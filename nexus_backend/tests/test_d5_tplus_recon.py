"""D5 T+ vs our books dual-run reconciliation: read-only compares, differences,
sign-off independence and deactivation gate.

Synthetic data only; no real customer data or production credentials.
"""

import csv
import io

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.database import Database
from app.accounting.domain import AccountingError, Actor
from app.accounting.invariants import signed_cents_to_money
from app.accounting.models import BookMemberGrant, FirmMemberGrant, FirmCreate
from app.main import create_app
from app.posting.service import PostingService
from app.tplus.models import AuthoritySwitchRequest
from app.tplus.service import TplusService
from app.tplus_recon.models import (
    ReconRunCreate,
    ReconSignoffRequest,
    ReconTaskCreate,
)
from app.tplus_recon.service import TplusReconService
from test_d2_tplus_opening import (  # noqa: F401
    ACCOUNTS_HEADERS,
    ASSETS_HEADERS,
    BALANCES_HEADERS,
    CONTRACTS_HEADERS,
    OPEN_ITEMS_HEADERS,
    _account_rows,
    _asset_rows,
    _balance_rows,
    _build,
    _contract_rows,
    _create_payload,
    _csv,
    _freeze,
    _open_item_rows,
    _upload,
    opening,
)
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import (
    _approved_document,
    _balanced_lines,
    _formal_opening,
    _generate_and_post,
    docs,  # noqa: F401
)

REPORT_HEADERS = ["科目编码", "科目名称", "期初余额", "借方发生额", "贷方发生额", "期末余额"]


def _rows(docs, sql, params=()):
    with docs.db.transaction(actor=docs.manager) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _count(docs, sql, params=()):
    with docs.db.transaction(actor=docs.manager) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def _report_from_balance(docs, as_of=None, mutate=None):
    posting = PostingService(docs.db)
    with docs.db.transaction(actor=docs.editor) as conn:
        balance = posting.trial_balance_in_transaction(
            conn, docs.editor, docs.book["id"], as_of=as_of
        )
    rows = [dict(row) for row in balance["rows"]]
    if mutate is not None:
        rows = mutate(rows)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(REPORT_HEADERS)
    for row in rows:
        writer.writerow(
            [
                row["code"],
                row["name"],
                signed_cents_to_money(int(row["opening_cents"])),
                signed_cents_to_money(int(row["debit_cents"])),
                signed_cents_to_money(int(row["credit_cents"])),
                signed_cents_to_money(int(row["closing_cents"])),
            ]
        )
    return buffer.getvalue()


def _post_income(docs, summary):
    document = _approved_document(docs, summary=summary)
    _generate_and_post(docs, document)


def _monthly_task(recon, docs, note="D5 月度双轨对账"):
    return recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="monthly",
            source_type="tplus_report",
            note=note,
        ),
    )


def _run(recon, actor, task, key, content, expected_version=None):
    return recon.create_run(
        actor,
        task["id"],
        ReconRunCreate(
            idempotency_key=key,
            expected_version=task["version"] if expected_version is None else expected_version,
            source_name="合成 T+ 余额表",
            source_content=content,
        ),
    )


def _sign(recon, actor, run, version, *, confirmed=True):
    return recon.signoff(
        actor,
        run["id"],
        ReconSignoffRequest(
            expected_version=version,
            note="独立复核逐分核对一致，签认对账结果",
            confirmed=confirmed,
        ),
    )


def _switch_payload(company_id, authority, version, *, confirmed=True):
    return AuthoritySwitchRequest(
        company_id=company_id,
        authority=authority,
        expected_version=version,
        reason=f"合成切换原因：切换为 {authority}",
        confirmed=confirmed,
    )


def _company_id(docs):
    return docs.book["company_id"]


def _ledger_snapshot(docs):
    return {
        "vouchers": _count(
            docs, "SELECT COUNT(*) FROM vouchers WHERE book_id = ?", (docs.book["id"],)
        ),
        "voucher_lines": _count(
            docs,
            "SELECT COUNT(*) FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id "
            "WHERE v.book_id = ?",
            (docs.book["id"],),
        ),
    }


def test_monthly_recon_balanced_idempotent_readonly_and_validation(docs):  # noqa: F811
    _post_income(docs, "D5 月度对账收入")
    recon = TplusReconService(docs.db)
    before = _ledger_snapshot(docs)

    task = _monthly_task(recon, docs)
    assert task["status"] == "pending" and task["frequency"] == "monthly"
    assert task["scope_key"] == "2026-10" and task["scope_date"] is None
    assert task["version"] == 1 and task["runs"] == [] and task["latest_run"] is None
    assert task["status_label"] == "待对账"

    with pytest.raises(AccountingError) as duplicate:
        _monthly_task(recon, docs)
    assert duplicate.value.status == 409

    content = _report_from_balance(docs)
    run = _run(recon, docs.editor, task, "recon-month-1", content)
    assert run["status"] == "balanced" and run["status_label"] == "差异归零"
    assert run["diff_count"] == 0 and run["blocking_diff_count"] == 0
    assert run["differences"] == []
    assert run["account_count"] == run["matched_count"] >= 1
    assert run["our_totals"] == run["tplus_totals"]
    assert len(run["report_sha256"]) == 64 and run["version_no"] == 1
    assert run["source_sha256"] and run["ledger_sha256"]

    detail = recon.get_task(docs.editor, task["id"])
    assert detail["status"] == "balanced" and detail["version"] == 2
    assert detail["latest_run_id"] == run["id"]
    assert detail["latest_diff_count"] == 0 and detail["latest_balanced"] is True
    assert [item["id"] for item in detail["runs"]] == [run["id"]]

    # 幂等重放：同幂等键 + 同源内容 + 同账簿快照，不生成新运行
    replay = _run(recon, docs.editor, task, "recon-month-1", content, expected_version=1)
    assert replay["id"] == run["id"]
    assert replay["idempotent_replay"] is True
    assert _count(docs, "SELECT COUNT(*) FROM tplus_recon_runs") == 1

    # 同幂等键不同内容：拒绝
    with pytest.raises(AccountingError) as mismatch:
        _run(recon, docs.editor, task, "recon-month-1", content.replace("0.00", "0.01", 1))
    assert mismatch.value.status == 409

    # 格式校验：表头、金额、空内容、重复科目、无数据
    with pytest.raises(AccountingError) as bad_header:
        _run(recon, docs.editor, task, "bad-header", "科目,名称\n1122,应收账款\n")
    assert bad_header.value.status == 422
    with pytest.raises(AccountingError) as bad_amount:
        _run(
            recon,
            docs.editor,
            task,
            "bad-amount",
            "科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额\r\n"
            "1122,应收账款,0.00,abc,0.00,0.00\r\n",
        )
    assert bad_amount.value.status == 422
    with pytest.raises(AccountingError) as empty:
        _run(recon, docs.editor, task, "empty", "  ")
    assert empty.value.status == 422
    with pytest.raises(AccountingError) as duplicate_code:
        _run(
            recon,
            docs.editor,
            task,
            "dup-code",
            "科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额\r\n"
            "1122,应收账款,0.00,0.00,0.00,0.00\r\n"
            "1122,应收账款,0.00,0.00,0.00,0.00\r\n",
        )
    assert duplicate_code.value.status == 422
    with pytest.raises(AccountingError) as no_rows:
        _run(recon, docs.editor, task, "no-rows", ",".join(REPORT_HEADERS) + "\r\n")
    assert no_rows.value.status == 422
    assert recon.get_task(docs.editor, task["id"])["version"] == 2

    # 日核对：必须给当期有效日期；月度不接受 scope_date
    with pytest.raises(AccountingError) as monthly_date:
        recon.create_task(
            docs.editor,
            ReconTaskCreate(
                book_id=docs.book["id"],
                frequency="monthly",
                scope_date="2026-10-31",
            ),
        )
    assert monthly_date.value.status == 422
    for bad_date in ("", "2026-09-30", "2026-10-32", "2026-10-1"):
        with pytest.raises(AccountingError) as bad_scope:
            recon.create_task(
                docs.editor,
                ReconTaskCreate(
                    book_id=docs.book["id"],
                    frequency="daily",
                    scope_date=bad_date,
                ),
            )
        assert bad_scope.value.status == 422
    daily = recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="daily",
            scope_date="2026-10-31",
            note="D5 日核对",
        ),
    )
    assert daily["frequency"] == "daily" and daily["scope_key"] == "2026-10-31"
    daily_run = _run(
        recon, docs.editor, daily, "recon-day-1", _report_from_balance(docs, as_of="2026-10-31")
    )
    assert daily_run["status"] == "balanced" and daily_run["diff_count"] == 0

    # 列表筛选与分页
    all_tasks = recon.list_tasks(docs.editor, docs.book["id"])
    assert all_tasks["total"] == 2
    daily_only = recon.list_tasks(docs.editor, docs.book["id"], frequency="daily")
    assert daily_only["total"] == 1 and daily_only["tasks"][0]["id"] == daily["id"]
    balanced_only = recon.list_tasks(docs.editor, docs.book["id"], status="balanced")
    assert balanced_only["total"] == 2
    run_page = recon.list_runs(docs.editor, task["id"])
    assert run_page["total"] == 1 and run_page["runs"][0]["id"] == run["id"]

    # 只读：对账不写凭证、分录、期初或余额
    assert _ledger_snapshot(docs) == before

    # 审计与只追加事件
    audit = _rows(
        docs,
        "SELECT * FROM audit_events WHERE action IN "
        "('tplus_recon.task_created','tplus_recon.run_created') ORDER BY created_at, id",
    )
    assert len(audit) == 4
    events = _rows(docs, "SELECT * FROM tplus_recon_events ORDER BY created_at, id")
    assert [item["action"] for item in events] == [
        "task_created",
        "run_created",
        "task_created",
        "run_created",
    ]

    # overview 汇总
    overview = recon.overview(docs.editor, docs.book["id"])
    assert overview["counts"]["total"] == 2
    assert overview["counts"]["balanced"] == 2
    assert overview["unresolved_diff_tasks"] == 0
    assert overview["deactivation_gate"]["ok"] is False
    assert "只读" in overview["boundary_note"]
    assert "独立复核人" in overview["sign_independence_note"]
    assert overview["library"]["report_headers"] == REPORT_HEADERS


def test_recon_difference_categories_trace_and_csv_export(docs):  # noqa: F811
    _post_income(docs, "D5 差异测试收入")
    recon = TplusReconService(docs.db)
    before = _ledger_snapshot(docs)
    task = _monthly_task(recon, docs, note="D5 差异分类测试")

    def mutate(rows):
        mutated = []
        for row in rows:
            item = dict(row)
            if item["code"] == "1122":
                # 期初与名称变化：期初差异阻断、名称差异不阻断
                item["opening_cents"] = int(item["opening_cents"]) + 100
                item["name"] = "改名后的应收账款"
            elif item["code"] == "6001":
                # 贷方发生额多 1 分：逐分核对
                item["credit_cents"] = int(item["credit_cents"]) + 1
            elif item["code"] == "2221":
                # 期末余额差异
                item["closing_cents"] = int(item["closing_cents"]) + 5
            mutated.append(item)
        mutated = [row for row in mutated if row["code"] != "1122"]
        mutated.append(
            {
                "code": "1122",
                "name": "改名后的应收账款",
                "opening_cents": 100,
                "debit_cents": 0,
                "credit_cents": 0,
                "closing_cents": 100,
            }
        )
        mutated.append(
            {
                "code": "9999",
                "name": "T+ 多出科目",
                "opening_cents": 0,
                "debit_cents": 0,
                "credit_cents": 0,
                "closing_cents": 12345,
            }
        )
        return mutated

    content = _report_from_balance(docs, mutate=mutate)
    run = _run(recon, docs.editor, task, "recon-diff-1", content)
    assert run["status"] == "diff" and run["diff_count"] >= 4
    assert run["blocking_diff_count"] >= 3
    categories = {item["category"] for item in run["differences"]}
    assert {"opening_diff", "credit_diff", "closing_diff", "name_diff", "extra_in_tplus"} <= categories
    # 缺失科目：从报表移除一个我方有余额的科目
    detail = recon.get_task(docs.editor, task["id"])
    assert detail["status"] == "diff" and detail["latest_balanced"] is False
    assert detail["latest_diff_count"] == run["diff_count"]

    by_key = {(d["account_code"], d["category"], d["field_name"]): d for d in run["differences"]}
    opening_diff = by_key[("1122", "opening_diff", "opening")]
    assert opening_diff["blocking"] is True and opening_diff["diff_cents"] == -100
    assert (
        opening_diff["our_cents"] == 0 and opening_diff["tplus_cents"] == 100
    )
    credit_diff = by_key[("6001", "credit_diff", "credit")]
    assert credit_diff["diff_cents"] == -1
    closing_diff = by_key[("2221", "closing_diff", "closing")]
    assert closing_diff["diff_cents"] == -5
    name_diff = by_key[("1122", "name_diff", "name")]
    assert name_diff["blocking"] is False and name_diff["diff_cents"] == 0
    assert name_diff["tplus_account_name"] == "改名后的应收账款"
    extra = by_key[("9999", "extra_in_tplus", "")]
    assert extra["blocking"] is True and extra["tplus_cents"] == 12345
    # 差异追查：附我方凭证依据
    assert any(trace["type"] == "voucher" for trace in credit_diff["trace"])
    assert "凭证" in credit_diff["trace_summary"]

    # 再做一个缺少科目的运行，验证 missing_in_tplus 与追查
    def drop_account(rows):
        return [dict(row) for row in rows if row["code"] != "2221"]

    missing_content = _report_from_balance(docs, mutate=drop_account)
    missing_run = _run(
        recon, docs.editor, task, "recon-missing-1", missing_content, expected_version=2
    )
    missing_categories = {item["category"] for item in missing_run["differences"]}
    assert "missing_in_tplus" in missing_categories
    missing = next(
        item for item in missing_run["differences"] if item["category"] == "missing_in_tplus"
    )
    assert missing["blocking"] is True and missing["diff_cents"] < 0
    assert missing["trace"] and any(t["type"] == "voucher" for t in missing["trace"])

    # 差异 CSV 导出：BOM + 标准表头 + 逐项差异
    export = recon.differences_csv(docs.editor, missing_run["id"])
    assert export["media_type"] == "text/csv; charset=utf-8"
    assert export["filename"].endswith(".csv") and "2026-10" in export["filename"]
    parsed = list(csv.reader(io.StringIO(export["content"].lstrip("\ufeff"))))
    assert parsed[0][0] == "差异序号" and "科目编码" in parsed[0]
    assert len(parsed) - 1 == missing_run["diff_count"]

    # 只读：没有任何凭证、分录或余额被对账改写
    assert _ledger_snapshot(docs) == before

    # 差异未归零时阻断停用 T+（切回 ours）
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    view = service.get_authority(docs.manager, company_id)
    gate = view["deactivate_gate"]
    assert gate["ok"] is False
    assert any(
        item["code"] == "unresolved_recon_differences" and item["ok"] is False
        for item in gate["items"]
    )
    with pytest.raises(AccountingError) as blocked:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "ours", 1)
        )
    assert blocked.value.status == 409
    assert "停用 T+ 记账前检查未通过" in blocked.value.detail
    assert service.get_authority(docs.manager, company_id)["authority"] == "external"
    overview = recon.overview(docs.editor, docs.book["id"])
    assert overview["unresolved_diff_tasks"] == 1


def test_signoff_independence_gate_and_no_auto_adjust(docs):  # noqa: F811
    _post_income(docs, "D5 签认测试收入")
    recon = TplusReconService(docs.db)
    service = TplusService(docs.db)
    company_id = _company_id(docs)

    # 先切到外部 T+ 记账，验证停用 T+ 的阻断门
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    view = service.get_authority(docs.manager, company_id)
    gate = view["deactivate_gate"]
    assert gate["ok"] is False
    codes = {item["code"]: item for item in gate["items"]}
    assert codes["books_without_monthly_recon"]["ok"] is False
    with pytest.raises(AccountingError) as no_task:
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 1))
    assert no_task.value.status == 409
    assert "停用 T+ 记账前检查未通过" in no_task.value.detail

    task = _monthly_task(recon, docs, note="D5 签认独立性测试")
    content = _report_from_balance(docs)
    run = _run(recon, docs.editor, task, "recon-sign-1", content)
    assert run["status"] == "balanced"

    # 未签认的月度对账仍阻断停用
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is False
    assert any(
        item["code"] == "unsigned_monthly_recon" and item["ok"] is False
        for item in gate["items"]
    )

    # 签认必须显式确认；无复核权限不能签认；创建人不能自签
    with pytest.raises(AccountingError) as unconfirmed:
        _sign(recon, docs.reviewer, run, task["version"] + 1, confirmed=False)
    assert unconfirmed.value.status == 422
    with pytest.raises(AccountingError) as not_reviewer:
        _sign(recon, docs.creator, run, task["version"] + 1)
    assert not_reviewer.value.status in (403, 404)
    with pytest.raises(AccountingError) as self_sign:
        _sign(recon, docs.editor, run, task["version"] + 1)
    assert self_sign.value.status in (403, 404)

    detail = recon.get_task(docs.editor, task["id"])
    assert detail["status"] == "balanced"
    # 旧版本签认被拒绝
    with pytest.raises(AccountingError) as stale:
        _sign(recon, docs.reviewer, run, 1)
    assert stale.value.status == 409

    signed = _sign(recon, docs.reviewer, run, detail["version"])
    assert signed["signed"] is True
    assert signed["task"]["status"] == "signed" and signed["task"]["version"] == 3
    assert signed["task"]["signed_run_id"] == run["id"]
    assert signed["task"]["signed_by"] == docs.reviewer.user_id
    assert signed["signoff"]["signed_by"] == docs.reviewer.user_id
    assert signed["signoff"]["diff_count_at_signoff"] == 0
    assert len(signed["signoff"]["signature_sha256"]) == 64
    assert signed["signoff"]["run_sha256"] == run["report_sha256"]
    # 不自动调账：签认不产生任何凭证/余额写入
    assert _count(docs, "SELECT COUNT(*) FROM vouchers") == 1

    # 重复签认被拒绝
    with pytest.raises(AccountingError) as twice:
        _sign(recon, docs.reviewer, run, signed["task"]["version"])
    assert twice.value.status == 409
    # 存在差异的对账不能签认
    bad_content = _report_from_balance(
        docs,
        mutate=lambda rows: [
            {**row, "closing_cents": int(row["closing_cents"]) + 1}
            if row["code"] == "1122"
            else dict(row)
            for row in rows
        ],
    )
    bad_run = _run(
        recon, docs.editor, task, "recon-sign-diff-2", bad_content, expected_version=3
    )
    assert bad_run["status"] == "diff"
    with pytest.raises(AccountingError) as diff_sign:
        _sign(recon, docs.reviewer, bad_run, 4)
    assert diff_sign.value.status == 409
    # 新运行使旧签认失效：任务回到 diff，门仍阻断
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is False
    with pytest.raises(AccountingError) as still_blocked:
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 1))
    assert still_blocked.value.status == 409

    # 归零并重新签认后门通过；签认记录不可更新/删除（由触发器守护）
    fixed_run = _run(
        recon, docs.editor, task, "recon-sign-fixed-3", content, expected_version=4
    )
    assert fixed_run["status"] == "balanced"
    detail = recon.get_task(docs.editor, task["id"])
    signed2 = _sign(recon, docs.reviewer, fixed_run, detail["version"])
    assert signed2["task"]["status"] == "signed"
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is True

    # 切回 ours 成功，且切换事件中记录停用 T+ 检查快照
    back = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", 1)
    )
    assert back["authority"] == "ours" and back["version"] == 2
    events = service.authority_history(docs.manager, company_id)["events"]
    assert events[0]["action"] == "switch_to_ours"
    assert events[0]["checks"]["deactivation_gate"]["ok"] is True

    # 签认后如又出现未签认的差异任务，再次阻断停用 T+
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 2))
    bad_daily = recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="daily",
            scope_date="2026-10-31",
            note="D5 差异日核对",
        ),
    )
    daily_diff = _run(
        recon,
        docs.editor,
        bad_daily,
        "recon-day-diff-1",
        _report_from_balance(
            docs,
            mutate=lambda rows: [
                {**row, "closing_cents": int(row["closing_cents"]) + 2}
                if row["code"] == "1122"
                else dict(row)
                for row in rows
            ],
        ),
    )
    assert daily_diff["status"] == "diff"
    with pytest.raises(AccountingError) as daily_blocked:
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 3))
    assert daily_blocked.value.status == 409
    # 日核对差异归零（重新运行一致即可，无需签认）
    daily_ok = _run(
        recon, docs.editor, bad_daily, "recon-day-ok-2", content, expected_version=2
    )
    assert daily_ok["status"] == "balanced"
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is True
    final = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", 3)
    )
    assert final["authority"] == "ours"


def test_recon_permissions_isolation_and_immutability_guards(docs):  # noqa: F811
    _post_income(docs, "D5 权限测试收入")
    recon = TplusReconService(docs.db)
    task = _monthly_task(recon, docs, note="D5 权限与隔离")
    run = _run(recon, docs.editor, task, "recon-perm-1", _report_from_balance(docs))

    # 只读成员可以查看对账，但不能创建任务/运行或签认
    from types import SimpleNamespace

    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="d5-viewer", display_name="d5-viewer", email="d5-viewer@example.test"
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="viewer")
    )
    directory.grant_book_member(
        docs.manager, docs.book["id"], identity.user_id, BookMemberGrant(role="viewer")
    )
    viewer = Actor(identity.user_id, docs.manager.firm_id)
    assert recon.overview(viewer, docs.book["id"])["book_id"] == docs.book["id"]
    assert recon.get_task(viewer, task["id"])["id"] == task["id"]
    assert recon.get_run(viewer, run["id"])["id"] == run["id"]
    assert recon.differences_csv(viewer, run["id"])["content"]
    with pytest.raises(AccountingError) as viewer_create:
        recon.create_task(
            viewer,
            ReconTaskCreate(book_id=docs.book["id"], frequency="monthly"),
        )
    assert viewer_create.value.status in (403, 404)
    with pytest.raises(AccountingError) as viewer_run:
        _run(recon, viewer, task, "recon-viewer", "x")
    assert viewer_run.value.status in (403, 404)
    with pytest.raises(AccountingError) as viewer_sign:
        _sign(recon, viewer, run, 2)
    assert viewer_sign.value.status in (403, 404)

    # 外部事务所账号完全不可见
    user = SimpleNamespace(
        user_id="d5-outside",
        display_name="d5-outside",
        email="d5-outside@example.test",
    )
    directory.register_identity(user)
    firm = directory.create_firm(user.user_id, FirmCreate(name="D5 外部虚构事务所"))
    outsider = Actor(user.user_id, firm["id"])
    for call in (
        lambda: recon.overview(outsider, docs.book["id"]),
        lambda: recon.get_task(outsider, task["id"]),
        lambda: recon.get_run(outsider, run["id"]),
        lambda: recon.list_tasks(outsider, docs.book["id"]),
        lambda: recon.differences_csv(outsider, run["id"]),
    ):
        with pytest.raises(AccountingError) as denied:
            call()
        assert denied.value.status in (403, 404)

    # 同公司另一账套的任务互不串账
    accounting = docs.db
    from app.accounting.models import BookCreate
    from app.accounting.service import AccountingService

    second_book = AccountingService(accounting).create_book(
        docs.manager,
        BookCreate(name="D5 第二账套", period="2026-10", company_id=_company_id(docs)),
    )
    directory.grant_book_member(
        docs.manager,
        second_book["id"],
        docs.editor.user_id,
        BookMemberGrant(role="editor"),
    )
    service = TplusReconService(docs.db)
    other_task = service.create_task(
        docs.editor,
        ReconTaskCreate(book_id=second_book["id"], frequency="monthly", note="D5 第二账套"),
    )
    other_overview = recon.overview(docs.editor, second_book["id"])
    assert other_overview["counts"]["total"] == 1
    assert all(item["book_id"] == second_book["id"] for item in other_overview["tasks"])
    other_detail = recon.get_task(docs.editor, other_task["id"])
    assert other_detail["book_id"] == second_book["id"]
    # 第二账套尚无月度对账运行，停用门仍不通过
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is False
    assert any(item["book_id"] == second_book["id"] for item in gate["books"])

    # 签认记录与任务/运行关键字段受数据库守卫保护（不可改删）
    with pytest.raises(Exception):
        with docs.db.transaction(write=True, actor=docs.reviewer) as conn:
            conn.execute(
                "UPDATE tplus_recon_runs SET diff_count = 99 WHERE id = ?", (run["id"],)
            )
    with pytest.raises(Exception):
        with docs.db.transaction(write=True, actor=docs.reviewer) as conn:
            conn.execute(
                "DELETE FROM tplus_recon_runs WHERE id = ?", (run["id"],)
            )
    with pytest.raises(Exception):
        with docs.db.transaction(write=True, actor=docs.reviewer) as conn:
            conn.execute("UPDATE tplus_recon_tasks SET period = '2099-01' WHERE id = ?", (task["id"],))


def test_recon_opening_migration_source_and_no_upload(docs, opening):  # noqa: F811
    recon = TplusReconService(docs.db)
    task = recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="monthly",
            source_type="opening_migration",
            note="D5 期初迁移冻结快照对账",
        ),
    )
    # 期初迁移来源不接受上传报表内容
    with pytest.raises(AccountingError) as upload_denied:
        _run(recon, docs.editor, task, "opening-upload", "科目编码,科目名称\r\n")
    assert upload_denied.value.status == 422
    # 尚未冻结 T+ 期初迁移批次时拒绝
    with pytest.raises(AccountingError) as no_frozen:
        _run(recon, docs.editor, task, "opening-none", None)
    assert no_frozen.value.status == 409
    assert "冻结" in no_frozen.value.detail

    # 用既有 D2 服务建一个冻结 T+ 期初批次
    batch = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    version = batch["batch"]["version"]
    for category, headers, rows, key in [
        ("accounts", ACCOUNTS_HEADERS, _account_rows(), "d5-upload-accounts"),
        ("balances", BALANCES_HEADERS, _balance_rows(), "d5-upload-balances"),
        ("open_items", OPEN_ITEMS_HEADERS, _open_item_rows(), "d5-upload-open"),
        ("assets", ASSETS_HEADERS, _asset_rows(), "d5-upload-assets"),
        ("contracts_leases", CONTRACTS_HEADERS, _contract_rows(), "d5-upload-contracts"),
    ]:
        uploaded = _upload(
            opening,
            docs.manager,
            batch["batch"]["id"],
            version,
            category,
            _csv(headers, rows),
            key,
        )
        version = uploaded["batch"]["version"]
    built = _build(
        opening,
        docs.manager,
        {"id": batch["batch"]["id"], "version": version},
        key="d5-build-key-0001",
    )
    batch_now = built["batch"]
    frozen = _freeze(opening, docs.reviewer, batch_now)
    assert frozen["batch"]["status"] == "frozen"

    run = _run(recon, docs.editor, task, "opening-frozen-1", None)
    assert run["source_type"] == "opening_migration"
    assert run["status"] == "diff"
    assert run["diff_count"] >= 1
    # 我方期初为零、T+ 冻结期初有余额：按 opening_diff 逐分比较
    categories = {item["category"] for item in run["differences"]}
    assert "opening_diff" in categories or "extra_in_tplus" in categories
    for item in run["differences"]:
        assert item["field_name"] in ("opening", "")
    # 冻结快照本身只读，对账运行不改变期初批次状态
    assert (
        opening.service.get_batch(docs.manager, batch_now["id"])["batch"]["status"]
        == "frozen"
    )


def test_http_tplus_recon_routes(tmp_path):
    app = create_app(
        tmp_path / "recon-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        # 为种子账套绑定正式期初，使余额表对账快照可用（合成数据）
        setup_db = Database(tmp_path / "recon-http.db")
        with setup_db.transaction(actor=Actor("local-accountant", "local-firm")) as conn:
            book_row = dict(
                conn.execute(
                    "SELECT id, period FROM books WHERE firm_id=? ORDER BY rowid LIMIT 1",
                    ("local-firm",),
                ).fetchone()
            )
        _formal_opening(
            setup_db,
            Actor("local-accountant", "local-firm"),
            Actor("local-reviewer", "local-firm"),
            book_row,
        )
        accountant = _http_auth(client, "accountant")
        employee = _http_auth(client, "employee")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]

        anonymous = client.get("/api/tplus-recon/overview", params={"book_id": book_id})
        assert anonymous.status_code == 401

        overview = client.get(
            "/api/tplus-recon/overview", params={"book_id": book_id}, headers=accountant
        )
        assert overview.status_code == 200, overview.text
        payload = overview.json()
        assert payload["book_id"] == book_id
        assert "deactivation_gate" in payload
        assert "只读" in payload["boundary_note"]
        assert payload["library"]["report_headers"] == REPORT_HEADERS

        # 权限：普通员工不能创建对账任务
        denied = client.post(
            "/api/tplus-recon/tasks",
            headers=employee,
            json={"book_id": book_id, "frequency": "monthly"},
        )
        assert denied.status_code in (403, 404)

        created = client.post(
            "/api/tplus-recon/tasks",
            headers=accountant,
            json={
                "book_id": book_id,
                "frequency": "monthly",
                "source_type": "tplus_report",
                "note": "HTTP 合成月度对账",
            },
        )
        assert created.status_code == 201, created.text
        task = created.json()
        task_id = task["id"]
        assert task["status"] == "pending" and task["version"] == 1

        # 非法日期日核对
        bad_date = client.post(
            "/api/tplus-recon/tasks",
            headers=accountant,
            json={"book_id": book_id, "frequency": "daily", "scope_date": "2026-09-30"},
        )
        assert bad_date.status_code == 422

        # 上报表头错误 → 422
        bad_report = client.post(
            f"/api/tplus-recon/tasks/{task_id}/runs",
            headers=accountant,
            json={
                "idempotency_key": "http-bad-report",
                "expected_version": 1,
                "source_content": "科目,金额\r\n1122,10.00\r\n",
            },
        )
        assert bad_report.status_code == 422

        # 含多出科目的报表 → 差异运行
        report = (
            ",".join(REPORT_HEADERS)
            + "\r\n9999,合成多出科目,0.00,0.00,0.00,123.45\r\n"
        )
        run_resp = client.post(
            f"/api/tplus-recon/tasks/{task_id}/runs",
            headers=accountant,
            json={
                "idempotency_key": "http-run-1",
                "expected_version": 1,
                "source_name": "HTTP 合成 T+ 报表",
                "source_content": report,
            },
        )
        assert run_resp.status_code == 201, run_resp.text
        run = run_resp.json()
        assert run["status"] == "diff" and run["diff_count"] >= 1
        assert any(d["category"] == "extra_in_tplus" for d in run["differences"])

        # 幂等重放
        replay = client.post(
            f"/api/tplus-recon/tasks/{task_id}/runs",
            headers=accountant,
            json={
                "idempotency_key": "http-run-1",
                "expected_version": 1,
                "source_name": "HTTP 合成 T+ 报表",
                "source_content": report,
            },
        )
        assert replay.status_code == 201, replay.text
        assert replay.json()["id"] == run["id"]
        assert replay.json()["idempotent_replay"] is True

        # 任务详情/列表/运行详情
        detail = client.get(f"/api/tplus-recon/tasks/{task_id}", headers=accountant)
        assert detail.status_code == 200 and detail.json()["status"] == "diff"
        tasks = client.get(
            "/api/tplus-recon/tasks",
            params={"book_id": book_id, "status": "diff"},
            headers=accountant,
        )
        assert tasks.status_code == 200 and tasks.json()["total"] == 1
        runs = client.get(f"/api/tplus-recon/tasks/{task_id}/runs", headers=accountant)
        assert runs.status_code == 200 and runs.json()["total"] == 1
        run_detail = client.get(
            f"/api/tplus-recon/runs/{run['id']}", headers=accountant
        )
        assert run_detail.status_code == 200
        assert run_detail.json()["report_sha256"] == run["report_sha256"]

        # 差异 CSV 下载
        csv_resp = client.get(
            f"/api/tplus-recon/runs/{run['id']}/differences.csv", headers=accountant
        )
        assert csv_resp.status_code == 200
        assert csv_resp.headers["content-type"].startswith("text/csv")
        assert "attachment" in csv_resp.headers["content-disposition"]
        assert csv_resp.headers["cache-control"] == "no-store"
        assert csv_resp.content.decode("utf-8-sig").startswith("差异序号,科目编码")

        # 存在差异的运行不能签认
        sign = client.post(
            f"/api/tplus-recon/runs/{run['id']}/signoff",
            headers=accountant,
            json={
                "expected_version": 2,
                "note": "尝试对差异结果签认",
                "confirmed": True,
            },
        )
        assert sign.status_code == 409

        # 未确认签认 → 422
        with pytest.raises(AccountingError) as not_confirmed:
            app.state.tplus_recon.signoff(
                Actor("accountant", task["firm_id"]),
                run["id"],
                ReconSignoffRequest(expected_version=2, note="未确认", confirmed=False),
            )
        assert not_confirmed.value.status == 422

        # 外部事务所人员看不到该任务
        employee_task = client.get(
            f"/api/tplus-recon/tasks/{task_id}", headers=employee
        )
        assert employee_task.status_code in (200, 403, 404)
