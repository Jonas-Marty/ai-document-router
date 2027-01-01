"""Keeping up with files renamed, moved or deleted in Nextcloud, outside this app (SPEC 6.2b,
6.2e).

A document's path is only where its file was last seen. Its file id (oc:fileid) stays the
same through renames and moves, so when the path no longer leads to the file, the id does.
Nothing here writes to WebDAV: it only corrects what the app has recorded.
"""

import logging
from collections.abc import Collection, Iterator, Sequence
from itertools import chain

from sqlmodel import Session, col, select

from app.models import AuditAction, Document, DocumentStatus, HistoryEntry, TestCase
from app.services import audit
from app.services import settings as settings_service
from app.services.audit import Actor
from app.services.errors import AppError, NotFoundError, WebDAVConflict, WebDAVUnreachable
from app.services.extraction import sha256
from app.services.paths import is_within, normalize_path
from app.services.times import to_storage, utc_now
from app.services.webdav import WebDAVError, WebDavService, parent_of

logger = logging.getLogger(__name__)

OPEN_STATUSES = (DocumentStatus.pending, DocumentStatus.skipped)
FILED_STATUSES = (DocumentStatus.moved, DocumentStatus.trashed)

# How many filed documents one poller pass checks. A pass is one search request, plus a small
# one for each document whose file was not found by it or has no known id yet.
SWEEP_BATCH = 50

# Where each user's sweep continues. In memory only: starting over after a restart is harmless.
_sweep_offsets: dict[str, int] = {}


def follow(session: Session, webdav: WebDavService, document: Document) -> None:
    """Make sure the document's path leads to its own file before anything acts on it.

    A file that is nowhere marks the document gone, without raising: the caller's own request
    then fails with the message it always had. Raises when going on with the old path could
    act on a different file: this one was found somewhere the record cannot follow, or another
    took its place.
    """
    try:
        current = webdav.file_id(document.webdav_path)
        missing = False
    except NotFoundError:
        current = None
        missing = True

    if document.file_id is None:
        if missing:
            _mark_gone(session, document)
        elif document.gone_since is None or _has_its_contents(webdav, document):
            _settle(session, document, current)
        return
    if current == document.file_id:
        _settle(session, document, current)
        return
    if current is None and not missing:
        return

    try:
        found = webdav.find_by_ids([document.file_id]).get(document.file_id)
    except WebDAVError as exc:
        logger.warning("Couldn't look up file %s: %s", document.file_id, exc.message)
        if current is not None:
            raise
        return
    if found is not None:
        if found != document.webdav_path:
            relocate(session, webdav, document, found)
    elif current is None:
        _mark_gone(session, document)
    elif _has_its_contents(webdav, document):
        _settle(session, document, current)
    else:
        # Scanners reuse names, so only the same contents prove the file at the path is this
        # document, restored or uploaded again.
        _mark_gone(session, document)
        raise WebDAVConflict(
            f"The original file is gone and a different one is now at {document.webdav_path}."
        )


def _has_its_contents(webdav: WebDavService, document: Document) -> bool:
    return sha256(b"".join(webdav.read_stream(document.webdav_path))) == document.content_hash


def _settle(session: Session, document: Document, file_id: str | None) -> None:
    """The file is at the recorded path: note its id, and that it is there again if it was
    gone. Not when another document has taken the path meanwhile."""
    if document.gone_since is not None:
        if holder_of(session, document.user_id, document.webdav_path, other_than=document.id):
            return
        _mark_returned(session, document)
    elif document.file_id == file_id:
        return
    document.file_id = file_id
    session.add(document)
    session.commit()


def _mark_gone(session: Session, document: Document) -> None:
    if document.gone_since is not None:
        return
    document.gone_since = to_storage(utc_now())
    waiting = document.status in OPEN_STATUSES
    if waiting:
        document.status = DocumentStatus.dismissed
    session.add(document)
    name = document.webdav_path.rsplit("/", 1)[-1]
    audit.record(
        session,
        AuditAction.document_gone,
        actor=Actor.system(),
        document_id=document.id,
        summary=f"{name} is no longer in Nextcloud" + (", left the inbox" if waiting else ""),
        details={"path": document.webdav_path},
    )
    session.commit()
    logger.info("Gone from the server: %s", document.webdav_path)


def _mark_returned(session: Session, document: Document) -> None:
    """Left to the caller to commit, together with where the file is."""
    document.gone_since = None
    if document.status is DocumentStatus.dismissed:
        document.status = DocumentStatus.pending
    audit.record(
        session,
        AuditAction.document_returned,
        actor=Actor.system(),
        document_id=document.id,
        summary=f"{document.webdav_path.rsplit('/', 1)[-1]} is back in Nextcloud",
        details={"path": document.webdav_path},
    )


def relocate(session: Session, webdav: WebDavService, document: Document, path: str) -> None:
    """Record that the document's file is now at `path`, and commit.

    Its name follows too: the scan's name while it waits, the filed name afterwards.
    """
    path = normalize_path(path)
    before = document.webdav_path
    folder, name = parent_of(path), path.rsplit("/", 1)[-1]
    if not webdav.permits(path):
        raise WebDAVConflict(
            f"This file was moved to {folder}, which is outside the folders set in Settings."
        )
    filed = document.status in FILED_STATUSES
    watch = settings_service.get_settings(session, document.user_id).watch_folder_path
    if filed and watch and is_within(normalize_path(watch), folder):
        # The poller takes it in as a new document; claiming the path here would hide it.
        raise WebDAVConflict("This file was put back in the watch folder outside the app.")
    if holder_of(session, document.user_id, path, other_than=document.id) is not None:
        raise WebDAVConflict(f"This file is now {path}, which belongs to another document here.")

    returned = document.gone_since is not None
    document.webdav_path = path
    if returned:
        _mark_returned(session, document)
    if filed:
        entry = session.exec(
            select(HistoryEntry)
            .where(HistoryEntry.document_id == document.id)
            .order_by(col(HistoryEntry.processed_at).desc())
        ).first()
        if entry is not None:
            entry.final_filename = name
            entry.final_folder_path = folder
            session.add(entry)
        _relocate_test_cases(session, document, before, path)
    else:
        document.original_filename = name
    session.add(document)
    if path != before:
        audit.record(
            session,
            AuditAction.document_relocated,
            actor=Actor.system(),
            document_id=document.id,
            summary=f"{before.rsplit('/', 1)[-1]} was renamed or moved in Nextcloud, now {path}",
            details={"from": before, "to": path},
        )
    session.commit()
    logger.info("Followed %s -> %s", before, path)


def _relocate_test_cases(session: Session, document: Document, before: str, path: str) -> None:
    """A Lab run reads the file at the case's path; its right answer stays as it was."""
    for case in session.exec(
        select(TestCase).where(TestCase.document_id == document.id, TestCase.path == before)
    ).all():
        taken = session.exec(
            select(TestCase.id).where(
                TestCase.test_set_id == case.test_set_id, TestCase.path == path
            )
        ).first()
        if taken is None:
            case.path = path
            session.add(case)


def holder_of(session: Session, user_id: str, path: str, *, other_than: str) -> Document | None:
    """Another document of this user whose file is at `path`; the database allows only one."""
    return session.exec(
        select(Document).where(
            Document.user_id == user_id,
            Document.webdav_path == path,
            col(Document.gone_since).is_(None),
            Document.id != other_than,
        )
    ).first()


def is_claimed(
    session: Session, webdav: WebDavService, user_id: str, path: str, *, other_than: str
) -> bool:
    """Whether another document still claims a path that has no file on the server.

    One whose file was renamed or deleted gives the name up here.
    """
    holder = holder_of(session, user_id, path, other_than=other_than)
    if holder is None:
        return False
    try:
        follow(session, webdav, holder)
    except WebDAVConflict as exc:
        logger.info("%s keeps its recorded path: %s", holder.id, exc.message)
    return holder.webdav_path == path and holder.gone_since is None


def read(session: Session, webdav: WebDavService, document: Document) -> Iterator[bytes]:
    """The file's bytes, looking for it when it is not where it was.

    The first chunk is read before returning, so a missing file raises here and not once a
    response is already on its way.
    """
    if document.gone_since is not None:
        # Whatever is at its old path now may be another file.
        follow(session, webdav, document)
        if document.gone_since is not None:
            raise NotFoundError("This file is no longer in Nextcloud.")
    try:
        return _started(webdav, document.webdav_path)
    except NotFoundError:
        before = document.webdav_path
        follow(session, webdav, document)
        if document.webdav_path == before:
            raise
        return _started(webdav, document.webdav_path)


def _started(webdav: WebDavService, path: str) -> Iterator[bytes]:
    chunks = webdav.read_stream(path)
    return chain([next(chunks, b"")], chunks)


def sweep(session: Session, webdav: WebDavService, user_id: str) -> None:
    """Check the next batch of filed documents, so lists and search show their current names
    and which ones are gone."""
    offset = _sweep_offsets.get(user_id, 0)
    batch = session.exec(
        select(Document)
        .where(Document.user_id == user_id)
        .where(col(Document.status).in_(FILED_STATUSES))
        .order_by(col(Document.discovered_at).desc(), col(Document.id))
        .offset(offset)
        .limit(SWEEP_BATCH)
    ).all()
    _sweep_offsets[user_id] = offset + SWEEP_BATCH if len(batch) == SWEEP_BATCH else 0
    _check(session, webdav, batch)


def check_waiting(
    session: Session, webdav: WebDavService, user_id: str, listed: Collection[str]
) -> None:
    """Take waiting documents whose file was deleted out of the queue. `listed` are the paths
    in the watch folder, which need no check."""
    waiting = session.exec(
        select(Document)
        .where(Document.user_id == user_id)
        .where(col(Document.status).in_(OPEN_STATUSES))
    ).all()
    unseen = [document for document in waiting if document.webdav_path not in listed]
    for start in range(0, len(unseen), SWEEP_BATCH):
        _check(session, webdav, unseen[start : start + SWEEP_BATCH])


def _check(session: Session, webdav: WebDavService, documents: Sequence[Document]) -> None:
    """One search answers for every document whose file is still there. Only the others are
    looked at one by one."""
    ids = [document.file_id for document in documents if document.file_id]
    found = webdav.find_by_ids(ids) if ids else {}
    for document in documents:
        path = found.get(document.file_id or "")
        try:
            if path is not None:
                # A waiting one moved out of the watch folder is followed when it is acted on.
                if document.status in FILED_STATUSES and (
                    path != document.webdav_path or document.gone_since is not None
                ):
                    relocate(session, webdav, document, path)
            elif document.gone_since is None or (
                document.file_id is None
                and holder_of(
                    session, document.user_id, document.webdav_path, other_than=document.id
                )
                is None
            ):
                follow(session, webdav, document)
        except WebDAVUnreachable:
            raise
        except AppError as exc:
            logger.debug("Not following %s: %s", document.id, exc.message)
