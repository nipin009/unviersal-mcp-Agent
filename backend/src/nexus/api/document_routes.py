"""Upload files (PDF, pictures, Office, text) and manage them. Each user sees only their own."""

from __future__ import annotations

import uuid
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status

from nexus.api.deps import owned_thread, runtime, take_daily
from nexus.documents.formats import detect
from nexus.documents.library import DocumentLibrary
from nexus.documents.pdf import DocumentError
from nexus.security.auth import CurrentUser

router = APIRouter(prefix="/documents", tags=["documents"])


def _library(request: Request) -> DocumentLibrary:
    lib = runtime(request).documents
    if lib is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "document upload is unavailable (disabled, or the embedding model is not reachable)",
        )
    return lib


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload(
    user: CurrentUser,
    request: Request,
    file: Annotated[UploadFile, File()],
    thread_id: Annotated[uuid.UUID | None, Form()] = None,
) -> dict[str, Any]:
    lib = _library(request)
    if thread_id is not None:
        await owned_thread(request, user, thread_id)
    limit = runtime(request).settings.documents_max_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"the file is larger than {limit // (1024 * 1024)} MB",
        )
    name = (file.filename or "upload").replace("/", "_").replace("\\", "_").strip() or "upload"
    try:
        detect(name, data)
    except DocumentError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(exc)) from exc
    await take_daily(request, user, "upload")
    doc = await lib.create(str(user.id), str(thread_id) if thread_id else None, name, data)
    return doc.as_dict()


@router.get("")
async def list_documents(
    user: CurrentUser, request: Request, thread_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    docs = await _library(request).catalog(str(user.id), str(thread_id) if thread_id else None)
    return [d.as_dict() for d in docs]


@router.get("/{doc_id}")
async def get_document(doc_id: uuid.UUID, user: CurrentUser, request: Request) -> dict[str, Any]:
    doc = await _library(request).get(str(user.id), str(doc_id))
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return doc.as_dict()


@router.get("/{doc_id}/image")
async def get_image(doc_id: uuid.UUID, user: CurrentUser, request: Request) -> Response:
    """The picture of an image upload (for previews in the chat)."""
    data = await _library(request).image(str(user.id), str(doc_id))
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no picture for this document")
    return Response(
        data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"}
    )


@router.get("/{doc_id}/file")
async def get_file(doc_id: uuid.UUID, user: CurrentUser, request: Request) -> Response:
    """The file as uploaded, to open (PDF, text) or download (Office)."""
    lib = _library(request)
    doc = await lib.get(str(user.id), str(doc_id))
    found = await lib.original(str(user.id), str(doc_id)) if doc is not None else None
    if doc is None or found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the original file is not kept")
    content_type, data = found
    return Response(
        data,
        media_type=content_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(doc.filename)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("/{doc_id}/text")
async def get_text(doc_id: uuid.UUID, user: CurrentUser, request: Request) -> dict[str, Any]:
    """The text read from the file, page by page (for files whose original isn't kept)."""
    pages = await _library(request).page_texts(str(user.id), str(doc_id))
    if pages is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return {"pages": pages}


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(doc_id: uuid.UUID, user: CurrentUser, request: Request) -> Response:
    if not await _library(request).delete(str(user.id), str(doc_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
