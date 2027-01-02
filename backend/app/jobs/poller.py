"""Scan the watch folder, OCR what needs it, and generate proposals.

SPEC 6.2 rule 4 is the important one: the poller only ever reads. It never moves or deletes
anything -- filing happens when the user approves, not here. The OCR phase keeps that rule:
it writes the searchable copy it produces to the data volume, not to WebDAV. Uploading it
is approve's job, after the move that puts the document where it belongs.

Every phase is capped per tick. A first run against a populated watch folder (the target
Nextcloud has 52 scans sitting in it) would otherwise download every file and make one LLM
call per document inside a single job run, while `max_instances=1` blocks the next tick.
"""

import logging
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import ColumnElement, and_, or_
from sqlmodel import Session, col, select

from app import db, log
from app.config import settings as config
from app.models import (
    AppSettings,
    AuditAction,
    Document,
    DocumentStatus,
    OcrStatus,
    ProposalStatus,
)
from app.services import (
    analysis,
    audit,
    documents,
    extraction,
    lab,
    locate,
    metrics,
    searchable,
)
from app.services import settings as settings_service
from app.services.documents import QUEUED_STATUSES
from app.services.errors import AppError, ValidationError, WebDAVConflict
from app.services.extraction import ExtractedDocument, extension_of
from app.services.paths import is_within, normalize_path
from app.services.times import to_storage, utc_now
from app.services.webdav import WebDavEntry, WebDavService, build_client, parent_of

logger = logging.getLogger(__name__)

# Everything the poller does, it does on nobody's direct instruction.
SYSTEM = audit.Actor.system()

# SPEC 6.2 rule 3: extensions that mean "still being written".
PARTIAL_SUFFIXES = (".part", ".tmp", ".crdownload", ".filepart")

_scheduler: BackgroundScheduler | None = None
JOB_ID = "poll_watch_folder"

# A tick and a check someone asked for must not both record the same new file. One per user,
# so nobody waits for someone else's slow Nextcloud.
_ingest_locks: dict[str, threading.Lock] = {}


def _ingest_lock(user_id: str) -> threading.Lock:
    # setdefault is atomic, so two threads asking first still share one lock.
    return _ingest_locks.setdefault(user_id, threading.Lock())


def start_scheduler() -> None:
    """Start the interval job. No-op when disabled."""
    global _scheduler
    if not config.poller_enabled:
        logger.info("Poller disabled; not scheduling.")
        return
    if _scheduler is not None:
        return

    _scheduler = BackgroundScheduler()
    _scheduler.add_job(
        run_once,
        "interval",
        seconds=config.poll_interval_seconds,
        # A slow LLM call must not let ticks stack up on top of each other.
        max_instances=1,
        coalesce=True,
        id=JOB_ID,
    )
    _scheduler.start()
    logger.info("Poller started, every %ss.", config.poll_interval_seconds)


def kick() -> None:
    """Run the next tick now rather than at the end of the interval.

    For a person who just asked for something and is watching the screen. A tick that is
    already running is left alone: max_instances=1 skips the extra run, and documents it has
    not reached yet are still picked up by it or by the next one.
    """
    if _scheduler is None:
        return
    job = _scheduler.get_job(JOB_ID)
    if job is not None:
        job.modify(next_run_time=datetime.now(UTC))


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def run_once() -> None:
    """One full tick, one pass per connected user. Never raises -- a failing tick must not
    kill the scheduler, and one user's unreachable Nextcloud must not stall everyone else's."""
    started = time.monotonic()
    ingested = ocred_count = ready = failed = 0
    with log.bound(f"tick={log.new_id()}"):
        try:
            with Session(db.engine) as session:
                user_ids = connected_users(session)
                if not user_ids:
                    logger.debug("Nobody has connected a Nextcloud yet; skipping tick.")
                    metrics.poller_ticks.labels("skipped").inc()
                    return
                for user_id in user_ids:
                    counts = _run_for_user(session, user_id)
                    ingested += counts[0]
                    ocred_count += counts[1]
                    ready += counts[2]
                    failed += counts[3]
                searchable.prune(config.ocr_cache_max_age_days)
                audit.prune(session, config.audit_retention_days)
        except Exception:
            logger.exception("Poller tick failed.")
            metrics.poller_ticks.labels("failed").inc()
            return

        elapsed = time.monotonic() - started
        metrics.poller_ticks.labels("ok").inc()
        metrics.poller_tick_duration.observe(elapsed)
        metrics.poller_last_tick.set_to_current_time()

        # Quiet when idle: a tick a minute that found nothing would otherwise be most of the
        # INFO log, and bury the ticks that actually did something.
        busy = ingested or ocred_count or ready or failed
        logger.log(
            logging.INFO if busy else logging.DEBUG,
            "Tick done in %.1fs: ingested %d, OCR %d, proposals %d ready / %d failed.",
            elapsed,
            ingested,
            ocred_count,
            ready,
            failed,
        )


def connected_users(session: Session) -> list[str]:
    """Users with a Nextcloud connection to work on. Nobody else has anything to poll."""
    rows = session.exec(
        select(AppSettings.user_id)
        .where(AppSettings.webdav_base_url != "")
        .where(AppSettings.webdav_password_encrypted.is_not(None))  # type: ignore[union-attr]
        .order_by(AppSettings.user_id)
    ).all()
    return list(rows)


def _run_for_user(session: Session, user_id: str) -> tuple[int, int, int, int]:
    """Ingest, OCR and propose for one user. Returns (ingested, ocred, ready, failed)."""
    # Appended to the tick's tag rather than replacing it, so a line still says which tick.
    with log.bound(f"{log.context_var.get()} user={user_id[:8]}".strip()):
        try:
            app_settings = settings_service.get_settings(session, user_id)
            service = build_service(session, app_settings)
            # Carry the bytes we just read straight into the proposal step, so a document
            # ingested this tick is not downloaded a second time to extract the same text.
            with _ingest_lock(user_id):
                fresh = ingest(session, service, app_settings)
            ingested = len(fresh)
            # Before proposals, not after: a document we just OCR'd has text for the
            # first time, and the whole point is that its proposal is built from that
            # text rather than from the "no text layer" it would otherwise be stuck with.
            ocred = ocr_pending(session, service, app_settings)
            for document_id in ocred:
                # Its cached extraction predates the text layer, so it must not be reused.
                fresh.pop(document_id, None)
            ready, failed = analysis.run_batch(session, service, app_settings, fresh)
            _follow_filed(session, service, user_id)
            # After the day's own documents, never instead of them, and on this thread so a
            # run never uses a connection at the same time (SPEC 6.4a). One interval's worth,
            # so a long run delays the next scan by at most about that much.
            lab.work(
                session,
                service,
                app_settings,
                deadline=time.monotonic() + config.poll_interval_seconds,
            )
        except Exception:
            session.rollback()
            logger.exception("Poller pass failed for one user; carrying on with the rest.")
            return 0, 0, 0, 0
    return ingested, len(ocred), ready, failed


@dataclass(frozen=True)
class CheckResult:
    found: int
    gone: int
    # Files too new to be sure they are complete; a later tick takes them in. Not every
    # partial one: an abandoned .part file would be announced forever.
    arriving: int


def check_now(session: Session, service: WebDavService, app_settings: AppSettings) -> CheckResult:
    """Look at the watch folder while the person who asked waits for the answer.

    Not just kick(): that does nothing while a tick is busy analysing, which can take
    minutes, and it cannot say what was found or that the server did not answer.
    """
    watch_folder = app_settings.watch_folder_path
    if not watch_folder:
        raise ValidationError("Set a watch folder in Settings first.")
    user_id = app_settings.user_id
    # Before the lock, not inside it: what a running tick takes in while this waits is new to
    # the person who asked, too.
    before = _queued_ids(session, user_id)
    with _ingest_lock(user_id):
        # Raises where ingest would only log, and leaves the listing cached for it.
        entries = service.list_dir(watch_folder, fresh=True)
        ingest(session, service, app_settings)
    after = _queued_ids(session, user_id)

    gone = session.exec(
        select(Document.id).where(
            Document.user_id == user_id,
            col(Document.status) == DocumentStatus.dismissed,
            col(Document.gone_since).is_not(None),
        )
    ).all()
    known = session.exec(
        select(Document.webdav_path).where(
            Document.user_id == user_id, col(Document.gone_since).is_(None)
        )
    ).all()
    arriving = {entry.path for entry in entries if not entry.is_dir and _is_recent(entry)} - set(
        known
    )
    # For the analysis, which would otherwise wait for the end of the interval.
    kick()
    return CheckResult(
        found=len(after - before), gone=len(before.intersection(gone)), arriving=len(arriving)
    )


def take_in(
    session: Session,
    service: WebDavService,
    app_settings: AppSettings,
    filename: str,
    data: bytes,
    *,
    actor: audit.Actor,
) -> tuple[Document, bool]:
    """Put an uploaded file in the watch folder and record it at once, analysis requested.

    Recorded here rather than left to the next tick, so the uploader gets the document's id
    to ask about; the age check that guards against half-written scans has nothing to guard
    here. Returns the document and whether it is new: the same bytes already waiting or filed
    are answered with that document instead of a second copy.
    """
    watch_folder = app_settings.watch_folder_path
    if not watch_folder:
        raise ValidationError("Set a watch folder in Settings first.")
    user_id = app_settings.user_id
    with _ingest_lock(user_id):
        known = _still_here(session, service, app_settings, extraction.sha256(data))
        if known is not None:
            _request_analysis(session, known)
            kick()
            return known, False

        path = _free_path(session, service, user_id, watch_folder, filename)
        service.create(path, data, extraction.guess_mime_type(filename))
        entry = service.stat(path)
        try:
            file_id = service.file_id(path)
        except AppError as exc:
            # locate finds ids later; the upload itself has succeeded.
            logger.debug("No file id for %s this time: %s", path, exc.message)
            file_id = None
        _record(session, service, app_settings, entry, watch_folder, file_id)
        # Read back rather than taken from _record: a file that was deleted while it waited
        # and is uploaded again continues its old document.
        document = session.exec(
            select(Document).where(
                Document.user_id == user_id,
                Document.webdav_path == path,
                col(Document.gone_since).is_(None),
            )
        ).first()
        if document is None:
            raise WebDAVConflict(
                "The file was uploaded but couldn't be read back. It will show up in the inbox "
                "within a few minutes."
            )
        audit.record(
            session,
            AuditAction.document_uploaded,
            actor=actor,
            document_id=document.id,
            summary=f"Uploaded {document.original_filename}",
            details={"path": path, "size_bytes": len(data)},
        )
        _request_analysis(session, document)
    session.refresh(document)
    kick()
    return document, True


def _still_here(
    session: Session, service: WebDavService, app_settings: AppSettings, content_hash: str
) -> Document | None:
    """A document with these bytes that is waiting or filed, its file confirmed to exist."""
    found = session.exec(
        select(Document)
        .where(
            Document.user_id == app_settings.user_id,
            or_(
                col(Document.content_hash) == content_hash,
                col(Document.original_hash) == content_hash,
            ),
            col(Document.status).in_((*QUEUED_STATUSES, DocumentStatus.moved)),
            col(Document.gone_since).is_(None),
        )
        .order_by(col(Document.discovered_at).desc())
    ).all()
    for document in found:
        # As everywhere else, what lies outside today's folders is from an earlier setup.
        if not settings_service.in_current_folders(app_settings, document.webdav_path):
            continue
        try:
            locate.follow(session, service, document)
        except WebDAVConflict:
            continue
        if document.gone_since is None:
            return document
    return None


def _free_path(
    session: Session, service: WebDavService, user_id: str, folder: str, filename: str
) -> str:
    """A path in the folder that neither a file nor a document has: "bill.pdf", "bill (2).pdf"."""
    extension = extension_of(filename)
    stem = filename[: -len(extension)] if extension else filename
    for number in range(1, 100):
        suffix = f" ({number})" if number > 1 else ""
        path = normalize_path(f"{folder}/{stem}{suffix}{filename[len(stem) :]}")
        if parent_of(path) != normalize_path(folder):
            raise ValidationError("That isn't a usable file name.")
        recorded = session.exec(
            select(Document.id).where(
                Document.user_id == user_id,
                Document.webdav_path == path,
                col(Document.gone_since).is_(None),
            )
        ).first()
        if recorded is None and not service.exists(path):
            return path
    raise WebDAVConflict(f"There are too many files named {filename} in the watch folder.")


def _request_analysis(session: Session, document: Document) -> None:
    """Someone is waiting for this one: analyse it even with automatic analysis off, and even
    when ingest found no text, which a vision configuration does not need."""
    if document.status in QUEUED_STATUSES and document.proposal_status is not ProposalStatus.ready:
        document.proposal_status = ProposalStatus.pending
        document.proposal_error = None
        document.analysis_requested = True
        session.add(document)
    session.commit()


def _queued_ids(session: Session, user_id: str) -> set[str]:
    return set(
        session.exec(
            select(Document.id).where(
                Document.user_id == user_id, col(Document.status).in_(QUEUED_STATUSES)
            )
        ).all()
    )


def _follow_filed(session: Session, service: WebDavService, user_id: str) -> None:
    """Housekeeping, so a server that refuses it must not cost the user the rest of the pass."""
    try:
        locate.sweep(session, service, user_id)
    except AppError as exc:
        session.rollback()
        logger.warning("Couldn't check filed documents for renames: %s", exc.message)


def build_service(session: Session, app_settings: AppSettings) -> WebDavService:
    connection = settings_service.require_connection(app_settings)
    return WebDavService(
        build_client(connection),
        settings_service.permitted_roots(session, app_settings),
        cache_namespace=connection.cache_namespace,
    )


def ingest(
    session: Session, service: WebDavService, app_settings: AppSettings
) -> dict[str, ExtractedDocument]:
    """Record new files in the watch folder.

    Returns what was extracted from each newly ingested document, keyed by document id, so
    the proposal step in the same tick can reuse it instead of re-downloading.
    """
    watch_folder = app_settings.watch_folder_path
    if not watch_folder:
        logger.debug("No watch folder set in Settings yet; nothing to ingest.")
        return {}
    try:
        entries = service.list_dir(watch_folder)
    except AppError as exc:
        logger.warning("Could not list %s: %s", watch_folder, exc.message)
        return {}

    extracted: dict[str, ExtractedDocument] = {}
    reports_ids = True
    for entry in entries:
        if len(extracted) >= config.poller_ingest_batch:
            logger.info("Ingest cap reached; remaining files wait for the next tick.")
            break
        if not _is_ready(entry):
            continue
        known = session.exec(
            select(Document).where(
                Document.user_id == app_settings.user_id,
                Document.webdav_path == entry.path,
                col(Document.gone_since).is_(None),
            )
        ).first()
        if known is not None and _was_replaced(session, service, known, entry):
            known = None
        if known is not None:
            if known.status is DocumentStatus.dismissed:
                _reopen(session, known)
            elif known.file_id is None and known.status in QUEUED_STATUSES and reports_ids:
                # Found before ids were kept.
                try:
                    known.file_id = service.file_id(entry.path)
                except AppError as exc:
                    logger.debug("No file id for %s this time: %s", entry.path, exc.message)
                    continue
                reports_ids = known.file_id is not None
                session.add(known)
                session.commit()
            continue
        try:
            file_id = service.file_id(entry.path) if reports_ids else None
        except AppError as exc:
            # Without knowing, a renamed scan could be taken for a new one. Next tick will do.
            logger.warning("Could not identify %s: %s", entry.path, exc.message)
            continue
        if file_id is not None and _follow_queued(
            session, service, app_settings.user_id, file_id, entry.path
        ):
            continue
        recorded = _record(session, service, app_settings, entry, watch_folder, file_id)
        if recorded is not None:
            document, document_text = recorded
            extracted[document.id] = document_text
    try:
        locate.check_waiting(
            session, service, app_settings.user_id, {entry.path for entry in entries}
        )
    except AppError as exc:
        session.rollback()
        logger.warning("Couldn't check for deleted scans: %s", exc.message)
    return extracted


def _was_replaced(
    session: Session, service: WebDavService, known: Document, entry: WebDavEntry
) -> bool:
    """Whether a waiting scan was deleted and a different one now has its name.

    Its size gives it away without a request per file and tick.
    """
    if known.status not in QUEUED_STATUSES or entry.size_bytes in (None, known.file_size_bytes):
        return False
    try:
        locate.follow(session, service, known)
    except AppError as exc:
        logger.debug("%s changed size: %s", entry.path, exc.message)
        return known.gone_since is not None
    if known.gone_since is not None or known.webdav_path != entry.path:
        return True
    # Edited in place. Without the new size, every later tick would ask again.
    known.file_size_bytes = entry.size_bytes
    session.add(known)
    session.commit()
    return False


def _follow_queued(
    session: Session, service: WebDavService, user_id: str, file_id: str, path: str
) -> bool:
    """Whether a file at a new path is one already known: waiting, and renamed or moved in
    Nextcloud, or deleted while it waited and now restored."""
    waiting = session.exec(
        select(Document).where(
            Document.user_id == user_id,
            Document.file_id == file_id,
            _waiting_or_gone(),
        )
    ).first()
    if waiting is None:
        return False
    _relocate(session, service, waiting, path)
    return True


def _waiting_or_gone() -> ColumnElement[bool]:
    """Open documents, and those that left the queue only because their file was deleted."""
    return or_(
        col(Document.status).in_(QUEUED_STATUSES),
        and_(
            col(Document.status) == DocumentStatus.dismissed,
            col(Document.gone_since).is_not(None),
        ),
    )


def _relocate(session: Session, service: WebDavService, document: Document, path: str) -> None:
    """One file that cannot be followed must not end the pass for every other document."""
    try:
        locate.relocate(session, service, document, path)
    except WebDAVConflict as exc:
        session.rollback()
        logger.warning("Not following %s to %s: %s", document.id, path, exc.message)


def _is_ready(entry: WebDavEntry) -> bool:
    """Whether a file looks finished rather than mid-upload (SPEC 6.2 rule 3)."""
    if entry.is_dir:
        return False
    if entry.name.lower().endswith(PARTIAL_SUFFIXES):
        return False
    if _is_recent(entry):
        logger.debug("Skipping %s: modified only just now.", entry.path)
        return False
    return True


def _is_recent(entry: WebDavEntry) -> bool:
    if entry.modified is None:
        return False
    # entry.modified is guaranteed tz-aware UTC by the webdav service, so this
    # subtraction is safe; a naive value here would raise TypeError.
    age = (utc_now() - entry.modified).total_seconds()
    return age < config.poller_min_file_age_seconds


def _reopen(session: Session, document: Document) -> None:
    """A dismissed document whose file is in the watch folder again goes back in the queue
    as it was, proposal and all -- the path is taken, so it could not be ingested anew."""
    document.status = DocumentStatus.pending
    session.add(document)
    audit.record(
        session,
        AuditAction.document_reopened,
        actor=SYSTEM,
        document_id=document.id,
        summary=f"Found {document.original_filename} in the watch folder again",
        details={"path": document.webdav_path},
    )
    session.commit()
    logger.info("Reopened %s: it is in the watch folder again.", document.webdav_path)


def _record(
    session: Session,
    service: WebDavService,
    app_settings: AppSettings,
    entry: WebDavEntry,
    watch_folder: str,
    file_id: str | None,
) -> tuple[Document, ExtractedDocument] | None:
    """Download once and derive everything from those bytes."""
    user_id = app_settings.user_id
    try:
        data = b"".join(service.read_stream(entry.path))
    except AppError as exc:
        logger.warning("Could not read %s: %s", entry.path, exc.message)
        return None

    extracted = extraction.extract(data, entry.name, entry.content_type)

    # Dedupe guard (SPEC 6.2 rule 1): the same bytes already waiting under another name in
    # the watch folder. Only there: a copy waiting in a former watch folder is on its way
    # out of the queue, and counting it would keep the new copy out for good.
    watched = normalize_path(watch_folder)
    duplicate = next(
        (
            document
            for document in session.exec(
                select(Document)
                .where(
                    Document.user_id == user_id,
                    Document.content_hash == extracted.content_hash,
                    _waiting_or_gone(),
                )
                # One still waiting is the better match.
                .order_by(col(Document.gone_since).is_not(None))
            ).all()
            if document.gone_since is not None
            or is_within(watched, parent_of(normalize_path(document.webdav_path)))
        ),
        None,
    )
    if duplicate is not None:
        if duplicate.gone_since is not None or _is_gone(service, duplicate.webdav_path):
            # Not a second copy but the same scan, renamed or uploaded again.
            duplicate.file_id = file_id
            _relocate(session, service, duplicate, entry.path)
            return None
        logger.info("Skipping %s: same content as %s.", entry.path, duplicate.webdav_path)
        return None

    # Looked up before the new row exists, so it cannot find itself.
    earlier = documents.earlier_copy(session, app_settings, extracted.content_hash)

    now = utc_now()
    document = Document(
        user_id=user_id,
        webdav_path=entry.path,
        original_filename=entry.name,
        mime_type=extracted.mime_type,
        file_size_bytes=extracted.file_size_bytes,
        page_count=extracted.page_count,
        content_hash=extracted.content_hash,
        original_hash=extracted.content_hash,
        file_id=file_id,
        scanned_at=to_storage(entry.modified or now),
        discovered_at=to_storage(now),
        status=DocumentStatus.pending,
        proposal_status=ProposalStatus.pending,
    )
    if extracted.text_error is not None:
        # Still fully approvable by hand -- SPEC 6.3.
        document.proposal_status = ProposalStatus.failed
        document.proposal_error = extracted.text_error
        if extracted.mime_type == extraction.PDF_MIME:
            # A PDF whose pages carry no text is exactly what OCR is for. Decided here,
            # where the bytes have just been read, rather than making the OCR phase
            # download every queued document to find out. It re-checks anyway.
            document.ocr_status = OcrStatus.pending

    session.add(document)
    reused = earlier is not None and documents.reuse_analysis(session, document, earlier)
    if earlier is not None:
        logger.info(
            "%s has the same content as %s%s.",
            entry.path,
            earlier.webdav_path,
            "; reused its analysis" if reused else "",
        )
    audit.record(
        session,
        AuditAction.document_ingested,
        actor=SYSTEM,
        document_id=document.id,
        summary=f"Found {entry.name} in the watch folder"
        + (f", the same file as {earlier.original_filename}" if earlier else "")
        + ("; reused its analysis" if reused else ""),
        details={
            "path": entry.path,
            "size_bytes": extracted.file_size_bytes,
            "page_count": extracted.page_count,
            "text_error": extracted.text_error,
            "same_file_as": earlier.id if earlier else None,
            "reused_analysis": reused,
        },
    )
    session.commit()
    metrics.documents_ingested.inc()
    logger.info("Ingested %s (%d bytes).", entry.path, extracted.file_size_bytes)
    return document, extracted


def _is_gone(service: WebDavService, path: str) -> bool:
    try:
        return not service.exists(path)
    except AppError:
        return False


def ocr_pending(session: Session, service: WebDavService, app_settings: AppSettings) -> list[str]:
    """Produce a searchable copy for queued documents whose pages carry no text.

    Here rather than in approve because ocrmypdf takes tens of seconds to minutes, and
    approve is synchronous with a person waiting on it (SPEC 6.4). The copy waits on the
    data volume until they file the document. Returns the ids that were OCR'd this tick.
    """
    if not app_settings.store_ocr_text:
        return []
    if not searchable.is_available():
        logger.debug("ocrmypdf is not installed; skipping the OCR phase.")
        return []

    pending = session.exec(
        select(Document)
        .where(Document.user_id == app_settings.user_id)
        .where(Document.ocr_status == OcrStatus.pending)
        # Same reason proposals are limited this way: a document already filed is not going
        # to be reviewed again, and OCRing it would spend minutes on nobody's behalf.
        .where(Document.status.in_(QUEUED_STATUSES))  # type: ignore[attr-defined]
        .order_by(Document.discovered_at)  # type: ignore[arg-type]
        .limit(config.poller_ocr_batch)
    ).all()

    return [document.id for document in pending if ocr_for(session, service, document)]


def ocr_for(session: Session, service: WebDavService, document: Document) -> bool:
    """OCR one document and cache the result. Returns True when a copy was produced.

    Like proposals, every failure lands on a status and a readable message rather than an
    exception: a document nobody could OCR is still filed by hand, just without a text layer.
    """
    try:
        data = b"".join(service.read_stream(document.webdav_path))
    except AppError as exc:
        _fail_ocr(session, document, f"Couldn't read the file: {exc.message}")
        return False

    extracted = extraction.extract(data, document.original_filename, document.mime_type)
    # Re-checked here rather than trusted from ingest. The migration that introduced this
    # column had to guess for documents already in the queue, and spending minutes adding a
    # text layer to a page that already has one is the one outcome worth a second read.
    if extracted.mime_type != extraction.PDF_MIME or extracted.has_usable_text:
        document.ocr_status = OcrStatus.not_needed
        document.ocr_error = None
        session.add(document)
        session.commit()
        return False

    ocr_started = time.monotonic()
    try:
        output = searchable.build(data)
    except searchable.SearchableUnavailable as exc:
        _fail_ocr(session, document, str(exc))
        return False
    finally:
        metrics.ocr_duration.observe(time.monotonic() - ocr_started)

    searchable.store(document.content_hash, output)
    document.ocr_status = OcrStatus.ready
    document.ocr_error = None
    # The document failed its proposal on "no text layer" at ingest, and that is no longer
    # true -- there is text now. Putting it back to pending is what lets the proposal phase
    # later in this same tick read it. Only when it failed: a proposal that already
    # succeeded is not improved by being thrown away.
    if document.proposal_status is ProposalStatus.failed:
        document.proposal_status = ProposalStatus.pending
        document.proposal_error = None
    session.add(document)
    audit.record(
        session,
        AuditAction.document_ocr_completed,
        actor=SYSTEM,
        document_id=document.id,
        summary=f"Made a searchable copy of {document.original_filename}",
        details={"size_bytes_before": document.file_size_bytes, "size_bytes_after": len(output)},
    )
    session.commit()
    metrics.ocr_runs.labels("ready").inc()

    logger.info(
        "OCR ready for %s (%d bytes -> %d).",
        document.webdav_path,
        document.file_size_bytes,
        len(output),
    )
    return True


def _fail_ocr(session: Session, document: Document, reason: str) -> None:
    document.ocr_status = OcrStatus.failed
    document.ocr_error = reason
    session.add(document)
    audit.record(
        session,
        AuditAction.document_ocr_failed,
        actor=SYSTEM,
        document_id=document.id,
        summary=f"Couldn't make {document.original_filename} searchable: {reason}",
        details={"reason": reason},
    )
    session.commit()
    metrics.ocr_runs.labels("failed").inc()
    logger.info("OCR failed for %s: %s", document.webdav_path, reason)
