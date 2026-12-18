"""Evidence for controlled off-platform handovers. Never signs on behalf of a customer."""

import base64
import json
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt

from ..accounting.audit import write_download_audit
from ..accounting.domain import AccountingError
from ..accounting.purpose import require_formal_output_allowed
from ..accounting.service import now
from ..documents.month_end import reviewer_active
from ..service_plans.attachments import validate_material_original
from .monthly_models import Identifier, Reason
from .monthly_package import check_release, digest


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: Identifier
    report_version: StrictInt = Field(ge=1)
    expected_revision: StrictInt = Field(ge=0)
    stage: Literal["archive", "unknown", "handover", "receipt", "verify"]
    note: Reason
    source: Identifier | None = None
    recipient: Identifier | None = None
    reference: Identifier | None = None
    requires_receipt: StrictBool = True
    event_time: AwareDatetime | None = None
    external_number: Identifier | None = None
    original: str = Field(default="", max_length=4_000_000)
    filename: str = Field(default="", max_length=150)


NEXT = {
    None: {"archive"},
    "archive": {"unknown", "handover"},
    "unknown": {"handover"},
    "handover": {"receipt"},
    "receipt": {"verify"},
    "verify": set(),
}


def _event(row):
    return {
        **{k: row[k] for k in ("id", "actor_id", "revision", "stage", "created_at")},
        **json.loads(row["payload_json"]),
    }


def _evidence(step, events):
    if not all((step.event_time, step.external_number, step.filename, step.original)):
        raise AccountingError("请提供外部流水号、时间和原件", 422)
    if step.event_time > datetime.now(timezone.utc):
        raise AccountingError("交接或回执时间不能晚于当前时间", 422)
    try:
        raw = base64.b64decode(step.original, validate=True)
    except ValueError:
        raise AccountingError("原件无法读取", 422) from None
    name, _ = validate_material_original(step.filename, "", raw)
    checksum = digest(raw)
    if step.stage == "receipt":
        if step.event_time < datetime.fromisoformat(events[-1]["event_time"]):
            raise AccountingError("回执不能早于交接", 409)
        if events[-1]["sha256"] == checksum:
            raise AccountingError("不得以交接凭据替代接收方回执", 409)
    return dict(
        event_time=step.event_time.isoformat(),
        external_number=step.external_number,
        filename=name,
        sha256=checksum,
    )


class Handoff:
    def __init__(self, monthly):
        self.monthly = monthly
        self.db = monthly.db

    def _actor(self, conn, actor, b):
        access = self.monthly.access
        book = access.book(conn, actor, b)
        reviewer = book["permissions"]["review"]
        archivist = book["permissions"]["export"] and (
            not access.archive_managed(conn, b)
            or "archive_manager" in access.duty_roles(conn, actor, b)
        )
        if not reviewer and not archivist:
            raise AccountingError("仅复核人员或有权导出的档案员可查阅交接记录", 403)
        return book, reviewer, archivist

    def _state(self, conn, actor, b):
        book, reviewer, archivist = self._actor(conn, actor, b)
        report = conn.execute(
            "SELECT id,version FROM report_runs WHERE book_id=? AND period=? AND status='published' ORDER BY created_at DESC,id LIMIT 1",
            (b, book["period"]),
        ).fetchone()
        events = []
        if report:
            events = [
                _event(row)
                for row in conn.execute(
                    "SELECT id,actor_id,stage,revision,created_at,payload_json FROM monthly_external_transfers WHERE book_id=? AND report_id=? ORDER BY revision",
                    (b, report["id"]),
                ).fetchall()
            ]
        last = events[-1] if events else {}
        stage = last.get("stage")
        complete = stage == "verify" or (
            stage == "handover" and not last["authorization"]["requires_receipt"]
        )
        available = NEXT[stage] if report and not complete else set()
        if reviewer and not events:
            available = {"archive"} if report else set()
        actions = [
            k
            for k in sorted(available)
            if (reviewer if k in {"archive", "verify"} else archivist)
            and (
                not events
                or (k == "verify" and last["actor_id"] != actor.user_id)
                or (k != "verify" and events[0]["actor_id"] != actor.user_id)
            )
        ]
        state = dict(
            stage=stage,
            report_id=report["id"] if report else None,
            report_version=report["version"] if report else None,
            revision=last.get("revision", 0),
            complete=complete,
            actions=actions,
            history=[{k: v for k, v in event.items() if k != "tplus_basis"} for event in events],
        )
        return book, events, state

    def status(self, actor, b):
        with self.db.transaction(actor=actor) as conn:
            return self._state(conn, actor, b)[2]

    def apply(self, actor, b, step):
        company = self.monthly._company(actor, b)
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book, events, state = self._state(conn, actor, b)
            require_formal_output_allowed(conn, book, action="登记外部资料交接")
            if (
                step.expected_revision != state["revision"]
                or step.report_id != state["report_id"]
                or step.report_version != state["report_version"]
                or book["company_id"] != company
            ):
                raise AccountingError("交接进度或报表已变化，请刷新后核对", 409)
            if step.stage not in state["actions"]:
                raise AccountingError("当前状态或岗位不能办理，请核对授权与独立复核要求", 403)
            if step.stage not in {"handover", "receipt"} and step.original:
                raise AccountingError("当前步骤不接收原件", 422)
            report = self.monthly.reports._current_in_transaction(conn, actor, step.report_id)
            if step.stage == "archive":
                if not all((step.source, step.recipient, step.reference)):
                    raise AccountingError("请填写交接渠道、接收单位和业务编号", 422)
                inspect = self.monthly._inspect(conn, actor, book)
                blockers = [
                    x["message"]
                    for x in inspect["blockers"]
                    if x["code"] not in {"contact_missing", "contact_ineligible"}
                ]
                if blockers:
                    raise AccountingError("；".join(blockers), 409)
                auth = dict(
                    source=step.source,
                    recipient=step.recipient,
                    reference=step.reference,
                    requires_receipt=step.requires_receipt,
                    report_hash=report["content_hash"],
                )
                basis = inspect["tplus_basis"]
            else:
                auth = events[0]["authorization"]
                basis = events[0]["tplus_basis"]
                if report["content_hash"] != auth["report_hash"] or not reviewer_active(
                    conn, book, events[0]["actor_id"]
                ):
                    raise AccountingError("原授权已失效，请由财务主管重新核对", 409)
                check_release(
                    conn,
                    book,
                    dict(tplus_basis=basis, package_id=events[0]["id"], report_id=step.report_id),
                    self.db.is_postgres,
                )
            detail = dict(authorization=auth, tplus_basis=basis, note=step.note)
            if step.stage in {"handover", "receipt"}:
                detail.update(_evidence(step, events))
            if step.stage == "verify":
                self._original(conn, b, events[-1]["id"])
            conn.execute(
                "INSERT INTO monthly_external_transfers(id,firm_id,company_id,book_id,report_id,report_version,revision,stage,actor_id,created_at,payload_json,original_b64) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    actor.firm_id,
                    company,
                    b,
                    step.report_id,
                    step.report_version,
                    step.expected_revision + 1,
                    step.stage,
                    actor.user_id,
                    now(),
                    json.dumps(detail, ensure_ascii=False),
                    step.original,
                ),
            )
            return self._state(conn, actor, b)[2]

    @staticmethod
    def _original(conn, b, event_id):
        row = conn.execute(
            "SELECT payload_json,original_b64 FROM monthly_external_transfers WHERE book_id=? AND id=? AND stage IN ('receipt','handover')",
            (b, event_id),
        ).fetchone()
        if not row:
            raise AccountingError("未找到本账套交接原件", 404)
        raw = base64.b64decode(row["original_b64"], validate=True)
        data = json.loads(row["payload_json"])
        if digest(raw) != data["sha256"]:
            raise AccountingError("原件已变化，不能核验", 409)
        return raw, data["filename"]

    def download(self, actor, b, event_id):
        from ..reports.xlsx import render_report_xlsx

        company = self.monthly._company(actor, b)
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book, events, state = self._state(conn, actor, b)
            require_formal_output_allowed(conn, book, action="下载已授权报表")
            if (
                state["stage"] != "archive"
                or events[0]["id"] != event_id
                or "handover" not in state["actions"]
                or not reviewer_active(conn, book, events[0]["actor_id"])
            ):
                raise AccountingError("无有效授权，或本次交接已办理，请先核对记录", 409)
            report = self.monthly.reports._current_in_transaction(conn, actor, state["report_id"])
            if report["content_hash"] != events[0]["authorization"]["report_hash"]:
                raise AccountingError("报表版本已变化，请重新核对", 409)
            check_release(
                conn,
                book,
                dict(
                    tplus_basis=events[0]["tplus_basis"],
                    package_id=event_id,
                    report_id=state["report_id"],
                ),
                self.db.is_postgres,
            )
            name = conn.execute("SELECT name FROM companies WHERE id=?", (company,)).fetchone()[0]
            data = render_report_xlsx(
                json.loads(report["content_json"]),
                company_name=name,
                period=book["period"],
                report_version=state["report_version"],
                published_at=report["published_at"] or "",
            )
            write_download_audit(
                conn,
                actor,
                action="external_transfer.report",
                object_id=event_id,
                company_id=company,
                book_id=b,
                details={"sha256": digest(data)},
            )
            return data

    def original(self, actor, b, event_id):
        company = self.monthly._company(actor, b)
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            self._actor(conn, actor, b)
            original = self._original(conn, b, event_id)
            write_download_audit(
                conn,
                actor,
                action="external_transfer.original",
                object_id=event_id,
                company_id=company,
                book_id=b,
            )
            return original
