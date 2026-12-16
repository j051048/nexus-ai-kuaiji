"""为本地演示库灌入可冒烟测试的模拟经营数据。

数据全部为合成数据，用于本地冒烟与演示，不对应任何真实企业、人员或交易。
名称中的字词组合仅用于让界面看起来像真实台账，如有雷同纯属巧合。

做的事：
1. 把三个演示企业、事务所与演示岗位改成更接近真实的名称（保留原 id，不动账套历史）。
2. 每家补部门、在岗人员、部门审批人与财务岗位。
3. 为当期（默认 2026-12）各建一个账套，导入约 26 条经营流水（回款、房租、工资、社保、
   采购、物流、水电、差旅、招待、税费等），生成草稿，并审核/导出其中一部分。
4. 每家补 8 条业务事项（员工报销、采购付款、日常收支），覆盖草稿、已提交、部门已批、
   财务已批、已退回五种状态，带真实图片附件。
5. 为所有演示账套补齐合成正式账套：核算政策、演示科目、全零期初（核验→提交→独立复核→
   冻结→绑定），使单据生成凭证与红冲全链路可在界面走通（A2）。

用法（在仓库根目录）：
    .venv/Scripts/python.exe scripts/seed_smoke_demo.py --db nexus_backend/data/accounting.db
    .venv/Scripts/python.exe scripts/seed_smoke_demo.py --db /tmp/dev.db --period 2026-12 --skip-review
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nexus_backend"))

from app.accounting.database import Database  # noqa: E402
from app.accounting.models import (  # noqa: E402
    ApprovalRequest,
    BookCreate,
    ExportRequest,
    ImportRequest,
    SourceRow,
)
from app.accounting.seed import LOCAL_ACTOR, bootstrap  # noqa: E402
from app.accounting.formal_seed import bootstrap_formal_demo  # noqa: E402
from app.accounting.models import cents_to_money  # noqa: E402
from app.accounting.service import AccountingService  # noqa: E402
from app.business.models import (  # noqa: E402
    BusinessEventCreate,
    BusinessPayload,
    ReturnRequest,
)
from app.business.service import BusinessService  # noqa: E402
from app.business.storage import AttachmentStore  # noqa: E402

FIRM_NAME = "宁波正衡联合会计师事务所"
ACCOUNTANT_NAME = "张丽敏"
REVIEWER = ("local-reviewer", "吴倩")
FINANCE = ("local-business-finance", "周敏")
FINANCE_LEAD = ("local-business-finance-lead", "何静")
DEPARTMENT_APPROVER = ("local-business-department", "林嘉怡")
EMPLOYEE = ("local-business-employee", "陈晓雨")

COMPANY_RENAMES = {
    "澄光科技（虚构示例）": "宁波澄光精密科技有限公司",
    "禾田商贸（虚构示例）": "苏州禾田商贸有限公司",
    "青屿设计（虚构示例）": "杭州青屿空间设计有限公司",
    # 早期联调留下的探针企业：改成本地客户名目后同样灌入经营数据。
    "probe-company": "宁波恒晟机电设备有限公司",
    "probe-company2": "绍兴锦禾纺织有限公司",
}

STAFF_NAMES = [
    "王思远",
    "李佳琪",
    "赵一鸣",
    "孙悦",
    "郑凯文",
    "何雨桐",
    "黄子豪",
    "许文静",
    "马晓东",
    "朱琳",
    "高志强",
    "谢婷",
]

PROFILES = {
    "宁波澄光精密科技有限公司": {
        "short": "澄光精密",
        "factor": 1.3,
        "departments": ["综合管理部", "销售部", "生产交付部", "采购行政部"],
        "customers": [
            "苏州霖远智能装备有限公司",
            "宁波华恪电子科技有限公司",
            "常州恒锐自动化有限公司",
        ],
        "vendors": [
            "宁波海曙薪火劳务服务有限公司",
            "宁波东方国际物流有限公司",
            "宁波高新区恒信办公用品商行",
        ],
        "bank": "宁波银行鄞州支行 3301 **** 8842",
    },
    "苏州禾田商贸有限公司": {
        "short": "禾田商贸",
        "factor": 1.0,
        "departments": ["综合管理部", "渠道销售部", "仓储物流部", "采购部"],
        "customers": ["杭州联禾食品有限公司", "绍兴越诚商贸有限公司", "嘉兴禾众供应链有限公司"],
        "vendors": [
            "嘉兴顺达冷链物流有限公司",
            "绍兴柯桥裕丰包装材料有限公司",
            "杭州余杭良渚创意广告工作室",
        ],
        "bank": "江苏银行苏州分行 7001 **** 3165",
    },
    "宁波恒晟机电设备有限公司": {
        "short": "恒晟机电",
        "factor": 1.15,
        "departments": ["综合管理部", "销售部", "售后服务部", "采购行政部"],
        "customers": [
            "宁波北仑永泰机械有限公司",
            "台州恒达模具有限公司",
            "舟山中远船舶配套有限公司",
        ],
        "vendors": [
            "宁波镇海鑫达钢材贸易有限公司",
            "宁波江北华通电气有限公司",
            "宁波鄞州立信货运代理有限公司",
        ],
        "bank": "宁波银行北仑支行 3301 **** 7719",
    },
    "绍兴锦禾纺织有限公司": {
        "short": "锦禾纺织",
        "factor": 0.9,
        "departments": ["综合管理部", "销售部", "生产部", "采购部"],
        "customers": [
            "绍兴柯桥布同纺织品有限公司",
            "杭州四季青服饰设计有限公司",
            "义乌市锦程贸易有限公司",
        ],
        "vendors": [
            "绍兴柯桥恒源纱线有限公司",
            "绍兴越城宏达染整有限公司",
            "绍兴柯桥明辉包装材料商行",
        ],
        "bank": "绍兴银行柯桥支行 8805 **** 4421",
    },
    "杭州青屿空间设计有限公司": {
        "short": "青屿设计",
        "factor": 0.8,
        "departments": ["综合管理部", "设计中心", "工程管理部", "采购行政部"],
        "customers": [
            "宁波前湾新区开发建设有限公司",
            "杭州云栖数字科技有限公司",
            "湖州南浔文旅发展有限公司",
        ],
        "vendors": [
            "杭州拱墅城北建材经营部",
            "浙江华鼎装饰工程有限公司",
            "杭州临平区启禾图文制作社",
        ],
        "bank": "杭州银行城西支行 7702 **** 9028",
    },
}

# (日期偏移, 摘要, 对方, 金额基数, 方向, 凭据, 相对金额系数)
LEDGER_ROWS = [
    (1, "收到项目货款", "customer0", 128600.00, "income", "银行回单 / 销售合同", 1.0),
    (
        2,
        "支付办公场地房租",
        "宁波安居物业管理有限公司",
        28600.00,
        "expense",
        "租赁合同 / 房租发票",
        1.0,
    ),
    (3, "办公用品采购", "vendor2", 3268.50, "expense", "增值税普通发票", 1.0),
    (4, "收到服务款", "customer1", 86400.00, "income", "银行回单 / 服务合同", 1.0),
    (5, "差旅费（高铁与住宿）", "携程商旅", 5842.00, "expense", "行程单 / 住宿发票", 1.0),
    (6, "电信与宽带服务费", "中国移动宁波分公司", 1299.00, "expense", "电子发票", 1.0),
    (7, "原材料采购", "vendor0", 42150.00, "expense", "采购合同 / 入库单", 1.0),
    (8, "支付物流运费", "vendor1", 8760.00, "expense", "运输发票 / 对账单", 1.0),
    (9, "收到预收货款", "customer2", 54300.00, "income", "银行回单", 1.0),
    (
        10,
        "预付年度财产保险费",
        "中国太平洋财产保险宁波分公司",
        20000.00,
        "expense",
        "保单 / 发票",
        1.0,
    ),
    (11, "水电燃气费", "国网浙江电力宁波供电公司", 4318.60, "expense", "缴费回执", 1.0),
    (12, "财务软件年度订阅", "宁波云帐房信息技术有限公司", 2388.00, "expense", "电子发票", 1.0),
    (13, "收到设计服务费", "customer0", 36000.00, "income", "银行回单 / 验收单", 1.0),
    (14, "支付供应商货款", "vendor0", 63800.00, "expense", "采购发票 / 付款审批单", 1.0),
    (15, "十二月工资代发", "工资代发", 186400.00, "expense", "工资表 / 银行代发回单", 1.0),
    (16, "社保与公积金缴纳", "宁波市社会保险管理服务中心", 42780.00, "expense", "缴费凭证", 1.0),
    (17, "业务招待费", "宁波鄞州中辰餐饮管理有限公司", 6240.00, "expense", "", 1.0),
    (18, "银行账户手续费", "宁波银行鄞州支行", 126.00, "expense", "银行回单", 1.0),
    (19, "收到年度框架合同首款", "customer1", 210000.00, "income", "银行回单 / 框架合同", 1.0),
    (20, "快递与文件寄送费", "顺丰速运宁波分公司", 862.40, "expense", "电子发票", 1.0),
    (21, "采购办公设备", "vendor2", 12980.00, "expense", "发票 / 验收单", 1.0),
    (
        22,
        "支付年度审计服务费",
        "宁波正衡联合会计师事务所",
        8000.00,
        "expense",
        "服务合同 / 发票",
        1.0,
    ),
    (23, "员工报销付款", "陈晓雨", 3120.00, "expense", "报销单 / 发票", 1.0),
    (24, "银行存款利息收入", "宁波银行鄞州支行", 318.44, "income", "银行利息清单", 1.0),
    (25, "支付平台服务费", "支付宝（中国）网络技术有限公司", 2760.00, "expense", "电子发票", 1.0),
    (26, "缴纳增值税及附加", "国家税务总局宁波市税务局", 18640.00, "expense", "完税凭证", 1.0),
]

EVENTS = [
    {
        "key": "reimbursement-travel",
        "template": "reimbursement",
        "payload": dict(
            occurred_on="12-03",
            description="客户现场支持差旅费（高铁与住宿）",
            counterparty="携程商旅",
            amount="2860.00",
            direction="expense",
            payment_status="unpaid",
            category="travel",
            purpose="客户设备调试支持",
            project="澄光-年度运维",
        ),
        "state": "submitted",
    },
    {
        "key": "reimbursement-office",
        "template": "reimbursement",
        "payload": dict(
            occurred_on="12-05",
            description="部门办公用品垫付（打印纸、硒鼓）",
            counterparty="宁波高新区恒信办公用品商行",
            amount="468.50",
            direction="expense",
            payment_status="unpaid",
            category="office",
            purpose="日常办公消耗补充",
            project="",
        ),
        "state": "submitted",
    },
    {
        "key": "reimbursement-visit",
        "template": "reimbursement",
        "payload": dict(
            occurred_on="12-08",
            description="客户拜访市内交通费",
            counterparty="滴滴出行",
            amount="236.00",
            direction="expense",
            payment_status="unpaid",
            category="travel",
            purpose="季度客户回访",
            project="",
        ),
        "state": "department_approved",
    },
    {
        "key": "reimbursement-training",
        "template": "reimbursement",
        "payload": dict(
            occurred_on="12-10",
            description="财务共享中心财税培训费",
            counterparty="宁波正衡联合会计师事务所",
            amount="1980.00",
            direction="expense",
            payment_status="unpaid",
            category="other",
            purpose="年度继续教育",
            project="",
        ),
        "state": "finance_approved",
    },
    {
        "key": "reimbursement-express",
        "template": "reimbursement",
        "payload": dict(
            occurred_on="12-12",
            description="寄送合同快递费（缺少发票）",
            counterparty="顺丰速运宁波分公司",
            amount="86.00",
            direction="expense",
            payment_status="unpaid",
            category="other",
            purpose="合同寄送",
            project="",
        ),
        "state": "returned",
    },
    {
        "key": "procurement-consumables",
        "template": "procurement_expense",
        "payload": dict(
            occurred_on="12-15",
            description="采购打印耗材与纸品（已付款）",
            counterparty="宁波高新区恒信办公用品商行",
            amount="3268.50",
            direction="expense",
            payment_status="paid",
            category="office",
            purpose="季度办公物料补充",
            project="",
        ),
        "state": "department_approved",
    },
    {
        "key": "procurement-furniture",
        "template": "procurement_expense",
        "payload": dict(
            occurred_on="12-18",
            description="采购员工工位与会议桌（待付款）",
            counterparty="宁波鄞州明格家具商行",
            amount="18600.00",
            direction="expense",
            payment_status="unpaid",
            category="office",
            purpose="新员工入职工位",
            project="",
        ),
        "state": "finance_approved",
    },
    {
        "key": "cashflow-receipt",
        "template": "daily_cashflow",
        "payload": dict(
            occurred_on="12-20",
            description="收到客户年度维护服务费",
            counterparty="customer1",
            amount="52000.00",
            direction="income",
            payment_status="paid",
            category="other",
            purpose="年度维护服务费",
            project="",
        ),
        "state": "draft",
    },
]


def _actor(user_id: str) -> object:
    from app.accounting.service import Actor

    return Actor(user_id=user_id, firm_id=LOCAL_ACTOR.firm_id)


def _conn(db: Database):
    return db.transaction(write=True)


def rename_demo(db: Database) -> list[str]:
    """改演示企业、账套、事务所与岗位名称；返回企业 id。"""
    ids: list[str] = []
    with db.transaction(write=True) as conn:
        conn.execute("UPDATE firms SET name=? WHERE id=?", (FIRM_NAME, LOCAL_ACTOR.firm_id))
        conn.execute("UPDATE users SET name=? WHERE id=?", (ACCOUNTANT_NAME, LOCAL_ACTOR.user_id))
        for user_id, name in (REVIEWER, FINANCE, FINANCE_LEAD, DEPARTMENT_APPROVER, EMPLOYEE):
            conn.execute(
                "INSERT INTO users(id,name,email,active) VALUES(?,?,?,1) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, active=1",
                (user_id, name, user_id + "@demo.example.invalid"),
            )
        for old, new in COMPANY_RENAMES.items():
            row = conn.execute("SELECT id FROM companies WHERE name=?", (old,)).fetchone()
            if not row:
                row = conn.execute("SELECT id FROM companies WHERE name=?", (new,)).fetchone()
            if not row:
                continue
            company_id = row["id"]
            ids.append(company_id)
            # companies 上有版本守卫（admin_company_version）：改名必须同时把 version 加一。
            conn.execute(
                "UPDATE companies SET name=?, version=version+1 WHERE id=? AND name<>?",
                (new, company_id, new),
            )
            conn.execute(
                "UPDATE books SET name=? WHERE company_id=? AND firm_id=? AND name<>?",
                (new, company_id, LOCAL_ACTOR.firm_id, new),
            )
    return ids


def drop_probe_companies(db: Database) -> int:
    """清掉手工探针留下的 probe-company*，只删没有业务数据的账套。"""
    removed = 0
    with db.transaction(write=True) as conn:
        for row in conn.execute(
            "SELECT id FROM companies WHERE name LIKE 'probe-company%'"
        ).fetchall():
            company_id = row["id"]
            books = conn.execute(
                "SELECT id FROM books WHERE company_id=?", (company_id,)
            ).fetchall()
            if any(
                conn.execute(
                    "SELECT 1 FROM sources WHERE book_id=? UNION ALL "
                    "SELECT 1 FROM drafts WHERE book_id=?",
                    (book["id"], book["id"]),
                ).fetchone()
                for book in books
            ):
                continue
            for book in books:
                for table in (
                    "accounts",
                    "periods",
                    "ledger_periods",
                    "book_access",
                    "opening_bindings",
                ):
                    try:
                        conn.execute(f"DELETE FROM {table} WHERE book_id=?", (book["id"],))
                    except Exception:  # 表结构差异不应阻断清理
                        pass
                conn.execute("DELETE FROM books WHERE id=?", (book["id"],))
            conn.execute("DELETE FROM firm_clients WHERE company_id=?", (company_id,))
            conn.execute("DELETE FROM audit_events WHERE company_id=?", (company_id,))
            conn.execute("DELETE FROM companies WHERE id=?", (company_id,))
            removed += 1
    return removed


def ensure_people(db: Database, company_id: str) -> dict[str, str]:
    """补部门、在岗人员、部门审批人与财务/复核权限。"""

    company = _conn_company(db, company_id)
    profile = PROFILES[company["name"]]
    departments: dict[str, str] = {}
    with db.transaction(write=True) as conn:
        for name in profile["departments"]:
            row = conn.execute(
                "SELECT id FROM departments WHERE company_id=? AND name=?", (company_id, name)
            ).fetchone()
            if row:
                departments[name] = row["id"]
                continue
            department_id = "demo-department-" + uuid4().hex[:12]
            conn.execute(
                "INSERT INTO departments(id,company_id,name) VALUES(?,?,?)",
                (department_id, company_id, name),
            )
            departments[name] = department_id
        staff_departments = list(departments.values())
        for index, name in enumerate(STAFF_NAMES):
            department_id = staff_departments[index % len(staff_departments)]
            user_id = f"demo-staff-{company_id[:8]}-{index + 1:02d}"
            conn.execute(
                "INSERT INTO users(id,name,email,active) VALUES(?,?,?,1) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, active=1",
                (user_id, name, f"{user_id}@demo.example.invalid"),
            )
            conn.execute(
                "INSERT INTO company_memberships(company_id,user_id,role,department_id) "
                "VALUES(?,?,'employee',?) ON CONFLICT(company_id,user_id) "
                "DO UPDATE SET department_id=excluded.department_id",
                (company_id, user_id, department_id),
            )
        for user_id, role in (
            (FINANCE[0], "finance"),
            (FINANCE_LEAD[0], "finance"),
            (DEPARTMENT_APPROVER[0], "employee"),
            (EMPLOYEE[0], "employee"),
        ):
            conn.execute(
                "INSERT INTO company_memberships(company_id,user_id,role,department_id) "
                "VALUES(?,?,?,?) ON CONFLICT(company_id,user_id) DO UPDATE SET role=excluded.role",
                (company_id, user_id, role, departments[profile["departments"][0]]),
            )
        for department_id in departments.values():
            conn.execute(
                "INSERT INTO department_approvers(firm_id,company_id,department_id,user_id) "
                "VALUES(?,?,?,?) ON CONFLICT(firm_id,department_id,user_id) DO NOTHING",
                (LOCAL_ACTOR.firm_id, company_id, department_id, DEPARTMENT_APPROVER[0]),
            )
    return departments


def _conn_company(db: Database, company_id: str) -> dict:
    with db.transaction() as conn:
        return dict(conn.execute("SELECT * FROM companies WHERE id=?", (company_id,)).fetchone())


def ensure_book(service: AccountingService, company_id: str, name: str, period: str) -> str:
    with service.db.transaction() as conn:
        row = conn.execute(
            "SELECT id FROM books WHERE company_id=? AND period=? AND firm_id=?",
            (company_id, period, LOCAL_ACTOR.firm_id),
        ).fetchone()
    if row:
        with service.db.transaction(write=True) as conn:
            conn.execute("UPDATE books SET name=? WHERE id=?", (name, row["id"]))
        return row["id"]
    book = service.create_book(
        LOCAL_ACTOR, BookCreate(name=name, period=period, company_id=company_id)
    )
    return book["id"]


def grant_book_roles(db: Database, book_id: str) -> None:
    with db.transaction(write=True) as conn:
        for user_id, role in ((REVIEWER[0], "reviewer"), (FINANCE[0], "editor")):
            conn.execute(
                "INSERT INTO book_access(book_id,firm_id,user_id,role) VALUES(?,?,?,?) "
                "ON CONFLICT(book_id,user_id) DO UPDATE SET role=excluded.role",
                (book_id, LOCAL_ACTOR.firm_id, user_id, role),
            )


def seed_sources(service: AccountingService, book_id: str, period: str, company_name: str) -> int:
    profile = PROFILES[company_name]
    factor = float(profile["factor"])
    rows = []
    for offset, summary, counterparty, amount, direction, evidence, ratio in LEDGER_ROWS:
        if "@customer" in counterparty or counterparty.startswith("customer"):
            counterparty = profile["customers"][int(counterparty[-1]) % len(profile["customers"])]
        elif counterparty.startswith("vendor"):
            counterparty = profile["vendors"][int(counterparty[-1]) % len(profile["vendors"])]
        rows.append(
            SourceRow(
                external_id=f"smoke:{book_id[:8]}:{offset:02d}",
                date=f"{period}-{offset:02d}",
                description=summary,
                counterparty=counterparty,
                amount=f"{round(amount * factor, 2):.2f}",
                direction=direction,
                evidence_ref=evidence,
            )
        )
    request = ImportRequest(source_name=f"{profile['bank']} 对账单", rows=rows)
    result = service.import_sources(LOCAL_ACTOR, book_id, request)
    return int(result.get("imported", 0))


ACCOUNT_BY_KEYWORD = (
    (("房租", "租金"), "6602.01"),
    (("办公", "文具", "耗材", "设备", "家具"), "6602.02"),
    (("差旅", "交通", "高铁", "打车", "出租车"), "6602.03"),
    (("通信", "电信", "宽带", "话费"), "6602.04"),
)


def _account_for(description: str) -> str:
    for words, code in ACCOUNT_BY_KEYWORD:
        if any(word in description for word in words):
            return code
    # 演示账套只挂了 10 个科目：工资、社保、税费、物流等统一归入「其他费用」，正式账套应按实际科目拆分。
    return "6602.99"


def assign_accounts(service: AccountingService, book_id: str) -> int:
    """按摘要把缺科目的一行草稿补成借贷成对的两行。"""
    from app.accounting.models import DraftLine, DraftUpdate

    fixed = 0
    with service.db.transaction() as conn:
        rows = conn.execute(
            "SELECT d.id,d.version,d.description,d.source_id,s.direction,s.amount_cents "
            "FROM drafts d JOIN sources s ON s.id=d.source_id WHERE d.book_id=? AND d.status='draft'",
            (book_id,),
        ).fetchall()
    for row in rows:
        with service.db.transaction() as conn:
            lines_now = conn.execute(
                "SELECT account_code,debit_cents,credit_cents FROM draft_lines "
                "WHERE draft_id=? ORDER BY ordinal",
                (row["id"],),
            ).fetchall()
        debit = sum(int(line["debit_cents"]) for line in lines_now)
        credit = sum(int(line["credit_cents"]) for line in lines_now)
        if (
            len(lines_now) == 2
            and debit == credit == int(row["amount_cents"])
            and all(line["account_code"] for line in lines_now)
        ):
            continue
        amount = cents_to_money(row["amount_cents"])
        if row["direction"] == "income":
            lines = [
                DraftLine(account_code="1002", debit=amount, credit="0.00"),
                DraftLine(account_code="6001", debit="0.00", credit=amount),
            ]
        else:
            lines = [
                DraftLine(
                    account_code=_account_for(row["description"]), debit=amount, credit="0.00"
                ),
                DraftLine(account_code="1002", debit="0.00", credit=amount),
            ]
        try:
            service.update_draft(
                LOCAL_ACTOR,
                book_id,
                row["id"],
                DraftUpdate(
                    expected_version=row["version"],
                    description=row["description"],
                    lines=lines,
                    correction_reason="演示数据：会计按凭证实质补记对应科目",
                ),
            )
            fixed += 1
        except Exception as error:
            print(f"  ! 补科目跳过 {row['id'][:8]}：{error}")
    return fixed


def review_drafts(service: AccountingService, book_id: str, reviewer) -> tuple[int, int]:
    """审核有凭据且校验通过的草稿，并导出其中一半。"""
    approved = exported = 0
    with service.db.transaction() as conn:
        drafts = conn.execute(
            "SELECT d.id,d.version,d.status,s.evidence_ref FROM drafts d "
            "JOIN sources s ON s.id=d.source_id WHERE d.book_id=? ORDER BY s.date,s.id",
            (book_id,),
        ).fetchall()
    approved_ids = []
    for draft in drafts:
        if draft["status"] != "draft" or not (draft["evidence_ref"] or "").strip():
            continue
        try:
            service.approve(
                reviewer,
                book_id,
                draft["id"],
                ApprovalRequest(expected_version=draft["version"], review_reason="月度常规复核"),
            )
        except Exception as error:  # 有校验问题的草稿留给人处理，不强行通过
            print(f"  ! 跳过审核 {draft['id'][:8]}：{error}")
            continue
        approved_ids.append(draft["id"])
        approved += 1
    if approved_ids:
        try:
            service.export(
                reviewer,
                book_id,
                ExportRequest(
                    draft_ids=approved_ids[:10],
                    idempotency_key=f"smoke-export-{book_id[:10]}",
                ),
            )
            exported = min(len(approved_ids), 10)
        except Exception as error:
            print(f"  ! 导出跳过：{error}")
    return approved, exported


def _png_evidence(label: str) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (520, 320), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((16, 16, 504, 304), outline=(209, 216, 204), width=2)
    draw.text((32, 40), "DEMO EVIDENCE / 演示用合成凭据", fill=(31, 61, 43))
    draw.text((32, 72), label[:46], fill=(60, 60, 60))
    draw.text((32, 104), "Not a real invoice. 仅供本地冒烟测试。", fill=(120, 120, 120))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def seed_events(
    service: BusinessService,
    store: AttachmentStore,
    company_id: str,
    period: str,
    departments: dict[str, str],
) -> int:
    created = 0
    default_department = next(iter(departments.values()))
    for index, spec in enumerate(EVENTS):
        payload = dict(spec["payload"])
        day = str(payload["occurred_on"]).rsplit("-", 1)[-1]
        payload["occurred_on"] = f"{period}-{day}"
        company_name = _conn_company(service.db, company_id)["name"]
        profile = PROFILES[company_name]
        if payload["counterparty"].startswith("customer"):
            slot = int(payload["counterparty"][-1]) % len(profile["customers"])
            payload["counterparty"] = profile["customers"][slot]
        actor_id = EMPLOYEE[0] if spec["template"] == "reimbursement" else FINANCE[0]
        applicant = _actor(actor_id)
        # 员工只能在自己所属部门提交，部门审批人也按该部门校验。
        with service.db.transaction() as conn:
            member = conn.execute(
                "SELECT department_id FROM company_memberships WHERE company_id=? AND user_id=?",
                (company_id, actor_id),
            ).fetchone()
        event_department = (member["department_id"] if member else None) or default_department
        try:
            event = service.create(
                applicant,
                BusinessEventCreate(
                    company_id=company_id,
                    department_id=event_department,
                    template_id=spec["template"],
                    idempotency_key=f"smoke-{company_id[-8:]}-{spec['key']}",
                    payload=BusinessPayload(**payload),
                ),
            )
        except Exception as error:
            print(f"  ! 事项 {spec['key']} 创建跳过：{error}")
            continue
        created += 1
        event_id = event["id"]
        version = event["version"]
        with service.db.transaction() as conn:
            has_attachment = conn.execute(
                "SELECT 1 FROM business_attachments WHERE event_id=?", (event_id,)
            ).fetchone()
        if not has_attachment:
            metadata = store.put(
                f"{profile['short']}-{spec['key']}.png",
                "image/png",
                _png_evidence(f"{profile['short']} {payload['description']}"),
            )
            event = service.add_attachment(applicant, event_id, version, metadata)
            version = event["version"]
        if event["status"] == "draft" and spec["state"] != "draft":
            try:
                event = service.submit(applicant, event_id, version)
                version = event["version"]
            except Exception as error:
                print(f"  ! 事项 {spec['key']} 提交跳过：{error}")
                continue
        target = spec["state"]
        try:
            if (
                target in {"department_approved", "finance_approved"}
                and event["status"] == "submitted"
            ):
                event = service.approve_department(
                    _actor(DEPARTMENT_APPROVER[0]), event_id, version
                )
                version = event["version"]
            if target == "finance_approved" and event["status"] == "department_approved":
                event = service.approve_finance(_actor(FINANCE_LEAD[0]), event_id, version)
                version = event["version"]
            if target == "returned" and event["status"] in {"submitted", "department_approved"}:
                service.return_event(
                    _actor(DEPARTMENT_APPROVER[0]),
                    event_id,
                    ReturnRequest(
                        expected_version=version, reason="缺少发票原件，请补齐后重新提交"
                    ),
                )
        except Exception as error:
            print(f"  ! 事项 {spec['key']} 流转到 {target} 跳过：{error}")
    return created


def main() -> int:
    parser = argparse.ArgumentParser(description="为本地演示库灌入冒烟测试用模拟经营数据")
    parser.add_argument("--db", default=str(ROOT / "nexus_backend" / "data" / "accounting.db"))
    parser.add_argument("--period", default="2026-12")
    parser.add_argument(
        "--attachment-root", default=str(ROOT / "nexus_backend" / "private-attachments")
    )
    parser.add_argument("--skip-review", action="store_true", help="只导入流水，不审核/导出")
    parser.add_argument("--skip-events", action="store_true", help="不生成业务事项")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"数据库不存在：{db_path}")
        return 2
    db = Database(str(db_path))
    service = AccountingService(db)
    business = BusinessService(db)
    store = AttachmentStore(Path(args.attachment_root))

    print(f"数据库：{db_path}")
    bootstrap(service, seed_examples=False)
    companies = rename_demo(db)
    if len(companies) < 3:
        print(
            f"只找到 {len(companies)} 家演示企业，请先让演示库完成初始化（ACCOUNTING_SEED=1 启动一次）"
        )
        return 2

    for company_id in companies:
        company_name = _conn_company(db, company_id)["name"]
        profile = PROFILES[company_name]
        print(f"\n== {company_name}")
        departments = ensure_people(db, company_id)
        book_id = ensure_book(service, company_id, company_name, args.period)
        grant_book_roles(db, book_id)
        imported = seed_sources(service, book_id, args.period, company_name)
        service.suggestions(LOCAL_ACTOR, book_id)
        print(f"  流水 +{imported} 条；账套 {book_id[:8]} 期间 {args.period}")
        if not args.skip_review:
            fixed = assign_accounts(service, book_id)
            approved, exported = review_drafts(service, book_id, _actor(REVIEWER[0]))
            print(f"  会计补科目 {fixed} 份")
            print(f"  审核 {approved} 份、导出 {exported} 份")
        if not args.skip_events:
            created = seed_events(business, store, company_id, args.period, departments)
            print(f"  业务事项 {created} 条（含退回、已批、待批）")
    formal = bootstrap_formal_demo(db)
    print(f"\n正式账套：{len(formal)} 个演示账套已补齐政策、科目与冻结期初并完成绑定。")
    print("\n完成。所有名称与金额均为合成数据，仅用于本地冒烟。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
