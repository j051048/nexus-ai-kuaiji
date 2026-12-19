from test_postgres_integration import case, peer, postgres, pytestmark  # noqa: F401
from test_t34_admin_settings import exercise_sources, exercise_presets


def test_admin_config_under_restricted_role(case):
    people = [
        peer(case, company_role="admin"),
        case.reviewer,
        peer(case, firm_role="owner", other_firm=True),
    ]
    exercise_sources(case.db, case.actor, case.company, people)
    for actor in people:
        with case.db.transaction(actor=actor) as conn:
            assert not conn.execute(
                "SELECT version FROM admin_source_settings WHERE company_id=?", (case.company,)
            ).fetchall()
    exercise_presets(case.db, case.actor, case.company, peer(case, firm_role="admin"), people)


def test_mapping_preview_under_restricted_role(case):
    from test_t01_t08_workspace_postgres import _case
    from test_t35_mapping_impact import exercise_impact

    exercise_impact(_case(case.db))
