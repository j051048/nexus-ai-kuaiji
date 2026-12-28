from test_fsc_r01_r02_postgres import pg, prepare, pytestmark  # noqa: F401
from test_fsc_r08_batches import verify_batches


def test_monthly_batches_and_revision_scope(pg, tmp_path):
    verify_batches(prepare(pg, tmp_path))
