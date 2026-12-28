from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from .models import (
    ArchiveConvert,
    ArchiveCreate,
    ArchiveSignatureAttach,
    ArchiveTimestampAttach,
)


def build_archive_router(actor_dependency):
    router = APIRouter(prefix="/api/books/{book_id}/archive", tags=["电子凭证档案中心"])

    def service(request: Request):
        return request.app.state.archive

    def compliance(request: Request):
        return request.app.state.archive_compliance

    @router.get("")
    def archive_list(
        book_id: str,
        period: str | None = Query(default=None, min_length=7, max_length=7),
        q: str | None = Query(default=None, max_length=100),
        actor=Depends(actor_dependency),
        archive=Depends(service),
    ):
        return archive.list(actor, book_id, period=period, q=q)

    @router.get("/readiness")
    def archive_readiness(
        book_id: str,
        actor=Depends(actor_dependency),
        archive=Depends(service),
    ):
        return archive.readiness(actor, book_id)

    @router.post("", status_code=201)
    def archive_create(
        book_id: str,
        payload: ArchiveCreate,
        actor=Depends(actor_dependency),
        archive=Depends(service),
    ):
        return archive.create(actor, book_id, payload)

    @router.get("/{archive_id}")
    def archive_detail(
        book_id: str,
        archive_id: str,
        category: str | None = Query(default=None, max_length=40),
        state: str | None = Query(default=None, max_length=40),
        q: str | None = Query(default=None, max_length=100),
        actor=Depends(actor_dependency),
        archive=Depends(service),
    ):
        return archive.detail(actor, book_id, archive_id, category=category, state=state, q=q)

    def inspection(request: Request, archive=Depends(service)):
        from .audit_pack import AuditPack

        return AuditPack(archive, request.app.state.attachment_store)

    @router.get("/{archive_id}/audit-pack")
    def inspection_preview(
        book_id: str,
        archive_id: str,
        actor=Depends(actor_dependency),
        packet=Depends(inspection),
    ):
        return packet.preview(actor, book_id, archive_id)

    @router.get("/{archive_id}/audit-pack/download")
    def inspection_download(
        book_id: str,
        archive_id: str,
        fingerprint: str = Query(pattern=r"^[0-9a-f]{64}$"),
        actor=Depends(actor_dependency),
        packet=Depends(inspection),
    ):
        return Response(
            packet.download(actor, book_id, archive_id, fingerprint),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="audit-pack.zip"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            },
        )

    @router.get("/{archive_id}/download")
    def archive_download(
        book_id: str,
        archive_id: str,
        actor=Depends(actor_dependency),
        archive=Depends(service),
    ):
        content = archive.download(actor, book_id, archive_id)
        # Archive IDs are server-generated UUIDs; use a constant attachment name.
        return Response(
            content,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="voucher-archive.zip"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @router.post("/{archive_id}/compliance/convert", status_code=201)
    def archive_convert(
        book_id: str,
        archive_id: str,
        payload: ArchiveConvert,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        return service.convert(actor, book_id, archive_id, payload)

    @router.post("/{archive_id}/compliance/signatures", status_code=201)
    def archive_signature_attach(
        book_id: str,
        archive_id: str,
        payload: ArchiveSignatureAttach,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        return service.attach_signature(actor, book_id, archive_id, payload)

    @router.post("/{archive_id}/compliance/timestamps", status_code=201)
    def archive_timestamp_attach(
        book_id: str,
        archive_id: str,
        payload: ArchiveTimestampAttach,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        return service.attach_timestamp(actor, book_id, archive_id, payload)

    @router.post("/{archive_id}/compliance/verify")
    def archive_verify(
        book_id: str,
        archive_id: str,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        return service.verify(actor, book_id, archive_id)

    @router.get("/{archive_id}/compliance")
    def archive_compliance_detail(
        book_id: str,
        archive_id: str,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        return service.detail(actor, book_id, archive_id)

    @router.get("/{archive_id}/compliance/conversions/{conversion_id}/download")
    def archive_conversion_download(
        book_id: str,
        archive_id: str,
        conversion_id: str,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        artifact = service.download_artifact(actor, book_id, archive_id, conversion_id)
        return Response(
            artifact["content"],
            media_type=artifact["media_type"],
            headers={
                "Content-Disposition": f'attachment; filename="{artifact["filename"]}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @router.get("/{archive_id}/compliance/recovery")
    def archive_recovery_export(
        book_id: str,
        archive_id: str,
        actor=Depends(actor_dependency),
        service=Depends(compliance),
    ):
        bundle = service.export_recovery(actor, book_id, archive_id)
        return Response(
            bundle["content"],
            media_type=bundle["media_type"],
            headers={
                "Content-Disposition": f'attachment; filename="{bundle["filename"]}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    return router
