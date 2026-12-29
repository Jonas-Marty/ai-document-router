from urllib.parse import quote

from fastapi import APIRouter, Query, Response
from fastapi.responses import StreamingResponse

from app.deps import AppSettingsDep, BrowseWebDavDep, CurrentUserDep, WebDavDep
from app.schemas import CreateFolderPathRequest, CreateFolderRequest, FolderContext, FolderNode
from app.services import folders as folders_service

router = APIRouter()


@router.get("/folders/tree")
def read_tree(
    _user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
    path: str | None = Query(None),
) -> list[FolderNode]:
    return folders_service.tree(webdav, app_settings, path)


@router.get("/folders/browse")
def read_browse(
    _user: CurrentUserDep,
    webdav: BrowseWebDavDep,
    path: str | None = Query(None),
) -> list[FolderNode]:
    return folders_service.browse(webdav, path)


@router.post("/folders")
def create_folder(
    payload: CreateFolderRequest,
    _user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
) -> FolderNode:
    return folders_service.create(webdav, app_settings, payload.parent_path, payload.name)


@router.post("/folders/path")
def create_folder_path(
    payload: CreateFolderPathRequest,
    _user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
) -> FolderNode:
    return folders_service.create_path(webdav, app_settings, payload.path)


@router.get("/folders/context")
def read_context(
    _user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
    path: str = Query(...),
    filename: str | None = Query(None),
    all: bool = Query(False),
) -> FolderContext:
    return folders_service.context(webdav, app_settings, path, filename, every_file=all)


@router.get("/folders/file")
def read_file(
    _user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
    path: str = Query(...),
) -> Response:
    media_type, chunks = folders_service.open_file(webdav, app_settings, path)
    filename = quote(path.rsplit("/", 1)[-1])
    return StreamingResponse(
        chunks,
        media_type=media_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{filename}",
            # HTML in a file named .png must not run here. nginx says so too, but this has to
            # hold without it.
            "X-Content-Type-Options": "nosniff",
        },
    )
