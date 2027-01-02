"""Cross-company agreement on management expense originals, separate from elimination."""

import json

from ..accounting.domain import AccountingError
from ..fsc.imports import FscImportService, _digest
from ..fsc.privacy import assert_no_patient_privacy
from ..fsc.sheet_close import sheet_is_open
from ..fsc.sheet_vouchers import _file
from .intercompany import allocate


def _source(svc, conn, actor, period, source, eid):
    svc._check_period(period)
    svc._require_pair_access(conn, actor, {source})
    rec = conn.execute(
        "SELECT * FROM fsc_import_envelopes WHERE id=? AND period=? AND firm_id=? AND company_id=? "
        "AND source_object='management' AND source_system='industry_original' AND status='confirmed'",
        (eid, period, actor.firm_id, source),
    ).fetchone()
    if (
        not rec
        or not rec["confirmed_by"]
        or rec["confirmed_by"] == rec["created_by"]
        or not _file(conn, rec)
    ):
        raise AccountingError("请选择本单位本月已独立确认并留存原件的费用表", 409)
    book = svc.access.book(conn, actor, rec["book_id"], "review")
    if book["period"] != period or book["company_id"] != source:
        raise AccountingError("费用表与账套不符", 409)
    _, _, meta = FscImportService.verified_rows(rec)
    if meta.get("voucher_blocker"):
        raise AccountingError("原表存在未核实差异，请先复核费用方向和金额", 409)
    return rec, book


def _plan(rec, weights, previous):
    trial = allocate(rec["total_cents"], weights)
    if not any(item["company_id"] != rec["company_id"] for item in trial["items"]) or any(
        item["amount_cents"] <= 0 for item in trial["items"]
    ):
        raise AccountingError("请包含其他单位，各单位分摊额至少为一分", 422)
    return trial, _digest(
        [
            "expense.v1",
            rec["firm_id"],
            rec["company_id"],
            rec["period"],
            rec["id"],
            rec["fingerprint"],
            trial["items"],
            previous,
        ]
    )


def _read(svc, conn, actor, period, source, eid):
    rec, book = _source(svc, conn, actor, period, source, eid)
    opened = sheet_is_open(conn, book)
    result = dict(
        envelope_id=eid,
        source_company_id=source,
        period=period,
        book=book["name"],
        total_cents=rec["total_cents"],
        rows=rec["row_count"],
        version=rec["source_version"],
        reference=rec["fingerprint"][:12],
        state="ready",
        fingerprint="",
        items=[],
        unconfirmed_cents=rec["total_cents"],
        can_send=opened,
        history=[],
    )
    sent = {}
    answers = {}
    for e in conn.execute(
        "SELECT event,actor_id,at,detail_json FROM fsc_import_envelope_events "
        "WHERE envelope_id=? AND event IN ('expense.sent','expense.answer')",
        (eid,),
    ):
        data = e["detail_json"]
        data = data if isinstance(data, dict) else json.loads(data)
        key = (
            data["previous"]
            if e["event"] == "expense.sent"
            else (data["fingerprint"], data["target"])
        )
        bucket = sent if e["event"] == "expense.sent" else answers
        if key in bucket:
            raise AccountingError("分摊确认记录重复，请核查", 409)
        bucket[key] = (data, e["actor_id"], e["at"])
    # Follow explicit versions, never timestamps (two replies may share a second).
    while sent:
        previous = result["fingerprint"]
        if previous not in sent or previous and result["state"] != "disputed":
            raise AccountingError("分摊版本不连续", 409)
        plan, maker, stamp = sent.pop(previous)
        trial, fp = _plan(rec, plan["weights"], previous)
        if fp != plan["fingerprint"]:
            raise AccountingError("分摊依据已变化", 409)
        svc._require_pair_access(conn, actor, {item["company_id"] for item in trial["items"]})
        disputed = False
        outstanding = 0
        for item in trial["items"]:
            target = item["company_id"]
            response = answers.pop((fp, target), None)
            item.update(decision="retained" if target == source else "pending", can_answer=False)
            if response:
                answer, reviewer, at = response
                if reviewer in (maker, rec["created_by"]) or target == source:
                    raise AccountingError("分摊确认岗位冲突", 409)
                item.update(
                    note=answer["note"],
                    at=at,
                    own=actor.user_id == reviewer,
                    decision="agreed" if answer["agree"] else "disputed",
                )
                disputed |= not answer["agree"]
            if item["decision"] in ("pending", "disputed"):
                outstanding += item["amount_cents"]
        for item in trial["items"]:
            item["can_answer"] = (
                opened
                and not disputed
                and item["decision"] == "pending"
                and actor.user_id not in (maker, rec["created_by"])
            )
        if previous:
            result["history"].append({k: result[k] for k in ("fingerprint", "sent_at", "items")})
        result.update(
            fingerprint=fp,
            items=trial["items"],
            sent_at=stamp,
            state="disputed" if disputed else "pending" if outstanding else "agreed",
            unconfirmed_cents=outstanding,
            can_send=opened and disputed,
        )
    if answers:
        raise AccountingError("无法核实分摊来源", 409)
    return result, rec


def sheets(svc, actor, period, source):
    svc._check_period(period)
    with svc.db.transaction(actor=actor) as conn:
        svc._require_pair_access(conn, actor, {source})
        ids = conn.execute(
            "SELECT id FROM fsc_import_envelopes WHERE firm_id=? AND period=? AND company_id=? "
            "AND source_system='industry_original' AND source_object='management' AND status='confirmed' "
            "ORDER BY created_at DESC,id",
            (actor.firm_id, period, source),
        ).fetchall()
        return [_read(svc, conn, actor, period, source, r["id"])[0] for r in ids]


def send(svc, actor, period, source, eid, weights, total, previous):
    with svc.db.transaction(
        write=True, actor=actor, company_id=source, write_scope="company"
    ) as conn:
        page, rec = _read(svc, conn, actor, period, source, eid)
        if type(total) is not int or total != rec["total_cents"]:
            raise AccountingError("分摊金额与原表不一致，请重新试算", 409)
        trial, fp = _plan(rec, weights, previous)
        svc._require_pair_access(conn, actor, {item["company_id"] for item in trial["items"]})
        if page["fingerprint"] == fp:
            return page
        if not page["can_send"] or previous != page["fingerprint"]:
            raise AccountingError("分摊状态已变化或已锁期，请刷新核对", 409)
        FscImportService(svc.db)._event(
            conn,
            eid,
            "expense.sent",
            actor,
            dict(previous=previous, weights=weights, fingerprint=fp),
        )
        return _read(svc, conn, actor, period, source, eid)[0]


def answer(svc, actor, period, source, eid, target, fp, agree, note):
    note = note.strip()
    if type(agree) is not bool or not 3 <= len(note) <= 150:
        raise AccountingError("请填写核对依据或差异原因（3至150字）", 422)
    assert_no_patient_privacy({"note": note}, subject="分摊确认")
    with svc.db.transaction(
        write=True, actor=actor, company_id=source, write_scope="company"
    ) as conn:
        page, _ = _read(svc, conn, actor, period, source, eid)
        row = next((i for i in page["items"] if i["company_id"] == target), None)
        if not row or fp != page["fingerprint"] or source == target:
            raise AccountingError("不能确认该版本或单位，请刷新核对", 409)
        if not row["can_answer"]:
            if (
                row.get("own")
                and row["decision"] == ("agreed" if agree else "disputed")
                and row["note"] == note
            ):
                return page
            raise AccountingError("请由另一位有双方权限的人员确认当前待办", 403)
        FscImportService(svc.db)._event(
            conn,
            eid,
            "expense.answer",
            actor,
            dict(target=target, fingerprint=fp, agree=agree, note=note),
        )
        return _read(svc, conn, actor, period, source, eid)[0]
