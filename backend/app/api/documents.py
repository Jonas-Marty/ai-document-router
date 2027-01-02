from urllib.parse import quote

from fastapi import APIRouter, Query
from fastapi.responses import Response, StreamingResponse

from app.deps import AppSettingsDep, CurrentUserDep, SessionDep, WebDavDep
from app.jobs import poller
from app.schemas import (
    ApproveRequest,
    DocumentRead,
    DocumentResponse,
    EmailRead,
    HistoryEntryRead,
    LocalOpenRead,
    RegenerateRequest,
    RetriedResponse,
    RoutedResponse,
    SimilarDocumentRead,
)
from app.services import cashflow as cashflow_service
from app.services import documents as documents_service
from app.services import duplicates, emails, locate
from app.services import router as router_service
from app.services.audit import Actor

router = APIRouter()


@router.post("/documents/retry-failed")
def retry_failed_proposals(session: SessionDep, user: CurrentUserDep) -> RetriedResponse:
    """Queue a fresh proposal for every document whose last one failed.

    Declared above `/documents/{document_id}` so the literal path wins the match. Same
    asynchronous contract as the single-document regenerate: this only resets status, and
    the poller does the work on its next tick.
    """
    retried = documents_service.retry_failed_proposals(
        session, user.id, actor=Actor.from_user(user)
    )
    poller.kick()
    return RetriedResponse(retried=retried)


@router.get("/documents/{document_id}")
def read_document(document_id: str, session: SessionDep, user: CurrentUserDep) -> DocumentRead:
    document = documents_service.get_document(session, user.id, document_id)
    return documents_service.to_read_schema(session, document)


@router.get("/documents/{document_id}/content")
def read_document_content(
    document_id: str, session: SessionDep, user: CurrentUserDep, webdav: WebDavDep
) -> Response:
    """Stream the file's bytes, or its OCR'd copy when one is waiting to be filed.

    locate.read resolves the first chunk before the response starts. Otherwise a missing file
    would raise only after the 200 headers were already on the wire -- the browser would see
    a truncated body instead of a 404.
    """
    document = documents_service.get_document(session, user.id, document_id)
    # The name it has now: a filed document opened from a re-scan note shows as filed.
    filename = quote(document.webdav_path.rsplit("/", 1)[-1])
    # Browsers disagree on what to do with an email opened in a tab; the preview has its own
    # endpoint, so this one only ever hands the file over.
    disposition = "attachment" if emails.is_email(document.mime_type) else "inline"
    headers = {"Content-Disposition": f"{disposition}; filename*=UTF-8''{filename}"}

    copy = documents_service.searchable_copy(document)
    if copy is not None:
        return Response(copy, media_type=document.mime_type, headers=headers)

    chunks = locate.read(session, webdav, document)
    return StreamingResponse(chunks, media_type=document.mime_type, headers=headers)


@router.get("/documents/{document_id}/email")
def read_document_email(
    document_id: str, session: SessionDep, user: CurrentUserDep, webdav: WebDavDep
) -> EmailRead:
    document = documents_service.get_document(session, user.id, document_id)
    return documents_service.read_email(session, webdav, document)


@router.post("/documents/{document_id}/open-locally")
def open_document_locally(
    document_id: str, session: SessionDep, user: CurrentUserDep, webdav: WebDavDep
) -> LocalOpenRead:
    document = documents_service.get_document(session, user.id, document_id)
    return LocalOpenRead(url=documents_service.local_open_url(session, webdav, document))


@router.get("/documents/{document_id}/similar")
def read_similar(
    document_id: str, session: SessionDep, user: CurrentUserDep
) -> list[SimilarDocumentRead]:
    document = documents_service.get_document(session, user.id, document_id)
    return duplicates.find_by_text(session, document)


@router.get("/documents/{document_id}/similar-names")
def read_similar_names(
    document_id: str,
    session: SessionDep,
    user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
    folder_path: str = Query(...),
    name: str = Query(...),
    sender: str = Query(...),
) -> list[SimilarDocumentRead]:
    document = documents_service.get_document(session, user.id, document_id)
    return duplicates.find_by_name(
        session, webdav, app_settings, document, folder_path, name, sender
    )


@router.post("/documents/{document_id}/regenerate")
def regenerate_proposal(
    document_id: str,
    session: SessionDep,
    user: CurrentUserDep,
    payload: RegenerateRequest | None = None,
) -> DocumentResponse:
    """Queue a fresh proposal.

    Asynchronous: the document goes back to `proposal_status=pending` and the poller picks
    it up. SPEC 8.8 already specifies a "Waiting for the AI proposal" skeleton, so the UI is
    built to wait, and this keeps the request off a call that can take 60s with its retry.
    """
    chosen = payload or RegenerateRequest()
    document = documents_service.request_regenerate(
        session,
        user.id,
        document_id,
        actor=Actor.from_user(user),
        configuration_id=chosen.configuration_id,
    )
    # Someone is watching the screen for this one; do not make them wait out the interval.
    poller.kick()
    return DocumentResponse(document=documents_service.to_read_schema(session, document))


@router.post("/documents/{document_id}/approve")
def approve_document(
    document_id: str,
    payload: ApproveRequest,
    session: SessionDep,
    user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
) -> RoutedResponse:
    """File the document. Synchronous, because the user is waiting on the result."""
    document, entry = router_service.approve(
        session,
        webdav,
        app_settings,
        document_id,
        final_name=payload.final_name,
        final_folder_path=payload.final_folder_path,
        document_date=payload.document_date,
        name_fields=payload.name_fields.model_dump() if payload.name_fields else None,
        remember_sender=payload.remember_sender,
        remember_account=payload.remember_account,
        actor=Actor.from_user(user),
    )
    cashflow_link = None
    if payload.cashflow_transaction_id:
        cashflow_link = cashflow_service.link_after_filing(
            session,
            webdav,
            app_settings,
            document.id,
            payload.cashflow_transaction_id,
            description=payload.cashflow_description,
            actor=Actor.from_user(user),
        )
        session.refresh(document)
    statement_import = None
    if payload.statement_import:
        statement_import = cashflow_service.import_after_filing(
            session,
            webdav,
            app_settings,
            document.id,
            payload.statement_import,
            actor=Actor.from_user(user),
        )
        session.refresh(document)
    return RoutedResponse(
        document=documents_service.to_read_schema(session, document),
        history_entry=HistoryEntryRead.from_model(entry),
        cashflow_link=cashflow_link,
        statement_import=statement_import,
    )


@router.post("/documents/{document_id}/skip")
def skip_document(document_id: str, session: SessionDep, user: CurrentUserDep) -> DocumentResponse:
    document = router_service.skip(session, user.id, document_id, actor=Actor.from_user(user))
    return DocumentResponse(document=documents_service.to_read_schema(session, document))


@router.post("/documents/{document_id}/trash")
def trash_document(
    document_id: str,
    session: SessionDep,
    user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
) -> RoutedResponse:
    """Move to the trash folder. There is no delete path anywhere in this codebase."""
    document, entry = router_service.trash(
        session, webdav, app_settings, document_id, actor=Actor.from_user(user)
    )
    return RoutedResponse(
        document=documents_service.to_read_schema(session, document),
        history_entry=HistoryEntryRead.from_model(entry),
    )
