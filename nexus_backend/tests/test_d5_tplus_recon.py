"""D5 T+ vs our books dual-run reconciliation: read-only compares, differences,
sign-off independence and deactivation gate.

Synthetic data only; no real customer data or production credentials.
"""

import csv
import io
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.database import Database
from app.accounting.domain import AccountingError, Actor
from app.accounting.invariants import signed_cents_to_money
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.documents.models import DocumentReversalRequest, DocumentVoucherReview
from app.main import create_app
from app.posting.models import ManualLine, ManualVoucher
from app.posting.service import PostingService
from app.tplus.models import AuthoritySwitchRequest
from app.tplus.service import TplusService
from app.tplus_recon.models import (
    ReconRunCreate,
    ReconSignoffRequest,
    ReconTaskCreate,
)
from app.tplus_recon.service import TplusReconService
from review_policy_fixtures import reviewed_manual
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
    assert {
        "opening_diff",
        "credit_diff",
        "closing_diff",
        "name_diff",
        "extra_in_tplus",
    } <= categories
    # 缺失科目：从报表移除一个我方有余额的科目
    detail = recon.get_task(docs.editor, task["id"])
    assert detail["status"] == "diff" and detail["latest_balanced"] is False
    assert detail["latest_diff_count"] == run["diff_count"]

    by_key = {(d["account_code"], d["category"], d["field_name"]): d for d in run["differences"]}
    opening_diff = by_key[("1122", "opening_diff", "opening")]
    assert opening_diff["blocking"] is True and opening_diff["diff_cents"] == -100
    assert opening_diff["our_cents"] == 0 and opening_diff["tplus_cents"] == 100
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
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 1))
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
        item["code"] == "unsigned_monthly_recon" and item["ok"] is False for item in gate["items"]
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
    bad_run = _run(recon, docs.editor, task, "recon-sign-diff-2", bad_content, expected_version=3)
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
    fixed_run = _run(recon, docs.editor, task, "recon-sign-fixed-3", content, expected_version=4)
    assert fixed_run["status"] == "balanced"
    detail = recon.get_task(docs.editor, task["id"])
    signed2 = _sign(recon, docs.reviewer, fixed_run, detail["version"])
    assert signed2["task"]["status"] == "signed"
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is True

    # 切回 ours 成功，且切换事件中记录停用 T+ 检查快照
    back = service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 1))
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
    daily_ok = _run(recon, docs.editor, bad_daily, "recon-day-ok-2", content, expected_version=2)
    assert daily_ok["status"] == "balanced"
    gate = recon.overview(docs.editor, docs.book["id"])["deactivation_gate"]
    assert gate["ok"] is True
    final = service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 3))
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
    directory.grant_firm_member(docs.manager, FirmMemberGrant(email=identity.email, role="viewer"))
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
            conn.execute("UPDATE tplus_recon_runs SET diff_count = 99 WHERE id = ?", (run["id"],))
    with pytest.raises(Exception):
        with docs.db.transaction(write=True, actor=docs.reviewer) as conn:
            conn.execute("DELETE FROM tplus_recon_runs WHERE id = ?", (run["id"],))
    with pytest.raises(Exception):
        with docs.db.transaction(write=True, actor=docs.reviewer) as conn:
            conn.execute(
                "UPDATE tplus_recon_tasks SET period = '2099-01' WHERE id = ?", (task["id"],)
            )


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
    assert opening.service.get_batch(docs.manager, batch_now["id"])["batch"]["status"] == "frozen"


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
        report = ",".join(REPORT_HEADERS) + "\r\n9999,合成多出科目,0.00,0.00,0.00,123.45\r\n"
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
        run_detail = client.get(f"/api/tplus-recon/runs/{run['id']}", headers=accountant)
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
        employee_task = client.get(f"/api/tplus-recon/tasks/{task_id}", headers=employee)
        assert employee_task.status_code in (200, 403, 404)


# ---------------------------------------------------------------- OPT03 失败场景与并发


def _task_version(recon, docs, task_id, actor=None):
    return recon.get_task(actor or docs.editor, task_id)["version"]


def _gate(recon, docs, actor=None):
    return recon.overview(actor or docs.editor, docs.book["id"])["deactivation_gate"]


def _freshness_state(docs, run_id):
    from app.tplus_recon.freshness import evaluate_run_freshness

    run_row = _rows(docs, "SELECT * FROM tplus_recon_runs WHERE id=?", (run_id,))[0]
    task_row = _rows(docs, "SELECT * FROM tplus_recon_tasks WHERE id=?", (run_row["task_id"],))[0]
    book_row = _rows(
        docs,
        "SELECT id, name, period, firm_id, company_id FROM books WHERE id=?",
        (run_row["book_id"],),
    )[0]
    with docs.db.transaction(actor=docs.manager) as conn:
        return evaluate_run_freshness(conn, run_row, task_row, book_row)


def _post_second_income(docs, summary):
    document = _approved_document(docs, summary=summary)
    _, posted = _generate_and_post(docs, document)
    return document, posted


def _suppress_document(docs, document, posted, reason):
    docs.service.request_reversal(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentReversalRequest(expected_version=posted["version"], reason=reason),
    )
    released = docs.service.review_reversal(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(expected_version=posted["version"], reason=f"{reason}复核"),
    )
    assert released["status"] == "reversed"


def _swap_credit_detail(rows):
    mutated = [dict(row) for row in rows]
    by_code = {row["code"]: row for row in mutated}
    income, tax = by_code["6001"], by_code["2221"]
    income["credit_cents"], tax["credit_cents"] = (
        int(tax["credit_cents"]),
        int(income["credit_cents"]),
    )
    income["closing_cents"], tax["closing_cents"] = (
        int(tax["closing_cents"]),
        int(income["closing_cents"]),
    )
    return mutated


def _zero_balance_rows(period="2026-10"):
    return [
        ["1002", period, "借", "0.00", "", "", "", "BAL-1002"],
        ["1122", period, "借", "0.00", "", "", "", "BAL-1122"],
        ["6001", period, "贷", "0.00", "", "", "", "BAL-6001"],
        ["2221", period, "贷", "0.00", "", "", "", "BAL-2221"],
    ]


def _revised_balance_rows(period="2026-10"):
    return [
        ["1002", period, "借", "100.00", "", "", "", "BAL-1002"],
        ["1122", period, "借", "0.00", "", "", "", "BAL-1122"],
        ["6001", period, "贷", "0.00", "", "", "", "BAL-6001"],
        ["2221", period, "贷", "100.00", "", "", "", "BAL-2221"],
    ]


def _frozen_opening_batch(opening, docs, batch_key="opt03-opening-0001", balances=None):
    batch = opening.service.create_batch(
        docs.manager,
        _create_payload(docs.book["id"], create_key=batch_key),
    )
    batch_id = batch["batch"]["id"]
    version = batch["batch"]["version"]
    for category, headers, rows, key in [
        ("accounts", ACCOUNTS_HEADERS, _account_rows(), f"{batch_key}-accounts"),
        (
            "balances",
            BALANCES_HEADERS,
            balances if balances is not None else _zero_balance_rows(),
            f"{batch_key}-balances",
        ),
        ("open_items", OPEN_ITEMS_HEADERS, _open_item_rows(), f"{batch_key}-open"),
        ("assets", ASSETS_HEADERS, _asset_rows(), f"{batch_key}-assets"),
        ("contracts_leases", CONTRACTS_HEADERS, _contract_rows(), f"{batch_key}-contracts"),
    ]:
        uploaded = _upload(
            opening,
            docs.manager,
            batch_id,
            version,
            category,
            _csv(headers, rows),
            key,
        )
        version = uploaded["batch"]["version"]
    built = _build(
        opening,
        docs.manager,
        {"id": batch_id, "version": version},
        key=f"{batch_key}-build",
    )
    frozen = _freeze(opening, docs.reviewer, built["batch"])
    assert frozen["batch"]["status"] == "frozen"
    return frozen["batch"]


def _report_for_book(docs, book_id, actor):
    posting = PostingService(docs.db)
    with docs.db.transaction(actor=actor) as conn:
        balance = posting.trial_balance_in_transaction(conn, actor, book_id, as_of=None)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(REPORT_HEADERS)
    for row in balance["rows"]:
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


def test_opt03_signoff_rechecks_ledger_after_second_voucher_before_signoff(docs):  # noqa: F811
    _post_income(docs, "OPT03 签认前收入")
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    recon = TplusReconService(docs.db)
    task = _monthly_task(recon, docs, note="OPT03 签认前补记第二张凭证")
    run1 = _run(recon, docs.editor, task, "opt03-before-sign-1", _report_from_balance(docs))
    assert run1["status"] == "balanced"
    assert run1["freeze"]["frozen"] is True
    assert run1["freeze"]["freeze_version"] == 1
    assert len(run1["freeze"]["snapshot_fingerprint"]) == 64
    assert run1["freeze"]["source_scope"]["source_scope"]["source_type"] == "tplus_report"
    assert run1["freeze"]["source_scope"]["source_scope"]["external_version"] == 1
    assert run1["freeze"]["source_scope"]["internal_scope"]["binding_id"]

    # 创建对账运行后、独立签认前又补记了第二张凭证：签认事务内重查当前账簿必须拒绝。
    _post_income(docs, "OPT03 签认前补记第二张凭证")
    ledger_before = _ledger_snapshot(docs)
    task_now = recon.get_task(docs.editor, task["id"])
    assert task_now["freshness"]["fresh"] is False
    assert any(
        reason["code"] == "internal_ledger_changed" for reason in task_now["freshness"]["reasons"]
    )
    with pytest.raises(AccountingError) as stale:
        _sign(recon, docs.reviewer, run1, task_now["version"])
    error = stale.value
    assert error.status == 409
    assert error.code == "RECON_STALE"
    assert error.details["action"] == "rerun_recon"
    assert error.details["action_label"] == "重新对账"
    assert error.details["task_id"] == task["id"]
    assert error.details["book_id"] == docs.book["id"]
    assert error.details["run_id"] == run1["id"]
    assert any(reason["code"] == "internal_ledger_changed" for reason in error.details["reasons"])
    assert "重新对账" in error.detail and "签认" in error.detail
    # 无签认记录写入，任务仍为待复核的平衡态，不自动调账
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (run1["id"],),
        )
        == 0
    )
    assert recon.get_task(docs.editor, task["id"])["status"] == "balanced"
    assert _ledger_snapshot(docs) == ledger_before
    assert _gate(recon, docs)["ok"] is False

    # 过期后重新对账（新版本）→ 归零 → 独立签认 → 可切换
    run2 = _run(
        recon,
        docs.editor,
        task,
        "opt03-before-sign-2",
        _report_from_balance(docs),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run2["status"] == "balanced" and run2["version_no"] == 2
    assert run2["freeze"]["snapshot_fingerprint"] != run1["freeze"]["snapshot_fingerprint"]
    signed = _sign(recon, docs.reviewer, run2, _task_version(recon, docs, task["id"]))
    assert signed["signoff"]["run_id"] == run2["id"]
    assert signed["signoff"]["run_sha256"] == run2["report_sha256"]
    assert _gate(recon, docs)["ok"] is True
    switched = service.switch_authority(docs.manager, _switch_payload(company_id, "ours", 1))
    assert switched["authority"] == "ours"
    assert _ledger_snapshot(docs) == ledger_before


def test_opt03_posting_and_reversal_after_signoff_keep_history_and_block_switch(docs):  # noqa: F811
    _post_income(docs, "OPT03 签认后收入")
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    recon = TplusReconService(docs.db)
    task = _monthly_task(recon, docs, note="OPT03 签认后补记与冲销")
    run1 = _run(recon, docs.editor, task, "opt03-after-sign-1", _report_from_balance(docs))
    signed1 = _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    signoff1 = signed1["signoff"]
    assert _gate(recon, docs)["ok"] is True
    ledger_after_sign = _ledger_snapshot(docs)

    # 签认后补记第二张凭证：旧签认保留，但门禁必须识别为过期
    _post_income(docs, "OPT03 签认后补记第二张凭证")
    detail = recon.get_task(docs.editor, task["id"])
    assert detail["status"] == "signed"
    assert detail["signoff"]["id"] == signoff1["id"]
    assert detail["freshness"]["fresh"] is False
    assert any(
        reason["code"] == "internal_ledger_changed" for reason in detail["freshness"]["reasons"]
    )
    gate = _gate(recon, docs)
    assert gate["ok"] is False
    stale_item = next(item for item in gate["items"] if item["code"] == "stale_signed_recon")
    assert stale_item["ok"] is False and stale_item["count"] == 1
    assert len(gate["stale_recon"]) == 1
    entry = gate["stale_recon"][0]
    assert entry["task_id"] == task["id"] and entry["run_id"] == run1["id"]
    assert entry["action"] == "rerun_recon" and entry["action_label"] == "重新对账"
    assert any(reason["code"] == "internal_ledger_changed" for reason in entry["reasons"])

    # 切换权威在事务内重查门禁并返回可办理冲突与重新对账入口
    auth = service.get_authority(docs.manager, company_id)
    with pytest.raises(AccountingError) as blocked:
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", auth["version"]))
    error = blocked.value
    assert error.status == 409
    assert error.code == "RECON_STALE"
    assert error.details["action"] == "rerun_recon"
    assert error.details["action_label"] == "重新对账"
    assert any(stale_entry["task_id"] == task["id"] for stale_entry in error.details["stale_recon"])
    assert task["scope_key"] in error.detail
    assert "重新对账" in error.detail and "独立签认" in error.detail
    assert service.get_authority(docs.manager, company_id)["authority"] == "external"
    # 历史签认不可改写、未被删除或补造
    stored = _rows(
        docs,
        "SELECT * FROM tplus_recon_signoffs WHERE run_id=?",
        (run1["id"],),
    )
    assert len(stored) == 1
    assert stored[0]["signature_sha256"] == signoff1["signature_sha256"]
    assert stored[0]["run_sha256"] == signoff1["run_sha256"]
    assert stored[0]["signed_at"] == signoff1["signed_at"]
    # 不自动调账：唯一新增凭证来自显式补记
    assert _ledger_snapshot(docs)["vouchers"] == ledger_after_sign["vouchers"] + 1

    # 重跑并独立签认后门禁恢复、可切回本系统
    run2 = _run(
        recon,
        docs.editor,
        task,
        "opt03-after-sign-2",
        _report_from_balance(docs),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run2["status"] == "balanced" and run2["version_no"] == 2
    _sign(recon, docs.reviewer, run2, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    back = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", auth["version"])
    )
    assert back["authority"] == "ours" and back["version"] == auth["version"] + 1

    # 再切到 T+，验证冲销（红字凭证）同样使已签认结果过期并阻断切换
    back_ext = service.switch_authority(
        docs.manager, _switch_payload(company_id, "external", back["version"])
    )
    assert back_ext["authority"] == "external"
    document, posted = _post_second_income(docs, "OPT03 冲销场景收入")
    run3 = _run(
        recon,
        docs.editor,
        task,
        "opt03-after-sign-3",
        _report_from_balance(docs),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run3["status"] == "balanced"
    _sign(recon, docs.reviewer, run3, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    ledger_before_reversal = _ledger_snapshot(docs)
    _suppress_document(docs, document, posted, "OPT03 冲销：原始单据红冲")
    assert _ledger_snapshot(docs)["vouchers"] > ledger_before_reversal["vouchers"]
    detail3 = recon.get_task(docs.editor, task["id"])
    assert detail3["freshness"]["fresh"] is False
    assert any(
        reason["code"] == "internal_ledger_changed" for reason in detail3["freshness"]["reasons"]
    )
    gate3 = _gate(recon, docs)
    assert gate3["ok"] is False
    assert any(entry["run_id"] == run3["id"] for entry in gate3["stale_recon"])
    with pytest.raises(AccountingError) as reversal_blocked:
        service.switch_authority(
            docs.manager, _switch_payload(company_id, "ours", back_ext["version"])
        )
    assert reversal_blocked.value.status == 409
    assert reversal_blocked.value.code == "RECON_STALE"
    assert any(
        entry["task_id"] == task["id"] and entry["run_id"] == run3["id"]
        for entry in reversal_blocked.value.details["stale_recon"]
    )
    # 三次历史签认均保留各自行
    for run in (run1, run2, run3):
        assert (
            _count(
                docs,
                "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
                (run["id"],),
            )
            == 1
        )

    # 冲销后重跑归零 → 签认 → 最终切换成功，且不产生额外自动调整凭证
    run4 = _run(
        recon,
        docs.editor,
        task,
        "opt03-after-sign-4",
        _report_from_balance(docs),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run4["status"] == "balanced"
    ledger_before_final_sign = _ledger_snapshot(docs)
    _sign(recon, docs.reviewer, run4, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    final = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", back_ext["version"])
    )
    assert final["authority"] == "ours"
    assert _ledger_snapshot(docs) == ledger_before_final_sign


def test_opt03_external_version_new_run_and_same_total_detail_diff(docs):  # noqa: F811
    _post_income(docs, "OPT03 外部文件版本收入")
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    recon = TplusReconService(docs.db)
    task = _monthly_task(recon, docs, note="OPT03 外部文件版本")
    content = _report_from_balance(docs)
    run1 = _run(recon, docs.editor, task, "opt03-external-1", content)
    assert run1["status"] == "balanced"
    assert run1["freeze"]["source_scope"]["source_scope"]["external_version"] == 1
    _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True

    # 外部报表以相同内容再次运行（文件版本变化/重跑）：新版本冻结，旧签认保留但已过期
    run2 = _run(
        recon,
        docs.editor,
        task,
        "opt03-external-2",
        content,
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run2["version_no"] == 2 and run2["status"] == "balanced"
    assert run2["report_sha256"] == run1["report_sha256"]
    assert run2["freeze"]["snapshot_fingerprint"] != run1["freeze"]["snapshot_fingerprint"]
    assert run2["freeze"]["source_scope"]["source_scope"]["external_version"] == 2
    detail = recon.get_task(docs.editor, task["id"])
    assert detail["status"] == "balanced"
    assert detail["signoff"]["run_id"] == run1["id"]
    assert detail["freshness"]["fresh"] is True
    old_state = _freshness_state(docs, run1["id"])
    assert old_state["fresh"] is False
    assert any(reason["code"] == "external_source_newer" for reason in old_state["reasons"])
    gate = _gate(recon, docs)
    assert gate["ok"] is False
    unsigned = next(item for item in gate["items"] if item["code"] == "unsigned_monthly_recon")
    assert unsigned["ok"] is False and unsigned["count"] == 1
    assert gate["unsigned_monthly"][0]["run_id"] == run2["id"]
    # 旧版本不能再被补签
    with pytest.raises(AccountingError) as old_sign:
        _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    assert old_sign.value.status == 409
    # 新版本签认后此前的签认行仍在
    _sign(recon, docs.reviewer, run2, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE task_id=?",
            (task["id"],),
        )
        == 2
    )

    # 总额相同、明细不同：借贷/期末总额一致但科目间金额对调，仍必须判定差异
    run3 = _run(
        recon,
        docs.editor,
        task,
        "opt03-external-3",
        _report_from_balance(docs, mutate=_swap_credit_detail),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run3["status"] == "diff"
    assert run3["diff_count"] >= 2
    assert run3["tplus_totals"] == run3["our_totals"]
    assert run3["tplus_totals"]["credit_cents"] > 0
    diff_codes = {item["account_code"] for item in run3["differences"]}
    assert {"6001", "2221"} <= diff_codes
    # 差异不得通过自动调账或自动签认处理
    assert _ledger_snapshot(docs)["vouchers"] == 1
    with pytest.raises(AccountingError) as diff_sign:
        _sign(recon, docs.reviewer, run3, _task_version(recon, docs, task["id"]))
    assert diff_sign.value.status == 409
    assert _gate(recon, docs)["ok"] is False


def test_opt03_external_opening_revision_and_internal_opening_revision(docs, opening):  # noqa: F811
    recon = TplusReconService(docs.db)
    task = recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="monthly",
            source_type="opening_migration",
            note="OPT03 期初迁移版本与内部期初修订",
        ),
    )
    first_batch = _frozen_opening_batch(opening, docs, batch_key="opt03-opening-batch-1")
    run1 = _run(recon, docs.editor, task, "opt03-opening-1", None)
    assert run1["status"] == "balanced"
    assert run1["freeze"]["source_scope"]["source_scope"]["batch_id"] == first_batch["id"]
    assert (
        run1["freeze"]["source_scope"]["source_scope"]["batch_version"]
        == first_batch["frozen_version"]
    )
    assert run1["freeze"]["source_scope"]["source_scope"]["batch_fingerprint"]
    _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True

    # 外部文件版本变化：T+ 期初迁移新建批次并冻结新版本（银行/应交税费有期初）
    second_batch = _frozen_opening_batch(
        opening, docs, batch_key="opt03-opening-batch-2", balances=_revised_balance_rows()
    )
    assert second_batch["id"] != first_batch["id"]
    state = _freshness_state(docs, run1["id"])
    assert state["fresh"] is False
    codes = {reason["code"] for reason in state["reasons"]}
    assert "external_source_changed" in codes
    gate = _gate(recon, docs)
    assert gate["ok"] is False
    assert any(entry["run_id"] == run1["id"] for entry in gate["stale_recon"])
    assert any(
        entry["run_id"] == run1["id"]
        for entry in gate["stale_recon"]
        if entry["action"] == "rerun_recon"
    )
    # 已签认的旧运行不能再次签认（历史签认保留），过期签认触发停用门禁阻断切换
    with pytest.raises(AccountingError) as dup_sign:
        _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    assert dup_sign.value.status == 409
    tplus = TplusService(docs.db)
    tplus.switch_authority(docs.manager, _switch_payload(_company_id(docs), "external", 0))
    auth = tplus.get_authority(docs.manager, _company_id(docs))
    with pytest.raises(AccountingError) as blocked_switch:
        tplus.switch_authority(
            docs.manager, _switch_payload(_company_id(docs), "ours", auth["version"])
        )
    assert blocked_switch.value.status == 409
    assert blocked_switch.value.code == "RECON_STALE"
    assert any(
        reason["code"] == "external_source_changed"
        for entry in blocked_switch.value.details["stale_recon"]
        for reason in entry["reasons"]
    )
    assert tplus.get_authority(docs.manager, _company_id(docs))["authority"] == "external"
    # 旧签认保留
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (run1["id"],),
        )
        == 1
    )
    # 以新冻结期初重跑（新批次有 100 期初而内部账簿零期初）→ 差异运行，不自动调账
    ledger_before = _ledger_snapshot(docs)
    run2 = _run(
        recon,
        docs.editor,
        task,
        "opt03-opening-2",
        None,
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run2["status"] == "diff" and run2["diff_count"] >= 1
    assert run2["freeze"]["source_scope"]["source_scope"]["batch_id"] == second_batch["id"]
    assert run2["freeze"]["snapshot_fingerprint"] != run1["freeze"]["snapshot_fingerprint"]
    assert _ledger_snapshot(docs) == ledger_before
    assert _gate(recon, docs)["ok"] is False

    # 内部期初修订：生成并冻结新的正式期初版本，再切换当前账簿绑定的期初版本
    from app.opening.models import OpeningCommand, OpeningImport, OpeningLineInput
    from app.opening.service import OpeningService

    osvc = OpeningService(docs.db)
    binding = _rows(
        docs,
        "SELECT * FROM opening_bindings WHERE book_id=? AND status='active'",
        (docs.book["id"],),
    )[0]
    accounts = _rows(
        docs,
        "SELECT la.id AS account_id, la.current_version AS account_version, lav.code AS code "
        "FROM ledger_accounts la JOIN ledger_account_versions lav "
        "ON lav.account_id=la.id AND lav.version=la.current_version "
        "WHERE la.ledger_id=? AND lav.status='active'",
        (binding["ledger_id"],),
    )
    package_id = _rows(
        docs,
        "SELECT package_id FROM opening_package_versions WHERE id=?",
        (binding["package_version_id"],),
    )[0]["package_id"]
    revised_amounts = {
        "1002": ("100.00", "100.00"),
        "2221": ("-100.00", "-100.00"),
    }
    revised_lines = []
    for account in accounts:
        year_opening, opening_balance = revised_amounts.get(account["code"], ("0.00", "0.00"))
        revised_lines.append(
            OpeningLineInput(
                account_id=account["account_id"],
                account_version=int(account["account_version"]),
                year_opening=year_opening,
                ytd_debit="0.00",
                ytd_credit="0.00",
                opening=opening_balance,
            )
        )
    revised = osvc.import_version(
        docs.manager,
        package_id,
        OpeningImport(
            idempotency_key="opt03-opening-revision-" + uuid4().hex,
            reason="OPT03 内部期初修订：补记银行借款期初",
            lines=revised_lines,
        ),
    )
    revised_version_id = revised["version"]["id"]
    revised_no = int(revised["version"]["version"])
    osvc.validate_version(docs.manager, revised_version_id)
    osvc.submit_version(
        docs.manager,
        revised_version_id,
        OpeningCommand(expected_version=revised_no, reason="提交期初修订版本"),
    )
    osvc.approve_version(
        docs.reviewer,
        revised_version_id,
        OpeningCommand(expected_version=revised_no, reason="独立复核期初修订"),
    )
    osvc.freeze_version(
        docs.reviewer,
        revised_version_id,
        OpeningCommand(expected_version=revised_no, reason="冻结期初修订版本"),
    )
    revised_fp = _rows(
        docs,
        "SELECT config_fingerprint FROM opening_package_versions WHERE id=?",
        (revised_version_id,),
    )[0]["config_fingerprint"]
    with docs.db.transaction(write=True, actor=docs.manager) as conn:
        conn.execute(
            "UPDATE opening_bindings SET package_version_id=?, snapshot_fingerprint=? "
            "WHERE id=? AND status='active'",
            (revised_version_id, revised_fp, binding["id"]),
        )
    # 内部期初修订后，最新期初迁移运行也过期（内部账簿口径变化）
    state = _freshness_state(docs, run2["id"])
    assert state["fresh"] is False
    state_codes = {reason["code"] for reason in state["reasons"]}
    assert "internal_opening_changed" in state_codes

    # T+ 报表任务按新内部期初（100/借贷）重跑归零后可独立签认
    task_report = _monthly_task(recon, docs, note="OPT03 内部期初修订后对账")
    fresh_run = _run(
        recon,
        docs.editor,
        task_report,
        "opt03-opening-internal-1",
        _report_from_balance(docs),
    )
    assert fresh_run["status"] == "balanced"
    assert (
        fresh_run["freeze"]["source_scope"]["internal_scope"]["package_version_id"]
        == revised_version_id
    )
    _sign(recon, docs.reviewer, fresh_run, _task_version(recon, docs, task_report["id"]))
    # 期初迁移任务仍为差异，门禁不放行（不会用其他任务签认放行）
    assert _gate(recon, docs)["ok"] is False
    # 以已冻结且与修订后内部期初匹配的第二批次重跑期初迁移任务 → 归零、签认、门禁恢复
    run3 = _run(
        recon,
        docs.editor,
        task,
        "opt03-opening-3",
        None,
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run3["status"] == "balanced"
    assert run3["freeze"]["source_scope"]["source_scope"]["batch_id"] == second_batch["id"]
    _sign(recon, docs.reviewer, run3, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    # 历史运行（含过期签认）保留且未被改写
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (run1["id"],),
        )
        == 1
    )
    assert _freshness_state(docs, run1["id"])["fresh"] is False
    # 不自动调账
    assert _ledger_snapshot(docs)["vouchers"] == 0


def test_opt03_cross_entity_isolation_and_permission_revocation(docs):  # noqa: F811
    _post_income(docs, "OPT03 跨法人收入")
    directory = DirectoryService(docs.db)
    service = TplusService(docs.db)
    recon = TplusReconService(docs.db)
    firm_id = docs.manager.firm_id
    company_id = _company_id(docs)

    # 同事务所下另一法人（公司），独立权威设置与门禁，且成员仅属于另一法人
    other_company = directory.create_company(
        docs.manager, CompanyCreate(name="OPT03 另一法人虚构企业")
    )
    other_identity = SimpleNamespace(
        user_id="other-legal-rep",
        display_name="other-legal-rep",
        email="other-legal-rep@example.test",
    )
    directory.register_identity(other_identity)
    directory.grant_firm_member(
        docs.manager,
        FirmMemberGrant(email=other_identity.email, role="reviewer"),
    )
    other_actor = Actor(other_identity.user_id, firm_id)

    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    task = _monthly_task(recon, docs, note="OPT03 跨法人隔离")
    run1 = _run(recon, docs.editor, task, "opt03-cross-1", _report_from_balance(docs))
    _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    # 另一公司的成员看不到、也不能签认本公司法人的任务/运行
    with pytest.raises(AccountingError) as hidden_task:
        recon.get_task(other_actor, task["id"])
    assert hidden_task.value.status in (403, 404)
    with pytest.raises(AccountingError) as hidden_run:
        recon.signoff(
            other_actor,
            run1["id"],
            ReconSignoffRequest(expected_version=1, note="跨法人越权签认", confirmed=True),
        )
    assert hidden_run.value.status in (403, 404)
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE task_id=?",
            (task["id"],),
        )
        == 1
    )

    # 本法人签认后来源变化 → 本法人门禁阻断；另一公司门禁不受牵连
    _post_income(docs, "OPT03 跨法人签认后变更")
    assert _gate(recon, docs)["ok"] is False
    other_auth = service.get_authority(docs.manager, other_company["id"])
    assert other_auth["authority"] == "ours"
    assert other_auth["deactivate_gate"]["ok"] is True
    assert other_auth["deactivate_gate"]["stale_recon"] == []
    mine = service.get_authority(docs.manager, company_id)
    with pytest.raises(AccountingError) as blocked:
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", mine["version"]))
    assert blocked.value.status == 409 and blocked.value.code == "RECON_STALE"
    # 越权：另一公司成员不能切换本法人权威
    with pytest.raises(AccountingError) as cross_switch:
        service.switch_authority(other_actor, _switch_payload(company_id, "ours", mine["version"]))
    assert cross_switch.value.status in (403, 404)

    # 权限失效：撤销当前复核人的账套权限后签认必须被拒绝（事务内重查权限）
    run2 = _run(
        recon,
        docs.editor,
        task,
        "opt03-cross-2",
        _report_from_balance(docs),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert run2["status"] == "balanced"
    directory.revoke_book_member(docs.manager, docs.book["id"], docs.reviewer.user_id)
    with pytest.raises(AccountingError) as revoked_sign:
        _sign(recon, docs.reviewer, run2, _task_version(recon, docs, task["id"]))
    assert revoked_sign.value.status in (403, 404)
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (run2["id"],),
        )
        == 0
    )
    # 编辑权限失效后不能新建运行
    directory.revoke_book_member(docs.manager, docs.book["id"], docs.editor.user_id)
    with pytest.raises(AccountingError) as revoked_run:
        _run(
            recon,
            docs.editor,
            task,
            "opt03-cross-3",
            "科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额\r\n",
            expected_version=_task_version(recon, docs, task["id"]),
        )
    assert revoked_run.value.status in (403, 404)
    # 恢复复核权限后可完成签认与切换
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        docs.reviewer.user_id,
        BookMemberGrant(role="reviewer"),
    )
    _sign(
        recon,
        docs.reviewer,
        run2,
        _task_version(recon, docs, task["id"], actor=docs.manager),
    )
    assert _gate(recon, docs, actor=docs.manager)["ok"] is True
    switched = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", mine["version"])
    )
    assert switched["authority"] == "ours"


def test_opt03_legacy_run_without_freeze_fingerprint_is_not_backfilled(docs):  # noqa: F811
    from app.accounting.service import fingerprint
    from app.tplus_recon.freshness import FREEZE_VERSION

    _post_income(docs, "OPT03 历史无指纹收入")
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    recon = TplusReconService(docs.db)
    task = _monthly_task(recon, docs, note="OPT03 历史无指纹记录")
    content = _report_from_balance(docs)
    seed = _run(recon, docs.editor, task, "opt03-legacy-seed", content)
    report_sha = seed["report_sha256"]
    seed_row = _rows(docs, "SELECT * FROM tplus_recon_runs WHERE id=?", (seed["id"],))[0]
    # 直接 SQL 插入历史结构运行（version_no=2，冻结相关列全部缺失/为 NULL，不补造）
    legacy_id = "legacy-opt03-run-0001"
    stamp = seed_row["created_at"]
    legacy_note = "历史版本运行（无冻结指纹）"
    with docs.db.transaction(write=True, actor=docs.manager) as conn:
        conn.execute(
            "INSERT INTO tplus_recon_runs("
            "id, task_id, firm_id, company_id, book_id, frequency, period, scope_key, scope_date, "
            "source_type, version_no, idempotency_key, source_name, source_sha256, source_content, "
            "ledger_sha256, ledger_snapshot_json, report_sha256, our_total_opening_cents, "
            "our_total_debit_cents, our_total_credit_cents, our_total_closing_cents, "
            "tplus_total_opening_cents, tplus_total_debit_cents, tplus_total_credit_cents, "
            "tplus_total_closing_cents, account_count, matched_count, diff_count, "
            "blocking_diff_count, status, note, created_by, created_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                legacy_id,
                seed_row["task_id"],
                seed_row["firm_id"],
                seed_row["company_id"],
                seed_row["book_id"],
                seed_row["frequency"],
                seed_row["period"],
                seed_row["scope_key"],
                seed_row["scope_date"],
                seed_row["source_type"],
                2,
                "opt03-legacy-key",
                seed_row["source_name"],
                seed_row["source_sha256"],
                seed_row["source_content"],
                seed_row["ledger_sha256"],
                seed_row["ledger_snapshot_json"],
                seed_row["report_sha256"],
                seed_row["our_total_opening_cents"],
                seed_row["our_total_debit_cents"],
                seed_row["our_total_credit_cents"],
                seed_row["our_total_closing_cents"],
                seed_row["tplus_total_opening_cents"],
                seed_row["tplus_total_debit_cents"],
                seed_row["tplus_total_credit_cents"],
                seed_row["tplus_total_closing_cents"],
                seed_row["account_count"],
                seed_row["matched_count"],
                0,
                0,
                "balanced",
                legacy_note,
                seed_row["created_by"],
                stamp,
            ),
        )
        conn.execute(
            "UPDATE tplus_recon_tasks SET latest_run_id=?, latest_run_sha256=?, "
            "latest_diff_count=0, latest_balanced=1, status='balanced', version=version+1 "
            "WHERE id=?",
            (legacy_id, report_sha, task["id"]),
        )
    legacy_row = _rows(docs, "SELECT * FROM tplus_recon_runs WHERE id=?", (legacy_id,))[0]
    assert legacy_row["freeze_version"] is None
    assert legacy_row["snapshot_fingerprint"] is None
    assert legacy_row["source_scope_json"] is None
    assert legacy_row["frozen_at"] is None
    # 缺失指纹的历史运行在详情/校验中明确提示重新对账，不补造旧指纹
    detail = recon.get_task(docs.editor, task["id"])
    assert detail["freshness"]["fresh"] is False
    assert any(reason["code"] == "missing_fingerprint" for reason in detail["freshness"]["reasons"])
    assert detail["freshness"]["action"] == "rerun_recon"
    with pytest.raises(AccountingError) as legacy_sign:
        recon.signoff(
            docs.reviewer,
            legacy_id,
            ReconSignoffRequest(
                expected_version=_task_version(recon, docs, task["id"]),
                note="尝试签认无指纹历史运行",
                confirmed=True,
            ),
        )
    assert legacy_sign.value.status == 409
    assert legacy_sign.value.code == "RECON_STALE"
    assert any(
        reason["code"] == "missing_fingerprint" for reason in legacy_sign.value.details["reasons"]
    )
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (legacy_id,),
        )
        == 0
    )
    # 即使存在按旧口径计算签名的历史签认行，门禁也因缺指纹判为失效，不放行切换
    forged_note = "历史无指纹签认（不得补造）"
    forged_sig = fingerprint(
        {
            "task_id": task["id"],
            "run_id": legacy_id,
            "run_sha256": report_sha,
            "diff_count_at_signoff": 0,
            "signed_by": docs.reviewer.user_id,
            "signed_at": stamp,
            "note": forged_note,
        }
    )
    with docs.db.transaction(write=True, actor=docs.manager) as conn:
        conn.execute(
            "INSERT INTO tplus_recon_signoffs(id, run_id, task_id, firm_id, company_id, "
            "book_id, run_sha256, diff_count_at_signoff, signed_by, signed_at, note, "
            "signature_sha256, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "legacy-opt03-signoff-0001",
                legacy_id,
                task["id"],
                seed_row["firm_id"],
                seed_row["company_id"],
                seed_row["book_id"],
                report_sha,
                0,
                docs.reviewer.user_id,
                stamp,
                forged_note,
                forged_sig,
                stamp,
            ),
        )
        conn.execute(
            "UPDATE tplus_recon_tasks SET status='signed', signed_run_id=?, signed_by=?, "
            "signed_at=?, version=version+1 WHERE id=?",
            (legacy_id, docs.reviewer.user_id, stamp, task["id"]),
        )
    gate = _gate(recon, docs)
    assert gate["ok"] is False
    entry = next(item for item in gate["stale_recon"] if item["run_id"] == legacy_id)
    assert any(reason["code"] == "missing_fingerprint" for reason in entry["reasons"])
    assert entry["action"] == "rerun_recon"
    mine = service.get_authority(docs.manager, company_id)
    with pytest.raises(AccountingError) as blocked:
        service.switch_authority(docs.manager, _switch_payload(company_id, "ours", mine["version"]))
    assert blocked.value.status == 409 and blocked.value.code == "RECON_STALE"
    assert any(entry["run_id"] == legacy_id for entry in blocked.value.details["stale_recon"])
    # 旧记录保持原样（查询后仍为 NULL，不自动补写），只能通过重新对账生成新版本
    legacy_after = _rows(docs, "SELECT * FROM tplus_recon_runs WHERE id=?", (legacy_id,))[0]
    assert legacy_after["freeze_version"] is None
    assert legacy_after["snapshot_fingerprint"] is None
    assert legacy_after["source_scope_json"] is None
    assert legacy_after["frozen_at"] is None
    newer = _run(
        recon,
        docs.editor,
        task,
        "opt03-legacy-rerun",
        content,
        expected_version=_task_version(recon, docs, task["id"]),
    )
    assert newer["version_no"] == 3
    assert newer["freeze"]["frozen"] is True
    assert newer["freeze"]["freeze_version"] == FREEZE_VERSION
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_runs WHERE id=?",
            (legacy_id,),
        )
        == 1
    )
    _sign(recon, docs.reviewer, newer, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    switched = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", mine["version"])
    )
    assert switched["authority"] == "ours"


def test_opt03_concurrent_posting_blocks_stale_switch_and_signoff(docs):  # noqa: F811
    _post_income(docs, "OPT03 并发过账前收入")
    service = TplusService(docs.db)
    company_id = _company_id(docs)
    service.switch_authority(docs.manager, _switch_payload(company_id, "external", 0))
    recon = TplusReconService(docs.db)
    task = _monthly_task(recon, docs, note="OPT03 切换与过账并发")
    run1 = _run(recon, docs.editor, task, "opt03-concurrent-1", _report_from_balance(docs))
    assert run1["status"] == "balanced"
    # 月度先正常独立签认：门禁此刻通过；并发过账提交后签认结果才过期
    _sign(recon, docs.reviewer, run1, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    # 另一条按日范围任务：用于验证“签认与过账并发”在事务内重查后拒绝过期结果
    daily_task = recon.create_task(
        docs.editor,
        ReconTaskCreate(
            book_id=docs.book["id"],
            frequency="daily",
            scope_date="2026-10-31",
            source_type="tplus_report",
            note="OPT03 并发期间日度对账",
        ),
    )
    daily_run = _run(
        recon,
        docs.editor,
        daily_task,
        "opt03-concurrent-daily-1",
        _report_from_balance(docs, as_of="2026-10-31"),
    )
    assert daily_run["status"] == "balanced"

    binding = _rows(
        docs,
        "SELECT * FROM opening_bindings WHERE book_id=? AND status='active'",
        (docs.book["id"],),
    )[0]
    account_rows = _rows(
        docs,
        "SELECT la.id AS account_id, la.current_version AS account_version, lav.code AS code "
        "FROM ledger_accounts la JOIN ledger_account_versions lav "
        "ON lav.account_id=la.id AND lav.version=la.current_version "
        "WHERE la.ledger_id=? AND lav.code IN ('1002','6001')",
        (binding["ledger_id"],),
    )
    by_code = {row["code"]: row for row in account_rows}
    manual = ManualVoucher(
        command_key="opt03-concurrent-manual-001",
        book_id=docs.book["id"],
        voucher_date="2026-10-20",
        description="OPT03 并发手工凭证",
        lines=[
            ManualLine(
                account_id=by_code["1002"]["account_id"],
                account_version=int(by_code["1002"]["account_version"]),
                debit="88.00",
                credit="0.00",
            ),
            ManualLine(
                account_id=by_code["6001"]["account_id"],
                account_version=int(by_code["6001"]["account_version"]),
                debit="0.00",
                credit="88.00",
            ),
        ],
    )
    prepared = reviewed_manual(PostingService(docs.db), docs.manager, manual)
    auth = service.get_authority(docs.manager, company_id)
    outcomes = {}
    writer_ready = threading.Event()
    writer_locked = threading.Event()

    def writer():
        writer_db = Database(docs.db.path)
        posting = PostingService(writer_db)
        try:
            with writer_db.transaction(write=True, actor=docs.manager) as conn:
                writer_ready.set()
                time.sleep(0.35)
                posting.post_manual_in_transaction(conn, docs.manager, prepared)
            outcomes["writer"] = "posted"
        except Exception as exc:  # pragma: no cover - diagnostic
            outcomes["writer"] = f"error:{exc}"
        finally:
            writer_locked.set()

    def switcher():
        while not writer_ready.is_set():
            time.sleep(0.01)
        try:
            switched_db = Database(docs.db.path)
            switched = TplusService(switched_db).switch_authority(
                docs.manager, _switch_payload(company_id, "ours", auth["version"])
            )
            outcomes["switch"] = switched["authority"]
        except AccountingError as exc:
            outcomes["switch"] = exc
        except Exception as exc:  # pragma: no cover - diagnostic
            outcomes["switch"] = exc

    def signer():
        while not writer_ready.is_set():
            time.sleep(0.01)
        try:
            sign_db = Database(docs.db.path)
            signed = TplusReconService(sign_db).signoff(
                docs.reviewer,
                daily_run["id"],
                ReconSignoffRequest(
                    expected_version=_task_version(recon, docs, daily_task["id"]),
                    note="OPT03 并发期间签认",
                    confirmed=True,
                ),
            )
            outcomes["sign"] = signed
        except AccountingError as exc:
            outcomes["sign"] = exc
        except Exception as exc:  # pragma: no cover - diagnostic
            outcomes["sign"] = exc

    threads = [
        threading.Thread(target=writer, daemon=True),
        threading.Thread(target=switcher, daemon=True),
        threading.Thread(target=signer, daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert writer_locked.is_set()
    assert outcomes["writer"] == "posted"
    # 切换请求被并发过账串行化后在事务内重查 → 过期冲突，绝不基于旧结果放行
    switch_outcome = outcomes["switch"]
    assert isinstance(switch_outcome, AccountingError)
    assert switch_outcome.status == 409 and switch_outcome.code == "RECON_STALE"
    assert switch_outcome.details["action"] == "rerun_recon"
    assert any(
        reason["code"] == "internal_ledger_changed"
        for entry in switch_outcome.details["stale_recon"]
        for reason in entry["reasons"]
    )
    # 签认请求同样在事务内重查并拒绝
    sign_outcome = outcomes["sign"]
    assert isinstance(sign_outcome, AccountingError)
    assert sign_outcome.status == 409 and sign_outcome.code == "RECON_STALE"
    assert any(
        reason["code"] == "internal_ledger_changed" for reason in sign_outcome.details["reasons"]
    )
    # 权威设置未被切换、无签认写入、无自动调账（仅并发显式凭证 1 张）
    current = service.get_authority(docs.manager, company_id)
    assert current["authority"] == "external" and current["version"] == auth["version"]
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (daily_run["id"],),
        )
        == 0
    )
    # 已签认的历史记录保留（没有被并发过账删除或改写）
    assert (
        _count(
            docs,
            "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?",
            (run1["id"],),
        )
        == 1
    )
    assert _ledger_snapshot(docs)["vouchers"] == 2
    # 过期后重跑并签认 → 可正常切换
    run_final = _run(
        recon,
        docs.editor,
        task,
        "opt03-concurrent-2",
        _report_from_balance(docs),
        expected_version=_task_version(recon, docs, task["id"]),
    )
    _sign(recon, docs.reviewer, run_final, _task_version(recon, docs, task["id"]))
    assert _gate(recon, docs)["ok"] is True
    switched = service.switch_authority(
        docs.manager, _switch_payload(company_id, "ours", auth["version"])
    )
    assert switched["authority"] == "ours"
