"""Manager-owned collection defaults and a safe path into the versioned FSC rules."""

import json
from typing import Literal
from hashlib import sha256

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr
from ..connectors.service import ConnectorService
from ..connectors.adapters import get_adapter
from ..connectors.models import CHANNELS, CHANNEL_POSITIONS, TemplateCreate
from ..fsc.caliber import CaliberRuleWrite, FscCaliberService, PRESET_SUBJECT
from .admin_service import _audit_reason
from .directory import DirectoryService
from .domain import AccountingError
from .service import now
from .queries import inactive_source_sql

SOURCES = {
    "business": (
        "出租车业务系统",
        "daily",
        "B",
        (
            "chuguan_contract",
            "chuguan_receivable",
            "chuguan_receipt",
            "chuguan_settlement",
            "chuguan_payment",
        ),
    ),
    "oa": ("泛微 OA", "monthly", "D", ("weaver_oa_paid", "weaver_oa_approval")),
    "bank": ("银行网银", "daily", "D", ("bank_statement", "bank_receipt")),
    "invoice": ("税务数字账户", "monthly", "C", ("tax_invoice_list",)),
    "workbook": ("计提摊销底稿", "monthly", "B", ("workbook",)),
}


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=5, max_length=200)


class SourceChange(Change):
    mode: Literal["file", "interface", "mixed"]
    frequency: Literal["daily", "monthly"]
    position: Literal["B", "C", "D"]
    template: str
    expected_version: int = Field(strict=True, ge=0)
    expected_template_version: int = Field(strict=True, ge=0)
    mapping: dict[StrictStr, StrictStr] = Field(default_factory=dict, max_length=30)
    options: dict[StrictStr, StrictStr | StrictBool] = Field(default_factory=dict, max_length=2)


def _scope(service, conn, actor, cid):
    service.access.require_manager(conn, actor)
    company = service.require_admin_company(conn, actor, cid)
    if company["status"] != "active":
        raise AccountingError("请先恢复单位服务", 409)
    service.access.company(conn, actor, cid, manage=True)
    return company


def _template(channel, row):
    if channel == "workbook":
        return dict(
            channel=channel,
            operator="B",
            label="计提摊销标准底稿",
            version=0,
            mapping={},
            options={},
            fields=[],
        )
    adapter = get_adapter(channel)
    return dict(
        channel=channel,
        label=CHANNELS[channel],
        operator=CHANNEL_POSITIONS[channel],
        version=row["version"] if row else 0,
        mapping=json.loads(row["mapping_json"]) if row else adapter.default_mapping,
        options=json.loads(row["options_json"]) if row else adapter.default_options,
        fields=[
            dict(key=k, label=label, required=k in adapter.required)
            for k, label in adapter.fields.items()
        ],
    )


def intake_advice(conn, actor, cid, mode):
    """Show discrepancies without changing the unit policy or implying live connectivity."""
    settings = conn.execute(
        "SELECT source,mode FROM admin_source_settings WHERE firm_id=? AND company_id=? ORDER BY source",
        (actor.firm_id, cid),
    ).fetchall()
    mismatch = [
        SOURCES[r["source"]][0]
        for r in settings
        if mode == "internal"
        or (mode == "interface" and r["mode"] != "interface")
        or (mode == "file" and r["mode"] != "file")
    ]
    notes = []
    if mismatch:
        notes.append("请核对单位接入方式与" + "、".join(mismatch) + "的来源设置。")
    if mode in ("interface", "mixed") or any(r["mode"] != "file" for r in settings):
        notes.append("接口需求仅登记，未连接外部系统，请按文件导入核对。")
    return "".join(notes)


def _entries(conn, actor, cid):
    scope = actor.firm_id, cid
    saved = {
        row["source"]: dict(row)
        for row in conn.execute(
            "SELECT source,mode,frequency,position,template,version FROM admin_source_settings WHERE firm_id=? AND company_id=?",
            scope,
        ).fetchall()
    }
    templates = ConnectorService.latest_templates(conn, actor, cid)
    for source, (name, freq, pos, channels) in SOURCES.items():
        current = saved.get(
            source,
            dict(
                source=source,
                mode="file",
                frequency=freq,
                position=pos,
                template=channels[0],
                version=0,
            ),
        )
        yield dict(
            **current, label=name, templates=[_template(ch, templates.get(ch)) for ch in channels]
        )


def sources(service, actor, cid):
    with service.db.transaction(actor=actor) as conn:
        _scope(service, conn, actor, cid)
        return {"company_id": cid, "items": list(_entries(conn, actor, cid))}


def update_source(service, actor, cid, source, cmd):
    with service.db.transaction(
        actor=actor, write=True, company_id=cid, write_scope="company"
    ) as conn:
        company = _scope(service, conn, actor, cid)
        if source not in SOURCES or cmd.template not in SOURCES[source][3]:
            raise AccountingError("资料来源与模板不匹配", 422)
        if source == "workbook" and (
            cmd.mode != "file" or cmd.frequency != "monthly" or cmd.mapping or cmd.options
        ):
            raise AccountingError("计提摊销仅支持每月按标准底稿导入", 422)
        before = next(i for i in _entries(conn, actor, cid) if i["source"] == source)
        templates = before.pop("templates")
        template = next(i for i in templates if i["channel"] == cmd.template)
        before.pop("label")
        if (
            cmd.expected_version != before["version"]
            or template["version"] != cmd.expected_template_version
        ):
            raise AccountingError("来源或模板版本已更新，请刷新后核对", 409)
        after = dict(
            source=source,
            mode=cmd.mode,
            frequency=cmd.frequency,
            position=cmd.position,
            template=cmd.template,
            version=cmd.expected_version,
        )
        changed = cmd.mapping != template["mapping"] or cmd.options != template["options"]
        if not changed and before == after and cmd.expected_version:
            raise AccountingError("设置没有变化", 409)
        if changed:
            if not cmd.mapping or any(
                not key or len(value) > 60 or any(ord(c) < 32 for c in value)
                for key, value in cmd.mapping.items()
            ):
                raise AccountingError("请填写有效的模板表头", 422)
            ConnectorService(service.db).create_template_in_transaction(
                conn,
                actor,
                TemplateCreate(
                    company_id=cid,
                    channel=cmd.template,
                    name=template["label"],
                    mapping=cmd.mapping,
                    options=cmd.options,
                ),
            )
        cursor = conn.execute(
            "INSERT INTO admin_source_settings(firm_id,company_id,source,mode,frequency,position,template,version,updated_by,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(firm_id,company_id,source) DO UPDATE SET mode=excluded.mode,frequency=excluded.frequency,"
            "position=excluded.position,template=excluded.template,version=excluded.version,updated_by=excluded.updated_by,updated_at=excluded.updated_at "
            "WHERE admin_source_settings.version=?",
            (
                actor.firm_id,
                cid,
                source,
                cmd.mode,
                cmd.frequency,
                cmd.position,
                cmd.template,
                cmd.expected_version + 1,
                actor.user_id,
                now(),
                cmd.expected_version,
            ),
        )
        if cursor.rowcount != 1:
            raise AccountingError("来源已变更，请刷新后再试", 409)
        after["version"] += 1
        before["template_version"] = next(
            i["version"] for i in templates if i["channel"] == before["template"]
        )
        after["template_version"] = template["version"] + int(changed)
        DirectoryService._audit(
            conn,
            actor,
            "admin.source.update",
            cid,
            dict(
                company_id=cid,
                source=source,
                before=before,
                after=after,
                reason=_audit_reason(cmd.reason, company),
            ),
        )
        return after


# Only these seven reference settings may travel with a preset. No tenant data.
INDUSTRIES = {
    "taxi": (
        "出租车企业",
        "营运收入",
        "车辆、驾驶员",
        "营运收入确认",
        "出租车业务系统",
        "营运结算单",
        "合同、流水与结算金额核对",
    ),
    "property": (
        "物业服务企业",
        "物业服务收入",
        "项目、客户",
        "物业费确认",
        "物业收费清单",
        "收费明细",
        "预收与应收核对",
    ),
    "media": (
        "广告传媒企业",
        "广告服务收入",
        "合同、项目",
        "广告收入确认",
        "广告合同台账",
        "验收单",
        "合同履约与回款核对",
    ),
    "medical": (
        "医疗机构",
        "医疗服务收入",
        "科室、项目",
        "医疗收入汇总",
        "脱敏结算汇总",
        "脱敏汇总表",
        "隐私范围及日结汇总核对",
    ),
    "general": (
        "通用企业",
        "主营业务收入",
        "客户、部门",
        "收入确认",
        "业务单据",
        "业务原件",
        "往来与收入核对",
    ),
}
PERIOD = r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$"


class PresetChange(Change):
    industry: str
    period: str = Field(pattern=PERIOD)
    snapshot: str = Field(pattern=r"^[0-9a-f]{64}$")


def _summary(row, actor):
    if not row:
        return None
    rule = FscCaliberService._view(row)
    data = json.loads(rule["authority_ref"])
    trial = rule["trial_result"]
    return dict(
        id=rule["id"],
        version=rule["version"],
        status=rule["status"],
        industry=data["industry"],
        settings=data["settings"],
        can_review=actor.user_id not in {rule["created_by"], rule["trialed_by"]},
        evidence=rule["evidence_required"],
        authority=rule["authority_source"],
        passed=trial.get("passed_count", 0),
        blocked=trial.get("blocked_count", 0),
        trial_digest=sha256(json.dumps(trial, sort_keys=True).encode()).hexdigest(),
        samples=[
            dict(
                number=str(item["business_key"].get("单据号", ""))[:70],
                amount_cents=item.get("amount_cents"),
                passed=item["passed"],
            )
            for item in trial.get("results", [])
        ],
        reason=data["reason"],
    )


def _preview(db, conn, actor, cid, period, industry):
    if industry not in INDUSTRIES and industry != "stop":
        raise AccountingError("请选择已有核算模板", 422)
    rows = conn.execute(
        "SELECT * FROM fsc_caliber_rules WHERE firm_id=? AND company_id=? AND subject=? AND period_from=? ORDER BY version DESC",
        (actor.firm_id, cid, PRESET_SUBJECT, period),
    ).fetchall()
    current = _summary(next((r for r in rows if r["status"] == "active"), None), actor)
    latest = _summary(rows[0], actor) if rows else None
    old = current["settings"] if current else {}
    choices = {k: v[0] for k, v in INDUSTRIES.items()}
    if current:
        choices["stop"] = "停用本月模板"
    if industry == "stop":
        if not current:
            raise AccountingError("本月没有生效模板，请刷新", 409)
        settings = {}
    else:
        _, account, aux, summary, source, _, checks = INDUSTRIES[industry]
        settings = {
            "科目体系": "主营业务收入 / " + account,
            "辅助核算": aux,
            "凭证字": "记",
            "摘要规则": summary + " · 单据号",
            "导入模板": source,
            "报表映射": "营业收入",
            "月结检查": checks,
        }
    diff = [
        dict(field=k, before=old.get(k), after=settings.get(k))
        for k in (settings or old)
        if old.get(k) != settings.get(k)
    ]
    drafts = conn.execute(
        "SELECT d.id,d.version FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id JOIN books b ON b.id=d.book_id WHERE b.firm_id=? AND b.company_id=? AND b.period=? AND d.status='draft' AND NOT ("
        + inactive_source_sql(db.dialect)
        + ") ORDER BY d.id",
        (actor.firm_id, cid, period),
    ).fetchall()
    pending = len(drafts)
    preview = dict(
        company_id=cid,
        period=period,
        choices=choices,
        industry=industry,
        current=current,
        latest=latest,
        settings=settings,
        diff=diff,
        pending=pending,
    )
    stamp = [preview, actor.user_id, actor.firm_id, [(r["id"], r["version"]) for r in drafts]]
    preview["snapshot"] = sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()
    return preview


def presets(service, actor, cid, period, industry):
    with service.db.transaction(actor=actor) as conn:
        _scope(service, conn, actor, cid)
        return _preview(service.db, conn, actor, cid, period, industry)


def make_rule(service, actor, cid, cmd):
    with service.db.transaction(
        actor=actor, write=True, company_id=cid, write_scope="company"
    ) as conn:
        company = _scope(service, conn, actor, cid)
        preview = _preview(service.db, conn, actor, cid, cmd.period, cmd.industry)
        if preview["snapshot"] != cmd.snapshot or not preview["diff"]:
            raise AccountingError("影响范围已变化或没有差异，请刷新后确认", 409)
        last = preview["latest"]
        if (
            last
            and last["status"] in ("draft", "trialed", "confirmed")
            and last["industry"] == cmd.industry
        ):
            raise AccountingError("已有相同模板待办理，请勿重复提交", 409)
        reason = _audit_reason(cmd.reason, company)
        source, evidence = (
            ("核算模板停用申请", "停用依据")
            if cmd.industry == "stop"
            else INDUSTRIES[cmd.industry][4:6]
        )
        reference = json.dumps(
            dict(industry=cmd.industry, settings=preview["settings"], reason=reason),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if len(reference) > 300:
            raise AccountingError("说明过长，请精简变更原因", 422)
        payload = CaliberRuleWrite(
            subject=PRESET_SUBJECT,
            period_from=cmd.period,
            period_to=cmd.period,
            authority_source=source,
            authority_ref=reference,
            unique_business_key=["单据号"],
            evidence_required=[evidence],
            preparer_role="核算会计",
            reviewer_role="财务主管",
            approval_boundary="核算模板需独立确认，不修改账簿或既有凭证",
            pending_allowed=["核对"],
            pending_forbidden=["记账", "导出"],
        )
        result = FscCaliberService(service.db).create_in_transaction(conn, actor, cid, payload)
        DirectoryService._audit(
            conn,
            actor,
            "admin.preset.create",
            cid,
            dict(
                company_id=cid,
                industry=cmd.industry,
                period=cmd.period,
                version=result["version"],
                reason=reason,
                before=dict(industry=last["industry"], version=last["version"], period=cmd.period)
                if last
                else {},
                after=dict(industry=cmd.industry, version=result["version"], period=cmd.period),
            ),
        )
        return result
