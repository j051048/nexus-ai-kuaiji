"""P2 C1 连接器底座与模板登记通道。

覆盖：统一适配器契约（税务发票清单、T+ 期初）、通道配置与调度、模板版本与不可变、
CSV 导入幂等与行级去重、错误接管/重试/解决与全流程审计、公司隔离与权限、
异常率口径以及调度到期仅执行已登记排队任务（不连接外部系统）。
"""

import sqlite3

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import CompanyCreate, CompanyMemberGrant
from app.connectors.adapters import adapter_contract, get_adapter
from app.connectors.models import (
    ChannelUpdate,
    ErrorResolve,
    ErrorRetry,
    ErrorTakeover,
    ImportCreate,
    TemplateCreate,
)
from app.connectors.service import ConnectorService
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import docs  # noqa: F401

INVOICE_HEADER = "发票代码,发票号码,开票日期,销方名称,购方名称,金额,税额,价税合计,发票状态"
OPENING_HEADER = "科目编码,科目名称,方向,期初余额,会计期间,辅助核算类型,辅助核算编码,来源编号"


def _company_id(docs):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(
            "SELECT company_id FROM books WHERE id = ?", (docs.book["id"],)
        ).fetchone()[0]


def _join_company(docs, actor, role):
    DirectoryService(docs.db).grant_company_member(
        docs.manager,
        _company_id(docs),
        CompanyMemberGrant(
            email=f"{actor.user_id}@example.test", role=role, department_id=None
        ),
    )


def test_adapter_contract_is_shared_and_validates_rows():
    contract = adapter_contract()
    assert [item["channel"] for item in contract] == [
        "tax_invoice_list",
        "tplus_opening",
        "chuguan_contract",
        "chuguan_receivable",
        "chuguan_receipt",
        "chuguan_settlement",
        "chuguan_payment",
        "bank_statement",
        "bank_receipt",
        "weaver_oa_paid",
        "weaver_oa_approval",
    ]
    shared_keys = {
        "channel",
        "label",
        "description",
        "template_name",
        "required_fields",
        "optional_fields",
        "fields",
        "default_options",
        "connectivity",
    }
    for item in contract:
        assert shared_keys <= set(item)
        assert item["connectivity"] == "template_registration_only"
        assert item["required_fields"]
        assert all(
            field["field"] in item["required_fields"] for field in item["fields"]
            if field["required"]
        )

    invoices = get_adapter("tax_invoice_list")
    parsed = invoices.parse_row(
        {
            "invoice_code": "310001",
            "invoice_number": "INV001",
            "invoice_date": "2026-10-15",
            "seller_name": "合成销方",
            "buyer_name": "合成购方",
            "amount": "100.00",
            "tax_amount": "13.00",
            "total_amount": "113.00",
            "invoice_status": "正常",
        }
    )
    assert parsed["external_key"] == "310001:INV001"
    assert parsed["record"]["amount"] == "100.00"
    assert parsed["record"]["total_amount"] == "113.00"
    with pytest.raises(ValueError, match="价税合计与金额\\+税额不一致"):
        invoices.parse_row(
            {
                "invoice_number": "INV002",
                "invoice_date": "2026-10-15",
                "amount": "100.00",
                "tax_amount": "13.00",
                "total_amount": "999.00",
            }
        )
    with pytest.raises(ValueError, match="发票号码不能为空"):
        invoices.parse_row({"invoice_date": "2026-10-15", "amount": "1.00"})

    opening = get_adapter("tplus_opening")
    parsed = opening.parse_row(
        {
            "account_code": "1122",
            "account_name": "应收账款",
            "direction": "借",
            "opening_balance": "1000.00",
            "period": "2026-10",
        }
    )
    assert parsed["external_key"] == "2026-10:1122:-"
    assert parsed["record"]["direction"] == "debit"
    assert parsed["record"]["opening_balance"] == "1000.00"
    with pytest.raises(ValueError, match="科目编码"):
        opening.parse_row(
            {
                "account_code": "abc",
                "account_name": "应收账款",
                "direction": "借",
                "opening_balance": "1000.00",
                "period": "2026-10",
            }
        )
    with pytest.raises(ValueError, match="方向须为借或贷"):
        opening.parse_row(
            {
                "account_code": "1122",
                "account_name": "应收账款",
                "direction": "平",
                "opening_balance": "1000.00",
                "period": "2026-10",
            }
        )


def test_channel_config_templates_versioning_and_permissions(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    service = ConnectorService(docs.db)

    listed = service.list_channels(docs.creator, company_id)
    assert listed["can_manage"] is False
    assert [item["channel"] for item in listed["channels"]] == [
        "tax_invoice_list",
        "tplus_opening",
        "chuguan_contract",
        "chuguan_receivable",
        "chuguan_receipt",
        "chuguan_settlement",
        "chuguan_payment",
        "bank_statement",
        "bank_receipt",
        "weaver_oa_paid",
        "weaver_oa_approval",
    ]
    assert all(item["configured"] is False for item in listed["channels"])
    assert {item["connectivity"] for item in listed["adapters"]} == {
        "template_registration_only"
    }

    with pytest.raises(AccountingError) as denied:
        service.update_channel(
            docs.creator,
            company_id,
            "tax_invoice_list",
            ChannelUpdate(schedule_minutes=30),
        )
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as denied:
        service.create_template(
            docs.creator,
            TemplateCreate(
                company_id=company_id,
                channel="tplus_opening",
                name="无权限模板",
                mapping={
                    "account_code": "科目编码",
                    "account_name": "科目名称",
                    "direction": "方向",
                    "opening_balance": "期初余额",
                    "period": "会计期间",
                },
            ),
        )
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as denied:
        service.create_import(
            docs.creator,
            ImportCreate(
                company_id=company_id,
                channel="tax_invoice_list",
                filename="无权限.csv",
                content="x",
            ),
        )
    assert denied.value.status == 403

    updated = service.update_channel(
        docs.editor,
        company_id,
        "tax_invoice_list",
        ChannelUpdate(schedule_minutes=30, expected_version=0),
    )
    assert updated["configured"] is True
    assert updated["schedule_minutes"] == 30
    assert updated["version"] == 1
    assert updated["next_run_at"] is not None
    with pytest.raises(AccountingError) as stale:
        service.update_channel(
            docs.editor,
            company_id,
            "tax_invoice_list",
            ChannelUpdate(schedule_minutes=60, expected_version=0),
        )
    assert stale.value.status == 409
    cleared = service.update_channel(
        docs.editor,
        company_id,
        "tax_invoice_list",
        ChannelUpdate(clear_schedule=True, expected_version=1),
    )
    assert cleared["schedule_minutes"] is None
    assert cleared["next_run_at"] is None
    assert cleared["version"] == 2

    mapping = {
        "account_code": "科目编码",
        "account_name": "科目名称",
        "direction": "方向",
        "opening_balance": "期初余额",
        "period": "会计期间",
    }
    first = service.create_template(
        docs.editor,
        TemplateCreate(
            company_id=company_id,
            channel="tplus_opening",
            name="合成 T+ 期初模板",
            mapping=mapping,
        ),
    )
    assert first["version"] == 1
    assert first["builtin"] is False
    second = service.create_template(
        docs.editor,
        TemplateCreate(
            company_id=company_id,
            channel="tplus_opening",
            name="合成 T+ 期初模板第二版",
            mapping=mapping,
            note="调整列名",
        ),
    )
    assert second["version"] == 2
    templates = service.list_templates(
        docs.creator, company_id, "tplus_opening"
    )["templates"]
    assert [item["version"] for item in templates] == [1, 2]
    assert all(item["mapping"]["account_code"] == "科目编码" for item in templates)

    with pytest.raises(AccountingError) as bad:
        service.create_template(
            docs.editor,
            TemplateCreate(
                company_id=company_id,
                channel="tplus_opening",
                name="缺字段",
                mapping={"account_code": "科目编码", "account_name": "科目名称"},
            ),
        )
    assert bad.value.status == 422
    assert "缺少必填字段映射" in bad.value.detail
    with pytest.raises(AccountingError) as bad:
        service.create_template(
            docs.editor,
            TemplateCreate(
                company_id=company_id,
                channel="tplus_opening",
                name="未知字段",
                mapping={**mapping, "unknown_field": "多余列"},
            ),
        )
    assert bad.value.status == 422
    assert "未知字段" in bad.value.detail
    with pytest.raises(AccountingError) as bad:
        service.create_template(
            docs.editor,
            TemplateCreate(
                company_id=company_id,
                channel="tplus_opening",
                name="重复表头",
                mapping={**mapping, "auxiliary_type": "科目名称"},
            ),
        )
    assert bad.value.status == 422
    assert "一个表头只能对应一个字段" in bad.value.detail
    with pytest.raises(AccountingError) as bad:
        service.create_template(
            docs.editor,
            TemplateCreate(
                company_id=company_id,
                channel="tplus_opening",
                name="坏选项",
                mapping=mapping,
                options={"date_format": "xyz"},
            ),
        )
    assert bad.value.status == 422
    assert "日期格式选项无效" in bad.value.detail

    # 历史模板与通道身份不可被篡改或删除（数据库守卫）
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True, actor=docs.manager, company_id=company_id, write_scope="company"
        ) as conn:
            conn.execute(
                "UPDATE connector_templates SET name = '篡改' WHERE id = ?",
                (first["id"],),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True, actor=docs.manager, company_id=company_id, write_scope="company"
        ) as conn:
            conn.execute("DELETE FROM connector_templates WHERE id = ?", (second["id"],))
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True, actor=docs.manager, company_id=company_id, write_scope="company"
        ) as conn:
            conn.execute(
                "DELETE FROM connector_channels WHERE company_id = ?", (company_id,)
            )

    events = service.list_audit(docs.creator, company_id)
    actions = [event["action"] for event in events["events"]]
    assert "channel.updated" in actions
    assert actions.count("template.created") == 2
    assert {event["action_label"] for event in events["events"]} >= {"登记模板版本"}


def test_tax_invoice_import_idempotency_dedupe_and_error_retry(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    service = ConnectorService(docs.db)

    content = "\n".join(
        [
            INVOICE_HEADER,
            "310001,INV001,2026-10-15,合成销方,合成购方,100.00,13.00,113.00,正常",
            "310001,INV002,2026-10-16,合成销方,合成购方,200.00,26.00,226.00,正常",
            "310001,BAD-001,2026-10-17,合成销方,合成购方,abc,0.00,0.00,正常",
        ]
    )
    first = service.create_import(
        docs.editor,
        ImportCreate(
            company_id=company_id,
            channel="tax_invoice_list",
            filename="合成发票清单.csv",
            content=content,
            idempotency_key="invoice-import-001",
        ),
    )
    assert first["idempotent"] is False
    assert first["state"] == "partial"
    assert (
        first["total_rows"],
        first["accepted_rows"],
        first["duplicate_rows"],
        first["rejected_rows"],
    ) == (3, 2, 0, 1)
    assert [row["state"] for row in first["rows"]] == [
        "accepted",
        "accepted",
        "rejected",
    ]
    assert first["rows"][0]["record"]["invoice_number"] == "INV001"
    assert first["rows"][0]["record"]["total_amount"] == "113.00"
    assert first["rows"][0]["external_key"] == "310001:INV001"
    assert first["template_version"] == 1
    assert len(first["errors"]) == 1
    error = first["errors"][0]
    assert error["state"] == "open"
    assert error["code"] == "invalid_row"
    assert error["row_number"] == 4
    assert "金额" in error["message"]

    again = service.create_import(
        docs.editor,
        ImportCreate(
            company_id=company_id,
            channel="tax_invoice_list",
            filename="合成发票清单.csv",
            content=content,
            idempotency_key="invoice-import-001",
        ),
    )
    assert again["idempotent"] is True
    assert again["id"] == first["id"]
    assert len(service.list_imports(docs.creator, company_id)["imports"]) == 1

    second = service.create_import(
        docs.editor,
        ImportCreate(
            company_id=company_id,
            channel="tax_invoice_list",
            filename="合成发票清单-重复导入.csv",
            content=content,
            idempotency_key="invoice-import-002",
        ),
    )
    assert second["id"] != first["id"]
    assert second["idempotent"] is False
    assert (
        second["accepted_rows"],
        second["duplicate_rows"],
        second["rejected_rows"],
    ) == (0, 2, 1)
    assert [row["state"] for row in second["rows"]] == [
        "duplicate",
        "duplicate",
        "rejected",
    ]
    assert "已存在相同来源键" in second["rows"][0]["message"]

    with pytest.raises(AccountingError) as bad:
        service.create_import(
            docs.editor,
            ImportCreate(
                company_id=company_id,
                channel="tax_invoice_list",
                filename="发票.xlsx",
                content=content,
            ),
        )
    assert bad.value.status == 422
    assert ".csv" in bad.value.detail

    # 校验失败的错误行：接管 → 更正重试 → 重新计入导入结果
    taken = service.takeover_error(
        docs.editor, error["id"], ErrorTakeover(expected_version=error["version"], note="安排出纳核对")
    )
    assert taken["state"] == "taken_over"
    assert taken["assignee_id"] == docs.editor.user_id
    assert taken["version"] == error["version"] + 1
    retried = service.retry_error(
        docs.editor,
        error["id"],
        ErrorRetry(
            expected_version=taken["version"],
            corrections={
                "amount": "300.00",
                "tax_amount": "39.00",
                "total_amount": "339.00",
            },
            note="按发票原件更正",
        ),
    )
    assert retried["resolved"] is True
    assert retried["error"]["state"] == "resolved"
    assert retried["error"]["resolution_code"] == "corrected"
    assert retried["import"]["state"] == "completed"
    assert (retried["import"]["accepted_rows"], retried["import"]["rejected_rows"]) == (
        3,
        0,
    )
    detail = service.get_import(docs.creator, first["id"])
    assert detail["state"] == "completed"
    assert [row["state"] for row in detail["rows"]] == [
        "accepted",
        "accepted",
        "accepted",
    ]
    assert detail["rows"][2]["record"]["invoice_number"] == "BAD-001"
    assert detail["errors"][0]["attempts"] == 2

    with pytest.raises(AccountingError) as done:
        service.takeover_error(
            docs.editor,
            error["id"],
            ErrorTakeover(expected_version=retried["error"]["version"]),
        )
    assert done.value.status == 409

    events = service.list_audit(docs.editor, company_id, "tax_invoice_list")
    actions = [event["action"] for event in events["events"]]
    for action in ("import.created", "import.completed", "error.takeover", "error.retry"):
        assert action in actions


def test_opening_import_overview_rate_and_error_resolve(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    service = ConnectorService(docs.db)

    empty = service.overview(docs.creator, company_id)
    assert empty["exception_rate"]["value"] is None
    assert empty["exception_rate"]["display"] == "—"
    assert empty["exception_rate"]["denominator"] == 0
    assert empty["rows"]["total"] == 0

    opening = "\n".join(
        [
            OPENING_HEADER,
            "1122,应收账款,借,1000.00,2026-10,客户,001,",
            "2202,应付账款,贷,500.00,2026-10,,,",
        ]
    )
    result = service.create_import(
        docs.editor,
        ImportCreate(
            company_id=company_id,
            channel="tplus_opening",
            filename="合成期初.csv",
            content=opening,
            idempotency_key="opening-import-001",
        ),
    )
    assert result["state"] == "completed"
    assert (result["accepted_rows"], result["rejected_rows"]) == (2, 0)
    assert result["rows"][0]["record"]["direction"] == "debit"
    assert result["rows"][0]["external_key"] == "2026-10:1122:001"
    assert result["rows"][1]["external_key"] == "2026-10:2202:-"

    custom = service.create_template(
        docs.editor,
        TemplateCreate(
            company_id=company_id,
            channel="tplus_opening",
            name="合成期初自定义模板",
            mapping={
                "account_code": "科目代码",
                "account_name": "科目全称",
                "direction": "余额方向",
                "opening_balance": "期初金额",
                "period": "期间",
            },
        ),
    )
    assert custom["version"] == 2
    custom_csv = "\n".join(
        [
            "科目代码,科目全称,余额方向,期初金额,期间",
            "1001,库存现金,借,800.00,2026-10",
            "2202,应付账款,贷,999.00,2026-10",
            "1123,预付账款,平,100.00,2026-10",
        ]
    )
    mixed = service.create_import(
        docs.editor,
        ImportCreate(
            company_id=company_id,
            channel="tplus_opening",
            filename="合成期初-混合.csv",
            content=custom_csv,
            template_id=custom["id"],
            idempotency_key="opening-import-002",
        ),
    )
    assert mixed["template_version"] == 2
    assert (
        mixed["accepted_rows"],
        mixed["duplicate_rows"],
        mixed["rejected_rows"],
    ) == (1, 1, 1)
    assert mixed["rows"][0]["record"]["account_code"] == "1001"
    assert mixed["rows"][1]["state"] == "duplicate"
    error = mixed["errors"][0]
    assert error["code"] == "invalid_row"
    assert "方向" in error["message"]
    resolved = service.resolve_error(
        docs.editor,
        error["id"],
        ErrorResolve(
            expected_version=error["version"], note="源表方向列填错，人工忽略此行"
        ),
    )
    assert resolved["state"] == "resolved"
    assert resolved["resolution_code"] == "ignored"
    assert resolved["resolution_note"] == "源表方向列填错，人工忽略此行"

    listed_errors = service.list_errors(docs.creator, company_id, state="resolved")
    assert listed_errors["total"] == 1
    assert listed_errors["errors"][0]["id"] == error["id"]

    overview = service.overview(docs.creator, company_id)
    assert overview["can_manage"] is False
    assert overview["imports"]["total"] == 2
    assert overview["imports"]["by_state"]["completed"] == 1
    assert overview["imports"]["by_state"]["partial"] == 1
    assert overview["rows"] == {
        "total": 5,
        "accepted": 3,
        "duplicate": 1,
        "rejected": 1,
    }
    rate = overview["exception_rate"]
    assert rate["numerator"] == 1
    assert rate["denominator"] == 5
    assert rate["value"] == 0.2
    assert rate["display"] == "20.00%"
    assert "分母为 0 时显示 —" in rate["definition"]
    assert overview["errors"] == {
        "total": 1,
        "open": 0,
        "taken_over": 0,
        "resolved": 1,
    }
    assert overview["pending_error_count"] == 0
    channels = {item["channel"]: item for item in overview["channels"]}
    assert channels["tplus_opening"]["template_count"] == 2
    assert channels["tplus_opening"]["open_errors"] == 0


def test_scheduler_dispatches_only_registered_queued_imports(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    service = ConnectorService(docs.db)

    content = "\n".join(
        [
            INVOICE_HEADER,
            "310001,INV101,2026-10-20,合成销方,合成购方,50.00,6.50,56.50,正常",
        ]
    )
    queued = service.create_import(
        docs.editor,
        ImportCreate(
            company_id=company_id,
            channel="tax_invoice_list",
            filename="排队发票.csv",
            content=content,
            idempotency_key="scheduled-import-001",
            auto_run=False,
        ),
    )
    assert queued["state"] == "queued"
    assert queued["finished_at"] is None

    idle = service.run_due(docs.editor, company_id)
    assert idle["dispatched"] == 0
    assert idle["channels"] == []
    assert service.get_import(docs.creator, queued["id"])["state"] == "queued"

    service.update_channel(
        docs.editor,
        company_id,
        "tax_invoice_list",
        ChannelUpdate(schedule_minutes=10),
    )
    early = service.run_due(docs.editor, company_id)
    assert early["dispatched"] == 0
    assert early["channels"][0]["channel"] == "tax_invoice_list"
    assert early["channels"][0]["due"] is False

    with docs.db.transaction(
        write=True, actor=docs.manager, company_id=company_id, write_scope="company"
    ) as conn:
        conn.execute(
            "UPDATE connector_channels SET next_run_at = ? WHERE firm_id = ? "
            "AND company_id = ? AND channel = ?",
            (
                "2020-01-01T00:00:00+00:00",
                docs.editor.firm_id,
                company_id,
                "tax_invoice_list",
            ),
        )
    due = service.run_due(docs.editor, company_id)
    assert due["dispatched"] == 1
    assert due["channels"][0]["due"] is True
    detail = service.get_import(docs.creator, queued["id"])
    assert detail["state"] == "completed"
    assert detail["trigger_source"] == "scheduler"
    assert detail["accepted_rows"] == 1
    actions = [
        event["action"]
        for event in service.list_audit(docs.editor, company_id)["events"]
    ]
    assert "schedule.dispatched" in actions
    assert "import.dispatched" not in actions

    with pytest.raises(AccountingError) as employee:
        service.run_due(docs.creator, company_id)
    assert employee.value.status == 403
    with pytest.raises(AccountingError) as repeat:
        service.run_import(docs.editor, queued["id"])
    assert repeat.value.status == 409


def test_connector_company_isolation(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    service = ConnectorService(docs.db)
    other = DirectoryService(docs.db).create_company(
        docs.manager, CompanyCreate(name="合成二号企业")
    )
    assert other["id"] != company_id
    with pytest.raises(AccountingError) as denied:
        service.list_channels(docs.editor, other["id"])
    assert denied.value.status == 404
    with pytest.raises(AccountingError) as denied:
        service.overview(docs.creator, other["id"])
    assert denied.value.status == 404

    manager_view = service.list_channels(docs.manager, other["id"])
    assert manager_view["can_manage"] is True
    assert [item["channel"] for item in manager_view["channels"]] == [
        "tax_invoice_list",
        "tplus_opening",
        "chuguan_contract",
        "chuguan_receivable",
        "chuguan_receipt",
        "chuguan_settlement",
        "chuguan_payment",
        "bank_statement",
        "bank_receipt",
        "weaver_oa_paid",
        "weaver_oa_approval",
    ]


def test_http_connector_routes(tmp_path):
    app = create_app(
        tmp_path / "connectors-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        reviewer = _http_auth(client, "reviewer")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        company_id = books[0]["company_id"]

        adapters = client.get("/api/connectors/adapters", headers=accountant)
        assert adapters.status_code == 200
        assert adapters.json()["connectivity"] == "template_registration_only"
        assert [item["channel"] for item in adapters.json()["adapters"]] == [
            "tax_invoice_list",
            "tplus_opening",
            "chuguan_contract",
            "chuguan_receivable",
            "chuguan_receipt",
            "chuguan_settlement",
            "chuguan_payment",
            "bank_statement",
            "bank_receipt",
            "weaver_oa_paid",
            "weaver_oa_approval",
        ]

        channels = client.get(
            "/api/connectors/channels",
            params={"company_id": company_id},
            headers=accountant,
        )
        assert channels.status_code == 200, channels.text
        assert len(channels.json()["channels"]) == 11

        before = client.get(
            "/api/connectors/overview",
            params={"company_id": company_id},
            headers=reviewer,
        )
        assert before.status_code == 200, before.text
        before_rows = before.json()["rows"]["total"]

        content = "\n".join(
            [
                INVOICE_HEADER,
                "310001,INV201,2026-10-21,合成销方,合成购方,88.00,11.44,99.44,正常",
            ]
        )
        created = client.post(
            "/api/connectors/imports",
            headers=accountant,
            json={
                "company_id": company_id,
                "channel": "tax_invoice_list",
                "filename": "http.csv",
                "content": content,
                "idempotency_key": "http-import-001",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["state"] == "completed"
        assert body["accepted_rows"] == 1
        fetched = client.get(
            f"/api/connectors/imports/{body['id']}", headers=reviewer
        )
        assert fetched.status_code == 200
        assert fetched.json()["id"] == body["id"]

        overview = client.get(
            "/api/connectors/overview",
            params={"company_id": company_id},
            headers=reviewer,
        )
        assert overview.status_code == 200
        assert overview.json()["rows"]["total"] == before_rows + 1
        assert overview.json()["rows"]["accepted"] >= 1

        bad_filter = client.get(
            "/api/connectors/imports",
            params={"company_id": company_id, "state": "unknown"},
            headers=accountant,
        )
        assert bad_filter.status_code == 422

        template = client.post(
            "/api/connectors/templates",
            headers=accountant,
            json={
                "company_id": company_id,
                "channel": "tplus_opening",
                "name": "HTTP 期初模板",
                "mapping": {
                    "account_code": "科目编码",
                    "account_name": "科目名称",
                    "direction": "方向",
                    "opening_balance": "期初余额",
                    "period": "会计期间",
                },
            },
        )
        assert template.status_code == 201, template.text
        assert template.json()["created_by_name"]

        audit = client.get(
            "/api/connectors/audit",
            params={"company_id": company_id},
            headers=reviewer,
        )
        assert audit.status_code == 200
        assert audit.json()["total"] >= 3
