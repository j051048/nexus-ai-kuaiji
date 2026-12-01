"""Explicit fake local identities, unavailable in real authentication mode."""

from ..accounting.seed import LOCAL_ACTOR, USER_NAME

PERSONAS = {
    "accountant": {
        "id": "accountant",
        "label": "会计复核",
        "user_id": LOCAL_ACTOR.user_id,
        "name": USER_NAME,
    },
    "employee": {
        "id": "employee",
        "label": "企业员工",
        "user_id": "local-business-employee",
        "name": "陈晓雨",
    },
    "department": {
        "id": "department",
        "label": "部门审批人",
        "user_id": "local-business-department",
        "name": "林嘉怡",
    },
    "finance": {
        "id": "finance",
        "label": "企业财务",
        "user_id": "local-business-finance",
        "name": "周敏",
    },
    "reviewer": {
        "id": "reviewer",
        "label": "独立复核",
        "user_id": "local-reviewer",
        "name": "吴倩",
    },
}


def bootstrap_business_demo(database, enabled=True):
    if not enabled or database.is_postgres:
        return
    # Only the explicitly fictional companies get demonstration assignments.
    with database.transaction(write=True) as conn:
        companies = conn.execute(
            "SELECT DISTINCT c.id FROM companies c JOIN books b ON b.company_id=c.id "
            "WHERE b.firm_id=? AND c.name IN (?,?,?)",
            (
                LOCAL_ACTOR.firm_id,
                "宁波澄光精密科技有限公司",
                "苏州禾田商贸有限公司",
                "杭州青屿空间设计有限公司",
            ),
        ).fetchall()
        if not companies:
            return
        for persona in PERSONAS.values():
            if persona["id"] == "accountant":
                continue
            conn.execute(
                "INSERT INTO users(id,name,email) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                (persona["user_id"], persona["name"], persona["id"] + "@demo.example.invalid"),
            )
            if persona["id"] == "reviewer":
                # 独立复核人：事务所 reviewer + 每个示例账套的 reviewer，
                # 与制单人分离，才能走正式的复核/锁期/发布。
                conn.execute(
                    "INSERT INTO memberships(firm_id,user_id,role) VALUES(?,?,'reviewer') "
                    "ON CONFLICT(firm_id,user_id) DO UPDATE SET role='reviewer'",
                    (LOCAL_ACTOR.firm_id, persona["user_id"]),
                )
        for company in companies:
            department_id = "demo-department-" + company["id"]
            conn.execute(
                "INSERT INTO departments(id,company_id,name) VALUES(?,?,'综合业务部') ON CONFLICT(id) DO NOTHING",
                (department_id, company["id"]),
            )
            for key, role in (
                ("employee", "employee"),
                ("department", "employee"),
                ("finance", "finance"),
            ):
                conn.execute(
                    "INSERT INTO company_memberships(company_id,user_id,role,department_id) VALUES(?,?,?,?) ON CONFLICT(company_id,user_id) DO NOTHING",
                    (company["id"], PERSONAS[key]["user_id"], role, department_id),
                )
            conn.execute(
                "INSERT INTO department_approvers(firm_id,company_id,department_id,user_id) VALUES(?,?,?,?) ON CONFLICT(firm_id,department_id,user_id) DO NOTHING",
                (
                    LOCAL_ACTOR.firm_id,
                    company["id"],
                    department_id,
                    PERSONAS["department"]["user_id"],
                ),
            )
            for book in conn.execute(
                "SELECT id FROM books WHERE company_id=? AND firm_id=?",
                (company["id"], LOCAL_ACTOR.firm_id),
            ):
                conn.execute(
                    "INSERT INTO book_access(book_id,firm_id,user_id,role) VALUES(?,?,?,'editor') ON CONFLICT(book_id,user_id) DO NOTHING",
                    (book["id"], LOCAL_ACTOR.firm_id, PERSONAS["finance"]["user_id"]),
                )
                conn.execute(
                    "INSERT INTO book_access(book_id,firm_id,user_id,role) VALUES(?,?,?,'reviewer') "
                    "ON CONFLICT(book_id,user_id) DO UPDATE SET role='reviewer'",
                    (book["id"], LOCAL_ACTOR.firm_id, PERSONAS["reviewer"]["user_id"]),
                )
