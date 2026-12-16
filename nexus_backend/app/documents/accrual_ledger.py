"""B3 通用计提摊销字典、版本化映射模板、计提计划与台账补全。

计划金额按分计算：每期取整数商，尾差全部计入最后一期（与 periodic 资产引擎
"最后一期吸收尾差"的口径一致）。租赁/资产来源计划只读取对应引擎已生成的
计划或已生成草稿金额，不复制第二套计提计算逻辑。单据统一走 DocumentService。
"""

import json
import re
from calendar import monthrange
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, StrictStr, field_validator, model_validator

from ..accounting.domain import AccountingError
from ..accounting.models import InputModel, cents_to_money, money_to_cents
from ..accounting.service import now
from .models import (
    DocumentCreate,
    DocumentLineInput,
    STATUS_LABELS,
)

CATEGORIES = ("lease", "insurance", "repair", "charging", "other")
CATEGORY_LABELS = {
    "lease": "租赁",
    "insurance": "保险",
    "repair": "维修",
    "charging": "充电",
    "other": "其他",
}
METHODS = ("straight_line", "prepaid", "accrued", "deferred")
METHOD_LABELS = {
    "straight_line": "直线摊销",
    "prepaid": "预付摊销",
    "accrued": "应计计提",
    "deferred": "递延摊销",
}
DICTIONARY_STATUS_LABELS = {"draft": "草稿", "active": "已启用", "retired": "已停用"}
TEMPLATE_STATUS_LABELS = {"active": "生效中", "retired": "已停用"}
PLAN_STATUS_LABELS = {"planned": "待生成单据", "document_created": "已生成单据"}
PLAN_SOURCE_LABELS = {
    "dictionary": "字典计划",
    "lease": "租赁引擎",
    "asset": "资产引擎",
    "repair": "维修",
}
PERIOD_PATTERN = r"^20\d{2}-(0[1-9]|1[0-2])$"
DATE_PATTERN = r"^20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"
CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$"


def _month_index(period):
    year, month = map(int, period.split("-"))
    return year * 12 + month - 1


def _index_to_period(index):
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _months_between(start, end):
    return _month_index(end) - _month_index(start) + 1


def _month_end(period):
    year, month = map(int, period.split("-"))
    return f"{period}-{monthrange(year, month)[1]:02d}"


def build_schedule(total_cents, period_count, effective_from):
    """按分生成直线计划：每期整数商，尾差全部计入最后一期。"""
    if period_count < 1 or total_cents < period_count:
        raise AccountingError("计提总额必须不少于期数（每期至少 0.01 元）", 422)
    monthly = total_cents // period_count
    start = _month_index(effective_from)
    rows = []
    for index in range(period_count):
        amount = total_cents - monthly * (period_count - 1) if index == period_count - 1 else monthly
        rows.append(
            {
                "seq": index + 1,
                "period": _index_to_period(start + index),
                "amount_cents": amount,
            }
        )
    return rows


def _money_positive(value):
    cents = money_to_cents(value)
    if cents <= 0:
        raise ValueError("金额必须大于零")
    return cents_to_money(cents)


def _auxiliary_size(value):
    if len(json.dumps(value, ensure_ascii=False, sort_keys=True)) > 4000:
        raise ValueError("辅助核算不能超过 4000 字符")
    return value


class _PlanBasis(InputModel):
    method: str
    total_amount: StrictStr
    period_count: int = Field(ge=1, le=120)
    effective_from: StrictStr
    effective_to: StrictStr
    debit_account_code: StrictStr = Field(min_length=1, max_length=40)
    credit_account_code: StrictStr = Field(min_length=1, max_length=40)
    auxiliary: dict = Field(default_factory=dict)
    mapping_template_code: StrictStr = Field(default="", max_length=40)

    @field_validator("method")
    @classmethod
    def method_ok(cls, value):
        if value not in METHODS:
            raise ValueError("计提方法无效")
        return value

    @field_validator("total_amount")
    @classmethod
    def total_ok(cls, value):
        return _money_positive(value)

    @field_validator("effective_from", "effective_to")
    @classmethod
    def period_ok(cls, value):
        if not re.fullmatch(PERIOD_PATTERN, value):
            raise ValueError("有效期格式应为 YYYY-MM")
        return value

    @field_validator("auxiliary")
    @classmethod
    def aux_ok(cls, value):
        return _auxiliary_size(value)

    @model_validator(mode="after")
    def window_ok(self):
        if _month_index(self.effective_to) < _month_index(self.effective_from):
            raise ValueError("有效期结束不能早于开始")
        if self.period_count > _months_between(self.effective_from, self.effective_to):
            raise ValueError("摊销期数不能超过有效期覆盖的月份数")
        if money_to_cents(self.total_amount) < self.period_count:
            raise ValueError("计提总额必须不少于期数（每期至少 0.01 元）")
        return self


class AccrualDictionaryCreate(_PlanBasis):
    code: StrictStr = Field(pattern=CODE_PATTERN)
    name: StrictStr = Field(min_length=1, max_length=120)
    category: str
    description: StrictStr = Field(default="", max_length=1000)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("category")
    @classmethod
    def category_ok(cls, value):
        if value not in CATEGORIES:
            raise ValueError("计提类别无效")
        return value

    @field_validator("name")
    @classmethod
    def name_ok(cls, value):
        stripped = value.strip()
        if not stripped:
            raise ValueError("名称不能为空")
        return stripped


class AccrualDictionaryVersionCreate(_PlanBasis):
    note: StrictStr = Field(default="", max_length=1000)


class AccrualDictionaryUpdate(InputModel):
    name: StrictStr | None = Field(default=None, min_length=1, max_length=120)
    description: StrictStr | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def has_change(self):
        if not (self.model_fields_set & {"name", "description"}):
            raise ValueError("至少需要提供一个可修改字段")
        for name in ("name", "description"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("修改字段不能为 null")
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("名称不能为空")
        return self


class MappingTemplateCreate(InputModel):
    code: StrictStr = Field(pattern=CODE_PATTERN)
    name: StrictStr = Field(min_length=1, max_length=120)
    source_kind: str
    description: StrictStr = Field(default="", max_length=1000)
    debit_account_code: StrictStr = Field(min_length=1, max_length=40)
    credit_account_code: StrictStr = Field(min_length=1, max_length=40)
    auxiliary: dict = Field(default_factory=dict)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("source_kind")
    @classmethod
    def source_kind_ok(cls, value):
        if value not in CATEGORIES:
            raise ValueError("来源类型无效")
        return value

    @field_validator("auxiliary")
    @classmethod
    def aux_ok(cls, value):
        return _auxiliary_size(value)

    @field_validator("name")
    @classmethod
    def name_ok(cls, value):
        stripped = value.strip()
        if not stripped:
            raise ValueError("名称不能为空")
        return stripped


class MappingTemplateVersionCreate(InputModel):
    debit_account_code: StrictStr = Field(min_length=1, max_length=40)
    credit_account_code: StrictStr = Field(min_length=1, max_length=40)
    auxiliary: dict = Field(default_factory=dict)
    note: StrictStr = Field(default="", max_length=1000)

    @field_validator("auxiliary")
    @classmethod
    def aux_ok(cls, value):
        return _auxiliary_size(value)


class MappingTemplateUpdate(InputModel):
    name: StrictStr | None = Field(default=None, min_length=1, max_length=120)
    description: StrictStr | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def has_change(self):
        if not (self.model_fields_set & {"name", "description"}):
            raise ValueError("至少需要提供一个可修改字段")
        for name in ("name", "description"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("修改字段不能为 null")
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("名称不能为空")
        return self


class GeneratePlanRequest(InputModel):
    version: int | None = Field(default=None, ge=1)
    start_period: StrictStr | None = None

    @field_validator("start_period")
    @classmethod
    def start_ok(cls, value):
        if value is None:
            return value
        if not re.fullmatch(PERIOD_PATTERN, value):
            raise ValueError("期间格式应为 YYYY-MM")
        return value


class SourcePlanImport(InputModel):
    source_kind: str
    source_id: StrictStr = Field(min_length=1, max_length=120)
    dictionary_id: StrictStr = Field(min_length=1, max_length=100)
    version: int | None = Field(default=None, ge=1)

    @field_validator("source_kind")
    @classmethod
    def source_kind_ok(cls, value):
        if value not in ("lease", "asset"):
            raise ValueError("仅支持对接租赁（lease）或资产（asset）引擎")
        return value


class PlanDocumentRequest(InputModel):
    document_date: StrictStr | None = None
    summary: StrictStr | None = Field(default=None, min_length=1, max_length=200)
    mapping_template_version: int | None = Field(default=None, ge=1)

    @field_validator("document_date")
    @classmethod
    def date_ok(cls, value):
        if value is None:
            return value
        if not re.fullmatch(DATE_PATTERN, value):
            raise ValueError("单据日期格式应为 YYYY-MM-DD")
        return value


class AccrualLedgerService:
    def __init__(self, db, documents):
        self.db = db
        self.documents = documents

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _scope(book):
        return {
            "firm_id": book["firm_id"],
            "company_id": book["company_id"],
            "book_id": book["id"],
        }

    @staticmethod
    def _audit(conn, book, entity_type, entity_id, action, actor, details, at):
        conn.execute(
            "INSERT INTO ledger_audit_events "
            "(id, firm_id, company_id, book_id, entity_type, entity_id, action, "
            "actor_id, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                book["firm_id"],
                book["company_id"],
                book["id"],
                entity_type,
                entity_id,
                action,
                actor.user_id,
                json.dumps(details, ensure_ascii=False),
                at,
            ),
        )

    @staticmethod
    def _events(conn, entity_type, entity_id):
        rows = conn.execute(
            "SELECT action, actor_id, details_json, created_at FROM ledger_audit_events "
            "WHERE entity_type=? AND entity_id=? ORDER BY created_at, id",
            (entity_type, entity_id),
        ).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            event["details"] = json.loads(event.pop("details_json") or "{}")
            events.append(event)
        return events

    @staticmethod
    def _dictionary_row(conn, book, dictionary_id):
        row = conn.execute(
            "SELECT * FROM accrual_dictionaries WHERE id=? AND firm_id=? AND company_id=? "
            "AND book_id=?",
            (
                dictionary_id,
                book["firm_id"],
                book["company_id"],
                book["id"],
            ),
        ).fetchone()
        if row is None:
            raise AccountingError("计提字典不存在或无权访问", 404)
        return dict(row)

    @staticmethod
    def _template_row(conn, book, template_id):
        row = conn.execute(
            "SELECT * FROM accrual_mapping_templates WHERE id=? AND firm_id=? AND company_id=? "
            "AND book_id=?",
            (template_id, book["firm_id"], book["company_id"], book["id"]),
        ).fetchone()
        if row is None:
            raise AccountingError("映射模板不存在或无权访问", 404)
        return dict(row)

    @staticmethod
    def _version_row(conn, book, dictionary_id, version):
        row = conn.execute(
            "SELECT * FROM accrual_dictionary_versions WHERE dictionary_id=? AND version=? "
            "AND firm_id=? AND company_id=? AND book_id=?",
            (
                dictionary_id,
                version,
                book["firm_id"],
                book["company_id"],
                book["id"],
            ),
        ).fetchone()
        if row is None:
            raise AccountingError("计提字典版本不存在", 404)
        return dict(row)

    @staticmethod
    def _version_view(row):
        version = dict(row)
        try:
            version["auxiliary"] = json.loads(version.pop("auxiliary_json", "{}") or "{}")
        except (TypeError, ValueError):
            version["auxiliary"] = {}
        version["total_amount"] = cents_to_money(int(version["total_amount_cents"]))
        version["method_label"] = METHOD_LABELS.get(version["method"], version["method"])
        return version

    def _dictionary_view(self, conn, row):
        dictionary = dict(row)
        dictionary["category_label"] = CATEGORY_LABELS.get(
            dictionary["category"], dictionary["category"]
        )
        dictionary["status_label"] = DICTIONARY_STATUS_LABELS.get(
            dictionary["status"], dictionary["status"]
        )
        versions = conn.execute(
            "SELECT * FROM accrual_dictionary_versions WHERE dictionary_id=? ORDER BY version",
            (dictionary["id"],),
        ).fetchall()
        dictionary["versions"] = [self._version_view(item) for item in versions]
        dictionary["current_version_detail"] = next(
            (
                item
                for item in dictionary["versions"]
                if int(item["version"]) == int(dictionary["current_version"])
            ),
            None,
        )
        return dictionary

    @staticmethod
    def _template_version_view(row):
        version = dict(row)
        try:
            version["auxiliary"] = json.loads(version.pop("auxiliary_json", "{}") or "{}")
        except (TypeError, ValueError):
            version["auxiliary"] = {}
        return version

    def _template_view(self, conn, row):
        template = dict(row)
        template["source_kind_label"] = CATEGORY_LABELS.get(
            template["source_kind"], template["source_kind"]
        )
        template["status_label"] = TEMPLATE_STATUS_LABELS.get(
            template["status"], template["status"]
        )
        versions = conn.execute(
            "SELECT * FROM accrual_mapping_template_versions WHERE template_id=? ORDER BY version",
            (template["id"],),
        ).fetchall()
        template["versions"] = [self._template_version_view(item) for item in versions]
        template["current_version_detail"] = next(
            (
                item
                for item in template["versions"]
                if int(item["version"]) == int(template["current_version"])
            ),
            None,
        )
        return template

    def _validate_plan_basis(
        self, conn, book, payload, *, mapping_template_code=None, effective_floor=None
    ):
        if effective_floor and _month_index(payload.effective_from) <= _month_index(effective_floor):
            raise AccountingError(
                f"新版本开始期间必须晚于上一版本结束期间 {effective_floor}", 422
            )
        code = payload.mapping_template_code if mapping_template_code is None else mapping_template_code
        if code:
            template = conn.execute(
                "SELECT * FROM accrual_mapping_templates WHERE book_id=? AND firm_id=? "
                "AND company_id=? AND code=?",
                (book["id"], book["firm_id"], book["company_id"], code),
            ).fetchone()
            if not template:
                raise AccountingError("映射模板不存在或不属于当前账套", 422)
            if template["status"] != "active":
                raise AccountingError("映射模板已停用", 422)
        return code

    def _plan_view(self, conn, row):
        plan = dict(row)
        plan["amount"] = cents_to_money(int(plan["amount_cents"]))
        plan["status_label"] = PLAN_STATUS_LABELS.get(plan["status"], plan["status"])
        plan["source_kind_label"] = PLAN_SOURCE_LABELS.get(
            plan["source_kind"], plan["source_kind"]
        )
        if plan.get("document_id"):
            document = conn.execute(
                "SELECT id, document_no, status, period, total_amount_cents "
                "FROM accounting_documents WHERE id=?",
                (plan["document_id"],),
            ).fetchone()
            if document:
                plan["document"] = {
                    **dict(document),
                    "status_label": STATUS_LABELS.get(document["status"], document["status"]),
                }
        return plan

    # ------------------------------------------------------------ dictionaries
    def list_dictionaries(self, actor, book_id, *, category=None, status=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            clauses = ["firm_id=?", "company_id=?", "book_id=?"]
            params = [book["firm_id"], book["company_id"], book_id]
            if category:
                clauses.append("category=?")
                params.append(category)
            if status:
                clauses.append("status=?")
                params.append(status)
            rows = conn.execute(
                "SELECT * FROM accrual_dictionaries WHERE "
                + " AND ".join(clauses)
                + " ORDER BY category, code",
                params,
            ).fetchall()
            items = []
            for row in rows:
                item = self._dictionary_view(conn, row)
                item["plan_count"] = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM accrual_plans WHERE dictionary_id=?",
                        (item["id"],),
                    ).fetchone()[0]
                )
                items.append(item)
            return {"items": items, "total": len(items)}

    def create_dictionary(self, actor, book_id, payload: AccrualDictionaryCreate):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            duplicate = conn.execute(
                "SELECT 1 FROM accrual_dictionaries WHERE book_id=? AND code=?",
                (book_id, payload.code),
            ).fetchone()
            if duplicate:
                raise AccountingError("计提字典编码已存在", 409)
            self._validate_plan_basis(conn, book, payload)
            dictionary_id = f"acc-{uuid4().hex[:16]}"
            conn.execute(
                "INSERT INTO accrual_dictionaries "
                "(id, firm_id, company_id, book_id, code, name, category, description, "
                "status, current_version, created_by, created_at, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', 1, ?, ?, ?, ?)",
                (
                    dictionary_id,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.code,
                    payload.name,
                    payload.category,
                    payload.description,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            conn.execute(
                "INSERT INTO accrual_dictionary_versions "
                "(id, dictionary_id, version, firm_id, company_id, book_id, method, "
                "total_amount_cents, period_count, effective_from, effective_to, "
                "debit_account_code, credit_account_code, auxiliary_json, "
                "mapping_template_code, note, created_by, created_at) "
                "VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"acv-{uuid4().hex[:16]}",
                    dictionary_id,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.method,
                    money_to_cents(payload.total_amount),
                    payload.period_count,
                    payload.effective_from,
                    payload.effective_to,
                    payload.debit_account_code,
                    payload.credit_account_code,
                    json.dumps(payload.auxiliary, ensure_ascii=False, sort_keys=True),
                    payload.mapping_template_code,
                    payload.note,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                book,
                "accrual_dictionary",
                dictionary_id,
                "created",
                actor,
                {
                    "code": payload.code,
                    "category": payload.category,
                    "version": 1,
                    "method": payload.method,
                    "total_amount_cents": money_to_cents(payload.total_amount),
                },
                at,
            )
            self._audit(
                conn,
                book,
                "accrual_dictionary_version",
                f"{dictionary_id}:1",
                "version_created",
                actor,
                {"dictionary_id": dictionary_id, "version": 1},
                at,
            )
            row = conn.execute(
                "SELECT * FROM accrual_dictionaries WHERE id=?", (dictionary_id,)
            ).fetchone()
            return {"dictionary": self._dictionary_view(conn, row)}

    def get_dictionary(self, actor, book_id, dictionary_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            row = self._dictionary_row(conn, book, dictionary_id)
            dictionary = self._dictionary_view(conn, row)
            plans = conn.execute(
                "SELECT p.*, d.name AS dictionary_name, d.code AS dictionary_code, "
                "d.category AS dictionary_category FROM accrual_plans p "
                "JOIN accrual_dictionaries d ON d.id=p.dictionary_id "
                "WHERE p.dictionary_id=? AND p.book_id=? ORDER BY p.period, p.seq",
                (dictionary_id, book_id),
            ).fetchall()
            return {
                "dictionary": dictionary,
                "plans": [self._plan_view(conn, plan) for plan in plans],
                "events": self._events(conn, "accrual_dictionary", dictionary_id),
            }

    def update_dictionary(self, actor, book_id, dictionary_id, payload: AccrualDictionaryUpdate):
        at = now()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=self._book_company(actor, book_id),
            write_scope="company",
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._dictionary_row(conn, book, dictionary_id)
            if row["status"] == "retired":
                raise AccountingError("已停用的计提字典不可修改", 409)
            values = {
                "name": payload.name if "name" in payload.model_fields_set else row["name"],
                "description": (
                    payload.description
                    if "description" in payload.model_fields_set
                    else row["description"]
                ),
            }
            conn.execute(
                "UPDATE accrual_dictionaries SET name=?, description=?, updated_by=?, "
                "updated_at=? WHERE id=?",
                (values["name"], values["description"], actor.user_id, at, dictionary_id),
            )
            self._audit(
                conn,
                book,
                "accrual_dictionary",
                dictionary_id,
                "updated",
                actor,
                {"fields": sorted(payload.model_fields_set)},
                at,
            )
        return self.get_dictionary(actor, book_id, dictionary_id)

    def _book_company(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            return book["company_id"]

    def change_dictionary_status(self, actor, book_id, dictionary_id, action):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._dictionary_row(conn, book, dictionary_id)
            if action == "activate":
                if row["status"] != "draft":
                    raise AccountingError("只有草稿状态的计提字典可以启用", 409)
                new_status = "active"
            else:
                if row["status"] not in ("draft", "active"):
                    raise AccountingError("计提字典已停用", 409)
                new_status = "retired"
            conn.execute(
                "UPDATE accrual_dictionaries SET status=?, updated_by=?, updated_at=? WHERE id=?",
                (new_status, actor.user_id, at, dictionary_id),
            )
            self._audit(
                conn,
                book,
                "accrual_dictionary",
                dictionary_id,
                "activated" if action == "activate" else "retired",
                actor,
                {"from": row["status"], "to": new_status},
                at,
            )
        return self.get_dictionary(actor, book_id, dictionary_id)

    def add_dictionary_version(
        self, actor, book_id, dictionary_id, payload: AccrualDictionaryVersionCreate
    ):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._dictionary_row(conn, book, dictionary_id)
            if row["status"] == "retired":
                raise AccountingError("已停用的计提字典不可新增版本", 409)
            latest = conn.execute(
                "SELECT * FROM accrual_dictionary_versions WHERE dictionary_id=? "
                "ORDER BY version DESC LIMIT 1",
                (dictionary_id,),
            ).fetchone()
            self._validate_plan_basis(
                conn,
                book,
                payload,
                effective_floor=latest["effective_to"],
            )
            new_version = int(row["current_version"]) + 1
            conn.execute(
                "INSERT INTO accrual_dictionary_versions "
                "(id, dictionary_id, version, firm_id, company_id, book_id, method, "
                "total_amount_cents, period_count, effective_from, effective_to, "
                "debit_account_code, credit_account_code, auxiliary_json, "
                "mapping_template_code, note, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"acv-{uuid4().hex[:16]}",
                    dictionary_id,
                    new_version,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.method,
                    money_to_cents(payload.total_amount),
                    payload.period_count,
                    payload.effective_from,
                    payload.effective_to,
                    payload.debit_account_code,
                    payload.credit_account_code,
                    json.dumps(payload.auxiliary, ensure_ascii=False, sort_keys=True),
                    payload.mapping_template_code,
                    payload.note,
                    actor.user_id,
                    at,
                ),
            )
            conn.execute(
                "UPDATE accrual_dictionaries SET current_version=?, updated_by=?, updated_at=? "
                "WHERE id=?",
                (new_version, actor.user_id, at, dictionary_id),
            )
            self._audit(
                conn,
                book,
                "accrual_dictionary",
                dictionary_id,
                "version_added",
                actor,
                {
                    "version": new_version,
                    "effective_from": payload.effective_from,
                    "effective_to": payload.effective_to,
                    "total_amount_cents": money_to_cents(payload.total_amount),
                },
                at,
            )
            self._audit(
                conn,
                book,
                "accrual_dictionary_version",
                f"{dictionary_id}:{new_version}",
                "version_created",
                actor,
                {"dictionary_id": dictionary_id, "version": new_version},
                at,
            )
        return self.get_dictionary(actor, book_id, dictionary_id)

    # ------------------------------------------------------- mapping templates
    def list_mapping_templates(self, actor, book_id, *, source_kind=None, status=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            clauses = ["firm_id=?", "company_id=?", "book_id=?"]
            params = [book["firm_id"], book["company_id"], book_id]
            if source_kind:
                clauses.append("source_kind=?")
                params.append(source_kind)
            if status:
                clauses.append("status=?")
                params.append(status)
            rows = conn.execute(
                "SELECT * FROM accrual_mapping_templates WHERE "
                + " AND ".join(clauses)
                + " ORDER BY source_kind, code",
                params,
            ).fetchall()
            items = [self._template_view(conn, row) for row in rows]
            return {"items": items, "total": len(items)}

    def create_mapping_template(self, actor, book_id, payload: MappingTemplateCreate):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            duplicate = conn.execute(
                "SELECT 1 FROM accrual_mapping_templates WHERE book_id=? AND code=?",
                (book_id, payload.code),
            ).fetchone()
            if duplicate:
                raise AccountingError("映射模板编码已存在", 409)
            template_id = f"acm-{uuid4().hex[:16]}"
            conn.execute(
                "INSERT INTO accrual_mapping_templates "
                "(id, firm_id, company_id, book_id, code, name, source_kind, description, "
                "status, current_version, created_by, created_at, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', 1, ?, ?, ?, ?)",
                (
                    template_id,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.code,
                    payload.name,
                    payload.source_kind,
                    payload.description,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            conn.execute(
                "INSERT INTO accrual_mapping_template_versions "
                "(id, template_id, version, firm_id, company_id, book_id, debit_account_code, "
                "credit_account_code, auxiliary_json, note, created_by, created_at) "
                "VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"acmv-{uuid4().hex[:16]}",
                    template_id,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.debit_account_code,
                    payload.credit_account_code,
                    json.dumps(payload.auxiliary, ensure_ascii=False, sort_keys=True),
                    payload.note,
                    actor.user_id,
                    at,
                ),
            )
            self._audit(
                conn,
                book,
                "accrual_mapping_template",
                template_id,
                "created",
                actor,
                {"code": payload.code, "source_kind": payload.source_kind, "version": 1},
                at,
            )
            self._audit(
                conn,
                book,
                "accrual_mapping_template_version",
                f"{template_id}:1",
                "version_created",
                actor,
                {"template_id": template_id, "version": 1},
                at,
            )
        return self.get_mapping_template(actor, book_id, template_id)

    def get_mapping_template(self, actor, book_id, template_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            row = self._template_row(conn, book, template_id)
            return {
                "template": self._template_view(conn, row),
                "events": self._events(conn, "accrual_mapping_template", template_id),
            }

    def update_mapping_template(
        self, actor, book_id, template_id, payload: MappingTemplateUpdate
    ):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._template_row(conn, book, template_id)
            if row["status"] == "retired":
                raise AccountingError("已停用的映射模板不可修改", 409)
            name = payload.name if "name" in payload.model_fields_set else row["name"]
            description = (
                payload.description
                if "description" in payload.model_fields_set
                else row["description"]
            )
            conn.execute(
                "UPDATE accrual_mapping_templates SET name=?, description=?, updated_by=?, "
                "updated_at=? WHERE id=?",
                (name, description, actor.user_id, at, template_id),
            )
            self._audit(
                conn,
                book,
                "accrual_mapping_template",
                template_id,
                "updated",
                actor,
                {"fields": sorted(payload.model_fields_set)},
                at,
            )
        return self.get_mapping_template(actor, book_id, template_id)

    def retire_mapping_template(self, actor, book_id, template_id):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._template_row(conn, book, template_id)
            if row["status"] != "active":
                raise AccountingError("映射模板已停用", 409)
            conn.execute(
                "UPDATE accrual_mapping_templates SET status='retired', updated_by=?, "
                "updated_at=? WHERE id=?",
                (actor.user_id, at, template_id),
            )
            self._audit(
                conn,
                book,
                "accrual_mapping_template",
                template_id,
                "retired",
                actor,
                {"from": "active", "to": "retired"},
                at,
            )
        return self.get_mapping_template(actor, book_id, template_id)

    def add_mapping_template_version(
        self, actor, book_id, template_id, payload: MappingTemplateVersionCreate
    ):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = self._template_row(conn, book, template_id)
            if row["status"] != "active":
                raise AccountingError("已停用的映射模板不可新增版本", 409)
            new_version = int(row["current_version"]) + 1
            conn.execute(
                "INSERT INTO accrual_mapping_template_versions "
                "(id, template_id, version, firm_id, company_id, book_id, debit_account_code, "
                "credit_account_code, auxiliary_json, note, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"acmv-{uuid4().hex[:16]}",
                    template_id,
                    new_version,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    payload.debit_account_code,
                    payload.credit_account_code,
                    json.dumps(payload.auxiliary, ensure_ascii=False, sort_keys=True),
                    payload.note,
                    actor.user_id,
                    at,
                ),
            )
            conn.execute(
                "UPDATE accrual_mapping_templates SET current_version=?, updated_by=?, "
                "updated_at=? WHERE id=?",
                (new_version, actor.user_id, at, template_id),
            )
            self._audit(
                conn,
                book,
                "accrual_mapping_template",
                template_id,
                "version_added",
                actor,
                {"version": new_version},
                at,
            )
            self._audit(
                conn,
                book,
                "accrual_mapping_template_version",
                f"{template_id}:{new_version}",
                "version_created",
                actor,
                {"template_id": template_id, "version": new_version},
                at,
            )
        return self.get_mapping_template(actor, book_id, template_id)

    # ------------------------------------------------------------------ plans
    def generate_plan(self, actor, book_id, dictionary_id, payload: GeneratePlanRequest):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            dictionary = self._dictionary_row(conn, book, dictionary_id)
            if dictionary["status"] != "active":
                raise AccountingError("只有已启用的计提字典可以生成计划", 409)
            version_number = payload.version or int(dictionary["current_version"])
            version = self._version_row(conn, book, dictionary_id, version_number)
            if payload.start_period:
                if (
                    _month_index(payload.start_period) < _month_index(version["effective_from"])
                    or _month_index(payload.start_period) > _month_index(version["effective_to"])
                ):
                    raise AccountingError("起始期间必须在字典版本有效期内", 422)
            schedule = build_schedule(
                int(version["total_amount_cents"]),
                int(version["period_count"]),
                version["effective_from"],
            )
            if payload.start_period:
                schedule = [
                    row
                    for row in schedule
                    if _month_index(row["period"]) >= _month_index(payload.start_period)
                ]
            existing = {
                row["period"]
                for row in conn.execute(
                    "SELECT period FROM accrual_plans WHERE dictionary_id=? "
                    "AND dictionary_version=?",
                    (dictionary_id, version_number),
                ).fetchall()
            }
            created = 0
            skipped = 0
            for row in schedule:
                if row["period"] in existing:
                    skipped += 1
                    continue
                self._insert_plan(
                    conn,
                    book,
                    dictionary_id=dictionary_id,
                    dictionary_version=version_number,
                    period=row["period"],
                    seq=row["seq"],
                    amount_cents=row["amount_cents"],
                    source_kind="dictionary",
                    source_ref="",
                    actor=actor,
                    at=at,
                )
                created += 1
            if created:
                self._audit(
                    conn,
                    book,
                    "accrual_dictionary",
                    dictionary_id,
                    "plan_generated",
                    actor,
                    {
                        "version": version_number,
                        "created": created,
                        "skipped": skipped,
                        "periods": [row["period"] for row in schedule],
                    },
                    at,
                )
            rows = conn.execute(
                "SELECT p.*, d.name AS dictionary_name, d.code AS dictionary_code, "
                "d.category AS dictionary_category FROM accrual_plans p "
                "JOIN accrual_dictionaries d ON d.id=p.dictionary_id "
                "WHERE p.dictionary_id=? AND p.dictionary_version=? ORDER BY p.period",
                (dictionary_id, version_number),
            ).fetchall()
            items = [self._plan_view(conn, row) for row in rows]
            return {
                "items": items,
                "created": created,
                "skipped": skipped,
                "total_cents": sum(int(item["amount_cents"]) for item in items),
            }

    def _insert_plan(
        self,
        conn,
        book,
        *,
        dictionary_id,
        dictionary_version,
        period,
        seq,
        amount_cents,
        source_kind,
        source_ref,
        actor,
        at,
    ):
        plan_id = f"acp-{uuid4().hex[:16]}"
        conn.execute(
            "INSERT INTO accrual_plans "
            "(id, firm_id, company_id, book_id, dictionary_id, dictionary_version, period, "
            "seq, amount_cents, status, source_kind, source_ref, created_by, created_at, "
            "updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                book["firm_id"],
                book["company_id"],
                book["id"],
                dictionary_id,
                dictionary_version,
                period,
                seq,
                amount_cents,
                source_kind,
                source_ref,
                actor.user_id,
                at,
                actor.user_id,
                at,
            ),
        )
        return plan_id

    def import_source_plan(self, actor, book_id, payload: SourcePlanImport):
        at = now()
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            dictionary = self._dictionary_row(conn, book, payload.dictionary_id)
            if dictionary["status"] != "active":
                raise AccountingError("只有已启用的计提字典可以对接来源计划", 409)
            version_number = payload.version or int(dictionary["current_version"])
            version = self._version_row(conn, book, payload.dictionary_id, version_number)
            if payload.source_kind == "lease":
                contract = conn.execute(
                    "SELECT * FROM lease_contracts WHERE id=? AND book_id=?",
                    (payload.source_id, book_id),
                ).fetchone()
                if not contract:
                    raise AccountingError("租赁合同不存在或不属于当前账套", 404)
                rows = conn.execute(
                    "SELECT period, amount_cents FROM lease_plan_rows WHERE contract_id=? "
                    "ORDER BY period",
                    (payload.source_id,),
                ).fetchall()
                source_rows = [
                    (row["period"], int(row["amount_cents"]))
                    for row in rows
                    if int(row["amount_cents"]) > 0
                ]
                label = "租赁计划"
            else:
                asset = conn.execute(
                    "SELECT * FROM periodic_assets WHERE id=? AND book_id=?",
                    (payload.source_id, book_id),
                ).fetchone()
                if not asset:
                    raise AccountingError("资产不存在或不属于当前账套", 404)
                rows = conn.execute(
                    "SELECT r.period AS period, COALESCE(SUM(l.debit_cents), 0) AS amount_cents "
                    "FROM periodic_runs r JOIN periodic_draft_lines l ON l.draft_id=r.draft_id "
                    "WHERE r.asset_id=? AND r.book_id=? GROUP BY r.period ORDER BY r.period",
                    (payload.source_id, book_id),
                ).fetchall()
                source_rows = [
                    (row["period"], int(row["amount_cents"]))
                    for row in rows
                    if int(row["amount_cents"]) > 0
                ]
                label = "资产引擎计提记录"
            source_rows = [
                (period, amount)
                for period, amount in source_rows
                if _month_index(version["effective_from"])
                <= _month_index(period)
                <= _month_index(version["effective_to"])
            ]
            if not source_rows:
                raise AccountingError(f"没有可对接的{label}（不在字典版本有效期内）", 409)
            existing = {
                row["period"]
                for row in conn.execute(
                    "SELECT period FROM accrual_plans WHERE dictionary_id=? "
                    "AND dictionary_version=?",
                    (payload.dictionary_id, version_number),
                ).fetchall()
            }
            max_seq = int(
                conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM accrual_plans WHERE dictionary_id=? "
                    "AND dictionary_version=?",
                    (payload.dictionary_id, version_number),
                ).fetchone()[0]
            )
            created = 0
            skipped = 0
            for period, amount in source_rows:
                if period in existing:
                    skipped += 1
                    continue
                max_seq += 1
                self._insert_plan(
                    conn,
                    book,
                    dictionary_id=payload.dictionary_id,
                    dictionary_version=version_number,
                    period=period,
                    seq=max_seq,
                    amount_cents=amount,
                    source_kind=payload.source_kind,
                    source_ref=payload.source_id,
                    actor=actor,
                    at=at,
                )
                created += 1
            if created:
                self._audit(
                    conn,
                    book,
                    "accrual_dictionary",
                    payload.dictionary_id,
                    "source_plan_imported",
                    actor,
                    {
                        "source_kind": payload.source_kind,
                        "source_id": payload.source_id,
                        "version": version_number,
                        "created": created,
                        "skipped": skipped,
                    },
                    at,
                )
            plans = conn.execute(
                "SELECT p.*, d.name AS dictionary_name, d.code AS dictionary_code, "
                "d.category AS dictionary_category FROM accrual_plans p "
                "JOIN accrual_dictionaries d ON d.id=p.dictionary_id "
                "WHERE p.dictionary_id=? AND p.dictionary_version=? AND p.source_kind=? "
                "AND p.source_ref=? ORDER BY p.period",
                (
                    payload.dictionary_id,
                    version_number,
                    payload.source_kind,
                    payload.source_id,
                ),
            ).fetchall()
            items = [self._plan_view(conn, row) for row in plans]
            return {
                "items": items,
                "created": created,
                "skipped": skipped,
                "total_cents": sum(int(item["amount_cents"]) for item in items),
            }

    def list_plans(
        self,
        actor,
        book_id,
        *,
        period=None,
        status=None,
        dictionary_id=None,
        source_kind=None,
        limit=50,
        offset=0,
    ):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            clauses = ["p.firm_id=?", "p.company_id=?", "p.book_id=?"]
            params = [book["firm_id"], book["company_id"], book_id]
            if period:
                clauses.append("p.period=?")
                params.append(period)
            if status:
                clauses.append("p.status=?")
                params.append(status)
            if dictionary_id:
                clauses.append("p.dictionary_id=?")
                params.append(dictionary_id)
            if source_kind:
                clauses.append("p.source_kind=?")
                params.append(source_kind)
            where = " AND ".join(clauses)
            total = conn.execute(
                "SELECT COUNT(*) FROM accrual_plans p WHERE " + where, params
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT p.*, d.name AS dictionary_name, d.code AS dictionary_code, "
                "d.category AS dictionary_category FROM accrual_plans p "
                "JOIN accrual_dictionaries d ON d.id=p.dictionary_id WHERE "
                + where
                + " ORDER BY p.period, p.dictionary_id, p.seq LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            items = [self._plan_view(conn, row) for row in rows]
            return {
                "items": items,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(items) < int(total),
            }

    def get_plan(self, actor, book_id, plan_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT p.*, d.name AS dictionary_name, d.code AS dictionary_code, "
                "d.category AS dictionary_category FROM accrual_plans p "
                "JOIN accrual_dictionaries d ON d.id=p.dictionary_id "
                "WHERE p.id=? AND p.firm_id=? AND p.company_id=? AND p.book_id=?",
                (plan_id, book["firm_id"], book["company_id"], book_id),
            ).fetchone()
            if row is None:
                raise AccountingError("计提计划不存在或无权访问", 404)
            plan = self._plan_view(conn, row)
            version = self._version_row(
                conn, book, plan["dictionary_id"], int(plan["dictionary_version"])
            )
            return {
                "plan": plan,
                "dictionary_version": self._version_view(version),
                "events": self._events(conn, "accrual_plan", plan_id),
            }

    def create_document_from_plan(self, actor, book_id, plan_id, payload: PlanDocumentRequest):
        company_id = self._book_company(actor, book_id)
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            row = conn.execute(
                "SELECT * FROM accrual_plans WHERE id=? AND firm_id=? AND company_id=? "
                "AND book_id=?",
                (plan_id, book["firm_id"], book["company_id"], book_id),
            ).fetchone()
            if row is None:
                raise AccountingError("计提计划不存在或无权访问", 404)
            plan = dict(row)
            if plan["status"] != "planned":
                raise AccountingError("该计提计划已生成单据，不可重复生成", 409)
            dictionary = self._dictionary_row(conn, book, plan["dictionary_id"])
            if dictionary["status"] == "retired":
                raise AccountingError("计提字典已停用，不能生成新单据", 409)
            version = self._version_row(
                conn, book, plan["dictionary_id"], int(plan["dictionary_version"])
            )
        document_date = payload.document_date or _month_end(plan["period"])
        if document_date[:7] != plan["period"]:
            raise AccountingError("单据日期必须落在计提计划期间内", 422)
        debit_account = version["debit_account_code"]
        credit_account = version["credit_account_code"]
        try:
            auxiliary = json.loads(version["auxiliary_json"] or "{}")
        except (TypeError, ValueError):
            auxiliary = {}
        template_code = version["mapping_template_code"]
        template_version_number = None
        if template_code:
            with self.db.transaction(actor=actor) as conn:
                template = conn.execute(
                    "SELECT * FROM accrual_mapping_templates WHERE book_id=? AND firm_id=? "
                    "AND company_id=? AND code=?",
                    (book_id, book["firm_id"], book["company_id"], template_code),
                ).fetchone()
                if not template or template["status"] != "active":
                    raise AccountingError("映射模板不存在或已停用", 409)
                wanted = (
                    payload.mapping_template_version
                    if payload.mapping_template_version is not None
                    else int(template["current_version"])
                )
                template_version = conn.execute(
                    "SELECT * FROM accrual_mapping_template_versions WHERE template_id=? "
                    "AND version=?",
                    (template["id"], wanted),
                ).fetchone()
                if not template_version:
                    raise AccountingError("映射模板版本不存在", 422)
                template_aux = json.loads(template_version["auxiliary_json"] or "{}")
            debit_account = template_version["debit_account_code"]
            credit_account = template_version["credit_account_code"]
            auxiliary = {**auxiliary, **template_aux}
            template_version_number = int(template_version["version"])
        summary = (
            payload.summary
            or f"计提摊销 {dictionary['name']} {plan['period']}"
        )[:200]
        amount = cents_to_money(int(plan["amount_cents"]))
        line_payload = {
            "source": "accrual_plan",
            "plan_id": plan_id,
            "dictionary_id": plan["dictionary_id"],
            "dictionary_code": dictionary["code"],
            "dictionary_name": dictionary["name"],
            "dictionary_version": int(plan["dictionary_version"]),
            "version_method": version["method"],
            "mapping_template_code": template_code,
            "mapping_template_version": template_version_number,
            "period": plan["period"],
            "source_kind": plan["source_kind"],
            "source_ref": plan["source_ref"],
            "auxiliary": auxiliary,
        }
        document = self.documents.create(
            actor,
            book_id,
            DocumentCreate(
                document_type="accrual_amortization",
                document_date=document_date,
                summary=summary,
                counterparty="",
                lines=[
                    DocumentLineInput(
                        summary=summary,
                        account_code=debit_account,
                        direction="debit",
                        amount=amount,
                        payload=line_payload,
                    ),
                    DocumentLineInput(
                        summary=summary,
                        account_code=credit_account,
                        direction="credit",
                        amount=amount,
                        payload=line_payload,
                    ),
                ],
            ),
        )
        at = now()
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.documents.access.book(conn, actor, book_id, "edit")
            current = conn.execute(
                "SELECT * FROM accrual_plans WHERE id=? AND book_id=?",
                (plan_id, book_id),
            ).fetchone()
            if current["status"] != "planned":
                raise AccountingError("该计提计划已生成单据，不可重复生成", 409)
            conn.execute(
                "UPDATE accrual_plans SET status='document_created', document_id=?, "
                "updated_by=?, updated_at=? WHERE id=?",
                (document["id"], actor.user_id, at, plan_id),
            )
            self._audit(
                conn,
                book,
                "accrual_plan",
                plan_id,
                "document_created",
                actor,
                {
                    "document_id": document["id"],
                    "document_no": document["document_no"],
                    "mapping_template_code": template_code,
                    "mapping_template_version": template_version_number,
                },
                at,
            )
        return self.get_plan(actor, book_id, plan_id) | {"document": document}

    def overview(self, actor, book_id, period=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.documents.access.book(conn, actor, book_id, "read")
            scope = (book["firm_id"], book["company_id"], book_id)
            target_period = period or book["period"]
            dictionaries = conn.execute(
                "SELECT status, COUNT(*) AS count FROM accrual_dictionaries "
                "WHERE firm_id=? AND company_id=? AND book_id=? GROUP BY status",
                scope,
            ).fetchall()
            templates = conn.execute(
                "SELECT status, COUNT(*) AS count FROM accrual_mapping_templates "
                "WHERE firm_id=? AND company_id=? AND book_id=? GROUP BY status",
                scope,
            ).fetchall()
            plans = conn.execute(
                "SELECT status, COUNT(*) AS count, COALESCE(SUM(amount_cents), 0) AS total "
                "FROM accrual_plans WHERE firm_id=? AND company_id=? AND book_id=? "
                "AND period=? GROUP BY status",
                (*scope, target_period),
            ).fetchall()
            rows = conn.execute(
                "SELECT p.*, d.name AS dictionary_name, d.code AS dictionary_code, "
                "d.category AS dictionary_category FROM accrual_plans p "
                "JOIN accrual_dictionaries d ON d.id=p.dictionary_id "
                "WHERE p.firm_id=? AND p.company_id=? AND p.book_id=? AND p.period=? "
                "ORDER BY d.code, p.seq",
                (*scope, target_period),
            ).fetchall()
            dictionary_stats = {"draft": 0, "active": 0, "retired": 0, "total": 0}
            for row in dictionaries:
                dictionary_stats[row["status"]] = int(row["count"])
                dictionary_stats["total"] += int(row["count"])
            template_stats = {"active": 0, "retired": 0, "total": 0}
            for row in templates:
                template_stats[row["status"]] = int(row["count"])
                template_stats["total"] += int(row["count"])
            plan_stats = {
                "period": target_period,
                "planned_count": 0,
                "planned_cents": 0,
                "document_created_count": 0,
                "document_created_cents": 0,
            }
            for row in plans:
                key = "planned" if row["status"] == "planned" else "document_created"
                plan_stats[f"{key}_count"] = int(row["count"])
                plan_stats[f"{key}_cents"] = int(row["total"])
            return {
                "period": target_period,
                "dictionaries": dictionary_stats,
                "templates": template_stats,
                "plans": plan_stats,
                "period_plans": [self._plan_view(conn, row) for row in rows],
            }


def build_accrual_ledger_router(actor_dependency):
    router = APIRouter(prefix="/api/books/{book_id}/accrual-ledger", tags=["计提摊销台账"])

    def service(request: Request):
        return request.app.state.accrual_ledger

    @router.get("/overview")
    def overview(
        book_id: str,
        period: str | None = Query(default=None, pattern=PERIOD_PATTERN),
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.overview(current, book_id, period=period)

    # ---- dictionaries
    @router.get("/dictionaries")
    def list_dictionaries(
        book_id: str,
        category: str | None = Query(default=None),
        status: str | None = Query(default=None),
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.list_dictionaries(current, book_id, category=category, status=status)

    @router.post("/dictionaries", status_code=201)
    def create_dictionary(
        book_id: str,
        payload: AccrualDictionaryCreate,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.create_dictionary(current, book_id, payload)

    @router.get("/dictionaries/{dictionary_id}")
    def get_dictionary(
        book_id: str,
        dictionary_id: str,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.get_dictionary(current, book_id, dictionary_id)

    @router.patch("/dictionaries/{dictionary_id}")
    def update_dictionary(
        book_id: str,
        dictionary_id: str,
        payload: AccrualDictionaryUpdate,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.update_dictionary(current, book_id, dictionary_id, payload)

    @router.post("/dictionaries/{dictionary_id}/versions", status_code=201)
    def add_dictionary_version(
        book_id: str,
        dictionary_id: str,
        payload: AccrualDictionaryVersionCreate,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.add_dictionary_version(current, book_id, dictionary_id, payload)

    @router.post("/dictionaries/{dictionary_id}/activate")
    def activate_dictionary(
        book_id: str,
        dictionary_id: str,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.change_dictionary_status(current, book_id, dictionary_id, "activate")

    @router.post("/dictionaries/{dictionary_id}/retire")
    def retire_dictionary(
        book_id: str,
        dictionary_id: str,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.change_dictionary_status(current, book_id, dictionary_id, "retire")

    @router.post("/dictionaries/{dictionary_id}/generate-plan", status_code=201)
    def generate_plan(
        book_id: str,
        dictionary_id: str,
        payload: GeneratePlanRequest,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.generate_plan(current, book_id, dictionary_id, payload)

    # ---- mapping templates
    @router.get("/mapping-templates")
    def list_mapping_templates(
        book_id: str,
        source_kind: str | None = Query(default=None),
        status: str | None = Query(default=None),
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.list_mapping_templates(
            current, book_id, source_kind=source_kind, status=status
        )

    @router.post("/mapping-templates", status_code=201)
    def create_mapping_template(
        book_id: str,
        payload: MappingTemplateCreate,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.create_mapping_template(current, book_id, payload)

    @router.get("/mapping-templates/{template_id}")
    def get_mapping_template(
        book_id: str,
        template_id: str,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.get_mapping_template(current, book_id, template_id)

    @router.patch("/mapping-templates/{template_id}")
    def update_mapping_template(
        book_id: str,
        template_id: str,
        payload: MappingTemplateUpdate,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.update_mapping_template(current, book_id, template_id, payload)

    @router.post("/mapping-templates/{template_id}/versions", status_code=201)
    def add_mapping_template_version(
        book_id: str,
        template_id: str,
        payload: MappingTemplateVersionCreate,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.add_mapping_template_version(current, book_id, template_id, payload)

    @router.post("/mapping-templates/{template_id}/retire")
    def retire_mapping_template(
        book_id: str,
        template_id: str,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.retire_mapping_template(current, book_id, template_id)

    # ---- plans
    @router.get("/plans")
    def list_plans(
        book_id: str,
        period: str | None = Query(default=None, pattern=PERIOD_PATTERN),
        status: str | None = Query(default=None),
        dictionary_id: str | None = Query(default=None, max_length=100),
        source_kind: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.list_plans(
            current,
            book_id,
            period=period,
            status=status,
            dictionary_id=dictionary_id,
            source_kind=source_kind,
            limit=limit,
            offset=offset,
        )

    @router.post("/plans/import-source", status_code=201)
    def import_source_plan(
        book_id: str,
        payload: SourcePlanImport,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.import_source_plan(current, book_id, payload)

    @router.get("/plans/{plan_id}")
    def get_plan(
        book_id: str,
        plan_id: str,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.get_plan(current, book_id, plan_id)

    @router.post("/plans/{plan_id}/document", status_code=201)
    def create_plan_document(
        book_id: str,
        plan_id: str,
        payload: PlanDocumentRequest,
        current=Depends(actor_dependency),
        ledger=Depends(service),
    ):
        return ledger.create_document_from_plan(current, book_id, plan_id, payload)

    return router
