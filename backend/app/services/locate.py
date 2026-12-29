"""Keeping up with files renamed or moved in Nextcloud, outside this app (SPEC 6.2b).

A document's path is only where its file was last seen. Its file id (oc:fileid) stays the
same through renames and moves, so when the path no longer leads to the file, the id does.
Nothing here writes to WebDAV: it only corrects what the app has recorded.
"""

import logging
from collections.abc import Iterator
from itertools import chain

from sqlmodel import Session, col, select

from app.models import AuditAction, Document, DocumentStatus, HistoryEntry, TestCase
from app.services import audit
from app.services import settings as settings_service
from app.services.audit import Actor
from app.services.errors import AppError, NotFoundError, WebDAVConflict
from app.services.extraction import sha256
from app.services.paths import is_within, normalize_path
from app.services.webdav import WebDAVError, WebDavService, parent_of

logger = logging.getLogger(__name__)

FILED_STATUSES = (DocumentStatus.moved, DocumentStatus.trashed)

# How many filed documents one poller pass checks. A pass is one search request, plus one
# small request for each document whose file id is not known yet.
SWEEP_BATCH = 50

# Where each user's sweep continues. In memory only: starting over after a restart is harmless.
_sweep_offsets: dict[str, int] = {}


def follow(session: Session, webdav: WebDavService, document: Document) -> None:
    """Make sure the document's path leads to its own file before anything acts on it.

    Silent when the file cannot be found: the caller's own request then fails with the
    message it always had. Raises when going on with the old path could act on a different
    file: this one was found somewhere the record cannot follow, or another took its place.
    """
    try:
        current = webdav.file_id(document.webdav_path)
        missing = False
    except NotFoundError:
        current = None
        missing = True

    if document.file_id is None or (current is None and not missing):
        if current is not None:
            _remember(session, document, current)
        return
    if current == document.file_id:
        return

    try:
        found = webdav.find_by_ids([document.file_id]).get(document.file_id)
    except WebDAVError as exc:
        logger.warning("Couldn't look up file %s: %s", document.file_id, exc.message)
        if current is not None:
            raise
        return
    if found is not None and found != document.webdav_path:
        relocate(session, webdav, document, found)
    elif found is None and current is not None:
        # Another file is at the path. Only the same contents prove it is this document,
        # restored or uploaded again; scanners reuse names, so anything else may be another.
        if sha256(b"".join(webdav.read_stream(document.webdav_path))) != document.content_hash:
            raise WebDAVConflict(
                f"The original file is gone and a different one is now at {document.webdav_path}. "
                "Rename that one in Nextcloud to keep the two apart."
            )
        _remember(session, document, current)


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

    document.webdav_path = path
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
    """Another document of this user recorded at `path`; the database allows only one."""
    return session.exec(
        select(Document).where(
            Document.user_id == user_id,
            Document.webdav_path == path,
            Document.id != other_than,
        )
    ).first()


def is_claimed(
    session: Session, webdav: WebDavService, user_id: str, path: str, *, other_than: str
) -> bool:
    """Whether another document still claims a path that has no file on the server.

    One whose file was renamed gives the name up here. One whose file is gone keeps it.
    """
    holder = holder_of(session, user_id, path, other_than=other_than)
    if holder is None:
        return False
    try:
        follow(session, webdav, holder)
    except WebDAVConflict as exc:
        logger.info("%s keeps its recorded path: %s", holder.id, exc.message)
    return holder.webdav_path == path


def read(session: Session, webdav: WebDavService, document: Document) -> Iterator[bytes]:
    """The file's bytes, looking for it when it is not where it was.

    The first chunk is read before returning, so a missing file raises here and not once a
    response is already on its way.
    """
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
    """Check the next batch of filed documents, so lists and search show their current names."""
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

    known = {document.file_id: document for document in batch if document.file_id}
    if known:
        for file_id, path in webdav.find_by_ids(list(known)).items():
            document = known.get(file_id)
            if document is None or document.webdav_path == path:
                continue
            try:
                relocate(session, webdav, document, path)
            except WebDAVConflict as exc:
                logger.debug("Not following %s: %s", document.id, exc.message)

    for document in batch:
        if document.file_id is not None:
            continue
        try:
            found = webdav.file_id(document.webdav_path)
        except AppError as exc:
            logger.debug("No file id for %s: %s", document.id, exc.message)
            continue
        if found is None:
            break  # This server does not report ids; asking for the rest is pointless.
        _remember(session, document, found)


def _remember(session: Session, document: Document, file_id: str) -> None:
    document.file_id = file_id
    session.add(document)
    session.commit()
