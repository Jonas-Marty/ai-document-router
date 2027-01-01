"""Files renamed or moved in Nextcloud, outside the app (SPEC 6.2b)."""

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.jobs import poller
from app.models import (
    AppSettings,
    Document,
    DocumentStatus,
    HistoryAction,
    HistoryEntry,
    ProposalStatus,
    TestCase,
    TestCaseSource,
)
from app.services import documents, inbox, locate, router
from app.services.audit import Actor
from app.services.errors import NotFoundError, NotRevertible, WebDAVConflict
from app.services.extraction import sha256
from app.services.paths import is_within
from app.services.times import utc_now
from app.services.webdav import WebDavEntry, WebDAVError, WebDavService, parent_of

OWNER = "owner-1"
ACTOR = Actor(user_id=None, label="test")
WATCH = "/Scans"
ROOT = "/Documents"
TRASH = "/Trash"


class FakeNextcloud:
    """Files with ids that survive a move, as Nextcloud's do."""

    def __init__(self, *, reports_ids: bool = True) -> None:
        self.files: dict[str, tuple[str, bytes]] = {}
        self.reports_ids = reports_ids
        self.reads: list[str] = []
        self.made: list[str] = []
        self.roots = [WATCH, ROOT, TRASH]
        self._next = 100

    def put(self, path: str, body: bytes) -> str:
        self._next += 1
        self.files[path] = (str(self._next), body)
        return str(self._next)

    def rename(self, before: str, after: str) -> None:
        self.files[after] = self.files.pop(before)

    def permits(self, path: str) -> bool:
        return any(is_within(root, path) for root in self.roots)

    def list_dir(self, path: str) -> list[WebDavEntry]:
        return [
            WebDavEntry(
                path=file,
                name=file.rsplit("/", 1)[-1],
                is_dir=False,
                size_bytes=len(self.files[file][1]),
                modified=utc_now() - timedelta(hours=1),
                content_type="application/pdf",
            )
            for file in sorted(self.files)
            if parent_of(file) == path
        ]

    def exists(self, path: str) -> bool:
        return path in self.files

    def file_id(self, path: str) -> str | None:
        if path not in self.files:
            raise NotFoundError("gone")
        return self.files[path][0] if self.reports_ids else None

    def find_by_ids(self, file_ids: list[str]) -> dict[str, str]:
        return {fid: path for path, (fid, _) in self.files.items() if fid in file_ids}

    def read_stream(self, path: str, chunk_size: int = 65536) -> Iterator[bytes]:
        if path not in self.files:
            raise NotFoundError("gone")
        self.reads.append(path)
        yield self.files[path][1]

    def mkdir_p(self, path: str) -> None:
        self.made.append(path)

    def move(self, source: str, destination: str) -> None:
        if source not in self.files:
            raise NotFoundError("gone")
        if destination in self.files:
            raise WebDAVConflict("taken")
        self.rename(source, destination)


@pytest.fixture(autouse=True)
def fresh_sweep() -> None:
    locate._sweep_offsets.clear()


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(
            AppSettings(
                id=1,
                user_id=OWNER,
                allowed_root_folders=[ROOT],
                trash_folder_path=TRASH,
                watch_folder_path=WATCH,
            )
        )
        s.commit()
        yield s


@pytest.fixture
def app_settings(session: Session) -> AppSettings:
    found = session.get(AppSettings, 1)
    assert found is not None
    return found


@pytest.fixture
def cloud() -> FakeNextcloud:
    return FakeNextcloud()


def add(
    session: Session,
    cloud: FakeNextcloud,
    path: str,
    status: DocumentStatus = DocumentStatus.pending,
    *,
    with_id: bool = True,
) -> Document:
    body = path.encode()
    file_id = cloud.put(path, body)
    name = path.rsplit("/", 1)[-1]
    document = Document(
        user_id=OWNER,
        webdav_path=path,
        original_filename="scan.pdf" if status in locate.FILED_STATUSES else name,
        mime_type="application/pdf",
        file_size_bytes=len(body),
        content_hash=sha256(body),
        scanned_at=datetime(2026, 12, 1),
        discovered_at=datetime(2026, 12, 1),
        status=status,
        proposal_status=ProposalStatus.ready,
        file_id=file_id if with_id else None,
    )
    session.add(document)
    if status in locate.FILED_STATUSES:
        session.add(
            HistoryEntry(
                document_id=document.id,
                original_filename="scan.pdf",
                final_filename=name,
                final_folder_path=parent_of(path),
                source_folder_path=WATCH,
                action=HistoryAction.moved,
                was_overridden=False,
                suggestion_snapshot={},
                processed_at=datetime(2026, 12, 2),
                revertible=True,
            )
        )
    session.commit()
    return document


def entry_of(session: Session, document: Document) -> HistoryEntry:
    return session.exec(select(HistoryEntry).where(HistoryEntry.document_id == document.id)).one()


def approve(
    session: Session, cloud: FakeNextcloud, app_settings: AppSettings, document: Document, name: str
) -> Document:
    filed, _ = router.approve(
        session,
        cloud,  # type: ignore[arg-type]
        app_settings,
        document.id,
        final_name=name,
        final_folder_path=ROOT,
        document_date=None,
        actor=ACTOR,
    )
    return filed


class TestInbox:
    def test_a_new_scan_keeps_its_file_id(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        file_id = cloud.put(f"{WATCH}/a.pdf", b"a")

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert session.exec(select(Document)).one().file_id == file_id

    @pytest.mark.parametrize("with_id", [True, False])
    def test_a_scan_edited_in_place_is_looked_at_once(
        self,
        session: Session,
        cloud: FakeNextcloud,
        app_settings: AppSettings,
        monkeypatch: pytest.MonkeyPatch,
        with_id: bool,
    ) -> None:
        path = f"{WATCH}/a.pdf"
        document = add(session, cloud, path, with_id=with_id)
        cloud.files[path] = (cloud.files[path][0], b"edited, and longer than it was before")
        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]
        asked: list[str] = []
        monkeypatch.setattr(cloud, "file_id", lambda path: asked.append(path))

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert asked == []
        assert document.status is DocumentStatus.pending
        assert session.exec(select(Document)).one().file_size_bytes == len(cloud.files[path][1])

    @pytest.mark.parametrize("with_id", [True, False])
    def test_a_renamed_scan_stays_the_same_document(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings, with_id: bool
    ) -> None:
        """Without a stored id the contents say so: documents from before ids were kept, and
        those already stuck because of a rename."""
        document = add(session, cloud, f"{WATCH}/a.pdf", with_id=with_id)
        cloud.rename(f"{WATCH}/a.pdf", f"{WATCH}/Invoice.pdf")

        added = poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert added == {}
        only = session.exec(select(Document)).one()
        assert only.id == document.id
        assert (only.webdav_path, only.original_filename) == (f"{WATCH}/Invoice.pdf", "Invoice.pdf")
        assert only.file_id == cloud.file_id(f"{WATCH}/Invoice.pdf")
        if with_id:
            assert cloud.reads == []

    @pytest.mark.parametrize("with_id", [True, False])
    def test_a_scan_that_cannot_be_followed_does_not_stop_the_pass(
        self,
        session: Session,
        cloud: FakeNextcloud,
        app_settings: AppSettings,
        monkeypatch: pytest.MonkeyPatch,
        with_id: bool,
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf", with_id=with_id)
        cloud.rename(f"{WATCH}/a.pdf", f"{WATCH}/b.pdf")
        cloud.put(f"{WATCH}/c.pdf", b"another scan")

        def refuse(*args: object) -> None:
            raise WebDAVConflict("taken")

        monkeypatch.setattr(locate, "relocate", refuse)

        added = poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert len(added) == 1
        assert document.webdav_path == f"{WATCH}/a.pdf"

    def test_one_failed_lookup_only_delays_that_file(
        self,
        session: Session,
        cloud: FakeNextcloud,
        app_settings: AppSettings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        waiting = add(session, cloud, f"{WATCH}/a.pdf", with_id=False)
        cloud.put(f"{WATCH}/b.pdf", b"b")
        second_id = cloud.put(f"{WATCH}/c.pdf", b"c")
        lookup = cloud.file_id

        def flaky(path: str) -> str | None:
            if path != f"{WATCH}/c.pdf":
                raise WebDAVError("timeout")
            return lookup(path)

        monkeypatch.setattr(cloud, "file_id", flaky)
        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        recorded = {d.webdav_path: d.file_id for d in session.exec(select(Document)).all()}
        assert recorded == {f"{WATCH}/a.pdf": None, f"{WATCH}/c.pdf": second_id}

        monkeypatch.setattr(cloud, "file_id", lookup)
        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert waiting.file_id is not None
        assert len(session.exec(select(Document)).all()) == 3

    def test_works_on_a_server_without_ids(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        cloud = FakeNextcloud(reports_ids=False)
        add(session, cloud, f"{WATCH}/a.pdf", with_id=False)
        cloud.rename(f"{WATCH}/a.pdf", f"{WATCH}/b.pdf")

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert session.exec(select(Document)).one().webdav_path == f"{WATCH}/b.pdf"

    def test_a_second_copy_is_still_a_duplicate(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        add(session, cloud, f"{WATCH}/a.pdf")
        cloud.put(f"{WATCH}/copy.pdf", f"{WATCH}/a.pdf".encode())

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert session.exec(select(Document)).one().webdav_path == f"{WATCH}/a.pdf"

    def test_a_waiting_document_without_an_id_gets_one(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf", with_id=False)

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert document.file_id == cloud.file_id(f"{WATCH}/a.pdf")

    def test_approve_files_a_scan_renamed_a_moment_ago(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.rename(f"{WATCH}/a.pdf", f"{WATCH}/b.pdf")

        filed = approve(session, cloud, app_settings, document, "Filed")

        assert filed.webdav_path == f"{ROOT}/Filed.pdf"
        assert set(cloud.files) == {f"{ROOT}/Filed.pdf"}

    def test_approve_never_files_another_scan_that_took_the_old_name(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/scan.pdf")
        cloud.rename(f"{WATCH}/scan.pdf", f"{WATCH}/b.pdf")
        cloud.put(f"{WATCH}/scan.pdf", b"another scan")

        approve(session, cloud, app_settings, document, "Filed")

        assert cloud.files[f"{ROOT}/Filed.pdf"][1] == f"{WATCH}/scan.pdf".encode()
        assert cloud.files[f"{WATCH}/scan.pdf"][1] == b"another scan"

    def test_trash_follows_a_rename(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.rename(f"{WATCH}/a.pdf", f"{WATCH}/b.pdf")

        router.trash(session, cloud, app_settings, document.id, actor=ACTOR)  # type: ignore[arg-type]

        assert set(cloud.files) == {f"{TRASH}/b.pdf"}

    def test_a_scan_moved_out_of_reach_says_where_it_is(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.rename(f"{WATCH}/a.pdf", "/Private/a.pdf")

        with pytest.raises(WebDAVConflict, match="moved to /Private"):
            approve(session, cloud, app_settings, document, "Filed")

        assert "/Private/a.pdf" in cloud.files
        assert document.status is DocumentStatus.pending

    def test_the_same_file_uploaded_again_is_still_the_document(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        new_id = cloud.put(f"{WATCH}/a.pdf", f"{WATCH}/a.pdf".encode())

        filed = approve(session, cloud, app_settings, document, "Filed")

        assert filed.file_id == new_id

    def test_another_file_in_place_of_a_deleted_one_is_not_touched(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/scan.pdf")
        cloud.put(f"{WATCH}/scan.pdf", b"another scan")

        with pytest.raises(WebDAVConflict, match="a different one"):
            approve(session, cloud, app_settings, document, "Filed")
        with pytest.raises(NotFoundError, match="left the inbox"):
            router.trash(session, cloud, app_settings, document.id, actor=ACTOR)  # type: ignore[arg-type]

        assert set(cloud.files) == {f"{WATCH}/scan.pdf"}

    def test_a_failed_search_does_not_let_another_file_through(
        self,
        session: Session,
        cloud: FakeNextcloud,
        app_settings: AppSettings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        document = add(session, cloud, f"{WATCH}/scan.pdf")
        cloud.put(f"{WATCH}/scan.pdf", b"another scan")

        def fail(file_ids: list[str]) -> dict[str, str]:
            raise WebDAVError("no search")

        monkeypatch.setattr(cloud, "find_by_ids", fail)

        with pytest.raises(WebDAVError):
            approve(session, cloud, app_settings, document, "Filed")

        assert set(cloud.files) == {f"{WATCH}/scan.pdf"}


class TestFiled:
    def test_the_poller_picks_up_the_new_name_and_folder(
        self, session: Session, cloud: FakeNextcloud
    ) -> None:
        document = add(session, cloud, f"{ROOT}/Old.pdf", DocumentStatus.moved)
        session.add(
            TestCase(
                user_id=OWNER,
                test_set_id="set",
                source=TestCaseSource.done,
                document_id=document.id,
                path=f"{ROOT}/Old.pdf",
                original_filename="scan.pdf",
                mime_type="application/pdf",
                expected_name="Old",
                expected_folder=ROOT,
                created_at=datetime(2026, 12, 3),
            )
        )
        session.commit()
        cloud.rename(f"{ROOT}/Old.pdf", f"{ROOT}/Bank/New.pdf")

        locate.sweep(session, cloud, OWNER)  # type: ignore[arg-type]

        entry = entry_of(session, document)
        assert document.webdav_path == f"{ROOT}/Bank/New.pdf"
        assert document.original_filename == "scan.pdf"
        assert (entry.final_folder_path, entry.final_filename) == (f"{ROOT}/Bank", "New.pdf")
        case = session.exec(select(TestCase)).one()
        assert (case.path, case.expected_name) == (f"{ROOT}/Bank/New.pdf", "Old")

    def test_the_sweep_reaches_every_document(
        self, session: Session, cloud: FakeNextcloud, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(locate, "SWEEP_BATCH", 2)
        filed = [
            add(session, cloud, f"{ROOT}/{n}.pdf", DocumentStatus.moved, with_id=False)
            for n in range(5)
        ]

        for _ in range(3):
            locate.sweep(session, cloud, OWNER)  # type: ignore[arg-type]

        assert all(document.file_id for document in filed)

    def test_opening_a_renamed_file_finds_it(self, session: Session, cloud: FakeNextcloud) -> None:
        document = add(session, cloud, f"{ROOT}/Old.pdf", DocumentStatus.moved)
        cloud.rename(f"{ROOT}/Old.pdf", f"{ROOT}/New.pdf")

        body = b"".join(locate.read(session, cloud, document))  # type: ignore[arg-type]

        assert body == f"{ROOT}/Old.pdf".encode()

    def test_undo_works_after_a_rename(self, session: Session, cloud: FakeNextcloud) -> None:
        document = add(session, cloud, f"{ROOT}/Old.pdf", DocumentStatus.moved)
        entry = entry_of(session, document)
        cloud.rename(f"{ROOT}/Old.pdf", f"{ROOT}/New.pdf")

        router.revert(session, cloud, OWNER, entry.id, actor=ACTOR)  # type: ignore[arg-type]

        assert set(cloud.files) == {f"{WATCH}/scan.pdf"}

    def test_undo_of_a_deleted_file_is_still_refused(
        self, session: Session, cloud: FakeNextcloud
    ) -> None:
        document = add(session, cloud, f"{ROOT}/Old.pdf", DocumentStatus.moved)
        entry = entry_of(session, document)
        cloud.files.clear()

        with pytest.raises(NotRevertible):
            router.revert(session, cloud, OWNER, entry.id, actor=ACTOR)  # type: ignore[arg-type]

        assert entry.revertible is True
        assert document.gone_since is not None

    def test_undo_leaves_another_file_with_the_same_name_alone(
        self, session: Session, cloud: FakeNextcloud
    ) -> None:
        document = add(session, cloud, f"{ROOT}/Old.pdf", DocumentStatus.moved)
        entry = entry_of(session, document)
        cloud.put(f"{ROOT}/Old.pdf", b"something else")

        with pytest.raises(WebDAVConflict, match="a different one"):
            router.revert(session, cloud, OWNER, entry.id, actor=ACTOR)  # type: ignore[arg-type]

        assert set(cloud.files) == {f"{ROOT}/Old.pdf"}

    def test_a_file_put_back_in_the_watch_folder_is_a_new_scan(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        """Claiming the path for the filed document would hide the file from the queue."""
        document = add(session, cloud, f"{ROOT}/Old.pdf", DocumentStatus.moved)
        cloud.rename(f"{ROOT}/Old.pdf", f"{WATCH}/Old.pdf")

        locate.sweep(session, cloud, OWNER)  # type: ignore[arg-type]
        added = poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert document.webdav_path == f"{ROOT}/Old.pdf"
        assert len(added) == 1

    def test_the_old_name_can_be_used_again(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        earlier = add(session, cloud, f"{ROOT}/Bill.pdf", DocumentStatus.moved)
        cloud.rename(f"{ROOT}/Bill.pdf", f"{ROOT}/Bill 1.pdf")
        document = add(session, cloud, f"{WATCH}/a.pdf")

        approve(session, cloud, app_settings, document, "Bill")

        assert document.webdav_path == f"{ROOT}/Bill.pdf"
        assert earlier.webdav_path == f"{ROOT}/Bill 1.pdf"


class TestDeletedWhileWaiting:
    @pytest.mark.parametrize("with_id", [True, False])
    def test_leaves_the_queue(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings, with_id: bool
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf", with_id=with_id)
        add(session, cloud, f"{WATCH}/b.pdf")
        del cloud.files[f"{WATCH}/a.pdf"]

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert document.status is DocumentStatus.dismissed
        assert document.gone_since is not None
        assert inbox.counts(session, OWNER) == {"analyse": 0, "ready": 1, "done": 0, "trashed": 0}

    def test_comes_back_with_its_proposal_when_restored(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        file = cloud.files.pop(f"{WATCH}/a.pdf")
        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]
        cloud.files[f"{WATCH}/a.pdf"] = file

        added = poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert added == {}
        assert document.status is DocumentStatus.pending
        assert document.gone_since is None
        assert document.proposal_status is ProposalStatus.ready

    def test_comes_back_when_the_same_scan_is_uploaded_again(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        _, body = cloud.files.pop(f"{WATCH}/a.pdf")
        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]
        new_id = cloud.put(f"{WATCH}/b.pdf", body)

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert session.exec(select(Document)).one().id == document.id
        assert (document.webdav_path, document.file_id) == (f"{WATCH}/b.pdf", new_id)
        assert document.status is DocumentStatus.pending

    def test_another_scan_under_its_name_is_a_new_document(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        """Also when both happen between two ticks, which the size gives away."""
        document = add(session, cloud, f"{WATCH}/scan.pdf")
        cloud.put(f"{WATCH}/scan.pdf", b"another scan altogether")

        added = poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert document.gone_since is not None
        assert len(added) == 1
        assert document.id not in added

    def test_stays_while_the_search_fails(
        self,
        session: Session,
        cloud: FakeNextcloud,
        app_settings: AppSettings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.files.clear()

        def fail(file_ids: list[str]) -> dict[str, str]:
            raise WebDAVError("no search")

        monkeypatch.setattr(cloud, "find_by_ids", fail)
        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert document.status is DocumentStatus.pending

    def test_moved_out_of_the_inbox_is_not_deleted(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.rename(f"{WATCH}/a.pdf", "/Private/a.pdf")

        poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        assert document.status is DocumentStatus.pending

    def test_approving_it_says_so_and_creates_no_folder(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.files.clear()

        for _ in range(2):
            with pytest.raises(NotFoundError, match="no longer in Nextcloud"):
                approve(session, cloud, app_settings, document, "Filed")

        assert cloud.made == []


class TestDeletedAfterFiling:
    def gone(self, session: Session, cloud: FakeNextcloud) -> tuple[Document, tuple[str, bytes]]:
        document = add(session, cloud, f"{ROOT}/Bill.pdf", DocumentStatus.moved)
        file = cloud.files.pop(f"{ROOT}/Bill.pdf")
        locate.sweep(session, cloud, OWNER)  # type: ignore[arg-type]
        return document, file

    def card(self, session: Session) -> inbox.Card:
        return inbox.page(session, None, OWNER, group=inbox.Group.done).items[0]

    def test_stays_in_done_marked_and_without_undo(
        self, session: Session, cloud: FakeNextcloud
    ) -> None:
        document, _ = self.gone(session, cloud)

        card = self.card(session)
        assert document.status is DocumentStatus.moved
        assert (card.gone, card.revertible, card.folder) == (True, False, ROOT)

    def test_a_restored_file_is_a_normal_document_again(
        self, session: Session, cloud: FakeNextcloud
    ) -> None:
        _, file = self.gone(session, cloud)
        cloud.files[f"{ROOT}/Bill.pdf"] = file

        locate.sweep(session, cloud, OWNER)  # type: ignore[arg-type]

        card = self.card(session)
        assert (card.gone, card.revertible) == (False, True)

    def test_its_name_can_be_used_again(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        old, _ = self.gone(session, cloud)
        document = add(session, cloud, f"{WATCH}/a.pdf")

        approve(session, cloud, app_settings, document, "Bill")
        locate.sweep(session, cloud, OWNER)  # type: ignore[arg-type]

        assert document.webdav_path == old.webdav_path == f"{ROOT}/Bill.pdf"
        assert (document.gone_since is None, old.gone_since is None) == (True, False)
        with pytest.raises(WebDAVConflict, match="a different one"):
            locate.read(session, cloud, old)  # type: ignore[arg-type]

    def test_undo_never_takes_the_file_of_the_document_that_has_its_name_now(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        """Even with the same contents, which is otherwise proof that it is the same file."""
        old, (_, body) = self.gone(session, cloud)
        document = add(session, cloud, f"{WATCH}/a.pdf")
        cloud.files[f"{WATCH}/a.pdf"] = (document.file_id or "", body)
        approve(session, cloud, app_settings, document, "Bill")

        with pytest.raises(NotRevertible):
            router.revert(session, cloud, OWNER, entry_of(session, old).id, actor=ACTOR)  # type: ignore[arg-type]

        assert set(cloud.files) == {f"{ROOT}/Bill.pdf"}
        assert old.status is DocumentStatus.moved

    def test_its_name_is_free_before_the_poller_noticed(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        add(session, cloud, f"{ROOT}/Bill.pdf", DocumentStatus.moved)
        cloud.files.clear()
        document = add(session, cloud, f"{WATCH}/a.pdf")

        approve(session, cloud, app_settings, document, "Bill")

        assert document.webdav_path == f"{ROOT}/Bill.pdf"

    def test_the_same_scan_again_is_told_the_earlier_copy_is_gone(
        self, session: Session, cloud: FakeNextcloud, app_settings: AppSettings
    ) -> None:
        _, (_, body) = self.gone(session, cloud)
        cloud.put(f"{WATCH}/again.pdf", body)

        (new_id,) = poller.ingest(session, cloud, app_settings)  # type: ignore[arg-type]

        new = session.get(Document, new_id)
        assert new is not None
        same = documents.same_file_as(session, new)
        assert same is not None and same.gone


def test_the_fake_matches_the_service() -> None:
    """The fake's methods must exist on the real one, or these tests prove nothing."""
    used = {name for name in vars(FakeNextcloud) if not name.startswith("_")} - {"put", "rename"}
    assert used <= set(dir(WebDavService))
