"""What the analysis of a document is doing right now, for the review screen.

In memory, not in the database: it is only true while the poller is working on the
document, which happens in this process, and writing it to SQLite from inside the
poller's transaction would contend with that very transaction. Lost on restart, which is
right -- a restarted process is not analysing anything.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[str | None] = ContextVar("analysed_document", default=None)
_stages: dict[str, str] = {}
_lock = threading.Lock()


@contextmanager
def tracking(document_id: str) -> Iterator[None]:
    """Attribute report() calls in this block to `document_id`; clear them after."""
    token = _current.set(document_id)
    try:
        yield
    finally:
        _current.reset(token)
        with _lock:
            _stages.pop(document_id, None)


def report(stage: str) -> None:
    """Say what is happening now. A no-op outside tracking(), e.g. in a comparison."""
    document_id = _current.get()
    if document_id is None:
        return
    with _lock:
        _stages[document_id] = stage


def stage_of(document_id: str) -> str | None:
    with _lock:
        return _stages.get(document_id)


def set_stage(document_id: str, stage: str) -> None:
    """Set a stage outside tracking(): between two passes over a batch, say."""
    with _lock:
        _stages[document_id] = stage


# Connection id -> calls in flight. A count, not a flag: a Lab run and the poller can use
# the same connection at once, and the first to finish must not mark it idle.
_busy: dict[str, int] = {}


@contextmanager
def using(endpoint_id: str | None) -> Iterator[None]:
    """Mark a connection busy for the length of one call, for the header."""
    if endpoint_id is None:
        yield
        return
    with _lock:
        _busy[endpoint_id] = _busy.get(endpoint_id, 0) + 1
    try:
        yield
    finally:
        with _lock:
            left = _busy[endpoint_id] - 1
            if left:
                _busy[endpoint_id] = left
            else:
                del _busy[endpoint_id]


def busy_endpoints() -> set[str]:
    with _lock:
        return set(_busy)
