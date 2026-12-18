"""OPT02 FIX01 · CTRL-01 控制样例：并发核销不得超扣应收余额。

两人同时对同一笔 100 元应收各核销 80 元：必须仅一笔成功、另一笔 409，
剩余余额 20 元。SQLite 与 PostgreSQL 双连接均覆盖（PG 版本见
test_opt02_ctrl01_writeoff_postgres.py）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from test_opt07_writeoff import (  # noqa: F401 - pytest fixture
    _create_order,
    _remaining,
    _version,
    case,
)
import test_opt07_writeoff as w


def test_concurrent_confirm_only_one_can_consume_balance(case):
    item = case.item("合成客户甲", "receivable", "100.00", 8, "1122")
    orders = []
    for i in (1, 2):
        voucher = w.post_reviewed_manual(
            case.posting,
            case.reviewer,
            w.ManualVoucher(
                command_key="independent-waiver-test-000" + str(i),
                book_id=case.book["id"],
                voucher_date="2026-10-20",
                voucher_type="记",
                description="并发减免-" + str(i),
                reason="虚构减免测试",
                lines=[
                    w.ManualLine(
                        account_id=case.accounts[code]["id"],
                        account_version=_version(case.accounts[code]),
                        debit=d,
                        credit=c,
                    )
                    for code, d, c in (("6601", "80.00", "0.00"), ("1122", "0.00", "80.00"))
                ],
            ),
        )
        order = _create_order(
            case,
            scenario="waiver",
            source_type="manual",
            existing_voucher_id=voucher["voucher"]["id"],
            total="80.00",
            allocations=[w.WriteoffPartInput(item_id=item["id"], amount="80.00")],
            idempotency_key="independent-waiver-order-000" + str(i),
            reason="授权隔离虚构测试",
        )["order"]
        case.writeoff.accept(case.maker, order["id"], w.WriteoffVersionRequest(expected_version=1))
        orders.append(order["id"])

    barrier = Barrier(2)

    def confirm(i):
        barrier.wait(timeout=10)
        try:
            return case.writeoff.confirm(
                [case.manager, case.reviewer][i],
                orders[i],
                w.WriteoffConfirm(expected_version=2),
            )["writeoff_status"]
        except w.AccountingError as error:
            return str(error.status)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(confirm, [0, 1]))
    assert sorted(outcomes) == ["409", "confirmed"]
    assert _remaining(case, item) == 2000
