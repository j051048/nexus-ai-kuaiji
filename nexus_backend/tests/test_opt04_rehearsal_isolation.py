"""OPT04 演练与正式账套隔离：服务端可信环境、账套用途、来源谱系与只读盘点。

覆盖：
- 账套用途仅由服务端创建时记录；客户端伪造字段、请求头、未知用途均不能绕过。
- 正式账套与用途未知（回退为正式）的账套拒绝合成工资写入；演练账套可完整运行并标识。
- 旧申请直调审批/过账、批量与 worker、导出、报表、归档、交付均受来源谱系约束。
- 历史已入账记录只读盘点并保留人工纠错路径，不自动改写历史。
"""

import pytest
from pydantic import ValidationError

from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, BookMemberGrant, ExportRequest
from app.accounting.purpose import (
    book_is_rehearsal,
    book_purpose,
    normalized_purpose,
    require_book_creation_purpose,
)
from app.accounting.review_policy_models import ManualReviewApproval, ManualReviewPost
from app.accounting.seed import LOCAL_ACTOR
from app.archive.models import ArchiveCreate
from app.delivery.monthly_models import MonthlyPackageCreate
from app.main import create_app
from app.posting.manual_review import ManualReviewService
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.payroll.models import (
    EmployeeCreate,
    ItemCreate,
    PaymentRegister,
    PayrollVoucherAccounts,
    PolicyConfirm,
    PolicyCreate,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)
from app.payroll.service import PayrollService
from app.reports.models import ReportCommand
from c01_bank_fixture import reviewed_export_draft
from test_business import business  # noqa: F401
from test_h1_payroll import (
    PAYROLL_ACCOUNTS,
    PERIOD,
    PERIOD_END,
    _employee_fields,
    _firm_identity,
    _http_client,
    _item_list,
    _mark_rehearsal,
    _payroll_bound_book,
    _policy_fields,
    _run_fields,
)


def _switch_purpose(db, book_id, purpose):
    with db.transaction() as conn:
        conn.execute("UPDATE books SET purpose=? WHERE id=?", (purpose, book_id))


def _snapshot(db):
    with db.transaction() as conn:
        vouchers = [
            dict(row)
            for row in conn.execute(
                "SELECT id,voucher_no,voucher_date,description,status,review_request_id "
                "FROM vouchers ORDER BY voucher_no,id"
            ).fetchall()
        ]
        lines = conn.execute("SELECT COUNT(*) FROM voucher_lines").fetchone()[0]
        requests = [
            dict(row)
            for row in conn.execute(
                "SELECT id,status,version,command_key FROM manual_review_requests ORDER BY id"
            ).fetchall()
        ]
    return {"vouchers": vouchers, "line_count": lines, "requests": requests}


def test_purpose_contract_rejects_synthetic_payroll_in_formal_and_unknown_books(
    business, monkeypatch
):
    case = business
    service = PayrollService(case.db)
    company_id = case.company["id"]

    # 未知用途被严格字面值校验拒绝；读取时未知值一律回退为正式。
    with pytest.raises(ValidationError):
        BookCreate(name="未知用途账套", period=PERIOD, company_id=company_id, purpose="production")
    assert normalized_purpose("rehearsal") == "rehearsal"
    assert normalized_purpose(" rehearsal ") == "rehearsal"
    assert normalized_purpose("unknown") == "formal"
    assert normalized_purpose(None) == "formal"
    assert book_purpose({"purpose": "unknown"}) == "formal"
    assert book_is_rehearsal({"purpose": "unknown"}) is False
    assert book_is_rehearsal({"purpose": "rehearsal"}) is True

    formal = case.ledger.create_book(
        case.manager, BookCreate(name="正式隔离测试账套", period=PERIOD, company_id=company_id)
    )
    assert formal["purpose"] == "formal"
    rehearsal = case.ledger.create_book(
        case.manager,
        BookCreate(
            name="演练隔离测试账套", period=PERIOD, company_id=company_id, purpose="rehearsal"
        ),
    )
    assert rehearsal["purpose"] == "rehearsal"
    detail = case.ledger.get_book(case.manager, rehearsal["id"])
    assert detail["book"]["purpose"] == "rehearsal"
    listing = case.ledger.workbench(case.manager, limit=100)
    purposes = {item["id"]: item["purpose"] for item in listing["books"]}
    assert purposes[rehearsal["id"]] == "rehearsal"
    assert purposes[formal["id"]] == "formal"
    assert purposes[case.book["id"]] == "formal"

    # 正式账套与未显式标注用途的账套都拒绝合成工资写入。
    for book_id in (case.book["id"], formal["id"]):
        with pytest.raises(AccountingError) as error:
            service.create_policy(case.manager, PolicyCreate(book_id=book_id, **_policy_fields()))
        assert error.value.status == 409
        assert "未标识为演练账套" in error.value.detail
        with pytest.raises(AccountingError) as error:
            service.create_employee(
                case.manager,
                EmployeeCreate(book_id=book_id, **_employee_fields("E1", "张合诚")),
            )
        assert error.value.status == 409
        assert "未标识为演练账套" in error.value.detail

    # 客户端伪造用途/数据性质/演练标记均被严格模型拒绝。
    with pytest.raises(ValidationError):
        PolicyCreate(book_id=formal["id"], purpose="rehearsal", **_policy_fields())
    with pytest.raises(ValidationError):
        EmployeeCreate(
            book_id=formal["id"],
            **{**_employee_fields("E1", "张合诚"), "data_basis": "real"},
        )
    with pytest.raises(ValidationError):
        EmployeeCreate(
            book_id=formal["id"],
            **_employee_fields("E1", "张合诚"),
            is_rehearsal=True,
        )

    # 演练账套允许登记合成工资数据；服务端可信环境为生产时一律拒绝。
    created = service.create_policy(
        case.manager, PolicyCreate(book_id=rehearsal["id"], **_policy_fields())
    )
    assert created["scope"]["purpose"] == "rehearsal"
    assert created["scope"]["is_rehearsal"] is True
    assert created["scope"]["rehearsal_allowed"] is True
    with monkeypatch.context() as patch:
        patch.setenv("ACCOUNTING_ENV", "production")
        patch.delenv("APP_ENV", raising=False)
        patch.delenv("ENV", raising=False)
        patch.delenv("ENVIRONMENT", raising=False)
        with pytest.raises(AccountingError) as error:
            service.create_employee(
                case.manager,
                EmployeeCreate(book_id=rehearsal["id"], **_employee_fields("E1", "张合诚")),
            )
        assert error.value.status == 409
        assert "生产环境禁止" in error.value.detail
        with pytest.raises(AccountingError) as error:
            case.ledger.create_book(
                case.manager,
                BookCreate(
                    name="生产环境演练账套",
                    period=PERIOD,
                    company_id=company_id,
                    purpose="rehearsal",
                ),
            )
        assert error.value.status == 409
        assert "生产环境不允许创建演练账套" in error.value.detail
        with pytest.raises(AccountingError) as error:
            require_book_creation_purpose("rehearsal")
        assert error.value.status == 409


def test_rehearsal_chain_marked_then_formal_history_read_only_and_gated(tmp_path):
    app = create_app(tmp_path / "opt04-rehearsal.db", seed=True, queue_worker_enabled=False)
    with _http_client(app):
        setup = _payroll_bound_book(app)
        book = setup["book"]
        book_id = book["id"]
        company_id = book["company_id"]
        app.state.posting.bind_opening(
            LOCAL_ACTOR,
            OpeningBind(
                book_id=book_id,
                package_version_id=setup["version_id"],
                reason="OPT04 绑定期初",
            ),
        )
        reviewer_identity, _ = _firm_identity(app, "reviewer", "opt04-reviewer")
        app.state.directory.grant_book_member(
            LOCAL_ACTOR, book_id, reviewer_identity.user_id, BookMemberGrant(role="reviewer")
        )
        reviewer = Actor(reviewer_identity.user_id, LOCAL_ACTOR.firm_id)
        manager = LOCAL_ACTOR
        payroll = app.state.payroll
        reviews = ManualReviewService(app.state.service.db)
        posting = PostingService(app.state.service.db)
        accounts = PayrollVoucherAccounts(**PAYROLL_ACCOUNTS)

        created = payroll.create_policy(manager, PolicyCreate(book_id=book_id, **_policy_fields()))
        assert created["scope"]["purpose"] == "rehearsal"
        payroll.confirm_policy(
            reviewer,
            created["policy"]["id"],
            PolicyConfirm(
                book_id=book_id,
                expected_version=1,
                confirmed=True,
                reason="独立复核合成政策",
            ),
        )
        for fields in _item_list():
            payroll.create_item(manager, ItemCreate(book_id=book_id, **fields))
        employees = [
            payroll.create_employee(
                manager, EmployeeCreate(book_id=book_id, **_employee_fields(code, name))
            )["employee"]
            for code, name in (("E1", "张合诚"), ("E2", "李合成"), ("E3", "王测试"))
        ]

        def reviewed_run(reason):
            generated = payroll.generate_run(
                manager, RunGenerate(**_run_fields(book_id, employees))
            )
            run = generated["run"]
            reviewed = payroll.review_run(
                reviewer,
                run["id"],
                RunReview(
                    book_id=book_id,
                    expected_version=run["version_no"],
                    confirmed=True,
                    reason=reason,
                ),
            )
            return reviewed["run"], reviewed

        def accrual_request(run, reason):
            link = payroll.create_voucher_link(
                manager,
                run["id"],
                VoucherLinkCreate(
                    book_id=book_id,
                    run_id=run["id"],
                    run_version=run["version_no"],
                    run_fingerprint=run["fingerprint"],
                    voucher_kind="accrual",
                    accounts=accounts,
                    reason=reason,
                ),
            )
            assert link["posted"] is False
            return link["request"]

        # 演练账套完整运行：批次逐分计算 → 复核 → 凭证申请 → 独立复核 → 过账。
        run1, _ = reviewed_run("独立复核合成批次一")
        assert run1["status"] == "reviewed" and run1["net_pay_cents"] == 3_386_495
        request1 = accrual_request(run1, "合成工资计提凭证申请一")
        assert request1["content"]["command_key"].startswith("payroll:")
        approved1 = reviews.approve(
            reviewer,
            request1["id"],
            ManualReviewApproval(
                expected_version=request1["version"],
                expected_policy_version=request1["policy_version"],
                reason="独立复核合成工资计提凭证一",
            ),
        )
        posted1 = reviews.post(
            manager,
            request1["id"],
            ManualReviewPost(
                expected_version=approved1["request"]["version"],
                command_key=request1["content"]["command_key"],
            ),
        )
        assert posted1["voucher"]["review_request_id"] == request1["id"]

        # 发放登记与第二个批次（批准后待过账），以及第三个批次（仍待复核）。
        payment = payroll.register_payment(
            manager,
            PaymentRegister(
                book_id=book_id,
                run_id=run1["id"],
                run_version=run1["version_no"],
                run_fingerprint=run1["fingerprint"],
                amount_cents=run1["net_pay_cents"],
                paid_on=PERIOD_END,
                external_ref="SYN-OPT04-202610-001",
                confirmed=True,
            ),
        )
        assert payment["payment"]["amount_cents"] == 3_386_495
        run2, _ = reviewed_run("复核合成批次二")
        request2 = accrual_request(run2, "合成工资计提凭证申请二")
        approved2 = reviews.approve(
            reviewer,
            request2["id"],
            ManualReviewApproval(
                expected_version=request2["version"],
                expected_policy_version=request2["policy_version"],
                reason="独立复核合成工资计提凭证二",
            ),
        )
        run3, _ = reviewed_run("复核合成批次三")
        request3 = accrual_request(run3, "合成工资计提凭证申请三")
        assert request3["status"] == "pending"

        # 演练账套的报表、导出前置、归档、交付与批量计划均标识并阻断正式链路。
        report = app.state.reports.create(manager, book_id, PERIOD)["report"]
        assert report["mode"] == "trial"
        assert report["rehearsal"] is True and report["book_purpose"] == "rehearsal"
        assert any("演练账套" in item for item in report["trial_reasons"])
        with pytest.raises(AccountingError) as error:
            app.state.reports.publish(
                manager,
                report["id"],
                ReportCommand(expected_version=report["version"], reason="尝试发布演练报表"),
            )
        assert error.value.status == 409
        assert "试算报表不能发布" in error.value.detail

        archive_ready = app.state.archive.readiness(manager, book_id)
        archive_codes = {item["code"] for item in archive_ready["blockers"]}
        assert "rehearsal_book" in archive_codes
        assert archive_ready["can_archive"] is False
        assert archive_ready["rehearsal"] is True
        with pytest.raises(AccountingError) as error:
            app.state.archive.create(
                manager,
                book_id,
                ArchiveCreate(idempotency_key="opt04-archive-rehearsal", reason="尝试归档演练账套"),
            )
        assert error.value.status == 409
        assert "不可建立凭证归档" in error.value.detail

        package_ready = app.state.monthly_packages.readiness(manager, book_id)
        package_codes = {item["code"] for item in package_ready["blockers"]}
        assert "rehearsal_book" in package_codes
        assert package_ready["rehearsal"] is True
        with pytest.raises(AccountingError) as error:
            app.state.monthly_packages.create(
                manager,
                book_id,
                MonthlyPackageCreate(
                    idempotency_key="opt04-package-rehearsal",
                    report_id=report["id"],
                    expected_report_version=report["version"],
                    reason="尝试生成演练交付包",
                ),
            )
        assert error.value.status == 409
        assert "不可生成月度交付包" in error.value.detail

        plan = app.state.batch_operations.preview_review_export(manager, [company_id], PERIOD)
        entry = next(item for item in plan["companies"] if item["company_id"] == company_id)
        assert entry["blocked"] == "rehearsal_book"
        package_plan = app.state.batch_operations.preview_package_drafts(
            manager, [company_id], PERIOD
        )
        package_entry = next(
            item for item in package_plan["companies"] if item["company_id"] == company_id
        )
        assert package_entry["blocked"] == "rehearsal_book"
        # 批量 worker 实际执行被阻断项：返回 skipped 且不产生任何导出或交付包文件。
        export_batch = app.state.batch_operations.create_review_export(
            manager, [company_id], PERIOD, plan["manifest"], "opt04-batch-rehearsal-export"
        )
        assert export_batch["total"] == 1
        worker_item = app.state.batch_operations.claim(
            "opt04-worker"
        ) or app.state.batch_operations.claim("opt04-worker")
        assert worker_item["kind"] == "review_export"
        worker_result = app.state.batch_operations.execute(worker_item)
        assert worker_result == {"status": "skipped", "message": "rehearsal_book"}
        app.state.batch_operations.finish(worker_item, "skipped", result=worker_result)
        package_batch = app.state.batch_operations.create_package_drafts(
            manager, [company_id], PERIOD, package_plan["manifest"], "opt04-batch-rehearsal-package"
        )
        assert package_batch["total"] == 1
        worker_item = app.state.batch_operations.claim(
            "opt04-worker"
        ) or app.state.batch_operations.claim("opt04-worker")
        assert worker_item["kind"] == "package_draft"
        worker_result = app.state.batch_operations.execute(worker_item)
        assert worker_result == {"status": "skipped", "message": "rehearsal_book"}
        app.state.batch_operations.finish(worker_item, "skipped", result=worker_result)
        with app.state.service.db.transaction() as conn:
            assert conn.execute("SELECT COUNT(*) FROM exports").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM monthly_delivery_packages").fetchone()[0] == 0

        # 模拟历史遗留：账套原本未标演练（迁移后回退 formal），此前已有合成工资申请与已入账凭证。
        _switch_purpose(app.state.service.db, book_id, "formal")
        before = _snapshot(app.state.service.db)

        # 旧待审申请直调审批被拒，状态保持 pending。
        with pytest.raises(AccountingError) as error:
            reviews.approve(
                reviewer,
                request3["id"],
                ManualReviewApproval(
                    expected_version=request3["version"],
                    expected_policy_version=request3["policy_version"],
                    reason="尝试复核旧合成工资申请",
                ),
            )
        assert error.value.status == 409
        assert "仅可只读盘点" in error.value.detail
        with pytest.raises(AccountingError) as error:
            reviews.post(
                manager,
                request3["id"],
                ManualReviewPost(
                    expected_version=request3["version"],
                    command_key=request3["content"]["command_key"],
                ),
            )
        assert error.value.status == 409

        # 旧已批准申请直调过账被拒；伪造普通命令编号仍因复核请求谱系被拒。
        with pytest.raises(AccountingError) as error:
            reviews.post(
                manager,
                request2["id"],
                ManualReviewPost(
                    expected_version=approved2["request"]["version"],
                    command_key=request2["content"]["command_key"],
                ),
            )
        assert error.value.status == 409
        assert "禁止过账" in error.value.detail
        with pytest.raises(AccountingError) as error:
            posting.post_manual(
                manager,
                ManualVoucher(**request2["content"], review_request_id=request2["id"]),
            )
        assert error.value.status == 409
        forged = dict(request2["content"])
        forged["command_key"] = "manual:forged-opt04-0001"
        with pytest.raises(AccountingError) as error:
            posting.post_manual(
                manager,
                ManualVoucher(**forged, review_request_id=request2["id"]),
            )
        assert error.value.status == 409

        # 新造 payroll: 命名的申请在正式账套被拒；历史请求无法被借道改为普通手工凭证。
        with pytest.raises(AccountingError) as error:
            reviews.prepare(
                manager,
                ManualVoucher(
                    book_id=book_id,
                    command_key="payroll:forged-opt04-0001",
                    voucher_date=PERIOD_END,
                    voucher_type="记",
                    description="伪造演练工资命令",
                    lines=[
                        ManualLine(
                            account_id=setup["accounts"]["6602"]["id"],
                            account_version=1,
                            debit="1.00",
                        ),
                        ManualLine(
                            account_id=setup["accounts"]["2211.01"]["id"],
                            account_version=1,
                            credit="1.00",
                        ),
                    ],
                    reason="正式账套伪造 payroll 命令应拒",
                ),
            )
        assert error.value.status == 409
        assert "未标识为演练账套" in error.value.detail

        # 历史记录只读盘点：不修改、不删除，并给出人工纠错路径。
        inventory = payroll.inventory(manager, book_id)
        assert inventory["scope"]["purpose"] == "formal"
        assert inventory["inventory"]["purpose"] == "formal"
        assert inventory["inventory"]["is_rehearsal"] is False
        assert inventory["inventory"]["read_only"] is True
        assert inventory["inventory"]["has_payroll_lineage"] is True
        assert inventory["inventory"]["counts"]["runs"] == 3
        assert inventory["inventory"]["counts"]["voucher_links"] == 3
        assert inventory["inventory"]["counts"]["policies"] == 1
        assert [item["id"] for item in inventory["inventory"]["vouchers"]] == [
            posted1["voucher"]["id"]
        ]
        request_states = {item["id"]: item for item in inventory["inventory"]["requests"]}
        assert request_states[request1["id"]]["posted"] is True
        assert request_states[request2["id"]]["status"] == "approved"
        assert request_states[request3["id"]]["status"] == "pending"
        assert "不自动修改" in inventory["inventory"]["correction_path"]
        assert "手工凭证" in inventory["inventory"]["correction_path"]
        assert isinstance(inventory["inventory"]["other_synthetic_markers"], list)
        assert _snapshot(app.state.service.db) == before

        # 历史账套的报表、导出、归档、交付与批量任务全部按谱系阻断，只读不改历史。
        historical_report = app.state.reports.create(manager, book_id, PERIOD)["report"]
        assert historical_report["mode"] == "trial"
        assert historical_report["book_purpose"] == "formal"
        assert any("合成工资" in item for item in historical_report["trial_reasons"])
        with pytest.raises(AccountingError) as error:
            app.state.reports.review(
                reviewer,
                historical_report["id"],
                ReportCommand(
                    expected_version=historical_report["version"], reason="尝试复核历史报表"
                ),
            )
        assert error.value.status == 409
        assert "试算报表不能进入复核" in error.value.detail or "不能进入复核" in error.value.detail

        with pytest.raises(AccountingError) as error:
            app.state.service.export(
                manager,
                book_id,
                ExportRequest(
                    draft_ids=["draft-opt04-placeholder"],
                    idempotency_key="opt04-export-formal-lineage",
                ),
            )
        assert error.value.status == 409
        assert "不可导出为正式账簿" in error.value.detail

        archive_ready = app.state.archive.readiness(manager, book_id)
        archive_codes = {item["code"] for item in archive_ready["blockers"]}
        assert "synthetic_payroll_lineage" in archive_codes
        assert archive_ready["can_archive"] is False
        with pytest.raises(AccountingError) as error:
            app.state.archive.create(
                manager,
                book_id,
                ArchiveCreate(idempotency_key="opt04-archive-formal", reason="尝试归档历史账套"),
            )
        assert error.value.status == 409
        assert "不可建立凭证归档" in error.value.detail

        package_ready = app.state.monthly_packages.readiness(manager, book_id)
        package_codes = {item["code"] for item in package_ready["blockers"]}
        assert "synthetic_payroll_lineage" in package_codes
        assert package_ready["synthetic_lineage"] is True
        with pytest.raises(AccountingError) as error:
            app.state.monthly_packages.create(
                manager,
                book_id,
                MonthlyPackageCreate(
                    idempotency_key="opt04-package-formal",
                    report_id=historical_report["id"],
                    expected_report_version=historical_report["version"],
                    reason="尝试生成历史账套交付包",
                ),
            )
        assert error.value.status == 409
        assert "不可生成月度交付包" in error.value.detail

        plan = app.state.batch_operations.preview_review_export(manager, [company_id], PERIOD)
        entry = next(item for item in plan["companies"] if item["company_id"] == company_id)
        assert entry["blocked"] == "synthetic_payroll_lineage"
        package_plan = app.state.batch_operations.preview_package_drafts(
            manager, [company_id], PERIOD
        )
        package_entry = next(
            item for item in package_plan["companies"] if item["company_id"] == company_id
        )
        assert package_entry["blocked"] == "synthetic_payroll_lineage"
        export_batch = app.state.batch_operations.create_review_export(
            manager, [company_id], PERIOD, plan["manifest"], "opt04-batch-formal-export"
        )
        assert export_batch["total"] == 1
        worker_item = app.state.batch_operations.claim(
            "opt04-worker"
        ) or app.state.batch_operations.claim("opt04-worker")
        assert worker_item["kind"] == "review_export"
        worker_result = app.state.batch_operations.execute(worker_item)
        assert worker_result == {"status": "skipped", "message": "synthetic_payroll_lineage"}
        app.state.batch_operations.finish(worker_item, "skipped", result=worker_result)
        package_batch = app.state.batch_operations.create_package_drafts(
            manager, [company_id], PERIOD, package_plan["manifest"], "opt04-batch-formal-package"
        )
        assert package_batch["total"] == 1
        worker_item = app.state.batch_operations.claim(
            "opt04-worker"
        ) or app.state.batch_operations.claim("opt04-worker")
        assert worker_item["kind"] == "package_draft"
        worker_result = app.state.batch_operations.execute(worker_item)
        assert worker_result == {"status": "skipped", "message": "synthetic_payroll_lineage"}
        app.state.batch_operations.finish(worker_item, "skipped", result=worker_result)
        with app.state.service.db.transaction() as conn:
            assert conn.execute("SELECT COUNT(*) FROM exports").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM monthly_delivery_packages").fetchone()[0] == 0

        # 人工纠错路径可用：普通手工凭证（非 payroll 谱系）经独立复核后过账，不自动改历史。
        correction = reviews.prepare(
            manager,
            ManualVoucher(
                book_id=book_id,
                command_key="manual:opt04-correction-0001",
                voucher_date=PERIOD_END,
                voucher_type="记",
                description="人工调整历史合成工资记录",
                lines=[
                    ManualLine(
                        account_id=setup["accounts"]["6602"]["id"],
                        account_version=1,
                        debit="1.00",
                    ),
                    ManualLine(
                        account_id=setup["accounts"]["2211.01"]["id"],
                        account_version=1,
                        credit="1.00",
                    ),
                ],
                reason="通过手工凭证调整纠错，不修改历史",
            ),
        )["request"]
        correction_approved = reviews.approve(
            reviewer,
            correction["id"],
            ManualReviewApproval(
                expected_version=correction["version"],
                expected_policy_version=correction["policy_version"],
                reason="独立复核人工纠错凭证",
            ),
        )
        correction_posted = reviews.post(
            manager,
            correction["id"],
            ManualReviewPost(
                expected_version=correction_approved["request"]["version"],
                command_key=correction["content"]["command_key"],
            ),
        )
        assert correction_posted["voucher"]["review_request_id"] == correction["id"]
        after = _snapshot(app.state.service.db)
        assert len(after["vouchers"]) == len(before["vouchers"]) + 1
        assert after["vouchers"][: len(before["vouchers"])] == before["vouchers"]
        assert {item["id"] for item in after["requests"]} >= {
            item["id"] for item in before["requests"]
        }
        # 原合成工资凭证保持原样，未被改写或删除。
        unchanged = next(
            item for item in after["vouchers"] if item["id"] == posted1["voucher"]["id"]
        )
        assert unchanged == next(
            item for item in before["vouchers"] if item["id"] == posted1["voucher"]["id"]
        )


def test_forged_client_markers_rejected_over_http(tmp_path):
    app = create_app(tmp_path / "opt04-http.db", seed=True, queue_worker_enabled=False)
    with _http_client(app) as client:
        headers = {"Authorization": "Bearer " + client.get("/api/session").json()["token"]}
        with app.state.service.db.transaction() as conn:
            book = conn.execute(
                "SELECT id, company_id FROM books ORDER BY rowid LIMIT 1"
            ).fetchone()
        book_id = book["id"]
        assert app.state.service.get_book(LOCAL_ACTOR, book_id)["book"]["purpose"] == "formal"

        # 伪造请求头不能替代服务端账套用途：正式账套仍拒绝合成员工写入。
        forged_headers = {
            **headers,
            "X-Book-Purpose": "rehearsal",
            "X-Rehearsal": "true",
            "X-Accounting-Environment": "local",
        }
        forged_body = client.post(
            "/api/payroll/employees",
            headers=forged_headers,
            json={"book_id": book_id, **_employee_fields("E1", "张合诚"), "purpose": "rehearsal"},
        )
        assert forged_body.status_code == 422
        denied = client.post(
            "/api/payroll/employees",
            headers=forged_headers,
            json={"book_id": book_id, **_employee_fields("E1", "张合诚")},
        )
        assert denied.status_code == 409
        assert "未标识为演练账套" in denied.text
        with app.state.service.db.transaction() as conn:
            current = conn.execute("SELECT purpose FROM books WHERE id=?", (book_id,)).fetchone()
        assert current["purpose"] == "formal"

        # 建账：默认正式，未知用途 422；cosmetic 额外标记 422；创建后无修改用途接口。
        base = {"name": "HTTP 隔离测试账套", "period": PERIOD, "company_id": book["company_id"]}
        unknown = client.post("/api/books", headers=headers, json={**base, "purpose": "trial"})
        assert unknown.status_code == 422
        extra = client.post(
            "/api/books", headers=headers, json={**base, "is_rehearsal": True, "purpose": "formal"}
        )
        assert extra.status_code == 422
        created = client.post("/api/books", headers=headers, json={**base, "purpose": "rehearsal"})
        assert created.status_code == 201, created.text
        created_body = created.json()
        assert created_body["purpose"] == "rehearsal"
        fetched = client.get(f"/api/books/{created_body['id']}", headers=headers)
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["book"]["purpose"] == "rehearsal"
        for method in ("patch", "put"):
            response = getattr(client, method)(
                f"/api/books/{created_body['id']}",
                headers=headers,
                json={"purpose": "formal"},
            )
            assert response.status_code in (404, 405)
        assert (
            app.state.service.get_book(LOCAL_ACTOR, created_body["id"])["book"]["purpose"]
            == "rehearsal"
        )

        # 构造“旧申请”：先在演练账套备好 payroll: 来源的待审/已审申请，再模拟历史账套回退为正式。
        setup = _payroll_bound_book(app)
        assert setup["book"]["id"] == book_id
        accounts = setup["accounts"]
        app.state.posting.bind_opening(
            LOCAL_ACTOR,
            OpeningBind(
                book_id=book_id,
                package_version_id=setup["version_id"],
                reason="OPT04 HTTP 绑定期初",
            ),
        )
        reviewer_identity, _ = _firm_identity(app, "reviewer", "opt04-http-reviewer")
        app.state.directory.grant_book_member(
            LOCAL_ACTOR, book_id, reviewer_identity.user_id, BookMemberGrant(role="reviewer")
        )
        reviewer = Actor(reviewer_identity.user_id, LOCAL_ACTOR.firm_id)
        reviews = ManualReviewService(app.state.service.db)

        def old_request(command_key):
            return reviews.prepare(
                LOCAL_ACTOR,
                ManualVoucher(
                    book_id=book_id,
                    command_key=command_key,
                    voucher_date=PERIOD_END,
                    voucher_type="记",
                    description="历史合成工资遗留申请",
                    lines=[
                        ManualLine(
                            account_id=accounts["6602"]["id"],
                            account_version=1,
                            debit="1.00",
                        ),
                        ManualLine(
                            account_id=accounts["2211.01"]["id"],
                            account_version=1,
                            credit="1.00",
                        ),
                    ],
                    reason="模拟历史遗留合成工资申请",
                ),
            )["request"]

        old_pending = old_request("payroll:http-old-0001")
        old_approved = old_request("payroll:http-old-0002")
        approved = reviews.approve(
            reviewer,
            old_approved["id"],
            ManualReviewApproval(
                expected_version=old_approved["version"],
                expected_policy_version=old_approved["policy_version"],
                reason="演练账套内先完成复核",
            ),
        )["request"]
        _switch_purpose(app.state.service.db, book_id, "formal")
        before_http = _snapshot(app.state.service.db)

        # 正式账套中通过 HTTP 直调旧申请审批/过账：即使伪造演练请求头也被服务端谱系拒绝。
        approve_response = client.post(
            f"/api/posting/manual-requests/{old_pending['id']}/approve",
            headers=forged_headers,
            json={
                "expected_version": old_pending["version"],
                "expected_policy_version": old_pending["policy_version"],
                "reason": "尝试审批旧合成工资申请",
            },
        )
        assert approve_response.status_code == 409, approve_response.text
        assert "仅可只读盘点" in approve_response.text
        post_response = client.post(
            f"/api/posting/manual-requests/{old_approved['id']}/post",
            headers=forged_headers,
            json={
                "expected_version": approved["version"],
                "command_key": approved["content"]["command_key"],
            },
        )
        assert post_response.status_code == 409, post_response.text
        assert "禁止过账" in post_response.text

        # 正式账套新造 payroll: 命令的申请即使伪造演练头仍被拒。
        forged_prepare = client.post(
            "/api/posting/manual-requests",
            headers=forged_headers,
            json={
                "book_id": book_id,
                "command_key": "payroll:http-forged-0001",
                "voucher_date": PERIOD_END,
                "voucher_type": "记",
                "description": "HTTP 伪造演练工资申请",
                "lines": [
                    {
                        "account_id": accounts["6602"]["id"],
                        "account_version": 1,
                        "debit": "1.00",
                    },
                    {
                        "account_id": accounts["2211.01"]["id"],
                        "account_version": 1,
                        "credit": "1.00",
                    },
                ],
                "reason": "正式账套伪造 payroll 命令应拒",
            },
        )
        assert forged_prepare.status_code == 409, forged_prepare.text
        assert "未标识为演练账套" in forged_prepare.text
        after_http = _snapshot(app.state.service.db)
        assert after_http == before_http


def test_rehearsal_export_is_marked_and_keeps_formal_export_clean(business):
    case = business
    _mark_rehearsal(case.db, case.book["id"])
    from test_posting_service import admin

    case.reviewer = admin(case)
    draft = reviewed_export_draft(case)
    exported = case.ledger.export(
        case.manager,
        case.book["id"],
        ExportRequest(draft_ids=[draft["id"]], idempotency_key="opt04-rehearsal-export-0001"),
    )
    assert exported["rehearsal"] is True
    assert exported["purpose"] == "rehearsal"
    assert exported["filename"].startswith("rehearsal-vouchers-")
    assert "数据性质" in exported["csv"]
    assert "演练数据（不可作为正式账务）" in exported["csv"]
    listed = case.ledger.list_exports(case.manager, case.book["id"])
    assert listed["rehearsal"] is True
    assert listed["purpose"] == "rehearsal"
    assert listed["synthetic_lineage"] is False
    assert all(item["rehearsal"] is True for item in listed["exports"])
    detail = case.ledger.get_export(case.manager, case.book["id"], exported["id"])
    assert detail["rehearsal"] is True
    assert detail["purpose"] == "rehearsal"
    assert detail["read_only"] is False
