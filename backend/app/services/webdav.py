"""The only module that talks to WebDAV. Nothing else imports webdav4.

Two rules from CLAUDE.md are structural here rather than conventional:

1. There is no delete. `Client.remove` is deliberately never wrapped.
2. There is no overwrite. `move()` always sends `Overwrite: F`; a destination that already
   exists surfaces as a conflict instead of clobbering the file. `replace()` is the single,
   narrow exception -- see its docstring.

Every path crossing this boundary is normalized and checked against the permitted roots,
because `..` handed to webdav4 escapes the base URL's own path prefix (see paths.py).
"""

import io
import logging
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree
from xml.sax.saxutils import escape

import httpx
from webdav4.client import (
    BadGatewayError,
    Client,
    ClientError,
    ForbiddenOperation,
    HTTPError,
    InsufficientStorage,
    ResourceAlreadyExists,
    ResourceConflict,
    ResourceLocked,
    ResourceNotFound,
)

from app.config import settings as config
from app.services import metrics
from app.services.errors import (
    AppError,
    NotFoundError,
    OutsideAllowedRootsError,
    WebDAVConflict,
    WebDAVUnreachable,
)
from app.services.paths import assert_within_allowed_roots, is_within, normalize_path
from app.services.times import to_utc_aware

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 30.0

# Module scope, not instance scope: a WebDavService is built per request (it has to see the
# current allowed_root_folders), so an instance cache would never hit. The poller in M4 runs
# in the same process and FastAPI runs sync handlers in a threadpool, so this is shared
# across threads and needs the lock.
_cache_lock = threading.Lock()
_listing_cache: dict[tuple[str, str], tuple[float, list["WebDavEntry"]]] = {}

_probe_client_lock = threading.Lock()
_probe_clients: dict["Connection", Client] = {}


class WebDAVError(AppError):
    """A WebDAV operation failed for a reason the server was reachable enough to report."""

    code = "webdav_error"
    status_code = 502


_FILEID_PROPFIND = (
    '<?xml version="1.0"?>'
    '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
    "<d:prop><oc:fileid/></d:prop></d:propfind>"
)


_DAV_ROOT = "/remote.php/dav"


@dataclass(frozen=True)
class WebDavEntry:
    """One directory entry. Deliberately our own shape, so webdav4's dict never leaks out."""

    path: str
    name: str
    is_dir: bool
    size_bytes: int | None = None
    modified: datetime | None = None
    content_type: str | None = None
    etag: str | None = None


def parent_of(path: str) -> str:
    """The containing directory of a normalized absolute path. Parent of '/' is '/'."""
    normalized = normalize_path(path)
    if normalized == "/":
        return "/"
    parent = normalized.rsplit("/", 1)[0]
    return parent or "/"


@dataclass(frozen=True)
class Connection:
    """One user's Nextcloud: where it is and how to sign in. The password is plaintext here
    and nowhere else -- built from the encrypted column just before a request, never stored."""

    base_url: str
    username: str
    password: str

    @property
    def cache_namespace(self) -> str:
        """Listings are cached per server and account, so one user never sees another's."""
        return f"{self.base_url}|{self.username}"


def build_client(connection: Connection, timeout: float | None = None) -> Client:
    """Construct a webdav4 client for one user's connection."""
    return Client(
        base_url=connection.base_url,
        auth=(connection.username, connection.password),
        timeout=config.webdav_timeout_seconds if timeout is None else timeout,
    )


def probe_reachable(connection: Connection) -> bool:
    """Cheap liveness check for /health. Never raises and never blocks for long.

    Uses its own short timeout rather than the operation timeout, because the frontend
    polls /health on an interval and a slow probe delays the outage banner.
    """
    try:
        _probe_client(connection).exists("")
    except Exception as exc:  # noqa: BLE001 - a health probe must never propagate
        logger.debug("WebDAV health probe failed: %s", exc)
        metrics.webdav_reachable.set(0)
        return False
    metrics.webdav_reachable.set(1)
    return True


def check_connection(connection: Connection) -> None:
    """Sign in and list the root, for Settings' Test button. Raises with a readable reason.

    Unlike the probe this distinguishes a wrong password from an unreachable server, which
    is the whole point of testing before saving.
    """
    client = build_client(connection, timeout=config.webdav_health_timeout_seconds * 5)
    try:
        with _translate_errors("test", connection.base_url):
            client.ls("", detail=False)
    except WebDAVError as exc:
        cause = exc.__cause__
        if isinstance(cause, HTTPError) and cause.status_code == 401:
            raise WebDAVError("Nextcloud refused the username or app password.") from cause
        raise
    except NotFoundError as exc:
        raise WebDAVError(
            "There is no WebDAV folder at that URL. For Nextcloud it ends in "
            "/remote.php/dav/files/<username>."
        ) from exc


def _probe_client(connection: Connection) -> Client:
    """One reused client per connection for health probes.

    /health is polled by both the frontend and the container healthcheck, so building a
    fresh connection pool each time would mean a TCP and TLS handshake every few seconds
    with no connection reuse.
    """
    with _probe_client_lock:
        client = _probe_clients.get(connection)
        if client is None:
            client = build_client(connection, timeout=config.webdav_health_timeout_seconds)
            _probe_clients[connection] = client
        return client


def reset_probe_client() -> None:
    """Drop the cached probe clients. Used by tests."""
    with _probe_client_lock:
        _probe_clients.clear()


def clear_cache() -> None:
    """Drop every cached listing. Used by tests and after a configuration change."""
    with _cache_lock:
        _listing_cache.clear()


def invalidate(path: str, namespace: str = "") -> None:
    """Invalidate the cached listing for one directory on one connection."""
    with _cache_lock:
        _listing_cache.pop((namespace, normalize_path(path)), None)


class WebDavService:
    """WebDAV operations, with every path checked against the permitted roots.

    `permitted_roots` is the app's whole universe: the allowed roots plus the deliberate
    exceptions (trash folder, watch folder). It is the backstop that keeps a bad path from
    reaching the server at all. Callers acting on user input additionally enforce the
    stricter SPEC 7.2 rule (inside an *allowed root*) via assert_within_allowed_roots.
    """

    def __init__(
        self,
        client: Client,
        permitted_roots: Iterable[str],
        clock: Callable[[], float] = time.monotonic,
        cache_namespace: str = "",
    ) -> None:
        self._client = client
        self._cache_namespace = cache_namespace
        self._permitted_roots = [normalize_path(root) for root in permitted_roots]
        self._clock = clock

    @classmethod
    def whole_store(cls, client: Client, cache_namespace: str = "") -> "WebDavService":
        """A service permitted everywhere on the server, for the Settings folder browser."""
        return cls(client, ["/"], cache_namespace=cache_namespace)

    # -- reads ----------------------------------------------------------------------

    def list_dir(self, path: str, *, fresh: bool = False) -> list[WebDavEntry]:
        """List a directory. Cached for CACHE_TTL_SECONDS, invalidated on writes.

        `fresh` asks the server even when a cached listing is still valid."""
        normalized = self._check(path)

        cached = None if fresh else self._cache_get(normalized)
        if cached is not None:
            return cached

        with _translate_errors("list", normalized):
            raw = self._client.ls(self._wire(normalized), detail=True)

        entries = [
            entry
            for entry in (self._to_entry(item, exclude=normalized) for item in raw)
            if entry is not None
        ]
        self._cache_put(normalized, entries)
        return entries

    def list_dirs_only(self, path: str) -> list[WebDavEntry]:
        """Subdirectories of a directory. Filters the same cached listing as list_dir."""
        return [entry for entry in self.list_dir(path) if entry.is_dir]

    def exists(self, path: str) -> bool:
        """Whether a path exists. Never cached.

        The pre-move collision check in M5 depends on this being a live read; a stale
        'no collision' answer would let approve overwrite a file.
        """
        normalized = self._check(path)
        with _translate_errors("exists", normalized):
            return bool(self._client.exists(self._wire(normalized)))

    def stat(self, path: str) -> WebDavEntry:
        """Metadata for a single path. Never cached, for the same reason as exists()."""
        normalized = self._check(path)
        with _translate_errors("stat", normalized):
            info = self._client.info(self._wire(normalized))
        entry = self._to_entry(info)
        if entry is None:
            raise WebDAVError(f"Could not read metadata for '{normalized}'.")
        return entry

    def read_stream(self, path: str, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        """Stream a file's bytes.

        Returns a generator that owns the underlying context manager, so the caller gets an
        open stream rather than one closed on the way out.
        """
        normalized = self._check(path)
        wire = self._wire(normalized)
        client = self._client

        def _chunks() -> Iterator[bytes]:
            with _translate_errors("read", normalized), client.open(wire, mode="rb") as handle:
                while True:
                    chunk = handle.read(chunk_size)
                    if not chunk:
                        break
                    yield chunk

        return _chunks()

    def file_id(self, path: str) -> str | None:
        """Nextcloud's id for a file (oc:fileid), which survives renames and moves. None on a
        server that does not report one. Never cached: it is asked for right after a move."""
        normalized = self._check(path)
        with _translate_errors("fileid", normalized):
            response = self._client.propfind(
                self._wire(normalized), data=_FILEID_PROPFIND, headers={"Depth": "0"}
            )
        element = response.tree.find(".//{http://owncloud.org/ns}fileid")
        text = (element.text or "").strip() if element is not None else ""
        return text or None

    def find_by_ids(self, file_ids: Iterable[str]) -> dict[str, str]:
        """Where files with these ids are now, by id. One that is gone is left out.

        One Nextcloud SEARCH request for all of them. Paths can lie outside the permitted
        roots, so a caller checks `permits` before using one. Empty for a server that is not
        addressed by Nextcloud's /remote.php/dav/files/ URL.
        """
        base = str(self._client.base_url).rstrip("/")
        prefix = unquote(urlsplit(base).path)
        server, marker, scope = base.partition(f"{_DAV_ROOT}/files/")
        wanted = [file_id for file_id in file_ids if file_id.isdecimal()]
        if not marker or not wanted:
            return {}

        matches = "".join(
            f"<d:eq><d:prop><oc:fileid/></d:prop><d:literal>{file_id}</d:literal></d:eq>"
            for file_id in wanted
        )
        body = (
            '<?xml version="1.0"?>'
            '<d:searchrequest xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:basicsearch>'
            "<d:select><d:prop><oc:fileid/></d:prop></d:select>"
            f"<d:from><d:scope><d:href>/files/{escape(scope)}</d:href>"
            "<d:depth>infinity</d:depth></d:scope></d:from>"
            f"<d:where><d:or>{matches}</d:or></d:where>"
            "</d:basicsearch></d:searchrequest>"
        )
        with _translate_errors("search", f"{len(wanted)} file ids"):
            response = self._client.http.request(
                "SEARCH",
                f"{server}{_DAV_ROOT}/",
                content=body,
                headers={"Content-Type": "text/xml"},
            )
            if response.status_code != 207:
                raise WebDAVError(
                    f"The WebDAV server refused a search for files ({response.status_code})."
                )
            try:
                tree = ElementTree.fromstring(response.content)
            except ElementTree.ParseError as exc:
                raise WebDAVError("The WebDAV server's search reply couldn't be read.") from exc

        found: dict[str, str] = {}
        for item in tree.iter("{DAV:}response"):
            path = unquote(urlsplit(item.findtext("{DAV:}href") or "").path)
            file_id = (item.findtext(".//{http://owncloud.org/ns}fileid") or "").strip()
            if not file_id or not path.startswith(f"{prefix}/"):
                continue
            try:
                found[file_id] = normalize_path(path[len(prefix) :])
            except ValueError:
                logger.warning("Skipping search result with unusable path: %r", path)
        return found

    def local_open_url(self, path: str) -> str:
        """The nc:// link with which the Nextcloud desktop client opens its synced copy of a
        file, as Nextcloud's own "Edit locally" builds it.

        The client checks the token with the server, which accepts it once within ten minutes,
        so a link can't be made ahead of the click.
        """
        normalized = self._check(path)
        base = str(self._client.base_url).rstrip("/")
        server, marker, rest = base.partition(f"{_DAV_ROOT}/files/")
        if not marker:
            raise WebDAVError("Only a Nextcloud server can open files on your computer.")
        # A connection can point below the user's root; the client counts from the root.
        subfolder = unquote(rest.partition("/")[2])
        full = f"/{subfolder}{normalized}" if subfolder else normalized
        with _translate_errors("open locally", normalized):
            response = self._client.http.request(
                "POST",
                f"{server}/ocs/v2.php/apps/files/api/v1/openlocaleditor",
                params={"format": "json"},
                json={"path": full},
                headers={"OCS-APIRequest": "true"},
            )
        if response.status_code == 429:
            raise WebDAVError("Nextcloud allows only a few of these at a time. Try again shortly.")
        try:
            data = response.json()["ocs"]["data"] if response.status_code == 200 else {}
            user, token = data["userId"], data["token"]
        except (ValueError, KeyError, TypeError) as exc:
            raise WebDAVError(
                f"Nextcloud couldn't prepare the file for your computer ({response.status_code})."
            ) from exc
        host = urlsplit(server).netloc.rpartition("@")[2]
        return f"nc://open/{quote(user, safe='@')}@{host}{quote(full)}?token={quote(token)}"

    def permits(self, path: str) -> bool:
        """Whether a path is inside the permitted roots."""
        return any(is_within(root, normalize_path(path)) for root in self._permitted_roots)

    # -- writes ---------------------------------------------------------------------

    def move(self, from_path: str, to_path: str) -> None:
        """Move a file. Never overwrites -- a existing destination raises WebDAVConflict.

        There is deliberately no `overwrite` parameter: CLAUDE.md rule 2 makes clobbering
        unavailable rather than merely discouraged.
        """
        source = self._check(from_path)
        destination = self._check(to_path)

        with _translate_errors("move", f"{source} -> {destination}"):
            self._client.move(self._wire(source), self._wire(destination), overwrite=False)

        # A move changes the *contents* of both containing directories, not the paths moved.
        invalidate(parent_of(source), self._cache_namespace)
        invalidate(parent_of(destination), self._cache_namespace)

    def replace(self, path: str, data: bytes, content_type: str | None = None) -> None:
        """Write bytes over a file that must already be there.

        Shaped so it cannot quietly become a general-purpose upload: the destination has to
        exist already, so this can replace a file but never create one somewhere unexpected.
        `create` is its counterpart, which only ever makes a new one.

        Its one caller is approve's OCR write-back, replacing the file the MOVE put at this
        path moments earlier with a searchable copy of that same document. CLAUDE.md rule 2
        is about a move clobbering a file someone else put somewhere; this overwrites our
        own, on purpose, with the same document plus a text layer. Rule 1 is untouched --
        nothing here deletes, and a failure leaves the original exactly where it was filed.
        """
        normalized = self._check(path)
        # Live, uncached, and for the same reason approve re-checks before its move: acting
        # on a stale "yes, that exists" is how you write over the wrong thing.
        if not self.exists(normalized):
            raise NotFoundError(f"There is no file at '{normalized}' to replace.")

        headers = {"Content-Type": content_type} if content_type else None
        with _translate_errors("replace", normalized):
            self._client.upload_fileobj(
                io.BytesIO(data),
                self._wire(normalized),
                overwrite=True,
                size=len(data),
                headers=headers,
            )

        # The file's size and etag changed, so the parent's cached listing is now wrong.
        invalidate(parent_of(normalized), self._cache_namespace)

    def create(self, path: str, data: bytes, content_type: str | None = None) -> None:
        """Write a new file. Never overwrites -- an existing one raises WebDAVConflict.

        Its one caller puts an agent's upload in the watch folder (poller.take_in). The check
        webdav4 makes first is the nicer message; `If-None-Match: *` is the guarantee, since
        the scanner can write the same name in between.
        """
        normalized = self._check(path)
        headers = {"If-None-Match": "*"}
        if content_type:
            headers["Content-Type"] = content_type
        with _translate_errors("create", normalized):
            try:
                self._client.upload_fileobj(
                    io.BytesIO(data),
                    self._wire(normalized),
                    overwrite=False,
                    size=len(data),
                    headers=headers,
                )
            except HTTPError as exc:
                if exc.status_code == 412:
                    raise ResourceAlreadyExists(normalized) from exc
                raise
        invalidate(parent_of(normalized), self._cache_namespace)

    def mkdir(self, path: str) -> None:
        """Create a single directory. Its parent must already exist."""
        normalized = self._check(path)
        with _translate_errors("mkdir", normalized):
            self._client.mkdir(self._wire(normalized))
        invalidate(parent_of(normalized), self._cache_namespace)

    def mkdir_p(self, path: str) -> None:
        """Create a directory and any missing parents. No-op if it already exists.

        Descends from the permitted root that contains the target rather than from '/'.
        Walking up from the filesystem root would visit directories above the root -- for a
        nested configuration like allowed=/Documents/Filed, that means '/Documents', which
        is outside the permitted set and would refuse its own legitimate operation.
        """
        target = self._check(path)
        root = self._containing_root(target)

        remainder = target[len(root) :] if root != "/" else target
        current = root
        pending = [root]
        for segment in (part for part in remainder.split("/") if part):
            # Rebuild through normalize_path so a separator smuggled into a single segment
            # cannot widen the path we are about to create.
            current = normalize_path(f"{current}/{segment}")
            pending.append(current)

        for directory in pending:
            if self.exists(directory):
                continue
            try:
                with _translate_errors("mkdir", directory):
                    self._client.mkdir(self._wire(directory))
            except WebDAVConflict:
                # Raced with someone else creating it; that is the state we wanted anyway.
                continue
            invalidate(parent_of(directory), self._cache_namespace)

    def _containing_root(self, normalized: str) -> str:
        """The most specific permitted root containing `normalized`.

        Most specific, not first: the watch folder may legitimately sit inside an allowed
        root, and starting from the deeper one creates the fewest directories.
        """
        matches = [root for root in self._permitted_roots if is_within(root, normalized)]
        if not matches:
            raise OutsideAllowedRootsError(f"'{normalized}' is outside the allowed folders.")
        return max(matches, key=len)

    # -- internals ------------------------------------------------------------------

    def _check(self, path: str) -> str:
        return assert_within_allowed_roots(path, self._permitted_roots)

    @staticmethod
    def _wire(normalized: str) -> str:
        """Our absolute path as webdav4 wants it: relative to base_url, no leading slash."""
        return normalized.lstrip("/")

    def _cache_get(self, normalized: str) -> list[WebDavEntry] | None:
        with _cache_lock:
            hit = _listing_cache.get((self._cache_namespace, normalized))
            if hit is None:
                return None
            stored_at, entries = hit
            if self._clock() - stored_at >= CACHE_TTL_SECONDS:
                del _listing_cache[(self._cache_namespace, normalized)]
                return None
            # A copy: callers sort listings (SPEC 8.3 wants siblings newest-first) and an
            # in-place sort would reorder the shared cache for everyone else.
            return list(entries)

    def _cache_put(self, normalized: str, entries: list[WebDavEntry]) -> None:
        with _cache_lock:
            # Store a copy too, so the list handed back on a cache *miss* is the caller's
            # own and mutating it cannot corrupt what the next reader sees.
            _listing_cache[(self._cache_namespace, normalized)] = (self._clock(), list(entries))

    def _to_entry(self, item: Any, exclude: str | None = None) -> WebDavEntry | None:
        """Convert one webdav4 dict to a WebDavEntry, or None if its path is unusable.

        webdav4 returns `name` as a path relative to base_url, so it becomes absolute by
        prefixing '/'. A server-side name we cannot normalize is skipped rather than
        allowed to break the whole listing. `exclude` drops the listed directory itself,
        which some servers include in its own listing.
        """
        if not isinstance(item, dict):
            return None

        raw_name = item.get("name")
        if not isinstance(raw_name, str) or not raw_name:
            return None

        try:
            absolute = normalize_path("/" + raw_name.lstrip("/"))
        except ValueError:
            logger.warning("Skipping WebDAV entry with unusable path: %r", raw_name)
            return None

        if exclude is not None and absolute == exclude:
            return None

        return WebDavEntry(
            path=absolute,
            name=absolute.rsplit("/", 1)[-1],
            is_dir=item.get("type") == "directory",
            size_bytes=_as_int(item.get("content_length")),
            modified=_as_utc(item.get("modified")),
            content_type=_as_str(item.get("content_type")),
            etag=_as_str(item.get("etag")),
        )


def _as_int(value: Any) -> int | None:
    return value if isinstance(value, int) else None


def _as_utc(value: Any) -> datetime | None:
    """Guarantee exactly one datetime convention leaves this module: aware UTC.

    webdav4 yields aware UTC for `getlastmodified`, but callers subtract these from
    `utc_now()` for the poller's partial-write guard, and a naive value there raises
    TypeError. Normalising here means no caller has to know or check.
    """
    if not isinstance(value, datetime):
        return None
    return to_utc_aware(value)


def _as_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


@contextmanager
def _translate_errors(operation: str, target: str) -> Iterator[None]:
    """Time one operation, and map webdav4 and httpx failures onto the app's error envelope.

    Every call to the server passes through here, which makes it the one place a slow or
    failing WebDAV server shows up in the log. DEBUG, because a single review screen is
    dozens of these.
    """
    # Ordering matters below: the specific webdav4 subclasses are caught before the ClientError
    # catch-all, and connection-level httpx failures never become webdav4 exceptions at all.
    started = time.perf_counter()
    # "error" until something below says otherwise: an exception none of these branches
    # recognise still has to be counted as a failure.
    outcome = "error"
    try:
        yield
        outcome = "ok"
    except (httpx.TransportError, BadGatewayError) as exc:
        outcome = "unreachable"
        raise WebDAVUnreachable(
            "Can't reach the WebDAV server. Check that it's up and the URL is right."
        ) from exc
    except ResourceNotFound as exc:
        outcome = "not_found"
        raise NotFoundError("That file or folder is no longer on the server.") from exc
    except (ResourceAlreadyExists, ResourceConflict) as exc:
        outcome = "conflict"
        raise WebDAVConflict("Something is already at that location on the server.") from exc
    except ResourceLocked as exc:
        outcome = "conflict"
        raise WebDAVConflict("That file is locked on the server. Try again shortly.") from exc
    except InsufficientStorage as exc:
        raise WebDAVError("The WebDAV server is out of storage space.") from exc
    except ForbiddenOperation as exc:
        raise WebDAVError(f"The WebDAV server refused that operation: {exc}") from exc
    except ClientError as exc:
        raise WebDAVError(f"The WebDAV server rejected the request: {exc}") from exc
    finally:
        seconds = time.perf_counter() - started
        metrics.webdav_operations.labels(operation, outcome).inc()
        metrics.webdav_operation_duration.labels(operation).observe(seconds)
        # Any answer at all, a 404 included, means the server is there.
        metrics.webdav_reachable.set(0 if outcome == "unreachable" else 1)
        logger.debug("WebDAV %s %s %s in %.0fms", operation, target, outcome, seconds * 1000)
