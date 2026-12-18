"""Driver settlement checklist. Only existing ledger and payment services can move money."""

import json
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from pydantic import Field, StrictStr, StrictBool
from ..accounting.domain import AccountingError
from ..accounting.models import InputModel, money_to_cents
from ..accounting.service import now
from ..exception_pool.service import ExceptionPoolService
from ..tax.fees import TaxFeeService

KINDS = {
    "swap": "换车",
    "renew": "续签",
    "termination": "合同终止",
    "departure": "离职",
    "regular": "常规结算",
}
LABELS = {
    "new": "待提交资料",
    "review": "待财务复核",
    "leader": "待领导审批",
    "returned": "退车队补件",
    "pending_signature": "待本人补签",
    "recheck": "待复检签字",
    "ready": "待交车队",
    "handed": "待车队回执",
    "received": "车队已回执",
    "cancelled": "已作废",
}


class FleetAction(InputModel):
    action: Literal[
        "request", "return", "review", "authorize", "sign", "recheck", "handoff", "receive"
    ]
    expected_revision: int = Field(strict=True, ge=0)
    expected_version: int = Field(strict=True, ge=1)
    note: StrictStr = Field(min_length=3, max_length=300)
    kind: Literal["swap", "renew", "termination", "departure", "regular"] = "regular"
    effective: date | None = None
    due: date | None = None
    evidence: StrictStr = Field(default="", max_length=100)
    signer: StrictStr = Field(default="", max_length=120)
    waiver: StrictStr = Field(default="0.00", max_length=18)
    deposit: StrictStr = Field(default="0.00", max_length=18)
    offset: StrictStr = Field(default="0.00", max_length=18)
    deposit_ref: StrictStr = Field(default="", max_length=80)
    policy_ref: StrictStr = Field(default="", max_length=100)
    replacement: StrictStr = Field(default="", max_length=100)
    allow_deferred: StrictBool = False
    receipt: StrictStr = Field(default="", max_length=100)


def require(ok, message, status=409):
    if not ok:
        raise AccountingError(message, status)


def basis(conn, book, snapshot):
    fees = snapshot["fee_items"]
    require(fees and not snapshot["subledger_items"], "驾驶员规费与其他往来请分单办理")
    identities = set()
    latest = ""
    for fee in fees:
        row = conn.execute(
            "SELECT r.*,t.vehicle_id,t.source_row_number,s.rows_json FROM fee_receivable_items r "
            "JOIN tax_fee_batches b ON b.id=r.batch_id AND b.book_id=r.book_id "
            "JOIN tax_fee_batch_rows t ON t.id=r.batch_row_id AND t.batch_id=b.id "
            "JOIN tax_source_files s ON s.id=t.source_file_id AND s.book_id=r.book_id "
            "WHERE r.id=? AND r.book_id=? AND b.status='reviewed' AND s.status='active'",
            (fee["receivable_id"], book["id"]),
        ).fetchone()
        require(
            row
            and row["driver_id"] == fee["driver_id"]
            and row["period"] == fee["period"]
            and row["batch_id"] == fee["batch_id"]
            and row["amount_cents"] == fee["original_cents"]
            and row["status"] != "settled"
            and TaxFeeService._net_collected(conn, row["id"]) == fee["paid_cents"],
            "驾驶员欠费来源或余额已变化，请重新核对",
        )
        src = next(
            (
                r
                for r in json.loads(row["rows_json"])
                if r.get("row_number") == row["source_row_number"]
            ),
            None,
        )
        day = str((src or {}).get("date") or "")
        require(day and day <= snapshot["as_of_date"], "请核对规费原件日期和结算截止日")
        latest = max(latest, day)
        matches = conn.execute(
            "SELECT DISTINCT contract_external_id FROM transport_assignments "
            "WHERE firm_id=? AND company_id=? AND driver_id=? AND vehicle_id=? AND valid_from<=? "
            "AND (valid_to IS NULL OR valid_to>=?)",
            (book["firm_id"], book["company_id"], row["driver_id"], row["vehicle_id"], day, day),
        ).fetchall()
        require(len(matches) == 1 and matches[0][0], "作业日无唯一合同，请先核对车辆排班")
        identities.add((row["driver_id"], row["vehicle_id"], matches[0][0]))
    require(len(identities) == 1, "不同驾驶员、车辆或合同请分别办理")
    return (*identities.pop(), latest)


def check_new(conn, book, snapshot, contract):
    _, _, ref, _ = basis(conn, book, snapshot)
    require(not contract or ref == contract.strip(), "合同与作业日排班不一致")
    keys = {r["receivable_id"] for r in snapshot["fee_items"]}
    for old in conn.execute(
        "SELECT p.fee_receivable_ids_json FROM arrears_settlement_profiles p "
        "JOIN accounting_documents d ON d.id=p.document_id WHERE p.book_id=? AND d.status<>'cancelled'",
        (book["id"],),
    ).fetchall():
        require(
            not keys.intersection(json.loads(old[0])),
            "该应收已有关联欠费单，请打开原单，不能重复结算",
        )


def last(conn, book_id, doc_id):
    rows = conn.execute(
        "SELECT details_json FROM ledger_audit_events WHERE entity_type='arrears_profile' AND book_id=? AND entity_id=? AND action='fleet_step'",
        (book_id, doc_id),
    ).fetchall()
    return max(
        (json.loads(r[0]) for r in rows),
        key=lambda r: r["revision"],
        default={"revision": 0, "state": "new"},
    )


def stamp(s):
    return {
        **s,
        "label": LABELS[s["state"]],
        "overdue": bool(
            s.get("due")
            and s["state"] not in ("received", "cancelled")
            and s["due"] < datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        ),
    }


def list_states(conn, book_id, items):
    if not items:
        return
    ids = [i["document_id"] for i in items]
    events = conn.execute(
        "SELECT entity_id,details_json FROM ledger_audit_events WHERE book_id=? AND entity_type='arrears_profile' AND action='fleet_step' AND entity_id IN ("
        + ",".join("?" for _ in ids)
        + ")",
        (book_id, *ids),
    ).fetchall()
    latest = {}
    for e in events:
        data = json.loads(e[1])
        if data["revision"] > latest.get(e[0], {}).get("revision", 0):
            latest[e[0]] = data
    for i in items:
        if s := latest.get(i["document_id"]):
            x = stamp(s)
            i["followup"] = {k: x[k] for k in ("label", "overdue", "due", "state")}


def actions(s, book, user, creator):
    p = book["permissions"]
    if not p["edit"]:
        return []
    maker = user == creator
    reviewer = p["review"] and not maker and user != s.get("leader")
    leader = p["manage"] and not maker and user != s.get("reviewer")
    return {
        "new": ["request"] if maker else [],
        "review": ["review", "return"] if reviewer else [],
        "leader": ["authorize", "return"] if leader else [],
        "returned": ["request"] if maker else [],
        "pending_signature": ["sign"] if maker else (["return"] if reviewer else []),
        "recheck": ["recheck", "return"] if reviewer else [],
        "ready": ["handoff"] if maker else (["return"] if reviewer else []),
        "handed": ["receive"] if maker else [],
        "received": [],
    }[s["state"]]


def view(conn, book, actor, doc):
    s = last(conn, book["id"], doc["id"])
    return {
        **stamp(s),
        "actions": actions(s, book, actor.user_id, doc["created_by"])
        if doc["status"] == "draft"
        else [],
    }


def evidence(conn, doc):
    return {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT id,sha256 FROM accounting_document_attachments a WHERE document_id=? AND NOT EXISTS (SELECT 1 FROM document_attachment_withdrawals w WHERE w.attachment_id=a.id)",
            (doc,),
        ).fetchall()
    }


def rule_for_signing(conn, book):
    from ..fsc.caliber import FscCaliberService

    rule = FscCaliberService.active_for_period(
        conn, book["company_id"], "arrears_settlement", book["period"]
    )

    def items(field):
        value = rule[field]
        return value if isinstance(value, list) else json.loads(value)

    require(
        rule
        and rule["firm_id"] == book["firm_id"]
        and "deferred_signature" in items("pending_allowed_json")
        and "deferred_signature" not in items("pending_forbidden_json"),
        "本期欠费结算口径未授权延期补签，请先取得本人签字原件或请负责人核对口径",
    )
    return {"id": rule["id"], "version": rule["version"], "fingerprint": rule["fingerprint"]}


def check_replacement(conn, book, origin, kind, effective, target):
    driver, vehicle, contract, _ = origin
    if kind in ("swap", "renew"):
        require(target, "请填写接续车辆或新合同编号")
        rows = conn.execute(
            "SELECT a.vehicle_id,a.contract_external_id,v.external_id FROM transport_assignments a JOIN transport_subjects v ON v.id=a.vehicle_id AND v.company_id=a.company_id "
            "WHERE a.firm_id=? AND a.company_id=? AND a.driver_id=? AND a.valid_from<=? AND (a.valid_to IS NULL OR a.valid_to>=?) AND v.active=TRUE",
            (book["firm_id"], book["company_id"], driver, effective, effective),
        ).fetchall()
        require(
            len(rows) == 1
            and (
                (rows[0][0] != vehicle and rows[0][2] == target)
                if kind == "swap"
                else (target != contract and rows[0][1] == target and rows[0][0] == vehicle)
            ),
            "请先核对生效日唯一有效的接续排班与新车或续签合同",
        )


def plan(conn, book, doc, profile, snapshot, origin, p, files, previous):
    _, _, contract, latest = origin
    require(
        p.effective
        and p.effective.isoformat()[:7] == doc["period"]
        and p.effective.isoformat() >= latest
        and p.effective.isoformat() <= profile["as_of_date"],
        "生效日须在当期作业日至结算截止日内",
    )
    require(p.due and p.due >= p.effective, "请指定有效的办理期限")
    require(p.evidence in files, "请关联业务原件")
    require(files[p.evidence] not in previous.get("prior_files", []), "退补后请上传新的补件原件")
    if p.signer:
        require(p.signer.strip() == doc["counterparty"].strip(), "签字人须为本单驾驶员")
    target = p.replacement.strip() if p.kind in ("swap", "renew") else ""
    check_replacement(conn, book, origin, p.kind, p.effective.isoformat(), target)
    try:
        waiver, deposit, offset = [money_to_cents(v) for v in (p.waiver, p.deposit, p.offset)]
    except (ValueError, ArithmeticError):
        raise AccountingError("调整金额无效") from None
    balance = snapshot["fee_total_cents"]
    require(
        min(waiver, deposit, offset) >= 0 and waiver + offset <= balance and offset <= deposit,
        "减免、抵扣不能超过应收余额或可用保证金",
    )
    ref = p.deposit_ref.strip()
    if deposit:
        require(ref, "请填写保证金原始凭据编号")
        latest_by_doc = {}
        for row in conn.execute(
            "SELECT e.entity_id,e.details_json FROM ledger_audit_events e "
            "JOIN accounting_documents d ON d.id=e.entity_id AND d.book_id=e.book_id "
            "WHERE e.firm_id=? AND e.company_id=? AND e.action='fleet_step' AND e.entity_id<>? AND d.status<>'cancelled'",
            (book["firm_id"], book["company_id"], doc["id"]),
        ).fetchall():
            item = json.loads(row[1])
            if item["revision"] > latest_by_doc.get(row[0], {}).get("revision", 0):
                latest_by_doc[row[0]] = item
        require(
            all(item.get("deposit_ref") != ref for item in latest_by_doc.values()),
            "同一保证金凭据已被其他结算单引用",
        )
    else:
        ref = ""
    require(
        p.policy_ref.strip() or (p.signer and not (waiver or deposit)),
        "暂缺本人签字或涉及减免及保证金时须填写授权依据",
    )
    return dict(
        rule=None if p.signer.strip() else rule_for_signing(conn, book),
        kind=p.kind,
        kind_name=KINDS[p.kind],
        contract=contract,
        vehicle=snapshot["fee_items"][0]["vehicle_name"],
        replacement=target,
        effective=p.effective.isoformat(),
        due=p.due.isoformat(),
        evidence=p.evidence,
        proof=files[p.evidence],
        signer=p.signer.strip(),
        policy_ref=p.policy_ref.strip(),
        deposit_ref=ref,
        waiver=waiver,
        deposit=deposit,
        offset=offset,
        gross=sum(f["original_cents"] for f in snapshot["fee_items"]),
        paid=sum(f["paid_cents"] for f in snapshot["fee_items"]),
        due_amount=balance - waiver - offset,
        refund=deposit - offset,
        owner=doc["created_by"],
        issue=previous.get("issue"),
        request_note=p.note,
    )


def sync_issue(pool, conn, actor, doc, s, at):
    if not s.get("issue") and s["state"] in ("returned", "pending_signature"):
        key = "fleet:" + doc["id"]
        eid = uuid4().hex
        conn.execute(
            "INSERT INTO document_exception_records (id,firm_id,company_id,book_id,document_id,category,reason,registered_by,registered_at) VALUES (?,?,?,?,?,'approval_missing',?,?,?)",
            (
                eid,
                actor.firm_id,
                doc["company_id"],
                doc["book_id"],
                doc["id"],
                s["note"],
                actor.user_id,
                at,
            ),
        )
        s["issue"] = pool._collect_source(
            conn,
            actor,
            actor.firm_id,
            doc["company_id"],
            dict(
                book_id=doc["book_id"],
                dedup_key=key,
                source_type="document",
                source_id=eid,
                source_ref=doc["document_no"],
                category="approval_missing",
                priority="high",
                severity="blocking",
                detail=s["note"],
                title="车队退补 " + doc["document_no"],
                occurred_at=at,
            ),
            at,
            dict(items_created=0, sources_added=0),
        )
    if not s.get("issue"):
        return
    item = pool._require_item(conn, s["issue"], for_update=True)
    closed = s["state"] in ("received", "cancelled")
    note = LABELS[s["state"]] + " · " + s["note"]
    conn.execute(
        "UPDATE exception_pool_items SET title=?,due_at=?,assignee_id=?,updated_by=?,updated_at=?,version=version+1 WHERE id=?",
        (
            doc["document_no"] + " · " + LABELS[s["state"]],
            s["due"] + "T23:59:59+08:00",
            s["owner"],
            actor.user_id,
            at,
            item["id"],
        ),
    )
    if closed:
        conn.execute(
            "UPDATE exception_pool_items SET status='resolved',resolved_at=?,resolved_by=?,resolution_note=?,resolution_code='fixed' WHERE id=?",
            (at, actor.user_id, note, item["id"]),
        )
    pool._append_event(
        conn,
        item,
        "resolved" if closed else "commented",
        actor,
        at,
        note=note,
        from_status=item["status"],
        to_status="resolved" if closed else item["status"],
        payload={"fleet_revision": s["revision"]},
    )


def check_change(conn, doc, actor, *, upload=False):
    if doc["document_type"] != "arrears_settlement":
        return
    s = last(conn, doc["book_id"], doc["id"])
    if not s["revision"]:
        return
    require(
        actor.user_id == doc["created_by"]
        and (
            s["state"] == "returned"
            or (upload and s["state"] == "pending_signature" and doc["version"] == s["doc_version"])
        ),
        "结算依据已冻结，请先退回经办人补件",
    )


def cancel(conn, db, actor, book, doc, reason, at):
    from .arrears import ArrearsService

    s = last(conn, book["id"], doc["id"])
    if not s["revision"]:
        return
    require(
        s["state"] not in ("handed", "received"), "清单已经交接，须先核查车队回执，不可直接作废"
    )
    require(
        actor.user_id == doc["created_by"] and book["permissions"]["edit"], "请交原经办人作废", 403
    )
    s.update(
        state="cancelled",
        step="cancel",
        note=reason,
        revision=s["revision"] + 1,
        doc_version=doc["version"],
    )
    sync_issue(ExceptionPoolService(db), conn, actor, doc, s, at)
    ArrearsService._audit(conn, book, doc["id"], "fleet_step", actor, s, at)


def apply(service, actor, book_id, doc_id, p):
    docs = service.documents
    company = docs._scope(actor, book_id, "edit")
    with service.db.transaction(
        write=True, actor=actor, company_id=company, write_scope="company"
    ) as conn:
        book = docs.access.book(conn, actor, book_id, "edit")
        doc = docs._require_document(conn, book, doc_id, for_update=True)
        docs._require_version(doc, p.expected_version)
        docs._require_open_period(conn, book_id, doc["period"])
        require(
            doc["document_type"] == "arrears_settlement" and doc["status"] == "draft",
            "仅可办理欠费草稿",
        )
        profile = service._profile(conn, doc_id)
        snapshot = json.loads(profile["aging_snapshot_json"])
        s = last(conn, book_id, doc_id)
        uid = actor.user_id
        require(s["revision"] == p.expected_revision, "办理版本已变化，请刷新")
        require(
            p.action in actions(s, book, uid, doc["created_by"]),
            "当前岗位或状态不能办理，请刷新",
            403,
        )
        require(len(p.note.strip()) >= 3, "请填写办理说明")
        files = evidence(conn, doc_id)
        if p.action == "return":
            s.update(state="returned", prior_files=list(files.values()))
        else:
            origin = basis(conn, book, snapshot)
            require(
                doc["counterparty"].strip() == profile["customer_name"].strip()
                and doc["total_amount_cents"] == snapshot["fee_total_cents"],
                "驾驶员或欠费余额不符，请回源更正",
            )
            if p.action == "request":
                s = plan(conn, book, doc, profile, snapshot, origin, p, files, s)
                s.update(state="review")
            else:
                require(origin[2] == s["contract"], "合同版本已变化，请退回重新核对")
                check_replacement(conn, book, origin, s["kind"], s["effective"], s["replacement"])
                if s.get("rule"):
                    require(
                        rule_for_signing(conn, book) == s["rule"], "补签口径版本已变化，请退补重审"
                    )
                require(files.get(s["evidence"]) == s["proof"], "业务原件已失效，请退补")
                if p.action == "sign":
                    require(p.signer.strip() == doc["counterparty"].strip(), "签字人须为本单驾驶员")
                    require(
                        p.evidence in files and files[p.evidence] not in s["prior_files"],
                        "请上传新的本人签字原件",
                    )
                    require(
                        doc["version"] == s["doc_version"] + 1,
                        "补签期间原单已发生其他变化，请退补重审",
                    )
                    s.update(
                        state="recheck",
                        signer=p.signer.strip(),
                        signed_id=p.evidence,
                        signature=files[p.evidence],
                    )
                else:
                    require(doc["version"] == s["doc_version"], "原单已变化，请退补重审")
                    if p.action == "review":
                        s.update(
                            state="leader"
                            if not s["signer"]
                            or s["waiver"]
                            or s["deposit"]
                            or s["kind"] != "regular"
                            else "ready",
                            reviewer=uid,
                        )
                    elif p.action == "authorize":
                        require(
                            s["signer"] or (p.allow_deferred and s["policy_ref"]),
                            "未明确授权延期补签，不能批准",
                        )
                        s.update(
                            state="ready" if s["signer"] else "pending_signature",
                            leader=uid,
                            allow_deferred=p.allow_deferred,
                            prior_files=list(files.values()),
                        )
                    elif p.action == "recheck":
                        require(files.get(s["signed_id"]) == s["signature"], "签字附件已失效")
                        s.update(state="ready", rechecked_by=uid)
                    elif p.action == "handoff":
                        require(
                            s["signer"]
                            and (
                                not s.get("signed_id")
                                or files.get(s["signed_id"]) == s["signature"]
                            ),
                            "须核实签字",
                        )
                        s.update(state="handed", handoff_id="FD-" + uuid4().hex[:16])
                    elif p.action == "receive":
                        require(len(p.receipt.strip()) >= 3, "请填写车队回执编号")
                        s.update(state="received", receipt=p.receipt.strip())
        at = now()
        s.update(
            revision=p.expected_revision + 1,
            doc_version=doc["version"],
            step=p.action,
            note=p.note.strip(),
        )
        sync_issue(ExceptionPoolService(service.db), conn, actor, doc, s, at)
        require(
            len(json.dumps(s, ensure_ascii=False)) <= 8000, "本单原件或说明过多，请核对材料后再办理"
        )
        service._audit(conn, book, doc_id, "fleet_step", actor, s, at)
        return stamp(s)
