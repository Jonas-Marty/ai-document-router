"""The folder tree, folder creation, and the sibling list behind the review form.

SPEC 8.5: the tree is rooted at `allowed_root_folders` and nothing outside is reachable or
selectable. That is enforced here, not only in the picker.
"""

import logging
import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from itertools import chain

from app.models import AppSettings
from app.schemas import FolderContext, FolderNode, SiblingFile, SimilarFile
from app.services import ai, naming, similar_names
from app.services.errors import AppError, NotFoundError, ValidationError, WebDAVConflict
from app.services.extraction import extension_of
from app.services.paths import assert_within_allowed_roots, is_within, normalize_path
from app.services.times import from_storage
from app.services.webdav import WebDavEntry, WebDavService, parent_of

logger = logging.getLogger(__name__)

MAX_SIBLINGS = 5
# "+N more" in the picker loads the rest; a bound so one huge folder stays one response.
MAX_ALL_SIBLINGS = 2000
# The picker's file panel shows this many of a folder's newest files, then "+N more".
MAX_RECENT_FILES = 20
VIEWABLE_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def tree(
    webdav: WebDavService, app_settings: AppSettings, path: str | None = None
) -> list[FolderNode]:
    """One level of the folder tree.

    Without a path, returns the allowed roots themselves as the top level -- the picker
    must not be able to walk up to '/' and browse the rest of the server.
    """
    roots = app_settings.allowed_root_folders
    if not roots:
        raise ValidationError("No allowed folders are configured yet — set them in Settings.")

    if path is None or path == "/":
        return [_node_for(webdav, normalize_path(root)) for root in roots]

    parent = assert_within_allowed_roots(path, roots)
    # The watch folder may sit inside a root, and approve refuses it as a destination
    # (SPEC 7.3): offering it in the picker would only lead to that refusal.
    hidden = {
        normalize_path(folder)
        for folder in (app_settings.watch_folder_path, app_settings.trash_folder_path)
        if folder
    }
    return [
        _node_for(webdav, entry.path)
        for entry in webdav.list_dirs_only(parent)
        if normalize_path(entry.path) not in hidden
    ]


def browse(webdav: WebDavService, path: str | None = None) -> list[FolderNode]:
    """One level of the user's whole WebDAV store, for choosing folders in Settings.

    Unlike tree() this is not confined to the allowed roots: it is how those roots get
    picked in the first place. It only ever reads the user's own server with their own
    credentials, which can already reach any path typed into Settings.
    """
    try:
        parent = normalize_path(path or "/")
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return [_node_for(webdav, entry.path) for entry in webdav.list_dirs_only(parent)]


def create(
    webdav: WebDavService, app_settings: AppSettings, parent_path: str, name: str
) -> FolderNode:
    """Create a subfolder under an allowed root (SPEC 7.2)."""
    roots = app_settings.allowed_root_folders
    if not roots:
        raise ValidationError("No allowed folders are configured yet — set them in Settings.")

    parent = assert_within_allowed_roots(parent_path, roots)
    folder_name = naming.validate_folder_name(name)
    target = normalize_path(f"{parent}/{folder_name}")

    if webdav.exists(target):
        raise WebDAVConflict(f"'{folder_name}' already exists in {parent}.")

    webdav.mkdir_p(target)
    return _node_for(webdav, target)


def create_path(webdav: WebDavService, app_settings: AppSettings, path: str) -> FolderNode:
    """Create a typed target folder and whichever of its parents are missing.

    The review form offers this when a path typed into Target folder does not exist yet. Each
    new segment gets the same name rules as a folder made in the picker, so typing a path is
    no wider a door than clicking through one.
    """
    roots = app_settings.allowed_root_folders
    if not roots:
        raise ValidationError("No allowed folders are configured yet — set them in Settings.")

    target = _typed_folder(path, roots)
    watch_folder = app_settings.watch_folder_path
    if watch_folder and is_within(normalize_path(watch_folder), target):
        raise ValidationError("Can't file into the watch folder; it would be picked up again.")

    missing = _missing_folders(webdav, target, roots)
    if not missing:
        raise WebDAVConflict(f"{target} already exists.")
    for folder in missing:
        segment = folder.rsplit("/", 1)[-1]
        # The picker trims a new name; a typed path is created as written, so a name with
        # spaces at its ends is refused rather than created (or used to pad past the limit).
        if naming.validate_folder_name(segment) != segment:
            raise ValidationError("Folder names can't start or end with a space.")

    webdav.mkdir_p(target)
    return _node_for(webdav, target)


def _typed_folder(path: str, roots: list[str]) -> str:
    """A folder path as typed into the review form, inside the allowed roots.

    Typing reaches here a keystroke at a time, so a malformed path (no leading slash, '..')
    is the person's mistake to fix and answers 422, not a server error.
    """
    try:
        return assert_within_allowed_roots(path, roots)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def _missing_folders(webdav: WebDavService, folder: str, roots: list[str]) -> list[str]:
    """The folders that would have to be created for `folder` to exist, outermost first.

    Walks up rather than down: the typed path is usually one or two levels short of an
    existing folder, so this asks the server a couple of times instead of once per level. It
    stops at the allowed root, since the WebDAV service refuses to look above one.
    """
    stops = {normalize_path(root) for root in roots}
    missing: list[str] = []
    current = folder
    while not webdav.exists(current):
        missing.append(current)
        parent = parent_of(current)
        if parent == current or current in stops:
            break
        current = parent
    return list(reversed(missing))


def context(
    webdav: WebDavService,
    app_settings: AppSettings,
    path: str,
    filename: str | None = None,
    *,
    every_file: bool = False,
) -> FolderContext:
    """What is already in a folder, and whether a name would collide.

    SPEC 8.3 calls the sibling list "the reason the app exists": it is how the user spots a
    naming inconsistency before creating another one.
    """
    roots = app_settings.allowed_root_folders
    folder = _typed_folder(path, roots) if roots else normalize_path(path)

    try:
        entries = webdav.list_dir(folder)
    except NotFoundError:
        # A folder the user is about to create is a normal state, not an error: the form
        # shows "will be created" rather than an error card.
        return FolderContext(
            path=folder,
            exists=False,
            missing_folders=_missing_folders(webdav, folder, roots) if roots else [folder],
            siblings=[],
            similar=[],
            total_file_count=0,
            filename_collision=False,
        )

    files = [entry for entry in entries if not entry.is_dir]
    limit = MAX_ALL_SIBLINGS if every_file else MAX_SIBLINGS
    newest_first = sorted(files, key=_sort_key, reverse=True)

    collision = False
    if filename:
        collision = any(entry.name == filename for entry in files)

    return FolderContext(
        path=folder,
        exists=True,
        missing_folders=[],
        siblings=[_sibling(entry) for entry in newest_first[:limit]],
        similar=[
            SimilarFile(**_sibling(found.newest).model_dump(), alike_count=found.alike_count)
            for found in (similar_names.find(filename, newest_first) if filename else [])
        ],
        total_file_count=len(files),
        filename_collision=collision,
    )


def _sibling(entry: WebDavEntry) -> SiblingFile:
    return SiblingFile(
        filename=entry.name,
        created_at=from_storage(entry.modified).isoformat() if entry.modified else None,
        size_bytes=entry.size_bytes or 0,
    )


def viewable_type(filename: str) -> str | None:
    """The type to show a file as in a browser tab, or None for one not to be shown.

    From the extension and this list only, never from the server: a file is served from the
    app's own address, where an HTML or SVG one could run scripts as the signed-in person.
    """
    return VIEWABLE_TYPES.get(extension_of(filename))


def open_file(
    webdav: WebDavService, app_settings: AppSettings, path: str
) -> tuple[str, Iterator[bytes]]:
    """A file inside the allowed folders, as its type and its bytes, to look at.

    The first chunk is read before returning, so a missing file raises here and not once a
    response is already on its way.
    """
    target = _typed_folder(path, app_settings.allowed_root_folders)
    media_type = viewable_type(target)
    if media_type is None:
        raise ValidationError("Only PDFs and images can be opened here.")
    chunks = webdav.read_stream(target)
    return media_type, chain([next(chunks, b"")], chunks)


def _sort_key(entry: WebDavEntry) -> float:
    return entry.modified.timestamp() if entry.modified else 0.0


def _node_for(webdav: WebDavService, path: str) -> FolderNode:
    """Build a node, peeking inside for its child count and newest files.

    This costs one listing per node, so rendering a level with N subfolders is N+1
    requests. The 30-second listing cache absorbs repeat views, and the picker is lazy, so
    only the level actually opened pays it.
    """
    normalized = normalize_path(path)
    try:
        entries = webdav.list_dir(normalized)
        has_children = any(entry.is_dir for entry in entries)
        files = [entry for entry in entries if not entry.is_dir]
    except NotFoundError:
        has_children, files = False, []
    newest = sorted(files, key=_sort_key, reverse=True)[:MAX_RECENT_FILES]

    return FolderNode(
        path=normalized,
        name=normalized.rsplit("/", 1)[-1] or "/",
        has_children=has_children,
        children=None,
        file_count=len(files),
        recent_files=[entry.name for entry in newest],
    )


def prompt_context(
    service: WebDavService, app_settings: AppSettings
) -> tuple[list[str], list[str]]:
    """The folder tree and a sample of existing filenames, for SPEC 6.3's prompt.

    Descends rather than listing only the roots: SPEC 6.3 wants filenames "sampled from
    across those folders", and a setup that files everything into a subfolder (say
    /Archive/2026) has no files at the root at all -- sampling only there would send the
    model an empty list and lose the naming convention entirely.

    The watch folder and the trash are skipped wherever they are -- inside an allowed root or
    listed as one: their files are unsorted scans, the opposite of an example, and neither is
    a destination.
    Samples are the most recently modified files, because the convention drifts and the
    newest names show the one in use now.
    """
    excluded = [
        normalize_path(path)
        for path in (app_settings.watch_folder_path, app_settings.trash_folder_path)
        if path
    ]
    tree: list[str] = []
    files: list[WebDavEntry] = []
    pattern = _compile_pattern(app_settings.filename_pattern)

    for root in app_settings.allowed_root_folders:
        # Settings refuses a root that is or sits in the watch folder or trash, but data
        # saved before that check (or seeded by a migration) can still have one.
        if any(is_within(skip, normalize_path(root)) for skip in excluded):
            continue
        tree.append(root)
        frontier = [(root, 0)]
        while frontier:
            path, depth = frontier.pop(0)
            if depth >= ai.MAX_TREE_DEPTH:
                continue
            try:
                entries = service.list_dir(path)
            except AppError as exc:
                logger.debug("Could not list %s for prompt context: %s", path, exc.message)
                continue
            for entry in entries:
                if entry.is_dir:
                    if any(is_within(skip, normalize_path(entry.path)) for skip in excluded):
                        continue
                    tree.append(entry.path)
                    frontier.append((entry.path, depth + 1))
                else:
                    files.append(entry)

    newest_first = sorted(
        files, key=lambda entry: entry.modified or datetime.min.replace(tzinfo=UTC), reverse=True
    )
    matching = [entry.name for entry in newest_first if _fits(entry.name, pattern)]
    samples = matching[: ai.MAX_SAMPLE_FILENAMES]
    return tree, samples


def _compile_pattern(pattern: str | None) -> re.Pattern[str] | None:
    if not pattern:
        return None
    try:
        return re.compile(pattern)
    except re.error:
        return None


def _fits(filename: str, pattern: re.Pattern[str] | None) -> bool:
    """Whether a file is an example worth showing the model.

    With a pattern, only names that follow it: the model copies examples more readily than it
    follows a written rule, so one old "2026 Steuern.pdf" teaches it to write year-only names
    however clearly the pattern asks for a full date. Matched without the extension, as the
    review form matches the name field.
    """
    return pattern is None or pattern.search(os.path.splitext(filename)[0]) is not None
