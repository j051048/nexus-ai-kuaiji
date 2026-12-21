from fastapi import APIRouter, Depends, Query, Request

from .store import Command, Start
from . import memory, notices


def kernel_router(actor_dependency):
    router = APIRouter(prefix="/api/agent-runtime", tags=["只读调查"])

    def runtime(request: Request):
        return request.app.state.kernel

    @router.post("/runs/{rid}/corrections")
    def propose(
        rid: str, body: memory.Correction, actor=Depends(actor_dependency), rt=Depends(runtime)
    ):
        return memory.propose(rt, actor, rid, body)

    @router.get("/books/{book_id}/templates")
    def catalog(book_id: str, actor=Depends(actor_dependency), rt=Depends(runtime)):
        return memory.catalog(rt, actor, book_id)

    @router.post("/books/{book_id}/templates/{tid}")
    def decide(
        book_id: str,
        tid: str,
        body: memory.Decision,
        actor=Depends(actor_dependency),
        rt=Depends(runtime),
    ):
        return memory.decide(rt, actor, book_id, tid, body)

    @router.post("/books/{book_id}/inspections/{item_id}", status_code=202)
    def from_inspection(
        book_id: str, item_id: str, actor=Depends(actor_dependency), rt=Depends(runtime)
    ):
        return notices.launch(rt, actor, book_id, item_id)

    @router.get("/books/{book_id}/inspections")
    def inspection_available(book_id: str, actor=Depends(actor_dependency), rt=Depends(runtime)):
        if not notices.enabled() or book_id not in rt.enabled():
            return {"enabled": False}
        from ..accounting.access import AccessControl

        with rt.db.transaction(actor=actor) as conn:
            AccessControl().book(conn, actor, book_id, "edit")
            AccessControl().book(conn, actor, book_id, "review")
        return {"enabled": True}

    @router.get("/capabilities")
    def capabilities(
        company_id: str,
        book_id: str | None = None,
        actor=Depends(actor_dependency),
        rt=Depends(runtime),
    ):
        return {"items": rt.capabilities(actor, company_id, book_id)}

    @router.get("/options")
    def options(
        book_id: str,
        period: str,
        role: str | None = Query(
            default=None, pattern="^(business|bank|tplus_receipt|tplus_report)$"
        ),
        query: str = Query(default="", max_length=100),
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        rt=Depends(runtime),
    ):
        return rt.options(actor, book_id, period, role=role, query=query, offset=offset)

    @router.get("/runs/{rid}/handoff")
    def handoff(rid: str, version: int, actor=Depends(actor_dependency), rt=Depends(runtime)):
        return rt.handoff(actor, rid, version)

    @router.get("/runs/{rid}/replay")
    def replay(rid: str, actor=Depends(actor_dependency), rt=Depends(runtime)):
        return rt.replay(actor, rid)

    @router.get("/runs")
    def recent(
        book_id: str | None = None,
        company_id: str | None = None,
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        rt=Depends(runtime),
    ):
        rows = rt.recent(actor, book_id, company_id=company_id, offset=offset, limit=21)
        return {"items": rows[:20], "more": len(rows) > 20}

    @router.post("/runs", status_code=202)
    def start(body: Start, actor=Depends(actor_dependency), rt=Depends(runtime)):
        return rt.start(actor, body)

    @router.get("/runs/{rid}")
    def get(rid: str, actor=Depends(actor_dependency), rt=Depends(runtime)):
        return rt.get(actor, rid)

    @router.get("/runs/{rid}/events")
    def events(
        rid: str,
        after: int = Query(default=0, ge=0),
        actor=Depends(actor_dependency),
        rt=Depends(runtime),
    ):
        return {"items": rt.events(actor, rid, after)}

    def handler(op):
        def issue(rid: str, body: Command, actor=Depends(actor_dependency), rt=Depends(runtime)):
            return rt.command(actor, rid, op, body)

        return issue

    for op in ("input", "cancel", "takeover"):
        router.add_api_route(
            "/runs/{rid}/" + op, handler(op), methods=["POST"], name="kernel_" + op
        )

    return router
