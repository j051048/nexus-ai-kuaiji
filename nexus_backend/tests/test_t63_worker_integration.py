from types import SimpleNamespace
from contextlib import nullcontext
from app.jobs.worker import QueueWorker


def test_maintenance_runs_one_inspection_only_while_active(monkeypatch):
    seen = []
    worker = SimpleNamespace(
        queue=SimpleNamespace(
            db=object(),
            automation=SimpleNamespace(resume_pending=lambda: None),
            worker_transaction=lambda: nullcontext(None),
        ),
        worker_id="local-test",
        _operations=SimpleNamespace(heartbeat=lambda *a: None, refresh_pending=lambda *_: None),
    )
    monkeypatch.setattr("app.exception_pool.inspections.inspect_one", seen.append)
    QueueWorker.maintenance(worker, stopped=True)
    assert not seen
    QueueWorker.maintenance(worker)
    assert seen == [worker.queue.db]
