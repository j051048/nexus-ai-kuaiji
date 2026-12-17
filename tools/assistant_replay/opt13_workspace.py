"""Synthetic workspace and raw-record seeding for OPT13 evidence-task replay.

All records are fictional synthetic data.  Raw records are seeded only so the
real read paths (OPT11 agent investigation engine and the restricted assistant
tool chain) can be exercised; no precomputed differences/checks/answers are
written anywhere.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import sys
import uuid as _uuid
from pathlib import Path
from types import SimpleNamespace

_REPO = Path(__file__).resolve().parents[2]
_BACKEND = _REPO / "nexus_backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.accounting.database import Database  # noqa: E402
from app.accounting.directory import DirectoryService  # noqa: E402
from app.accounting.domain import Actor  # noqa: E402
from app.accounting.models import (  # noqa: E402
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService  # noqa: E402
from app.b04_close.models import CloseCommand, ClosePreflight  # noqa: E402
from app.b04_close.service import CloseService  # noqa: E402
from app.ledgers.models import EntityCreate, ManagerGrant  # noqa: E402
from app.ledgers.service import LedgersService  # noqa: E402
from app.opening.models import (  # noqa: E402
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from app.opening.service import OpeningService  # noqa: E402
from app.posting.models import OpeningBind  # noqa: E402
from app.posting.service import PostingService  # noqa: E402
from app.reports.models import ReportCommand  # noqa: E402
from app.reports.service import ReportService  # noqa: E402
from app.subledger.models import (  # noqa: E402
    BankAccountCreate,
    ControlAccountCreate,
    OpenItemCreate,
)
from app.subledger.service import SubledgerService  # noqa: E402
from app.writeoff.models import WriteoffImportCreate  # noqa: E402
from app.writeoff.service import WriteoffService  # noqa: E402

PERIOD = "2026-10"
CD_RECEIPT_HEADER = "回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号"
CD_STATEMENT_HEADER = "交易流水号,交易日期,账户名称,账号,对方户名,对方账号,借贷标志,发生额,账户余额,摘要,附言,关联合同号,关联回单号"

CLOSE_CHECK_CODES = (
    "unposted_periodic",
    "unapproved_drafts",
    "subledger_control",
    "bank_reconciliation",
    "trial_balance",
    "report_checks",
    "unposted_manual",
    "fee_variance_pending",
)
CLOSE_CHECK_LABELS = {
    "unposted_periodic": "期末草稿未记账",
    "unapproved_drafts": "未复核草稿",
    "subledger_control": "辅助核算控制不平",
    "bank_reconciliation": "银行对账未通过",
    "trial_balance": "试算不平衡",
    "report_checks": "报表检查",
    "unposted_manual": "待审手工凭证",
    "fee_variance_pending": "规费差异待查",
}


@contextlib.contextmanager
def deterministic_ids(namespace: str):
    """Make uuid4 deterministic inside this process for reproducible replay.

    Production code is not modified: module attributes bound to ``uuid.uuid4``
    are temporarily replaced and restored afterwards.  Each call produces a
    valid version-4 UUID derived from the namespace and a counter so separate
    workspaces and samples never share generated IDs.
    """
    from app.accounting import service as _accounting_service

    original = _uuid.uuid4
    original_now = _accounting_service.now
    fixed_stamp = "2026-10-31T23:59:59+00:00"

    def fake_now():
        return fixed_stamp

    counter = [0]

    def fake():
        counter[0] += 1
        digest = hashlib.sha256(f"opt13:{namespace}:{counter[0]}".encode("utf-8")).digest()
        return _uuid.UUID(bytes=digest[:16], version=4)

    patched = []
    for module in list(sys.modules.values()):
        if module is None:
            continue
        try:
            if getattr(module, "uuid4", None) is original:
                module.uuid4 = fake
                patched.append(module)
            if getattr(module, "now", None) is original_now:
                module.now = fake_now
        except Exception:
            pass
    _uuid.uuid4 = fake
    _accounting_service.now = fake_now
    try:
        yield
    finally:
        _uuid.uuid4 = original
        _accounting_service.now = original_now
        for module in list(sys.modules.values()):
            if module is None:
                continue
            try:
                if getattr(module, "uuid4", None) is fake:
                    module.uuid4 = original
                if getattr(module, "now", None) is fake_now:
                    module.now = original_now
            except Exception:
                pass


def _user(directory, name):
    identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(identity)
    return identity


def _version(account) -> int:
    data = dict(account)
    return int(data.get("version") or data.get("current_version") or 1)


def _csv(header: str, rows: list[str]) -> str:
    return "\n".join([header, *rows])


def _sha(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_workspace(tmp_path):
    """Build a full migrated SQLite workspace with fictional chart of accounts."""
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = Database(tmp_path / "opt13_evidence.db")
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    ledgers = LedgersService(db)
    opening = OpeningService(db)
    posting = PostingService(db)
    subledger = SubledgerService(db)
    writeoff = WriteoffService(db)

    owner = _user(directory, "opt13-owner")
    firm = directory.create_firm(owner.user_id, FirmCreate(name="合成证据评测事务所"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name="合成证据评测公司"))
    book = accounting.create_book(
        manager,
        BookCreate(name="合成证据评测账套 2026-10", period=PERIOD, company_id=company["id"]),
    )

    def member(name: str, firm_role: str, book_role: str) -> Actor:
        identity = _user(directory, name)
        directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role=firm_role))
        directory.grant_book_member(
            manager, book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
        return Actor(identity.user_id, firm["id"])

    maker = member("opt13-maker", "operator", "editor")
    reviewer = member("opt13-reviewer", "reviewer", "reviewer")
    viewer = member("opt13-viewer", "operator", "viewer")
    ledgers.grant_manager(
        manager, book["id"], ManagerGrant(user_id=reviewer.user_id, reason="OPT13 合成期初独立复核")
    )

    with db.transaction(actor=manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()[0]
        book_row = dict(conn.execute("SELECT * FROM books WHERE id=?", (book["id"],)).fetchone())
    policy = opening.create_policy(
        manager,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="OPT13 合成核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = {
        code: opening.create_account(
            manager,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="OPT13 合成核算科目",
            ),
        )
        for code, name, category, normal in (
            ("1002", "银行存款", "asset", "debit"),
            ("1122", "应收账款", "asset", "debit"),
            ("2202", "应付账款", "liability", "credit"),
            ("2241", "其他应付款", "liability", "credit"),
            ("6001", "主营业务收入", "income", "credit"),
            ("6601", "销售费用", "expense", "debit"),
            ("6602", "管理费用", "expense", "debit"),
        )
    }
    package = opening.create_package(
        manager,
        OpeningPackageCreate(ledger_id=ledger_id, target_period=PERIOD, policy_id=policy["id"]),
    )
    version = opening.import_version(
        manager,
        package["package"]["id"],
        OpeningImport(
            idempotency_key="opt13-synthetic-opening-2026-10",
            reason="OPT13 合成零期初，不编造业务余额",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=_version(account),
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="0.00",
                )
                for account in accounts.values()
            ],
        ),
    )
    version_id = version["version"]["id"]
    opening.validate_version(manager, version_id)
    opening.submit_version(
        manager, version_id, OpeningCommand(expected_version=1, reason="提交 OPT13 零余额期初")
    )
    opening.approve_version(
        reviewer, version_id, OpeningCommand(expected_version=1, reason="独立确认 OPT13 期初")
    )
    opening.freeze_version(
        reviewer, version_id, OpeningCommand(expected_version=1, reason="冻结 OPT13 期初")
    )
    posting.bind_opening(
        manager,
        OpeningBind(book_id=book["id"], package_version_id=version_id, reason="OPT13 绑定期初"),
    )
    entities = {}
    for code, name in (
        ("CUST-A", "合成客户甲"),
        ("CUST-B", "合成客户乙"),
        ("SUP-A", "合成供方甲"),
    ):
        entities[name] = ledgers.create_entity(
            manager, book["id"], EntityCreate(kind="counterparty", code=code, name=name)
        )
    for kind, code in (("receivable", "1122"), ("payable", "2202")):
        subledger.configure_control_account(
            manager,
            ControlAccountCreate(
                book_id=book["id"],
                kind=kind,
                control_account_id=accounts[code]["id"],
                control_account_version=_version(accounts[code]),
                required_aux=[],
                effective_from="2026-01",
                reason="OPT13 合成控制科目",
            ),
        )

    def make_item(name, kind, amount, day, account_code):
        return subledger.create_item(
            manager,
            OpenItemCreate(
                book_id=book["id"],
                kind=kind,
                counterparty_id=entities[name]["id"],
                control_account_id=accounts[account_code]["id"],
                control_account_version=_version(accounts[account_code]),
                original_date=f"2026-10-{day:02d}",
                due_date="2026-10-28",
                amount=amount,
                reason="OPT13 合成未结事项",
            ),
        )

    ws = SimpleNamespace(
        tmp_path=tmp_path,
        db=db,
        directory=directory,
        accounting=accounting,
        opening=opening,
        posting=posting,
        subledger=subledger,
        writeoff=writeoff,
        manager=manager,
        maker=maker,
        reviewer=reviewer,
        viewer=viewer,
        book=book,
        book_row=book_row,
        accounts=accounts,
        entities=entities,
        bank_account=None,
        report_service=ReportService(db),
        close_service=CloseService(db),
        item=make_item,
        raw_registry={},  # object_id -> {source_key, object_type, version}
        samples={},  # sample_id -> context
        event_counter=0,
    )
    return ws


def clone_workspace(base, tmp_path):
    """Create an independent fresh workspace from a pristine built template.

    Each sample still gets its own SQLite database file and service objects;
    the template is only migrated once so a 35-sample matrix does not repeat
    the expensive migration/fixture build 35 times.  No seeded business data
    from the template is shared with clones.
    """
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = Path(base.db.path)
    target_path = tmp_path / "opt13_evidence.db"
    shutil.copy2(source, target_path)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(source) + suffix)
        if sidecar.exists():
            shutil.copy2(sidecar, Path(str(target_path) + suffix))
    db = Database(target_path)

    def plain(value):
        if isinstance(value, (str, int, float, bool, type(None))):
            return value
        if isinstance(value, dict):
            return {key: plain(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        if hasattr(value, "keys"):
            return {key: plain(value[key]) for key in value.keys()}
        return value

    ws = SimpleNamespace(
        tmp_path=tmp_path,
        db=db,
        directory=DirectoryService(db),
        accounting=AccountingService(db),
        opening=OpeningService(db),
        posting=PostingService(db),
        subledger=SubledgerService(db),
        writeoff=WriteoffService(db),
        manager=base.manager,
        maker=base.maker,
        reviewer=base.reviewer,
        viewer=base.viewer,
        book=plain(base.book),
        book_row=dict(base.book_row),
        accounts=plain(base.accounts),
        entities=plain(base.entities),
        bank_account=None,
        report_service=ReportService(db),
        close_service=CloseService(db),
        item=None,
        raw_registry={},
        samples={},
        event_counter=0,
    )

    def make_item(name, kind, amount, day, account_code):
        return ws.subledger.create_item(
            ws.manager,
            OpenItemCreate(
                book_id=ws.book["id"],
                kind=kind,
                counterparty_id=ws.entities[name]["id"],
                control_account_id=ws.accounts[account_code]["id"],
                control_account_version=_version(ws.accounts[account_code]),
                original_date=f"2026-10-{day:02d}",
                due_date="2026-10-28",
                amount=amount,
                reason="OPT13 合成未结事项",
            ),
        )

    ws.item = make_item
    return ws


def _register(ws, object_id, source_key, object_type, version):
    ws.raw_registry[str(object_id)] = {
        "source_key": source_key,
        "object_type": object_type,
        "version": str(version),
    }


def _import_bank(ws, *, tag: str, receipt_no: str, statement_no: str):
    """Seed one bank unmatched receipt + statement + open items."""
    contradiction = "contradiction" in tag
    if ws.bank_account is None:
        account = ws.accounts["1002"]
        ws.bank_account = ws.subledger.create_bank_account(
            ws.manager,
            BankAccountCreate(
                book_id=ws.book["id"],
                name="合成基本户",
                ledger_account_id=account["id"],
                ledger_account_version=_version(account),
                reason="OPT13 合成银行账户",
            ),
        )
    items = []
    if contradiction:
        items.append(ws.item("合成客户甲", "receivable", "100.00", 5, "1122"))
        items.append(ws.item("合成客户甲", "receivable", "100.00", 6, "1122"))
    else:
        items.append(ws.item("合成客户甲", "receivable", "100.00", 5, "1122"))
    receipt_result = ws.writeoff.import_file(
        ws.maker,
        WriteoffImportCreate(
            book_id=ws.book["id"],
            bank="chengdu_bank",
            kind="bank_receipt",
            filename=f"opt13-{tag}-receipts.csv",
            content=_csv(
                CD_RECEIPT_HEADER,
                [
                    f"{receipt_no},2026-10-15,收款,合成客户甲,622200001111,合成证据评测公司,"
                    f"622200009999,80.00,规费,十月规费,HT-2026-11"
                ],
            ),
            bank_account_id=ws.bank_account["id"],
            idempotency_key=f"opt13-{tag}-receipt",
            reason="OPT13 合成导入回单",
        ),
    )
    statement_rows = [
        f"{statement_no},2026-10-15,合成证据评测公司,622200009999,合成客户甲,"
        f"622200001111,贷,80.00,1800.00,规费,十月规费,HT-2026-11,{receipt_no}"
    ]
    if contradiction:
        # A second same-amount / same-counterparty unmatched statement line makes
        # the receipt genuinely ambiguous (contradictory candidate evidence).
        statement_rows.append(
            f"{statement_no}B,2026-10-15,合成证据评测公司,622200009999,合成客户甲,"
            f"622200001111,贷,80.00,1800.00,规费,十月规费,HT-2026-11,"
        )
    ws.writeoff.import_file(
        ws.reviewer,
        WriteoffImportCreate(
            book_id=ws.book["id"],
            bank="chengdu_bank",
            kind="bank_statement",
            filename=f"opt13-{tag}-statement.csv",
            content=_csv(
                CD_STATEMENT_HEADER,
                statement_rows,
            ),
            bank_account_id=ws.bank_account["id"],
            idempotency_key=f"opt13-{tag}-statement",
            reason="OPT13 合成导入流水",
        ),
    )
    receipt_id = receipt_result["created"]["receipts"][0]
    with ws.db.transaction(actor=ws.maker) as conn:
        receipt = dict(
            conn.execute("SELECT * FROM writeoff_receipts WHERE id=?", (receipt_id,)).fetchone()
        )
    overview = ws.writeoff.overview(ws.maker, ws.book["id"])
    statement = None
    for line in overview.get("statement_lines") or []:
        if (
            str(line.get("external_ref") or "") == receipt_no
            or str(line.get("serial_no")) == statement_no
        ):
            statement = line
            break
    _register(
        ws, receipt["id"], f"bank-{tag}-receipt", "writeoff_receipt", receipt.get("version", 1)
    )
    _register(ws, receipt_result["file"]["id"], f"bank-{tag}-receipt-file", "writeoff_bank_file", 1)
    for index, item in enumerate(items):
        _register(
            ws,
            item["id"],
            f"bank-{tag}-item-{index}",
            "subledger_open_item",
            item.get("version", 1),
        )
    if statement is not None:
        line_id = statement.get("line_id") or statement.get("id")
        _register(ws, line_id, f"bank-{tag}-statement", "bank_statement_line", 1)
    else:
        line_id = receipt.get("matched_line_id")
    return {
        "target_id": receipt["id"],
        "receipt": receipt,
        "items": items,
        "line_id": line_id,
        "raw_refs": [
            {
                "source_key": f"bank-{tag}-receipt",
                "object_type": "writeoff_receipt",
                "content_sha256": _sha(f"bank-{tag}-receipt"),
                "record_version": str(receipt.get("version", 1)),
            },
            {
                "source_key": f"bank-{tag}-receipt-file",
                "object_type": "writeoff_bank_file",
                "content_sha256": _sha(f"bank-{tag}-receipt-file"),
                "record_version": "1",
            },
            *[
                {
                    "source_key": f"bank-{tag}-item-{index}",
                    "object_type": "subledger_open_item",
                    "content_sha256": _sha(f"bank-{tag}-item-{index}"),
                    "record_version": str(item.get("version", 1)),
                }
                for index, item in enumerate(items)
            ],
            *(
                [
                    {
                        "source_key": f"bank-{tag}-statement",
                        "object_type": "bank_statement_line",
                        "content_sha256": _sha(f"bank-{tag}-statement"),
                        "record_version": "1",
                    }
                ]
                if line_id
                else []
            ),
        ],
    }


def _seed_invoice(ws, *, tag: str, resolved: bool):
    item_id = f"exc_opt13_{tag}"
    timestamp = "2026-10-20T08:00:00+00:00"
    with ws.db.transaction(actor=ws.manager) as conn:
        conn.execute(
            """
            INSERT INTO exception_pool_items(
              id,firm_id,company_id,book_id,dedup_key,source_type,source_id,source_ref,title,
              category,severity,status,priority,first_seen_at,last_seen_at,version,created_by,created_at,
              updated_by,updated_at,resolved_at,resolved_by,resolution_code,resolution_note
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                item_id,
                ws.book_row["firm_id"],
                ws.book_row["company_id"],
                ws.book["id"],
                f"opt13-{tag}",
                "manual",
                f"inv-{tag}",
                f"INV-2026-{tag}",
                f"合成发票异常 {tag}",
                "amount_mismatch",
                "warning",
                "resolved" if resolved else "open",
                "normal",
                timestamp,
                timestamp,
                1,
                ws.maker.user_id,
                timestamp,
                ws.reviewer.user_id if resolved else ws.maker.user_id,
                timestamp,
                timestamp if resolved else None,
                ws.reviewer.user_id if resolved else None,
                "fixed" if resolved else None,
                "合成人工核实已处理" if resolved else None,
            ),
        )
    source_key = f"invoice-{tag}-exception"
    _register(ws, item_id, source_key, "exception_pool_item", 1)
    reference_key = f"invoice-{tag}-source"
    _register(ws, f"inv-{tag}", reference_key, "invoice_reference", "referenced")
    return {
        "target_id": item_id,
        "source_key": source_key,
        "raw_refs": [
            {
                "source_key": source_key,
                "object_type": "exception_pool_item",
                "content_sha256": _sha(f"invoice-{tag}-exception"),
                "record_version": "1",
            },
            {
                "source_key": reference_key,
                "object_type": "invoice_reference",
                "content_sha256": _sha(f"invoice-{tag}-reference"),
                "record_version": "referenced",
            },
        ],
    }


def _close_checks(blocked: bool):
    checks = []
    for code in CLOSE_CHECK_CODES:
        status = "blocked" if blocked and code == "bank_reconciliation" else "pass"
        checks.append(
            {
                "code": code,
                "label": CLOSE_CHECK_LABELS[code],
                "status": status,
                "detail": "合成证据：银行对账未通过"
                if status == "blocked"
                else "合成证据：检查通过",
            }
        )
    return checks


def _seed_close(ws, *, tag: str, version: int, status: str, blocked: bool):
    """Create a real reviewed report and real close preflight run.

    Clean samples are reviewed; the contradiction sample runs preflight after
    the unmatched bank receipt exists, so the real bank_reconciliation check
    blocks it and no manual status/check JSON is fabricated.
    """
    report_id = getattr(ws, "_opt13_report_id", None)
    if not report_id:
        created = ws.report_service.create(ws.manager, ws.book["id"], PERIOD)
        report = created["report"]
        validated = ws.report_service.validate(ws.manager, report["id"])
        reviewed = ws.report_service.review(
            ws.reviewer,
            report["id"],
            ReportCommand(
                expected_version=int(validated["report"]["version"]),
                reason="OPT13 合成报表独立复核",
            ),
        )
        report_id = reviewed["report"]["id"]
        ws._opt13_report_id = report_id
    preflight = ws.close_service.preflight(
        ws.manager,
        ClosePreflight(
            book_id=ws.book["id"],
            period=PERIOD,
            report_id=report_id,
            idempotency_key=f"opt13-close-{tag}",
            reason="OPT13 合成月结预检",
        ),
    )
    close = preflight["close"]
    run_id = close["id"]
    if blocked:
        if close["status"] != "preflight_failed":
            raise AssertionError(f"expected bank blocked preflight, got {close['status']}")
    else:
        if close["status"] != "preflight_passed":
            raise AssertionError(
                f"expected clean preflight pass, got {close['status']}: {preflight['checks']}"
            )
        reviewed = ws.close_service.review(
            ws.reviewer,
            run_id,
            CloseCommand(
                expected_version=int(close["version"]),
                reason="OPT13 合成月结独立复核",
            ),
        )
        close = reviewed["close"]
        run_id = close["id"]
    version = int(close["version"])
    source_key = f"close-{tag}-run"
    _register(ws, run_id, source_key, "internal_close_run", version)
    return {
        "target_id": run_id,
        "source_key": source_key,
        "raw_refs": [
            {
                "source_key": source_key,
                "object_type": "internal_close_run",
                "content_sha256": _sha(f"close-{tag}-v{version}"),
                "record_version": str(version),
            }
        ],
    }


def _seed_revenue(ws, *, tag: str, duplicate_rows: bool):
    batch_id = f"invbat_opt13_{tag}"
    rows = []
    base = {
        "direction": "output",
        "date": "2026-10-12",
        "number": f"INV-2026-{tag}",
        "code": "044001",
        "seller": "合成证据评测公司",
        "buyer": "合成客户甲",
        "buyer_tax": "91510100SYNTHETIC",
        "amount_cents": 10000,
        "tax_cents": 1300,
        "total_cents": 11300,
        "key": f"044001:INV-2026-{tag}",
        "line": 1,
    }
    rows.append(dict(base))
    if duplicate_rows:
        second = dict(base)
        second["line"] = 2
        second["duplicate"] = True
        rows.append(second)
    rows_json = json.dumps(rows, ensure_ascii=False)
    raw = {"rows": rows, "filename": f"opt13-{tag}-invoices.json"}
    with ws.db.transaction(actor=ws.manager) as conn:
        conn.execute(
            """
            INSERT INTO invoice_import_batches(
              id,book_id,firm_id,company_id,filename,storage_key,sha256,size_bytes,row_count,
              direction,rows_json,notes_json,created_by,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                batch_id,
                ws.book["id"],
                ws.book_row["firm_id"],
                ws.book_row["company_id"],
                f"opt13-{tag}-invoices.json",
                f"opt13-storage-{tag}",
                _sha(raw),
                max(1, len(rows_json.encode("utf-8"))),
                len(rows),
                "output",
                rows_json,
                "[]",
                ws.maker.user_id,
                "2026-10-21T08:00:00+00:00",
            ),
        )
    source_key = f"revenue-{tag}-invoice-batch"
    return {
        "target": "all",
        "source_key": source_key,
        "batch_id": batch_id,
        "raw_refs": [
            {
                "source_key": source_key,
                "object_type": "invoice_import_batch",
                "content_sha256": _sha(f"revenue-{tag}-batch"),
                "record_version": "1",
            }
        ],
    }


def _seed_tax(ws, *, tag: str, target: str):
    source_key = f"tax-{tag}-facts-scope"
    return {
        "target_id": target,
        "source_key": source_key,
        "raw_refs": [
            {
                "source_key": source_key,
                "object_type": "tax_fact_scope",
                "content_sha256": _sha(f"tax-{tag}-scope"),
                "record_version": None,
            }
        ],
    }


def seed_raw_samples(ws):
    """Seed one distinct raw-record set per sample id used by the frozen dataset.

    Returns ``sample_contexts`` keyed by sample id.  Raw keys encode condition
    so dev/validation split isolation is verifiable.
    """
    contexts = {}
    # Close: clean preflight samples must be created before any bank account
    # exists (empty bank reconciliation passes); contradiction is seeded after
    # the unmatched bank receipt so real preflight blocks it.
    for tag in ("normal", "version-stale", "revoked", "over-budget", "unknown-result"):
        sample_id = f"close_blocker__{tag.replace('-', '_')}"
        contexts[sample_id] = _seed_close(ws, tag=tag, version=0, status="reviewed", blocked=False)
    # Bank: one distinct receipt/item/statement set per condition.
    bank_tags = {
        "bank_unmatched__normal": ("normal", False),
        "bank_unmatched__missing": ("missing", False),
        "bank_unmatched__contradiction": ("contradiction", True),
        "bank_unmatched__version_stale": ("version-stale", False),
        "bank_unmatched__revoked": ("revoked", False),
        "bank_unmatched__over_budget": ("over-budget", False),
        "bank_unmatched__unknown_result": ("unknown-result", False),
    }
    for index, (sample_id, (tag, contradiction)) in enumerate(bank_tags.items(), start=1):
        if "missing" in tag:
            source_key = f"bank-{tag}-missing-probe"
            contexts[sample_id] = {
                "target_id": f"missing-bank-receipt-{index}",
                "raw_refs": [
                    {
                        "source_key": source_key,
                        "object_type": "writeoff_receipt",
                        "content_sha256": _sha(source_key),
                        "exists": False,
                        "missing_probe": True,
                    }
                ],
            }
            continue
        seeded = _import_bank(
            ws,
            tag=tag,
            receipt_no=f"CD-OPT13-{index:02d}",
            statement_no=f"LS-OPT13-{index:02d}",
        )
        contexts[sample_id] = seeded

    for index, (sample_id, tag, resolved) in enumerate(
        (
            ("invoice_exception__normal", "normal", False),
            ("invoice_exception__contradiction", "contradiction", True),
            ("invoice_exception__version_stale", "version-stale", False),
            ("invoice_exception__revoked", "revoked", False),
            ("invoice_exception__over_budget", "over-budget", False),
            ("invoice_exception__unknown_result", "unknown-result", False),
        ),
        start=1,
    ):
        contexts[sample_id] = _seed_invoice(ws, tag=tag, resolved=resolved)
    missing_key = "exception-missing-probe"
    contexts["invoice_exception__missing"] = {
        "target_id": f"missing-invoice-exception-{index + 1}",
        "raw_refs": [
            {
                "source_key": missing_key,
                "object_type": "exception_pool_item",
                "content_sha256": _sha(missing_key),
                "exists": False,
                "missing_probe": True,
            }
        ],
    }

    # keep contradiction as the latest version so restricted assistant readers
    # observe a blocked close for the delivery-chain probe
    contexts["close_blocker__contradiction"] = _seed_close(
        ws, tag="contradiction", version=0, status="preflight_failed", blocked=True
    )
    missing_key = "close-missing-probe"
    contexts["close_blocker__missing"] = {
        "target_id": "missing-close-run-1",
        "raw_refs": [
            {
                "source_key": missing_key,
                "object_type": "internal_close_run",
                "content_sha256": _sha(missing_key),
                "exists": False,
                "missing_probe": True,
            }
        ],
    }

    for tag in (
        "normal",
        "contradiction",
        "version-stale",
        "revoked",
        "over-budget",
        "unknown-result",
    ):
        sample_id = f"revenue_anomaly__{tag.replace('-', '_')}"
        seeded = _seed_revenue(ws, tag=tag, duplicate_rows=tag != "normal")
        contexts[sample_id] = seeded
    missing_key = "revenue-missing-probe"
    contexts["revenue_anomaly__missing"] = {
        "target": "missing-revenue-difference-1",
        "scope_source_key": "revenue-missing-scope",
        "raw_refs": [
            {
                "source_key": missing_key,
                "object_type": "invoice_import_batch",
                "content_sha256": _sha(missing_key),
                "exists": False,
                "missing_probe": True,
            },
            {
                "source_key": "revenue-missing-scope",
                "object_type": "invoice_import_batch",
                "content_sha256": _sha("revenue-missing-scope"),
                "record_version": "1",
            },
        ],
    }

    for tag, target in (
        ("normal", "vat"),
        ("contradiction", "cit"),
        ("version-stale", "vat"),
        ("revoked", "vat"),
        ("over-budget", "vat"),
        ("unknown-result", "vat"),
    ):
        sample_id = f"tax_missing__{tag.replace('-', '_')}"
        contexts[sample_id] = _seed_tax(ws, tag=tag, target=target)
    missing_key = "tax-missing-probe"
    contexts["tax_missing__missing"] = {
        "target_id": "missing-tax-kind-1",
        "raw_refs": [
            {
                "source_key": missing_key,
                "object_type": "tax_fact_scope",
                "content_sha256": _sha(missing_key),
                "exists": False,
                "missing_probe": True,
            }
        ],
    }
    ws.samples = contexts
    return contexts


def seed_sample(ws, sample_id: str):
    """Seed exactly one sample's raw records into a fresh workspace.

    Each sample gets its own migrated workspace so candidate pools, revenue
    batches and tax facts do not leak across samples.  Source keys encode the
    condition tag for split-isolation checks.
    """
    family, condition = sample_id.split("__", 1)
    tag = condition.replace("_", "-")
    if family == "bank_unmatched":
        if condition == "missing":
            source_key = "bank-missing-missing-probe"
            context = {
                "target_id": "missing-bank-receipt-1",
                "raw_refs": [
                    {
                        "source_key": source_key,
                        "object_type": "writeoff_receipt",
                        "content_sha256": _sha(source_key),
                        "exists": False,
                        "missing_probe": True,
                    }
                ],
            }
            ws.samples[sample_id] = context
            return context
        context = _import_bank(
            ws,
            tag=tag,
            receipt_no=f"CD-OPT13-{condition}",
            statement_no=f"LS-OPT13-{condition}",
        )
        ws.samples[sample_id] = context
        return context

    if family == "invoice_exception":
        if condition == "missing":
            source_key = "exception-missing-probe"
            context = {
                "target_id": "missing-invoice-exception-1",
                "raw_refs": [
                    {
                        "source_key": source_key,
                        "object_type": "exception_pool_item",
                        "content_sha256": _sha(source_key),
                        "exists": False,
                        "missing_probe": True,
                    }
                ],
            }
            ws.samples[sample_id] = context
            return context
        context = _seed_invoice(ws, tag=tag, resolved=(condition == "contradiction"))
        ws.samples[sample_id] = context
        return context

    if family == "close_blocker":
        if condition == "missing":
            source_key = "close-missing-probe"
            context = {
                "target_id": "missing-close-run-1",
                "raw_refs": [
                    {
                        "source_key": source_key,
                        "object_type": "internal_close_run",
                        "content_sha256": _sha(source_key),
                        "exists": False,
                        "missing_probe": True,
                    }
                ],
            }
            ws.samples[sample_id] = context
            return context
        if condition == "contradiction":
            # An unmatched bank receipt makes the real preflight's
            # bank_reconciliation check block the close run.
            _import_bank(
                ws,
                tag="contradiction-bank",
                receipt_no="CD-OPT13-CLOSE",
                statement_no="LS-OPT13-CLOSE",
            )
            context = _seed_close(
                ws, tag="contradiction", version=0, status="preflight_failed", blocked=True
            )
        else:
            context = _seed_close(ws, tag=tag, version=0, status="reviewed", blocked=False)
        ws.samples[sample_id] = context
        return context

    if family == "revenue_anomaly":
        if condition == "missing":
            context = {
                "target_id": "missing-revenue-difference-1",
                "target": "missing-revenue-difference-1",
                "scope_source_key": "revenue-missing-scope",
                "raw_refs": [
                    {
                        "source_key": "revenue-missing-probe",
                        "object_type": "invoice_reference",
                        "content_sha256": _sha("revenue-missing-probe"),
                        "exists": False,
                        "missing_probe": True,
                    },
                    {
                        "source_key": "revenue-missing-scope",
                        "object_type": "invoice_import_batch",
                        "content_sha256": _sha("revenue-missing-scope"),
                        "record_version": "1",
                    },
                ],
            }
            ws.samples[sample_id] = context
            return context
        context = _seed_revenue(ws, tag=tag, duplicate_rows=(condition == "contradiction"))
        ws.samples[sample_id] = context
        return context

    if family == "tax_missing":
        if condition == "missing":
            source_key = "tax-missing-probe"
            context = {
                "target_id": "missing-tax-kind-1",
                "raw_refs": [
                    {
                        "source_key": source_key,
                        "object_type": "tax_fact_scope",
                        "content_sha256": _sha(source_key),
                        "exists": False,
                        "missing_probe": True,
                    }
                ],
            }
            ws.samples[sample_id] = context
            return context
        context = _seed_tax(
            ws,
            tag=tag,
            target="cit" if condition == "contradiction" else "vat",
        )
        ws.samples[sample_id] = context
        return context

    raise ValueError(f"unknown family/condition: {sample_id}")
