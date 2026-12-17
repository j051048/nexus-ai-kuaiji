"""Deterministic tool registry for the agent orchestrator (F1/F2).

Every tool delegates to an existing deterministic accounting engine. There is
no model call, no amount/tax/balance computation inside the orchestrator, and
no tool performs an automatic approval, posting or write-off.
"""

from __future__ import annotations

from .models import TASK_TYPES

PRINCIPLES = [
    "编排器与全部工具均为确定性规则/既有引擎调用，不调用真实模型，模型不参与金额、税额、余额计算",
    "金额、税额、科目映射与匹配关系仅来自显式输入或既有引擎的事实结果，缺证据即转人工，不臆造",
    "写动作一律先预览（指纹+过期时间）再人工明确确认，幂等键防重复，失败不自动重发",
    "L2 为默认级别：只输出建议/草稿；L3 白名单自动草稿仅限既有自动化白名单且默认关闭",
    "低置信、缺字段、歧义与工具异常一律转人工并汇入异常池；不隐藏不确定性",
    "全部运行、发现、写动作回执与人工复核均写审计事件，权限按账套读写/复核能力隔离",
    "模型调用只能经显式模型网关边界且默认关闭，受调用次数/Token/成本预算硬拦截；本编排器与各工具不调用模型",
]

TOOLS: tuple[dict, ...] = (
    {
        "name": "document_classification",
        "label": TASK_TYPES["document_classification"],
        "description": "规则对单据文本做分类与字面字段抽取/补全，输出待确认建议或转人工；不计算金额税额，不提交审批过账。",
        "engine": "app.automation.rules.classify_document_request + AutomationService",
        "requires_capability": "edit",
        "write_action": "create_draft",
        "write_scope": "仅草稿：确认后调用既有单据服务创建草稿，不提交、不审批、不生成凭证、不过账",
        "inputs": [
            "source_text（单据文本，2-4000 字）",
            "document_type / document_date / counterparty / summary / amount / tax_amount / template_id / source_ref（可选结构化字段）",
        ],
        "outputs": ["finding(status=suggested|manual_review|confirmed)", "异常池（低置信/缺字段）"],
        "confidence_policy": "规则置信度阈值 0.8；缺字段、歧义、科目/模板/期间校验失败一律降级转人工",
        "model_used": False,
        "auto_approval": False,
        "auto_posting": False,
    },
    {
        "name": "template_matching",
        "label": TASK_TYPES["template_matching"],
        "description": "对收入确认单使用固定科目模板、对计提摊销单匹配启用中的唯一模板版本；多模板/无模板/缺科目转人工。",
        "engine": "app.automation.rules + AutomationService.run_document_classification",
        "requires_capability": "edit",
        "write_action": "create_draft",
        "write_scope": "仅草稿：确认后创建草稿，不提交、不审批、不生成凭证、不过账",
        "inputs": [
            "source_text 与可选结构化字段（document_type 默认 accrual_amortization，template_id 可指定计提模板）",
        ],
        "outputs": [
            "finding(status=suggested|manual_review|confirmed)",
            "异常池（模板不唯一/缺失）",
        ],
        "confidence_policy": "模板必须唯一且启用、科目启用、期间开放；否则转人工",
        "model_used": False,
        "auto_approval": False,
        "auto_posting": False,
    },
    {
        "name": "bank_match",
        "label": TASK_TYPES["bank_match"],
        "description": "复用 treasury.receipt_matcher 对银行回单与流水做五字段（账号/流水号/日期/金额/方向及对方户名）精确唯一匹配，仅输出建议。",
        "engine": "app.automation.service.AutomationService.run_bank_match + app.treasury.receipt_matcher",
        "requires_capability": "edit",
        "write_action": "accept_match",
        "write_scope": "仅接受匹配建议：确认后不写连接器匹配表、不改流水状态、不自动核销或过账",
        "inputs": ["无额外输入（book_id 由任务指定）"],
        "outputs": [
            "finding(status=suggested|manual_review)",
            "异常池（不唯一/不完整/不一致/疑似重复）",
        ],
        "confidence_policy": "仅唯一且五字段全部精确匹配为自动建议；模糊、拆分、部分匹配、重复均转人工",
        "model_used": False,
        "auto_approval": False,
        "auto_posting": False,
    },
    {
        "name": "expense_reconciliation",
        "label": TASK_TYPES["expense_reconciliation"],
        "description": "复用 analytics.reimbursement_recon 只读三方比对（发票/报销/付款台账）并解释差异类别与阻断性。",
        "engine": "app.analytics.reimbursement.ReimbursementReconService.reconcile",
        "requires_capability": "read",
        "write_action": None,
        "write_scope": "只读：不写任何业务表，仅记录运行、发现、审计",
        "inputs": ["period（YYYY-MM，必填）", "as_of / batch_id（可选）"],
        "outputs": ["finding(status=manual_review, action_kind=null)", "异常池（差异逐项）"],
        "confidence_policy": "事实差异直接列示并附规则/证据与只读说明；歧义类差异低置信并明确标注",
        "model_used": False,
        "auto_approval": False,
        "auto_posting": False,
    },
    {
        "name": "close_attribution",
        "label": TASK_TYPES["close_attribution"],
        "description": "复用 b04_close 预检快照（只读）对未通过检查项给出责任角色、下一步动作与处理入口；不执行月结写操作。",
        "engine": "app.b04_close.service.CloseService._snapshot / get / list",
        "requires_capability": "read",
        "write_action": None,
        "write_scope": "只读：不执行预检落库、不锁期、不发布报表，仅记录运行、发现、审计",
        "inputs": [
            "report_id（可选，已复核/已发布的月结报告）",
            "period（可选，须与账套开放期间一致）",
        ],
        "outputs": ["finding(status=manual_review, action_kind=null)", "异常池（阻断检查项）"],
        "confidence_policy": "仅对预检快照中 status=blocked 的检查项逐项归因并附责任角色/下一步/入口；无报告或工具失败转人工",
        "model_used": False,
        "auto_approval": False,
        "auto_posting": False,
    },
    {
        "name": "tax_policy_qa",
        "label": TASK_TYPES["tax_policy_qa"],
        "description": "复用 tax_policy 确定性知识库问答，答案必须带条目出处；计算类问题拒答且不由模型计算税额。",
        "engine": "app.tax_policy.qa.TaxPolicyQaService.answer",
        "requires_capability": "read",
        "write_action": None,
        "write_scope": "只读：不写任何业务表，仅记录运行、发现、审计（问答本身另记 tax.policy.qa 审计）",
        "inputs": ["question（4-500 字）", "period / taxpayer_type（可选）"],
        "outputs": [
            "finding(status=manual_review, action_kind=null)",
            "异常池（拒答/无依据/计算类问题）",
        ],
        "confidence_policy": "有匹配依据为 grounded 并附引用；无依据、期间冲突、计算类问题拒答并转人工，不臆造",
        "model_used": False,
        "auto_approval": False,
        "auto_posting": False,
    },
)

TOOLS_BY_NAME = {tool["name"]: tool for tool in TOOLS}


def list_tools() -> list[dict]:
    """Return a defensive copy of the deterministic tool registry."""

    return [
        {
            **tool,
            "inputs": list(tool["inputs"]),
            "outputs": list(tool["outputs"]),
        }
        for tool in TOOLS
    ]


def get_tool(task_type: str) -> dict:
    tool = TOOLS_BY_NAME.get(task_type)
    if tool is None:
        raise KeyError(task_type)
    return {
        **tool,
        "inputs": list(tool["inputs"]),
        "outputs": list(tool["outputs"]),
    }


def requires_edit(task_type: str) -> bool:
    return get_tool(task_type)["requires_capability"] == "edit"
