"""Reading documents and asking for a fresh analysis."""

from urllib.parse import quote

from sqlmodel import Session, col, or_, select

from app.models import (
    AiConfiguration,
    AppSettings,
    AuditAction,
    Document,
    DocumentStatus,
    HistoryAction,
    HistoryEntry,
    OcrStatus,
    Proposal,
    ProposalStatus,
    Reading,
)
from app.schemas import (
    AIProposalRead,
    DocumentRead,
    DocumentReadingRead,
    EmailAttachmentRead,
    EmailRead,
    LastFiledRead,
    NameFieldsBody,
    PaymentRead,
    SameFileRead,
    StatementRead,
)
from app.services import (
    ai,
    audit,
    configurations,
    emails,
    locate,
    naming,
    progress,
    searchable,
)
from app.services import settings as settings_service
from app.services.audit import Actor
from app.services.errors import NotFoundError, ValidationError
from app.services.extraction import extension_of
from app.services.times import to_storage, to_utc_aware, utc_now
from app.services.webdav import WebDavService

QUEUED_STATUSES = (DocumentStatus.pending, DocumentStatus.skipped)


def get_document(session: Session, user_id: str, document_id: str) -> Document:
    """Someone else's document is as missing as a deleted one: 404, never 403, so an id
    cannot be used to find out that a document exists (SPEC 6.5)."""
    document = session.get(Document, document_id)
    if document is None or document.user_id != user_id:
        raise NotFoundError("That document no longer exists.")
    return document


def searchable_copy(document: Document) -> bytes | None:
    """The OCR'd copy waiting to be filed in place of a scan, if there is one.

    The review preview shows this rather than the original so a scan that came in without
    a text layer is selectable there too. It is the same page images with invisible text
    added (searchable.py), so nothing the reviewer sees differs from what gets filed.
    """
    if document.ocr_status is not OcrStatus.ready:
        return None
    return searchable.load(document.content_hash)


def nextcloud_link(webdav_base_url: str, path: str, file_id: str | None) -> str:
    """A file's page in Nextcloud, built as Cash-Flow builds its own: the /f/<fileid>
    permalink, which survives renames, else the folder view."""
    base = webdav_base_url.split("/remote.php", 1)[0].rstrip("/")
    if file_id:
        return f"{base}/f/{quote(file_id, safe='')}"
    folder, _, name = path.rpartition("/")
    return f"{base}/apps/files/?dir={quote(folder or '/', safe='')}&scrollto={quote(name, safe='')}"


def nextcloud_url(session: Session, document: Document) -> str | None:
    """Where to open the document in Nextcloud. None when there is nothing to open there: the
    file is gone, or the server is not addressed as a Nextcloud."""
    base = settings_service.get_settings(session, document.user_id).webdav_base_url or ""
    if document.gone_since is not None or "/remote.php" not in base:
        return None
    return nextcloud_link(base, document.webdav_path, document.file_id)


def local_open_url(session: Session, webdav: WebDavService, document: Document) -> str:
    """A one-time link that has the Nextcloud desktop client open its synced copy."""
    # The client looks the file up by path, so the path must be today's.
    locate.follow(session, webdav, document)
    if document.gone_since is not None:
        raise NotFoundError("This file is no longer in Nextcloud.")
    return webdav.local_open_url(document.webdav_path)


def read_email(session: Session, webdav: WebDavService, document: Document) -> EmailRead:
    """What the review preview shows of an email. Its HTML is as untrusted as when it was
    sent: the browser puts it in a frame that runs nothing and loads nothing."""
    if not emails.is_email(document.mime_type):
        raise NotFoundError("This document isn't an email.")
    try:
        email = emails.parse(b"".join(locate.read(session, webdav, document)))
    except emails.EmailUnreadable as exc:
        raise ValidationError(str(exc)) from exc
    return EmailRead(
        subject=email.subject,
        sender=email.sender,
        to=email.to,
        cc=email.cc,
        sent_at=to_utc_aware(email.sent_at) if email.sent_at else None,
        html=emails.html_with_images(email) or None,
        text=email.text,
        attachments=[
            EmailAttachmentRead(name=item.name, size_bytes=len(item.data))
            for item in emails.listed_attachments(email)
        ],
    )


def proposal_fields(proposal: Proposal) -> dict[str, str | None] | None:
    """The proposal's name fields, or None for a free name from before fields existed."""
    if proposal.sender is None or proposal.title is None:
        return None
    return naming.NameFields(
        sender=proposal.sender,
        title=proposal.title,
        account=proposal.account,
        period=proposal.period,
        number=proposal.number,
    ).to_json()


def _fields_body(fields: dict[str, str | None] | None) -> NameFieldsBody | None:
    return NameFieldsBody.model_validate(fields) if fields else None


def read_proposal(session: Session, document_id: str) -> AIProposalRead | None:
    proposal = session.exec(select(Proposal).where(Proposal.document_id == document_id)).first()
    if proposal is None:
        return None
    return AIProposalRead(
        suggested_name=proposal.suggested_name,
        fields=_fields_body(proposal_fields(proposal)),
        payment=(
            PaymentRead(
                amount=proposal.amount, currency=proposal.currency, due_date=proposal.due_date
            )
            if proposal.amount is not None or proposal.due_date is not None
            else None
        ),
        statement=_statement_read(proposal),
        target_folder_path=proposal.target_folder_path,
        document_date=proposal.document_date,
        confidence_score=proposal.confidence_score,
        reasoning_text=proposal.reasoning_text,
        model_name=proposal.model_name,
        connection_name=proposal.endpoint_name,
        configuration_name=proposal.configuration_name,
        reading_label=proposal.reading_label,
        prompt_text=proposal.prompt_text,
        system_prompt=proposal.system_prompt or ai.SYSTEM_PROMPT,
    )


def _statement_read(proposal: Proposal) -> StatementRead | None:
    if proposal.statement_kind == "bank":
        return StatementRead(kind="bank")
    return StatementRead(kind="card") if proposal.statement_kind == "card" else None


def last_filed(session: Session, document: Document) -> LastFiledRead | None:
    """How an open document was filed before it was reverted, while that is still the newest
    thing known about it: a fresh analysis afterwards wins (SPEC 6.4)."""
    if document.status not in (DocumentStatus.pending, DocumentStatus.skipped):
        return None
    entry = session.exec(
        select(HistoryEntry)
        .where(HistoryEntry.document_id == document.id)
        .order_by(col(HistoryEntry.processed_at).desc())
    ).first()
    if entry is None or entry.action is not HistoryAction.moved:
        return None
    proposal = session.exec(select(Proposal).where(Proposal.document_id == document.id)).first()
    if proposal is not None and proposal.created_at > entry.processed_at:
        return None
    stem = entry.final_filename
    extension = extension_of(document.original_filename)
    if extension and stem.endswith(extension):
        stem = stem[: -len(extension)]
    return LastFiledRead(
        final_folder_path=entry.final_folder_path,
        final_name=stem,
        name_fields=_fields_body(entry.name_fields),  # type: ignore[arg-type]
    )


def earlier_copy(session: Session, app_settings: AppSettings, content_hash: str) -> Document | None:
    """The document these exact bytes were found as before, if any.

    Matched on the hash it was found with as well as the current one: a scan filed with a
    grafted text layer has a new content_hash, but the scanner's original may be dropped in
    again. One with a proposal is preferred, since that is what can be reused; among those,
    the most recent. Only the owner's documents, ever (SPEC 6.5), and none outside today's
    folders: its proposal was made for a setup the owner has moved away from.
    """
    known = session.exec(
        select(Document).where(
            Document.user_id == app_settings.user_id,
            or_(Document.original_hash == content_hash, Document.content_hash == content_hash),
        )
    ).all()
    candidates = [
        document
        for document in known
        if settings_service.in_current_folders(app_settings, document.webdav_path)
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda d: (d.proposal_status is ProposalStatus.ready, d.discovered_at),
    )


def reuse_analysis(session: Session, document: Document, earlier: Document) -> bool:
    """Give a newly found document the proposal of an earlier one with the same bytes.

    The model would read the same pages and be asked the same question, so it is not asked
    again; Re-analyse is still there for a different answer. The copy is new, dated now, so
    it is this document's own from here on. Returns whether a proposal was copied.
    """
    document.same_file_as_id = earlier.id
    source = session.exec(select(Proposal).where(Proposal.document_id == earlier.id)).first()
    if source is None or earlier.proposal_status is not ProposalStatus.ready:
        return False
    now = to_storage(utc_now())
    session.add(
        Proposal.model_validate(
            source.model_dump(exclude={"id", "document_id", "created_at"})
            | {"document_id": document.id, "created_at": now}
        )
    )
    document.proposal_status = ProposalStatus.ready
    document.proposal_error = None
    document.analysed_at = now
    return True


def same_file_as(session: Session, document: Document) -> SameFileRead | None:
    if document.same_file_as_id is None:
        return None
    earlier = session.get(Document, document.same_file_as_id)
    if earlier is None or earlier.user_id != document.user_id:
        return None
    # Asked again here: the folders may have changed since the link was made.
    app_settings = settings_service.get_settings(session, document.user_id)
    if not settings_service.in_current_folders(app_settings, earlier.webdav_path):
        return None
    return SameFileRead(
        id=earlier.id,
        original_filename=earlier.original_filename,
        status=earlier.status,
        path=earlier.webdav_path,
        discovered_at=earlier.discovered_at,
        gone=earlier.gone_since is not None,
    )


def to_read_schema(session: Session, document: Document) -> DocumentRead:
    reading = session.get(Reading, document.reading_id) if document.reading_id else None
    picked = (
        session.get(AiConfiguration, document.configuration_id)
        if document.configuration_id
        else None
    )
    proposal = read_proposal(session, document.id)
    if proposal is not None and emails.is_email(document.mime_type):
        # Cash-Flow is given the filed file, and it reads statements, not mails that bring one.
        proposal.statement = None
    return DocumentRead.from_models(
        document,
        proposal,
        progress.stage_of(document.id),
        reading=DocumentReadingRead(label=reading.label, text=reading.text) if reading else None,
        configuration_name=picked.name if picked and picked.user_id == document.user_id else None,
        last_filed=last_filed(session, document),
        same_file_as=same_file_as(session, document),
        nextcloud_url=nextcloud_url(session, document),
    )


def request_regenerate(
    session: Session,
    user_id: str,
    document_id: str,
    *,
    actor: Actor,
    configuration_id: str | None = None,
) -> Document:
    """Queue a fresh analysis. The poller does the work; this only resets the status.

    With `configuration_id` the document is analysed with that configuration from now on;
    the default's id clears the pick (SPEC 6.3a). Checked against the user here, so the
    poller never sees an id that is not theirs.
    """
    document = get_document(session, user_id, document_id)
    label = ""
    if configuration_id is not None:
        configuration = configurations.get_configuration(session, user_id, configuration_id)
        label = f" with '{configuration.name}'"
        document.configuration_id = None if configuration.is_default else configuration.id
    document.proposal_status = ProposalStatus.pending
    document.proposal_error = None
    document.waiting_reason = None
    document.analysis_requested = True
    session.add(document)
    audit.record(
        session,
        AuditAction.document_regenerate_requested,
        actor=actor,
        document_id=document.id,
        summary=f"Asked for a new proposal for {document.original_filename}{label}",
    )
    session.commit()
    session.refresh(document)
    return document


def retry_failed_proposals(session: Session, user_id: str, *, actor: Actor) -> int:
    """Put every failed proposal in the queue back to pending. Returns how many moved.

    The poller only ever looks at `pending` documents, so a proposal that failed stays failed
    for good -- which is right for a per-document problem, but wrong for the common case,
    where the *configuration* was the problem and one fix in Settings makes every one of them
    retryable at once. Without this the only route back is opening all of them one at a time
    and pressing Try again on each.

    Documents that failed for a reason no setting can change (no text layer) are included
    rather than filtered out: telling those apart means parsing `proposal_error` prose, and
    they re-fail on extraction without costing an LLM call.
    """
    failed = session.exec(
        select(Document)
        .where(Document.user_id == user_id)
        .where(Document.proposal_status == ProposalStatus.failed)
        # A document that has already been filed keeps its proposal_status; retrying those
        # would burn LLM calls on documents nobody is going to review again.
        .where(Document.status.in_(QUEUED_STATUSES))  # type: ignore[attr-defined]
    ).all()

    for document in failed:
        document.proposal_status = ProposalStatus.pending
        document.proposal_error = None
        document.analysis_requested = True
        session.add(document)
    audit.record(
        session,
        AuditAction.documents_retry_failed,
        actor=actor,
        summary=f"Retried {len(failed)} failed proposal{'' if len(failed) == 1 else 's'}",
        details={"count": len(failed), "document_ids": [document.id for document in failed]},
    )
    session.commit()
    return len(failed)
