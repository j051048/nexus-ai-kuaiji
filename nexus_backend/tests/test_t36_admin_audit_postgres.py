"""T36 under restricted PostgreSQL application policies."""

from test_postgres_integration import case, peer, postgres, pytestmark  # noqa: F401
from test_t36_admin_audit import verify_duty, verify_redaction, verify_rules, verify_scope


def test_pg_scope_and_redaction(case):
    verify_scope(
        case,
        case.company,
        peer(case, company_role="admin"),
        peer(case, firm_role="owner", other_firm=True),
    )
    verify_redaction(case, case.company)


def test_pg_rules_and_duties(case):
    verify_rules(case, case.company)
    verify_duty(
        case,
        case.company,
        case.book,
        peer(case, firm_role="operator", book_role="editor"),
        peer(case, company_role="admin"),
    )


def test_pg_approver_under_admin_policy(case):
    from test_t36_admin_audit import verify_approver

    verify_approver(
        case, case.company, peer(case, company_role="employee"), peer(case, company_role="admin")
    )
