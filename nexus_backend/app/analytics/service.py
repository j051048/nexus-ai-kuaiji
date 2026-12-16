"""Facade for the read-only E2/E3/E5 reconciliation and operating analysis services.

All three services only read the book; none of them mutates invoices, expenses,
vouchers, tax returns or ledgers.
"""

from __future__ import annotations

from .operating import OperatingAnalysisService
from .reimbursement import ReimbursementReconService
from .revenue import RevenueReconService


class AnalyticsService:
    def __init__(self, db):
        self.db = db
        self.reimbursement = ReimbursementReconService(db)
        self.revenue = RevenueReconService(db)
        self.operating = OperatingAnalysisService(db)

    # E2：发票池 ↔ OA 报销/付款 ↔ 凭证 三方比对
    def reimbursement_recon(self, actor, book_id, period, as_of=None, batch_id=None):
        return self.reimbursement.reconcile(
            actor, book_id, period, as_of=as_of, batch_id=batch_id
        )

    # E3：业务应收 ↔ 账面收入 ↔ 开票 ↔ 申报 四方比对
    def revenue_recon(self, actor, book_id, period, as_of=None):
        return self.revenue.reconcile(actor, book_id, period, as_of=as_of)

    # E5：多维经营分析
    def operating_overview(self, actor, book_id, period, dimension="vehicle", as_of=None):
        return self.operating.overview(
            actor, book_id, period, dimension=dimension, as_of=as_of
        )

    def operating_drilldown(self, actor, book_id, period, dimension, key, as_of=None):
        return self.operating.drilldown(
            actor, book_id, period, dimension, key, as_of=as_of
        )

    def daily(self, actor, book_id, date_from, date_to):
        return self.operating.daily(actor, book_id, date_from, date_to)
