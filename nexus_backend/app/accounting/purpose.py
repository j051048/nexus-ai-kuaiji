"""OPT04 账套用途与合成来源谱系。

演练与正式账套隔离由三层共同决定，缺一不可绕过：
1. 服务端可信环境：非生产环境才允许演练链路；生产环境一律拒绝合成来源与演练账套操作。
2. 账套用途：只有创建时明确标识为 ``rehearsal`` 的隔离账套才能接收合成来源并为演练链路出表；
   历史账套、未标识或未知用途一律按正式口径处理，不再接受合成数据流入。
3. 来源谱系：手工凭证申请/过账按服务端记录的工资来源（幂等键前缀与工资凭证关联表）识别，
   不信任客户端提交的标记；历史已入账记录只读盘点，不自动改写。
"""

from __future__ import annotations

import os

from .domain import AccountingError

PURPOSE_FORMAL = "formal"
PURPOSE_REHEARSAL = "rehearsal"
PURPOSES = (PURPOSE_FORMAL, PURPOSE_REHEARSAL)
PURPOSE_LABELS = {
    PURPOSE_FORMAL: "正式账套",
    PURPOSE_REHEARSAL: "演练账套",
}
PAYROLL_COMMAND_PREFIX = "payroll:"
_PRODUCTION_MARKERS = {"production", "prod"}
_ENV_KEYS = ("APP_ENV", "ENV", "ENVIRONMENT")


def normalized_purpose(value) -> str:
    """未知、空值或伪造值一律按正式口径处理，只有明确的演练标识被认可。"""
    return PURPOSE_REHEARSAL if str(value or "").strip() == PURPOSE_REHEARSAL else PURPOSE_FORMAL


def book_purpose(book) -> str:
    try:
        value = book["purpose"]
    except (KeyError, IndexError, TypeError):
        return PURPOSE_FORMAL
    return normalized_purpose(value)


def book_is_rehearsal(book) -> bool:
    return book_purpose(book) == PURPOSE_REHEARSAL


def purpose_label(book_or_purpose) -> str:
    if isinstance(book_or_purpose, str):
        return PURPOSE_LABELS[normalized_purpose(book_or_purpose)]
    return PURPOSE_LABELS[book_purpose(book_or_purpose)]


def server_environment() -> str:
    """按服务端环境变量判断运行环境，不读取请求头、请求体或客户端标记。"""
    environment = (os.getenv("ACCOUNTING_ENV", "local") or "local").strip().lower()
    for key in _ENV_KEYS:
        if (os.getenv(key, "") or "").strip().lower() in _PRODUCTION_MARKERS:
            return "production"
    return environment


def production_environment(environment: str | None = None) -> bool:
    env = environment if environment is not None else server_environment()
    return env == "production" or env in _PRODUCTION_MARKERS


def rehearsal_allowed(environment: str | None = None) -> bool:
    return not production_environment(environment)


def require_rehearsal(book, *, action: str = "写入合成工资数据", environment: str | None = None):
    """工资等合成来源的写链路：仅非生产环境的明确演练账套可执行。"""
    if production_environment(environment):
        raise AccountingError(
            f"生产环境禁止{action}：合成来源与演练链路仅在非生产环境的隔离演练账套开放",
            409,
        )
    if not book_is_rehearsal(book):
        raise AccountingError(
            f"{purpose_label(book)}未标识为演练账套，禁止{action}；"
            "合成工资数据仅在明确隔离的演练账套内办理，正式账套仅可只读盘点历史记录",
            409,
        )


def require_book_creation_purpose(purpose, *, environment: str | None = None) -> str:
    value = normalized_purpose(purpose)
    if value == PURPOSE_REHEARSAL and production_environment(environment):
        raise AccountingError("生产环境不允许创建演练账套或接收合成数据", 409)
    return value


def command_key_is_synthetic(command_key) -> bool:
    return str(command_key or "").strip().startswith(PAYROLL_COMMAND_PREFIX)


def request_is_synthetic(conn, request_row) -> bool:
    """手工凭证申请是否来源于工资合成演练数据（服务端记录为准）。"""
    if request_row is None:
        return False
    keys = request_row.keys() if hasattr(request_row, "keys") else ()
    if "command_key" in keys and command_key_is_synthetic(request_row["command_key"]):
        return True
    identifier = request_row["id"] if "id" in keys else None
    if not identifier:
        return False
    linked = conn.execute(
        "SELECT 1 FROM payroll_voucher_links WHERE request_id=? LIMIT 1", (identifier,)
    ).fetchone()
    return linked is not None


def request_has_payroll_lineage(conn, *, request_id=None, command_key=None) -> bool:
    if command_key_is_synthetic(command_key):
        return True
    if not request_id:
        return False
    row = conn.execute(
        "SELECT command_key FROM manual_review_requests WHERE id=?", (request_id,)
    ).fetchone()
    if row is not None and command_key_is_synthetic(row["command_key"]):
        return True
    linked = conn.execute(
        "SELECT 1 FROM payroll_voucher_links WHERE request_id=? LIMIT 1", (request_id,)
    ).fetchone()
    return linked is not None


def require_synthetic_posting_allowed(
    conn, book, *, request_id=None, command_key=None, action: str = "复核/过账"
) -> bool:
    """对合成工资来源的申请/过账做最终可信门禁；返回是否为合成来源。

    旧申请可能在修复前已进入待复核或已复核状态；这里以数据库当前账套用途、
    服务端环境和持久化来源谱系重新判定，绝不信任客户端标记。
    """
    if not request_has_payroll_lineage(conn, request_id=request_id, command_key=command_key):
        return False
    if production_environment():
        raise AccountingError(
            f"生产环境禁止对合成工资来源凭证执行{action}；历史记录仅可只读盘点，"
            "如需纠错请走人工凭证调整/冲销流程",
            409,
        )
    if not book_is_rehearsal(book):
        raise AccountingError(
            f"该申请来源于合成工资演练数据，{purpose_label(book)}仅可只读盘点，"
            f"禁止{action}；历史不自动修改，如需纠错请由有权人员通过人工凭证调整/冲销办理",
            409,
        )
    return True


def book_has_payroll_lineage(conn, book_id) -> bool:
    """账套是否已存在工资合成来源的服务端记录（申请、关联或凭证）。"""
    row = conn.execute(
        "SELECT 1 FROM manual_review_requests WHERE book_id=? AND command_key LIKE ? LIMIT 1",
        (book_id, PAYROLL_COMMAND_PREFIX + "%"),
    ).fetchone()
    if row is not None:
        return True
    row = conn.execute(
        "SELECT 1 FROM payroll_voucher_links WHERE book_id=? LIMIT 1", (book_id,)
    ).fetchone()
    if row is not None:
        return True
    row = conn.execute(
        "SELECT 1 FROM vouchers v JOIN manual_review_requests r ON r.id=v.review_request_id"
        " WHERE v.book_id=? AND r.command_key LIKE ? LIMIT 1",
        (book_id, PAYROLL_COMMAND_PREFIX + "%"),
    ).fetchone()
    return row is not None


def require_book_not_rehearsal(book, *, action: str) -> None:
    if book_is_rehearsal(book):
        raise AccountingError(
            f"演练账套仅用于合成工资演练与内部核对，不可{action}；"
            "演练输出均已标识，不能进入正式出表、导出、归档、交付或批量任务链路",
            409,
        )


def require_formal_output_allowed(conn, book, *, action: str) -> None:
    """正式出表/导出/归档/交付等对外链路：拒绝演练账套与合成工资谱系账套。"""
    require_book_not_rehearsal(book, action=action)
    if book_has_payroll_lineage(conn, book["id"]):
        raise AccountingError(
            f"账套包含合成工资来源记录，仅可只读盘点与人工纠错，不可{action}；"
            "历史已入账记录不自动改写",
            409,
        )
