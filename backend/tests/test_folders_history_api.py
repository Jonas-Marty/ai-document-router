"""Endpoint tests for /folders, revert, and the routing actions."""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app import db
from app.deps import get_browse_webdav, get_webdav
from app.main import app
from app.models import (
    AppSettings,
    Document,
    DocumentStatus,
    HistoryAction,
    HistoryEntry,
    ProposalStatus,
)
from app.services.errors import NotFoundError
from app.services.webdav import WebDavEntry
from tests.conftest import signed_in_settings, signed_in_user_id

# Rows need an owner; foreign keys are not enforced here, so no user row is needed.
OWNER = "owner-1"

ROOT = "/Test-Outbox"
TRASH = "/Test-Trash"
WATCH = "/Test-Inbox"


class FakeWebDav:
    def __init__(self) -> None:
        self.listings: dict[str, list[WebDavEntry]] = {}
        self.existing: set[str] = set()
        self.moves: list[tuple[str, str]] = []
        self.mkdirs: list[str] = []

    def file_id(self, path: str) -> str | None:
        """Like a server that reports no ids; test_locate.py covers one that does."""
        return None

    def list_dir(self, path: str) -> list[WebDavEntry]:
        if path not in self.listings:
            raise NotFoundError("That folder is no longer on the server.")
        return self.listings[path]

    def list_dirs_only(self, path: str) -> list[WebDavEntry]:
        return [entry for entry in self.list_dir(path) if entry.is_dir]

    def exists(self, path: str) -> bool:
        return path in self.existing

    def mkdir_p(self, path: str) -> None:
        self.mkdirs.append(path)
        self.existing.add(path)
        self.listings.setdefault(path, [])

    def move(self, source: str, destination: str) -> None:
        self.moves.append((source, destination))
        self.existing.discard(source)
        self.existing.add(destination)


def folder(path: str) -> WebDavEntry:
    name = path.rsplit("/", 1)[-1]
    return WebDavEntry(path=path, name=name, is_dir=True)


def file_entry(path: str, *, size: int = 100, modified: datetime | None = None) -> WebDavEntry:
    from datetime import UTC

    name = path.rsplit("/", 1)[-1]
    return WebDavEntry(
        path=path,
        name=name,
        is_dir=False,
        size_bytes=size,
        modified=modified or datetime(2026, 8, 21, 12, 0, tzinfo=UTC),
    )


@pytest.fixture
def fake() -> Iterator[FakeWebDav]:
    stub = FakeWebDav()
    app.dependency_overrides[get_webdav] = lambda: stub
    app.dependency_overrides[get_browse_webdav] = lambda: stub
    yield stub
    app.dependency_overrides.pop(get_webdav, None)
    app.dependency_overrides.pop(get_browse_webdav, None)


@pytest.fixture
def configured(client: TestClient) -> TestClient:
    with Session(db.engine) as session:
        settings = signed_in_settings(session)
        settings.allowed_root_folders = [ROOT]
        settings.trash_folder_path = TRASH
        settings.watch_folder_path = WATCH
        session.add(settings)
        session.commit()
    return client


def make_document(name: str = "scan.pdf") -> str:
    with Session(db.engine) as session:
        document = Document(
            user_id=signed_in_user_id(),
            webdav_path=f"{WATCH}/{name}",
            original_filename=name,
            mime_type="application/pdf",
            file_size_bytes=1024,
            page_count=1,
            content_hash=f"hash-{name}",
            scanned_at=datetime(2026, 8, 21, 9, 0),
            discovered_at=datetime(2026, 8, 21, 9, 1),
            status=DocumentStatus.pending,
            proposal_status=ProposalStatus.ready,
        )
        session.add(document)
        session.commit()
        return document.id


class TestFolderNodeFiles:
    def test_lists_newest_files_first_capped(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        fake.listings[ROOT] = [folder(f"{ROOT}/sub")] + [
            file_entry(f"{ROOT}/f{day:02}.pdf", modified=datetime(2026, 1, day, tzinfo=UTC))
            for day in range(1, 26)
        ]
        fake.listings[f"{ROOT}/sub"] = []

        body = configured.get("/api/v1/folders/tree").json()

        assert body[0]["file_count"] == 25
        assert len(body[0]["recent_files"]) == 20
        assert body[0]["recent_files"][:2] == ["f25.pdf", "f24.pdf"]


class TestFolderBrowse:
    def test_lists_the_server_root_without_allowed_roots(
        self, client: TestClient, fake: FakeWebDav
    ) -> None:
        """Settings needs to browse before any root is configured."""
        fake.listings["/"] = [folder("/Docs"), file_entry("/a.pdf")]
        fake.listings["/Docs"] = []

        body = client.get("/api/v1/folders/browse").json()

        assert [node["path"] for node in body] == ["/Docs"]

    def test_rejects_traversal(self, client: TestClient, fake: FakeWebDav) -> None:
        response = client.get("/api/v1/folders/browse?path=/Docs/../..")

        assert response.status_code == 422


class TestFolderTree:
    def test_top_level_is_the_allowed_roots_only(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        """SPEC 8.5: nothing outside the allowed roots is reachable through the picker."""
        fake.listings[ROOT] = [folder(f"{ROOT}/2026"), file_entry(f"{ROOT}/a.pdf")]
        fake.listings[f"{ROOT}/2026"] = []

        body = configured.get("/api/v1/folders/tree").json()

        assert [node["path"] for node in body] == [ROOT]
        assert body[0]["has_children"] is True
        assert body[0]["file_count"] == 1
        assert body[0]["children"] is None

    def test_lists_children_of_a_path(self, configured: TestClient, fake: FakeWebDav) -> None:
        fake.listings[ROOT] = [folder(f"{ROOT}/2026"), folder(f"{ROOT}/2025")]
        fake.listings[f"{ROOT}/2026"] = [file_entry(f"{ROOT}/2026/a.pdf")]
        fake.listings[f"{ROOT}/2025"] = []

        body = configured.get(f"/api/v1/folders/tree?path={ROOT}").json()

        assert sorted(node["path"] for node in body) == [f"{ROOT}/2025", f"{ROOT}/2026"]

    def test_hides_a_watch_folder_inside_a_root(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        """SPEC 7.3: approve refuses it, so the picker does not offer it."""
        with Session(db.engine) as session:
            settings = signed_in_settings(session)
            settings.watch_folder_path = f"{ROOT}/Scans"
            session.add(settings)
            session.commit()
        fake.listings[ROOT] = [folder(f"{ROOT}/Scans"), folder(f"{ROOT}/2026")]
        fake.listings[f"{ROOT}/2026"] = []

        body = configured.get(f"/api/v1/folders/tree?path={ROOT}").json()

        assert [node["path"] for node in body] == [f"{ROOT}/2026"]

    def test_refuses_a_path_outside_the_allowed_roots(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        response = configured.get("/api/v1/folders/tree?path=/etc")

        assert response.status_code == 403
        assert response.json()["error"]["code"] == "outside_allowed_roots"

    def test_reports_when_no_roots_are_configured(
        self, client: TestClient, fake: FakeWebDav
    ) -> None:
        response = client.get("/api/v1/folders/tree")

        assert response.status_code == 422
        assert "Settings" in response.json()["error"]["message"]


class TestCreateFolder:
    def test_creates_under_an_allowed_root(self, configured: TestClient, fake: FakeWebDav) -> None:
        fake.listings[ROOT] = []

        body = configured.post("/api/v1/folders", json={"parent_path": ROOT, "name": "2026"}).json()

        assert body["path"] == f"{ROOT}/2026"
        assert body["name"] == "2026"
        assert f"{ROOT}/2026" in fake.mkdirs

    def test_refuses_an_existing_folder(self, configured: TestClient, fake: FakeWebDav) -> None:
        fake.existing.add(f"{ROOT}/2026")

        response = configured.post("/api/v1/folders", json={"parent_path": ROOT, "name": "2026"})

        assert response.status_code == 409

    @pytest.mark.parametrize("name", ["", "  ", "a/b", "bad|name", "..", "x" * 101])
    def test_refuses_invalid_names(
        self, configured: TestClient, fake: FakeWebDav, name: str
    ) -> None:
        response = configured.post("/api/v1/folders", json={"parent_path": ROOT, "name": name})

        assert response.status_code == 422
        assert fake.mkdirs == []

    def test_refuses_a_parent_outside_the_allowed_roots(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        response = configured.post("/api/v1/folders", json={"parent_path": "/etc", "name": "evil"})

        assert response.status_code == 403
        assert fake.mkdirs == []


class TestCreateFolderPath:
    def test_creates_every_missing_level(self, configured: TestClient, fake: FakeWebDav) -> None:
        fake.existing.add(ROOT)

        response = configured.post("/api/v1/folders/path", json={"path": f"{ROOT}/Sunrise/2026/"})

        assert response.status_code == 200
        assert response.json()["path"] == f"{ROOT}/Sunrise/2026"
        assert fake.mkdirs == [f"{ROOT}/Sunrise/2026"]

    def test_refuses_a_path_outside_the_allowed_roots(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        response = configured.post("/api/v1/folders/path", json={"path": "/Photos/2026"})

        assert response.status_code == 403
        assert fake.mkdirs == []

    @pytest.mark.parametrize("path", [f"{ROOT}/../etc", f"{ROOT}\\x", "relative/path"])
    def test_refuses_escapes(self, configured: TestClient, fake: FakeWebDav, path: str) -> None:
        fake.existing.add(ROOT)

        response = configured.post("/api/v1/folders/path", json={"path": path})

        assert response.status_code in (403, 422)
        assert fake.mkdirs == []

    def test_refuses_a_name_the_picker_would_refuse(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        fake.existing.add(ROOT)

        response = configured.post("/api/v1/folders/path", json={"path": f"{ROOT}/bad|name/x"})

        assert response.status_code == 422
        assert fake.mkdirs == []

    @pytest.mark.parametrize("segment", [" Finance", "Finance ", " " + "x" * 100])
    def test_refuses_names_with_spaces_at_their_ends(
        self, configured: TestClient, fake: FakeWebDav, segment: str
    ) -> None:
        fake.existing.add(ROOT)

        response = configured.post("/api/v1/folders/path", json={"path": f"{ROOT}/{segment}/2026"})

        assert response.status_code == 422
        assert fake.mkdirs == []

    def test_refuses_the_watch_folder(self, client: TestClient, fake: FakeWebDav) -> None:
        with Session(db.engine) as session:
            settings = signed_in_settings(session)
            settings.allowed_root_folders = [ROOT]
            settings.watch_folder_path = f"{ROOT}/Inbox"
            session.add(settings)
            session.commit()
        fake.existing.update({ROOT, f"{ROOT}/Inbox"})

        response = client.post("/api/v1/folders/path", json={"path": f"{ROOT}/Inbox/new"})

        assert response.status_code == 422
        assert fake.mkdirs == []

    def test_refuses_a_folder_that_already_exists(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        fake.existing.update({ROOT, f"{ROOT}/2026"})

        response = configured.post("/api/v1/folders/path", json={"path": f"{ROOT}/2026"})

        assert response.status_code == 409


class TestFolderContext:
    def test_returns_newest_siblings_first_capped_at_five(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        from datetime import UTC

        fake.listings[ROOT] = [
            file_entry(f"{ROOT}/f{i}.pdf", modified=datetime(2026, 1, i + 1, tzinfo=UTC))
            for i in range(8)
        ]

        body = configured.get(f"/api/v1/folders/context?path={ROOT}").json()

        assert body["exists"] is True
        assert body["total_file_count"] == 8
        assert len(body["siblings"]) == 5
        assert [s["filename"] for s in body["siblings"]] == [
            "f7.pdf",
            "f6.pdf",
            "f5.pdf",
            "f4.pdf",
            "f3.pdf",
        ]

    def test_lists_every_file_when_asked_for_all(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        """The picker's "+N more" loads the rest of the folder, still newest first."""
        from datetime import UTC

        fake.listings[ROOT] = [
            file_entry(f"{ROOT}/f{i}.pdf", modified=datetime(2026, 1, i + 1, tzinfo=UTC))
            for i in range(30)
        ]

        body = configured.get(f"/api/v1/folders/context?path={ROOT}&all=true").json()

        assert body["total_file_count"] == 30
        assert len(body["siblings"]) == 30
        assert body["siblings"][0]["filename"] == "f29.pdf"
        assert body["siblings"][-1]["filename"] == "f0.pdf"

    def test_all_files_stay_inside_the_allowed_folders(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        response = configured.get("/api/v1/folders/context?path=/Elsewhere&all=true")

        assert response.status_code == 403

    def test_flags_a_filename_collision(self, configured: TestClient, fake: FakeWebDav) -> None:
        fake.listings[ROOT] = [file_entry(f"{ROOT}/taken.pdf")]

        taken = configured.get(f"/api/v1/folders/context?path={ROOT}&filename=taken.pdf").json()
        free = configured.get(f"/api/v1/folders/context?path={ROOT}&filename=free.pdf").json()

        assert taken["filename_collision"] is True
        assert free["filename_collision"] is False

    def test_a_folder_that_does_not_exist_yet_is_not_an_error(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        """The form shows "will be created" rather than an error card."""
        body = configured.get(f"/api/v1/folders/context?path={ROOT}/new").json()

        assert body["exists"] is False
        assert body["siblings"] == []
        assert body["filename_collision"] is False

    def test_lists_the_folders_a_typed_path_would_need(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        fake.existing.update({ROOT, f"{ROOT}/Finance"})

        sunrise = f"{ROOT}/Finance/Sunrise"

        body = configured.get(f"/api/v1/folders/context?path={sunrise}/2026").json()

        assert body["missing_folders"] == [sunrise, f"{sunrise}/2026"]

    def test_stops_at_the_allowed_root(self, configured: TestClient, fake: FakeWebDav) -> None:
        body = configured.get(f"/api/v1/folders/context?path={ROOT}/a").json()

        assert body["missing_folders"] == [ROOT, f"{ROOT}/a"]

    def test_lists_similar_names_beyond_the_newest_five(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        from datetime import UTC

        fake.listings[ROOT] = [
            file_entry(f"{ROOT}/{name}", modified=datetime(2026, 1, 28 - i, tzinfo=UTC))
            for i, name in enumerate(
                [
                    *(f"2026.01.0{n} Migros Quittung.pdf" for n in range(1, 7)),
                    "2025.12.01 Sunrise Rechnung.pdf",
                    "2025.11.01 Sunrise Rechnung.pdf",
                    "2025.10.01 Sunrize Rechnung.pdf",
                ]
            )
        ]

        body = configured.get(
            "/api/v1/folders/context",
            params={"path": ROOT, "filename": "2026.02.01 Sunrise Rechnung.pdf"},
        ).json()

        assert [(s["filename"], s["alike_count"]) for s in body["similar"]] == [
            ("2025.12.01 Sunrise Rechnung.pdf", 2),
            ("2025.10.01 Sunrize Rechnung.pdf", 1),
        ]
        assert len(body["siblings"]) == 5

    def test_excludes_subfolders_from_the_sibling_list(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        fake.listings[ROOT] = [folder(f"{ROOT}/2026"), file_entry(f"{ROOT}/a.pdf")]

        body = configured.get(f"/api/v1/folders/context?path={ROOT}").json()

        assert [s["filename"] for s in body["siblings"]] == ["a.pdf"]
        assert body["total_file_count"] == 1


class TestRoutingEndpoints:
    def test_approve_returns_document_and_history_entry(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        document_id = make_document()

        body = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={"final_name": "Filed Name", "final_folder_path": ROOT, "document_date": None},
        ).json()

        assert body["document"]["status"] == "moved"
        assert body["history_entry"]["final_filename"] == "Filed Name.pdf"
        assert body["history_entry"]["revertible"] is True

    def test_a_statement_that_cannot_be_imported_is_still_filed(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        body = configured.post(
            f"/api/v1/documents/{make_document()}/approve",
            json={
                "final_name": "Statement",
                "final_folder_path": ROOT,
                "statement_import": {"account_id": "acc-1", "numbers": []},
            },
        ).json()

        assert body["document"]["status"] == "moved"
        # No Cash-Flow is connected here.
        assert body["statement_import"]["status"] == "failed"
        assert "Connect Cash-Flow" in body["statement_import"]["message"]

    def test_approve_from_fields_assembles_the_name(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        document_id = make_document()

        response = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={
                "name_fields": {"sender": "Rega", "title": "Gönnerschaft"},
                "final_folder_path": ROOT,
                "document_date": "2026-01-08",
            },
        )

        assert response.status_code == 200, response.text
        assert response.json()["history_entry"]["final_filename"] == (
            "2026.01.08 Rega Gönnerschaft.pdf"
        )

    def test_approve_with_neither_a_name_nor_fields_is_422(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        document_id = make_document()

        response = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={"final_folder_path": ROOT, "document_date": None},
        )

        assert response.status_code == 422
        assert fake.moves == []

    def test_approve_collision_is_409(self, configured: TestClient, fake: FakeWebDav) -> None:
        document_id = make_document()
        fake.existing.add(f"{ROOT}/Taken.pdf")

        response = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={"final_name": "Taken", "final_folder_path": ROOT, "document_date": None},
        )

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "filename_collision"
        assert fake.moves == []

    def test_skip_advances_the_count(self, configured: TestClient, fake: FakeWebDav) -> None:
        document_id = make_document()

        body = configured.post(f"/api/v1/documents/{document_id}/skip").json()

        assert body["document"]["status"] == "skipped"
        assert body["document"]["skip_count"] == 1

    def test_trash_moves_and_records(self, configured: TestClient, fake: FakeWebDav) -> None:
        document_id = make_document()

        body = configured.post(f"/api/v1/documents/{document_id}/trash").json()

        assert body["document"]["status"] == "trashed"
        assert body["history_entry"]["action"] == "trashed"
        assert fake.moves == [(f"{WATCH}/scan.pdf", f"{TRASH}/scan.pdf")]


class TestWatchFolderBoundary:
    def test_approve_refuses_a_watch_folder_inside_an_allowed_root(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        # Filed there, the poller would ingest it again on the next tick, forever.
        with Session(db.engine) as session:
            settings = signed_in_settings(session)
            settings.watch_folder_path = f"{ROOT}/Inbox"
            session.add(settings)
            session.commit()
        document_id = make_document()

        response = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={
                "final_name": "Filed",
                "final_folder_path": f"{ROOT}/Inbox",
                "document_date": None,
            },
        )

        assert response.status_code == 422
        assert fake.moves == []

    def test_documents_from_a_previous_watch_folder_stay_reachable(
        self, configured: TestClient
    ) -> None:
        from app.services import settings as settings_service

        open_id = make_document("open.pdf")
        filed_id = make_document("filed.pdf")
        with Session(db.engine) as session:
            filed = session.get(Document, filed_id)
            assert filed is not None
            filed.webdav_path = "/Elsewhere/filed.pdf"
            filed.status = DocumentStatus.moved
            session.add(filed)
            settings = signed_in_settings(session)
            settings.watch_folder_path = "/New-Inbox"
            session.add(settings)
            session.commit()
            assert session.get(Document, open_id) is not None

            roots = settings_service.permitted_roots(session, settings)

        # Still queued from the old folder: approvable where it is. Already filed: not a
        # reason to widen anything.
        assert WATCH in roots
        assert "/New-Inbox" in roots
        assert "/Elsewhere" not in roots


class TestHistory:
    def _entry(self, session: Session, name: str, processed_at: datetime) -> HistoryEntry:
        document = Document(
            user_id=signed_in_user_id(),
            webdav_path=f"{ROOT}/{name}",
            original_filename=name,
            mime_type="application/pdf",
            file_size_bytes=1,
            content_hash=f"h-{name}",
            scanned_at=datetime(2026, 8, 21, 9, 0),
            discovered_at=datetime(2026, 8, 21, 9, 1),
            status=DocumentStatus.moved,
        )
        session.add(document)
        session.commit()
        entry = HistoryEntry(
            document_id=document.id,
            original_filename=name,
            final_filename=name,
            final_folder_path=ROOT,
            source_folder_path=WATCH,
            action=HistoryAction.moved,
            was_overridden=False,
            suggestion_snapshot={},
            processed_at=processed_at,
            revertible=True,
        )
        session.add(entry)
        session.commit()
        return entry

    def test_revert_puts_the_document_back_in_the_queue(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        document_id = make_document()
        approved = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={"final_name": "Filed", "final_folder_path": ROOT, "document_date": None},
        ).json()
        entry_id = approved["history_entry"]["id"]
        fake.moves.clear()

        body = configured.post(f"/api/v1/history/{entry_id}/revert").json()

        assert body["document"]["status"] == "pending"
        assert body["history_entry"]["revertible"] is False
        assert fake.moves == [(f"{ROOT}/Filed.pdf", f"{WATCH}/scan.pdf")]

        # Open again, which is the point of revert.
        ready = configured.get("/api/v1/inbox?group=ready").json()
        assert [i["id"] for i in ready["items"]] == [document_id]

    def test_reverting_twice_is_409(self, configured: TestClient, fake: FakeWebDav) -> None:
        document_id = make_document()
        approved = configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={"final_name": "Filed", "final_folder_path": ROOT, "document_date": None},
        ).json()
        entry_id = approved["history_entry"]["id"]
        configured.post(f"/api/v1/history/{entry_id}/revert")

        response = configured.post(f"/api/v1/history/{entry_id}/revert")

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "not_revertible"

    def test_history_records_the_full_round_trip(
        self, configured: TestClient, fake: FakeWebDav
    ) -> None:
        document_id = make_document()
        configured.post(
            f"/api/v1/documents/{document_id}/approve",
            json={"final_name": "Filed", "final_folder_path": ROOT, "document_date": None},
        )

        items = configured.get("/api/v1/inbox?group=done").json()["items"]

        assert len(items) == 1
        assert items[0]["id"] == document_id
        assert items[0]["folder"] == ROOT
        assert items[0]["revertible"] is True
        assert items[0]["processed_at"].endswith("+00:00")


class TestNoDeleteEndpointExists:
    def test_no_route_deletes_anything(self) -> None:
        """CLAUDE.md rule 1: trash means moving to the trash folder."""
        for route in app.router.routes:
            methods = getattr(route, "methods", set()) or set()
            path = getattr(route, "path", "")
            assert "DELETE" not in methods, f"{path} exposes DELETE"


class TestPromptContext:
    """The folder tree and example filenames sent to the AI with every proposal."""

    @pytest.fixture
    def archive(self) -> FakeWebDav:
        # The watch folder and trash living *inside* an allowed root is a common layout,
        # and exactly where unsorted scans used to leak into the naming examples.
        stub = FakeWebDav()
        stub.listings = {
            "/Docs": [folder("/Docs/Inbox"), folder("/Docs/Trash"), folder("/Docs/Finance")],
            "/Docs/Inbox": [file_entry("/Docs/Inbox/scan_0041.pdf")],
            "/Docs/Trash": [file_entry("/Docs/Trash/scan_0007.pdf")],
            "/Docs/Finance": [
                file_entry(
                    "/Docs/Finance/2025.01.13 Green Rechnung 9000001.pdf",
                    modified=datetime(2025, 1, 13),
                ),
                file_entry(
                    "/Docs/Finance/2026.08.13 green Rechnung 9253636.pdf",
                    modified=datetime(2026, 8, 13),
                ),
            ],
        }
        return stub

    def _context(self, stub: FakeWebDav) -> tuple[list[str], list[str]]:
        from app.services import folders

        app_settings = AppSettings(
            id=1,
            user_id=OWNER,
            allowed_root_folders=["/Docs"],
            trash_folder_path="/Docs/Trash",
            watch_folder_path="/Docs/Inbox",
        )
        return folders.prompt_context(stub, app_settings)  # type: ignore[arg-type]

    def test_examples_come_from_filed_documents_not_the_inbox_or_trash(
        self, archive: FakeWebDav
    ) -> None:
        _, samples = self._context(archive)

        assert "scan_0041.pdf" not in samples
        assert "scan_0007.pdf" not in samples
        assert "2026.08.13 green Rechnung 9253636.pdf" in samples

    def test_inbox_and_trash_are_not_offered_as_destinations(self, archive: FakeWebDav) -> None:
        tree, _ = self._context(archive)

        assert tree == ["/Docs", "/Docs/Finance"]

    def test_a_watch_folder_listed_as_an_allowed_root_is_still_skipped(self) -> None:
        # Settings refuses this layout, but the move to per-user settings copied the old
        # WEBDAV_WATCH_FOLDER in without checking it, so existing data can have it.
        from app.services import folders

        stub = FakeWebDav()
        stub.listings = {
            "/Test-Inbox": [file_entry("/Test-Inbox/08_22_2026_10_24_10_AM.pdf")],
            "/Docs": [file_entry("/Docs/2026.08.13 green Rechnung 9253636.pdf")],
        }
        app_settings = AppSettings(
            id=1,
            user_id=OWNER,
            allowed_root_folders=["/Test-Inbox", "/Docs"],
            trash_folder_path="/Trash",
            watch_folder_path="/Test-Inbox",
        )

        tree, samples = folders.prompt_context(stub, app_settings)  # type: ignore[arg-type]

        assert tree == ["/Docs"]
        assert samples == ["2026.08.13 green Rechnung 9253636.pdf"]

    def test_only_examples_that_follow_the_filename_pattern_are_sent(self) -> None:
        # The model copies examples over a written rule: an old year-only name taught it to
        # write "2026 Helvetia ..." despite a pattern asking for the full date.
        from app.services import folders

        stub = FakeWebDav()
        stub.listings = {
            "/Docs": [
                file_entry("/Docs/2026 Steuern.pdf"),
                file_entry("/Docs/2026.08.13 green Rechnung 9253636.pdf"),
            ],
        }
        app_settings = AppSettings(
            id=1,
            user_id=OWNER,
            allowed_root_folders=["/Docs"],
            trash_folder_path="/Trash",
            watch_folder_path="/Inbox",
            filename_pattern=r"^\d{4}\.\d{2}\.\d{2} .+$",
        )

        _, samples = folders.prompt_context(stub, app_settings)  # type: ignore[arg-type]

        assert samples == ["2026.08.13 green Rechnung 9253636.pdf"]

    def test_most_recently_filed_examples_come_first(self, archive: FakeWebDav) -> None:
        # The naming convention drifts; the newest files show the one in use now.
        _, samples = self._context(archive)

        assert samples[0] == "2026.08.13 green Rechnung 9253636.pdf"
