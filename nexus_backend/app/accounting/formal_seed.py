"""A2: 为本地合成演示账套补齐正式账套科目与冻结期初。

只服务本地演示/端到端验收（SQLite 合成数据）：

1. 为每个演示账套所属长期账套建立并批准核算政策（小企业会计准则、本地账簿）。
2. 建立演示单据模板会引用的末级科目（银行、往来、收入、费用）。
3. 导入全零期初 → 核验 → 提交 → 独立复核人核准 → 冻结 → 绑定账套。

流程全部经 OpeningService / PostingService / LedgersService 的真实业务入口，
不复用历史数据、不直接写凭证或期初表；重复调用幂等。
"""

from __future__ import annotations

from collections.abc import Iterable

from ..business.demo import bootstrap_business_demo
from ..ledgers.models import ManagerGrant
from ..ledgers.service import LedgersService
from ..opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from ..opening.service import OpeningService
from ..posting.models import OpeningBind
from ..posting.service import PostingService
from .database import Database
from .seed import LOCAL_ACTOR
from .service import Actor

REVIEWER_ID = "local-reviewer"
REVIEWER_ACTOR = Actor(user_id=REVIEWER_ID, firm_id=LOCAL_ACTOR.firm_id)
REASON = "A2 演示种子：为合成演示账套补齐正式账套与冻结期初"

# 演示单据模板（收入确认/费用报销/付款）会用到的末级科目。
FORMAL_CHART: tuple[tuple[str, str, str, str], ...] = (
    ("1002", "银行存款", "asset", "debit"),
    ("1122", "应收账款", "asset", "debit"),
    ("2202", "应付账款", "liability", "credit"),
    ("2211", "应付职工薪酬", "liability", "credit"),
    ("2221", "应交税费", "liability", "credit"),
    ("2241", "其他应付款", "liability", "credit"),
    ("6001", "主营业务收入", "income", "credit"),
    ("6602.01", "管理费用—办公费", "expense", "debit"),
    ("6602.02", "管理费用—差旅费", "expense", "debit"),
    ("6602.03", "管理费用—业务招待费", "expense", "debit"),
    ("6602.04", "管理费用—房租物业费", "expense", "debit"),
    ("6602.99", "管理费用—其他", "expense", "debit"),
)


def _books(database: Database) -> list[dict]:
    with database.transaction() as conn:
        rows = conn.execute(
            "SELECT b.id,b.name,b.period,b.company_id,b.firm_id,lp.ledger_id "
            "FROM books b LEFT JOIN ledger_periods lp ON lp.book_id=b.id AND lp.firm_id=b.firm_id "
            "WHERE b.firm_id=? ORDER BY b.period,b.id",
            (LOCAL_ACTOR.firm_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def _ensure_reviewer(database: Database) -> None:
    """确保独立复核人（事务所 reviewer）存在；合成身份仅本地演示使用。"""
    with database.transaction(write=True, write_scope="global") as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users(id,name,email) VALUES(?,?,?)",
            (REVIEWER_ID, "吴倩", "local-reviewer@demo.example.invalid"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO memberships(firm_id,user_id,role) VALUES(?,?,?)",
            (LOCAL_ACTOR.firm_id, REVIEWER_ID, "reviewer"),
        )


def _ledger_for_book(database: Database, book: dict) -> str:
    ledger_id = book.get("ledger_id")
    if ledger_id:
        return str(ledger_id)
    with database.transaction(
        write=True, actor=LOCAL_ACTOR, company_id=book["company_id"], write_scope="company"
    ) as conn:
        row = conn.execute("SELECT * FROM books WHERE id=?", (book["id"],)).fetchone()
        return str(LedgersService(database).ensure_book_in_transaction(conn, LOCAL_ACTOR, row))


def _ensure_reviewer_is_manager(database: Database, book: dict, ledger_id: str) -> None:
    with database.transaction() as conn:
        row = conn.execute(
            "SELECT 1 FROM ledger_managers WHERE ledger_id=? AND user_id=?",
            (ledger_id, REVIEWER_ID),
        ).fetchone()
    if row:
        return
    LedgersService(database).grant_manager(
        LOCAL_ACTOR,
        book["id"],
        ManagerGrant(user_id=REVIEWER_ID, reason="A2 演示种子：独立复核人复核政策与期初"),
    )


def _ensure_policy(opening: OpeningService, ledger_id: str, year: int) -> dict:
    start = f"{year}-01"
    end = f"{year}-12"
    policies = opening.list_policies(LOCAL_ACTOR, ledger_id)
    active = next((p for p in policies if p["status"] == "active"), None)
    if active is None or not (
        str(active["effective_from"]) <= start
        and (not active["effective_to"] or active["effective_to"] >= end)
    ):
        active = opening.create_policy(
            LOCAL_ACTOR,
            PolicyCreate(
                ledger_id=ledger_id,
                standard_kind="small_enterprise",
                taxpayer_kind="small_scale",
                formal_book_system="local",
                industry="软件和信息技术服务业",
                effective_from=start,
                effective_to=end,
                is_synthetic=True,
                reason=REASON,
            ),
        )
    if not active.get("approved_by"):
        approver = REVIEWER_ACTOR if active["created_by"] == LOCAL_ACTOR.user_id else LOCAL_ACTOR
        active = opening.approve_policy(approver, active["id"])
    return active


def _ensure_accounts(opening: OpeningService, ledger_id: str, year: int) -> list[dict]:
    start = f"{year}-01"
    end = f"{year}-12"
    existing = {row["code"]: row for row in opening.list_accounts(LOCAL_ACTOR, ledger_id)}
    for code, name, category, normal_balance in FORMAL_CHART:
        if code in existing:
            continue
        opening.create_account(
            LOCAL_ACTOR,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal_balance,
                effective_from=start,
                effective_to=end,
                reason=REASON,
            ),
        )
    accounts = {row["code"]: row for row in opening.list_accounts(LOCAL_ACTOR, ledger_id)}
    missing = [code for code, *_ in FORMAL_CHART if code not in accounts]
    if missing:
        raise RuntimeError(f"正式账套科目缺失：{','.join(missing)}")
    return [accounts[code] for code, *_ in FORMAL_CHART]


def _latest_version(database: Database, package_id: str) -> dict | None:
    with database.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM opening_package_versions WHERE package_id=? "
            "ORDER BY version DESC LIMIT 1",
            (package_id,),
        ).fetchone()
    return dict(row) if row else None


def _drive_version(opening: OpeningService, version: dict) -> tuple[str, str]:
    """把最新期初版本推进到 frozen；返回 (version_id, status)。"""
    version_id = version["id"]
    status = version["status"]
    cmd = lambda: OpeningCommand(expected_version=int(version["version"]), reason=REASON)
    if status in {"draft", "rejected"}:
        view = opening.validate_version(REVIEWER_ACTOR, version_id)
        status = view["version"]["status"]
    if status == "validated":
        view = opening.submit_version(LOCAL_ACTOR, version_id, cmd())
        status = view["version"]["status"]
    if status == "submitted":
        view = opening.approve_version(REVIEWER_ACTOR, version_id, cmd())
        status = view["version"]["status"]
    if status == "approved":
        view = opening.freeze_version(REVIEWER_ACTOR, version_id, cmd())
        status = view["version"]["status"]
    return version_id, status


def _ensure_opening_for_book(
    database: Database,
    opening: OpeningService,
    posting: PostingService,
    book: dict,
    ledger_id: str,
) -> dict:
    period = str(book["period"])
    year = int(period[:4])
    policy = _ensure_policy(opening, ledger_id, year)
    accounts = _ensure_accounts(opening, ledger_id, year)

    packages = [
        p for p in opening.list_packages(LOCAL_ACTOR, ledger_id) if p["target_period"] == period
    ]
    package = packages[0] if packages else None
    if package is None:
        created = opening.create_package(
            LOCAL_ACTOR,
            OpeningPackageCreate(ledger_id=ledger_id, target_period=period, policy_id=policy["id"]),
        )
        package = created["package"]
        opening.import_version(
            LOCAL_ACTOR,
            package["id"],
            OpeningImport(
                idempotency_key=f"a2-demo-opening:{book['id']}:{period}",
                reason=REASON,
                lines=[
                    OpeningLineInput(
                        account_id=row["id"],
                        account_version=int(row["current_version"]),
                        year_opening="0.00",
                        ytd_debit="0.00",
                        ytd_credit="0.00",
                        opening="0.00",
                    )
                    for row in accounts
                ],
            ),
        )

    latest = _latest_version(database, package["id"])
    if latest is None:
        raise RuntimeError(f"期初包没有版本：{package['id']}")
    version_id, status = _drive_version(opening, latest)
    if status != "frozen":
        raise RuntimeError(f"期初版本未能冻结（{book['id']}）：{status}")

    posting.bind_opening(
        LOCAL_ACTOR,
        OpeningBind(book_id=book["id"], package_version_id=version_id, reason=REASON),
    )
    return {
        "book_id": book["id"],
        "period": period,
        "ledger_id": ledger_id,
        "policy_id": policy["id"],
        "package_id": package["id"],
        "package_version_id": version_id,
        "accounts": len(accounts),
    }


def bootstrap_formal_demo(database: Database, book_ids: Iterable[str] | None = None) -> list[dict]:
    """为合成演示账套补齐正式账套与冻结期初（仅 SQLite 本地演示）。"""
    if database.is_postgres:
        return []
    # 先补齐演示人员/岗位（复核人事务所 reviewer、账套访问），仅对已知虚构公司生效。
    bootstrap_business_demo(database, True)
    _ensure_reviewer(database)
    wanted = set(book_ids) if book_ids is not None else None
    books = [b for b in _books(database) if wanted is None or b["id"] in wanted]
    opening = OpeningService(database)
    posting = PostingService(database)
    results: list[dict] = []
    for book in books:
        ledger_id = _ledger_for_book(database, book)
        _ensure_reviewer_is_manager(database, book, ledger_id)
        results.append(_ensure_opening_for_book(database, opening, posting, book, ledger_id))
    return results
