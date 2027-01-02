"""The owner's agent (SPEC 6.5b): tokens, uploads, and the MCP tools, through the real routes.

Only WebDAV and Cash-Flow are faked; what an agent may not do is checked where it would try.
"""

import json
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import db
from app.config import settings as config
from app.jobs import poller
from app.models import (
    AgentAccess,
    AgentToken,
    AuditEvent,
    Document,
    DocumentStatus,
    OcrStatus,
    Proposal,
    ProposalStatus,
    User,
)
from app.services import agent_access, crypto
from app.services.errors import NotFoundError, WebDAVConflict
from app.services.extraction import sha256
from app.services.times import utc_now
from app.services.webdav import WebDavEntry
from tests.conftest import signed_in_settings

WATCH = "/Scans"
ROOT = "/Documents"
BILLS = "/Documents/Bills"
PDF = b"%PDF-1.4 not really, but it says so"
CASHFLOW = "https://cash.example.com"


class FakeWebDav:
    """A store in memory with Nextcloud's file ids."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.ids: dict[str, str] = {}
        self.dirs = {WATCH, ROOT, BILLS}

    def add(self, path: str, data: bytes) -> None:
        self.files[path] = data
        self.ids[path] = str(len(self.ids) + 1)

    def exists(self, path: str) -> bool:
        return path in self.files or path in self.dirs

    def create(self, path: str, data: bytes, content_type: str | None = None) -> None:
        if path in self.files:
            raise WebDAVConflict("taken")
        self.add(path, data)

    def stat(self, path: str) -> WebDavEntry:
        return WebDavEntry(path, path.rsplit("/", 1)[-1], False, len(self.files[path]), utc_now())

    def file_id(self, path: str) -> str | None:
        if path not in self.files:
            raise NotFoundError("gone")
        return self.ids[path]

    def permits(self, path: str) -> bool:
        return True

    def find_by_ids(self, file_ids: list[str]) -> dict[str, str]:
        return {i: p for p, i in self.ids.items() if i in file_ids and p in self.files}

    def read_stream(self, path: str, chunk_size: int = 65536) -> Iterator[bytes]:
        yield self.files[path]

    def list_dir(self, path: str, *, fresh: bool = False) -> list[WebDavEntry]:
        files = [self.stat(p) for p in self.files if p.rsplit("/", 1)[0] == path]
        dirs = [d for d in self.dirs if d.rsplit("/", 1)[0] == path]
        return files + [WebDavEntry(d, d.rsplit("/", 1)[-1], True) for d in dirs]

    def list_dirs_only(self, path: str) -> list[WebDavEntry]:
        return [entry for entry in self.list_dir(path) if entry.is_dir]

    def mkdir_p(self, path: str) -> None:
        self.dirs.add(path)

    def move(self, source: str, destination: str) -> None:
        if destination in self.files:
            raise WebDAVConflict("taken")
        self.files[destination] = self.files.pop(source)
        self.ids[destination] = self.ids.pop(source)


@pytest.fixture
def webdav(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> FakeWebDav:
    fake = FakeWebDav()
    monkeypatch.setattr(poller, "build_service", lambda session, app_settings: fake)
    with Session(db.engine) as session:
        settings = signed_in_settings(session)
        settings.webdav_base_url = "https://cloud.example.com/remote.php/dav/files/demo"
        settings.allowed_root_folders = [ROOT]
        settings.watch_folder_path = WATCH
        settings.trash_folder_path = "/Trash"
        session.add(settings)
        session.commit()
    return fake


def make_token(client: TestClient, access: str = "file", **extra: Any) -> str:
    response = client.post(
        "/api/v1/settings/agent-tokens", json={"name": "OpenCode", "access": access, **extra}
    )
    assert response.status_code == 201, response.text
    return str(response.json()["token"])


def bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def rpc(client: TestClient, token: str, method: str, params: dict[str, Any]) -> httpx.Response:
    return client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers=bearer(token),
    )


def call(client: TestClient, token: str, tool: str, **arguments: Any) -> dict[str, Any]:
    """A tool's result; a refusal comes back as {"refused": message}."""
    response = rpc(client, token, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    text = result["content"][0]["text"]
    if result["isError"]:
        return {"refused": text}
    return dict(json.loads(text))


def ticket_for(client: TestClient, token: str, filename: str = "bill.pdf") -> str:
    command = call(client, token, "request_upload", filename=filename)["command"]
    return str(command.split("Bearer ")[1].split('"')[0])


def upload(client: TestClient, token: str, data: bytes = PDF, name: str = "bill.pdf") -> Any:
    response = client.put(
        "/api/v1/agent/upload", content=data, headers=bearer(ticket_for(client, token, name))
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_suggestion(document_id: str) -> None:
    """What the analysis would have stored."""
    with Session(db.engine) as session:
        document = session.get(Document, document_id)
        assert document is not None
        document.proposal_status = ProposalStatus.ready
        session.add(document)
        session.add(
            Proposal(
                document_id=document_id,
                suggested_name="2026.12.20 Swisscom Invoice 4711",
                target_folder_path=BILLS,
                document_date=date(2026, 12, 20),
                confidence_score=0.9,
                reasoning_text="An invoice.",
                model_name="m",
                created_at=utc_now(),
                sender="Swisscom",
                title="Invoice",
                number="4711",
                amount="79.90",
                currency="CHF",
                due_date=date(2027, 1, 20),
            )
        )
        session.commit()


# -- tokens -----------------------------------------------------------------------------


def test_a_token_is_shown_once_and_stored_hashed(client: TestClient) -> None:
    token = make_token(client, expires_in_days=90)
    listed = client.get("/api/v1/settings/agent-tokens").json()
    assert listed["mcp_url"].endswith("/api/v1/mcp")
    assert [(t["name"], t["access"]) for t in listed["tokens"]] == [("OpenCode", "file")]
    assert token not in json.dumps(listed)
    with Session(db.engine) as session:
        assert token not in session.exec(select(AgentToken)).one().model_dump_json()
        logged = session.exec(select(AuditEvent)).all()
        assert any(event.action == "agent_token.created" for event in logged)
        assert not any(token in event.model_dump_json() for event in logged)


def test_a_token_opens_nothing_but_the_agent_routes(client: TestClient) -> None:
    token = make_token(client)
    client.cookies.clear()
    for path in ("/settings", "/settings/agent-tokens", "/inbox", "/auth/me"):
        assert client.get(f"/api/v1{path}", headers=bearer(token)).status_code == 401
    assert (
        client.post(
            "/api/v1/settings/agent-tokens",
            json={"name": "x", "access": "file"},
            headers=bearer(token),
        ).status_code
        == 401
    )
    assert rpc(client, token, "ping", {}).status_code == 200


def test_the_session_cookie_does_not_open_the_agent_routes(client: TestClient) -> None:
    assert client.post("/api/v1/mcp", json={}).status_code == 401
    assert client.put("/api/v1/agent/upload", content=PDF).status_code == 401


def test_revoked_and_expired_tokens_are_refused(client: TestClient) -> None:
    revoked, expired = make_token(client), make_token(client, expires_in_days=1)
    with Session(db.engine) as session:
        for token in session.exec(select(AgentToken)).all():
            if token.expires_at is not None:
                token.expires_at -= timedelta(days=2)
                session.add(token)
            else:
                revoked_id = token.id
        session.commit()
    assert client.delete(f"/api/v1/settings/agent-tokens/{revoked_id}").status_code == 204
    assert rpc(client, revoked, "ping", {}).status_code == 401
    assert rpc(client, expired, "ping", {}).status_code == 401


def test_another_users_token_cannot_be_revoked(client: TestClient) -> None:
    with Session(db.engine) as session:
        other = AgentToken(
            user_id="someone-else", name="x", token_hash="h", access="file", created_at=utc_now()
        )
        session.add(other)
        session.commit()
        other_id = other.id
    assert client.delete(f"/api/v1/settings/agent-tokens/{other_id}").status_code == 404
    assert client.get("/api/v1/settings/agent-tokens").json()["tokens"] == []


@pytest.mark.parametrize(
    ("access", "tools"),
    [
        ("read", ["list_documents", "get_document", "list_folders"]),
        ("upload", ["list_documents", "get_document", "list_folders", "request_upload"]),
    ],
)
def test_the_level_decides_the_tools(client: TestClient, access: str, tools: list[str]) -> None:
    token = make_token(client, access)
    listed = rpc(client, token, "tools/list", {}).json()["result"]["tools"]
    assert [tool["name"] for tool in listed] == tools
    # Not offering a tool is not what stops it.
    assert "agent_access_denied" in call(client, token, "file_document", document_id="x")["refused"]


# -- uploading --------------------------------------------------------------------------


def test_an_upload_lands_in_the_watch_folder_and_is_recorded(
    client: TestClient, webdav: FakeWebDav
) -> None:
    with Session(db.engine) as session:
        settings = signed_in_settings(session)
        settings.auto_analyse = False
        session.add(settings)
        session.commit()
    token = make_token(client)
    result = upload(client, token)
    assert result["already_known"] is False
    assert webdav.files == {f"{WATCH}/bill.pdf": PDF}
    with Session(db.engine) as session:
        document = session.get(Document, result["document_id"])
        assert document is not None
        # Asked for, so it runs although automatic analysis is off.
        assert document.analysis_requested and document.proposal_status is ProposalStatus.pending
        event = session.exec(
            select(AuditEvent).where(AuditEvent.action == "document.uploaded")
        ).one()
        assert event.actor_label == "owner@example.com via OpenCode"


def test_an_upload_never_overwrites(client: TestClient, webdav: FakeWebDav) -> None:
    webdav.add(f"{WATCH}/bill.pdf", b"someone else's")
    upload(client, make_token(client))
    assert webdav.files == {
        f"{WATCH}/bill.pdf": b"someone else's",
        f"{WATCH}/bill (2).pdf": PDF,
    }


def test_the_same_file_again_is_answered_with_the_first_document(
    client: TestClient, webdav: FakeWebDav
) -> None:
    token = make_token(client)
    first = upload(client, token)
    again = upload(client, token, name="other name.pdf")
    assert again["already_known"] is True
    assert again["document_id"] == first["document_id"]
    assert list(webdav.files) == [f"{WATCH}/bill.pdf"]
    # Once its file is gone, the upload is a real one.
    webdav.files.clear()
    upload(client, token, name="third.pdf")
    assert list(webdav.files) == [f"{WATCH}/third.pdf"]


def test_an_upload_ticket_works_once_and_dies_with_its_token(
    client: TestClient, webdav: FakeWebDav
) -> None:
    token = make_token(client)
    ticket = bearer(ticket_for(client, token))
    assert client.put("/api/v1/agent/upload", content=PDF, headers=ticket).status_code == 201
    assert client.put("/api/v1/agent/upload", content=PDF, headers=ticket).status_code == 401
    # The token itself does not upload, and a ticket is no token.
    assert client.put("/api/v1/agent/upload", content=PDF, headers=bearer(token)).status_code == 401
    unused = ticket_for(client, token)
    assert rpc(client, unused, "ping", {}).status_code == 401
    token_id = client.get("/api/v1/settings/agent-tokens").json()["tokens"][0]["id"]
    client.delete(f"/api/v1/settings/agent-tokens/{token_id}")
    response = client.put("/api/v1/agent/upload", content=b"%PDF-2", headers=bearer(unused))
    assert response.status_code == 401


def test_an_expired_ticket_is_refused(
    client: TestClient, webdav: FakeWebDav, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_access, "TICKET_LIFETIME", timedelta(seconds=-1))
    ticket = ticket_for(client, make_token(client))
    response = client.put("/api/v1/agent/upload", content=PDF, headers=bearer(ticket))
    assert response.status_code == 401


def test_waiting_uploads_are_limited_per_user(
    client: TestClient, webdav: FakeWebDav, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_access, "MAX_TICKETS", 2)
    monkeypatch.setattr(agent_access, "_tickets", {})
    other = agent_access.Caller(User(id="someone-else"), "theirs", "x", AgentAccess.upload)
    for _ in range(2):
        agent_access.issue_ticket(other, "bill.pdf")

    # Someone else's full quota is no concern of this user.
    first = ticket_for(client, make_token(client))
    second_token = make_token(client)
    ticket_for(client, second_token)
    # A second token does not bring a second quota.
    refused = call(client, second_token, "request_upload", filename="bill.pdf")["refused"]
    assert "Too many uploads" in refused
    # Using one makes room.
    assert client.put("/api/v1/agent/upload", content=PDF, headers=bearer(first)).status_code == 201
    ticket_for(client, second_token)


@pytest.mark.parametrize("name", ["../x.pdf", "a/b.pdf", "a\\b.pdf", "run.exe", "noextension", ""])
def test_unusable_names_are_refused(client: TestClient, webdav: FakeWebDav, name: str) -> None:
    assert "refused" in call(client, make_token(client), "request_upload", filename=name)


def test_too_large_empty_and_mislabelled_files_are_refused(
    client: TestClient, webdav: FakeWebDav, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "upload_max_bytes", 1_000)
    token = make_token(client)
    for data, status in ((b"%PDF-" + b"x" * 1_000, 413), (b"", 422), (b"<html>", 422)):
        ticket = bearer(ticket_for(client, token))
        response = client.put("/api/v1/agent/upload", content=data, headers=ticket)
        assert response.status_code == status
    assert webdav.files == {}


# -- reading and filing -----------------------------------------------------------------


def test_filing_as_suggested_with_one_correction_and_a_link(
    client: TestClient, webdav: FakeWebDav
) -> None:
    with Session(db.engine) as session:
        settings = signed_in_settings(session)
        settings.cashflow_base_url = CASHFLOW
        settings.cashflow_token_encrypted = crypto.encrypt(config.secret_key, "cfjm_x")
        session.add(settings)
        session.commit()
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    assert call(client, token, "get_document", document_id=document_id)["state"] == "analysing"
    add_suggestion(document_id)

    found = call(client, token, "get_document", document_id=document_id)
    assert found["state"] == "ready"
    assert found["suggestion"]["sender"] == "Swisscom"
    assert found["payment"] == {"amount": "79.90", "currency": "CHF", "due_date": "2027-01-20"}

    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(f"{CASHFLOW}/api/public/attachments").respond(
            201, json={"attachment": {"id": "att-1"}}
        )
        filed = call(
            client,
            token,
            "file_document",
            document_id=document_id,
            period="2026.12",
            number="",
            cashflow_transaction_id="tx-1",
        )
    assert filed["name"] == "2026.12.20 Swisscom Invoice 2026.12.pdf"
    assert filed["cashflow_link"]["status"] == "linked"
    assert json.loads(route.calls[0].request.content)["transaction_id"] == "tx-1"
    assert list(webdav.files) == [f"{BILLS}/2026.12.20 Swisscom Invoice 2026.12.pdf"]

    after = call(client, token, "get_document", document_id=document_id)
    assert after["state"] == "filed"
    assert after["cashflow_transaction_ids"] == ["tx-1"]
    assert "not waiting" in call(client, token, "file_document", document_id=document_id)["refused"]
    done = call(client, token, "list_documents", group="done")
    assert [d["document_id"] for d in done["documents"]] == [document_id]


def test_a_failed_link_leaves_it_filed_and_can_be_retried(
    client: TestClient, webdav: FakeWebDav
) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    add_suggestion(document_id)
    # Without a connection nothing moves at all.
    refused = call(
        client, token, "file_document", document_id=document_id, cashflow_transaction_id="tx"
    )
    assert "refused" in refused and list(webdav.files) == [f"{WATCH}/bill.pdf"]

    with Session(db.engine) as session:
        settings = signed_in_settings(session)
        settings.cashflow_base_url = CASHFLOW
        settings.cashflow_token_encrypted = crypto.encrypt(config.secret_key, "cfjm_x")
        session.add(settings)
        session.commit()
    with respx.mock as mock:
        route = mock.post(f"{CASHFLOW}/api/public/attachments").respond(404, json={})
        filed = call(
            client, token, "file_document", document_id=document_id, cashflow_transaction_id="tx"
        )
        assert filed["state"] == "filed" and filed["cashflow_link"]["status"] == "failed"
        route.respond(201, json={"attachment": {"id": "a"}})
        linked = call(
            client, token, "link_to_cashflow", document_id=document_id, cashflow_transaction_id="tx"
        )
    assert linked["status"] == "linked"


@pytest.mark.parametrize(
    "folder", ["/Private", "/Documents/../Private", "Documents/Bills", "/Scans", "/DocumentsX"]
)
def test_filing_stays_inside_the_allowed_folders(
    client: TestClient, webdav: FakeWebDav, folder: str
) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    add_suggestion(document_id)
    refused = call(
        client, token, "file_document", document_id=document_id, folder=folder, create_folder=True
    )
    assert "refused" in refused
    assert "refused" in call(client, token, "list_folders", folder=folder)
    assert list(webdav.files) == [f"{WATCH}/bill.pdf"]


def test_a_new_folder_is_made_only_when_asked_for(client: TestClient, webdav: FakeWebDav) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    add_suggestion(document_id)
    new = f"{BILLS}/2026"
    refused = call(client, token, "file_document", document_id=document_id, folder=new)
    assert "create_folder" in refused["refused"] and new not in webdav.dirs
    filed = call(
        client, token, "file_document", document_id=document_id, folder=new, create_folder=True
    )
    assert filed["folder"] == new


def test_a_collision_is_reported_and_nothing_moves(client: TestClient, webdav: FakeWebDav) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    add_suggestion(document_id)
    webdav.add(f"{BILLS}/2026.12.20 Swisscom Invoice 4711.pdf", b"already there")
    refused = call(client, token, "file_document", document_id=document_id)["refused"]
    assert "filename_collision" in refused
    assert f"{WATCH}/bill.pdf" in webdav.files


def test_without_a_suggestion_the_agent_must_send_the_values(
    client: TestClient, webdav: FakeWebDav
) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    refused = call(client, token, "file_document", document_id=document_id, sender="X")["refused"]
    assert "title, document_date, folder" in refused
    filed = call(
        client,
        token,
        "file_document",
        document_id=document_id,
        sender="X",
        title="Bill",
        document_date="2026-12-01",
        folder=BILLS,
    )
    assert filed["name"] == "2026.12.01 X Bill.pdf"


def test_a_misspelled_argument_is_an_error(client: TestClient, webdav: FakeWebDav) -> None:
    token = make_token(client)
    refused = call(client, token, "file_document", document_id="x", folder_path=BILLS)["refused"]
    assert "folder_path" in refused


def test_another_users_document_is_not_found(client: TestClient, webdav: FakeWebDav) -> None:
    with Session(db.engine) as session:
        session.add(
            Document(
                id="theirs",
                user_id="someone-else",
                webdav_path=f"{WATCH}/theirs.pdf",
                original_filename="theirs.pdf",
                mime_type="application/pdf",
                file_size_bytes=1,
                content_hash=sha256(PDF),
                scanned_at=utc_now(),
                discovered_at=utc_now(),
            )
        )
        session.commit()
    token = make_token(client)
    for tool in ("get_document", "file_document"):
        assert "not_found" in call(client, token, tool, document_id="theirs")["refused"]
    assert call(client, token, "list_documents", group="analyse")["documents"] == []
    # Nor does uploading the same bytes lead to it.
    assert upload(client, token)["already_known"] is False


def test_waiting_ends_when_the_analysis_does(
    client: TestClient, webdav: FakeWebDav, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    monkeypatch.setattr("time.sleep", lambda seconds: add_suggestion(document_id))
    found = call(client, token, "get_document", document_id=document_id, wait_seconds=30)
    assert found["state"] == "ready"


def test_a_failed_analysis_says_why(client: TestClient, webdav: FakeWebDav) -> None:
    token = make_token(client)
    document_id = upload(client, token)["document_id"]
    with Session(db.engine) as session:
        document = session.get(Document, document_id)
        assert document is not None
        document.proposal_status = ProposalStatus.failed
        document.proposal_error = "The model said nothing."
        document.ocr_status = OcrStatus.failed
        session.add(document)
        session.commit()
    found = call(client, token, "get_document", document_id=document_id)
    assert found["state"] == "analysis_failed" and found["error"] == "The model said nothing."
    with Session(db.engine) as session:
        document = session.get(Document, document_id)
        assert document is not None and document.status is DocumentStatus.pending


# -- the protocol -----------------------------------------------------------------------


def test_the_older_handshake(client: TestClient) -> None:
    token = make_token(client)
    result = rpc(client, token, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert result["protocolVersion"] == "2025-06-18"
    unknown = rpc(client, token, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]
    assert unknown["protocolVersion"] == "2025-11-25"
    notified = client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=bearer(token),
    )
    assert notified.status_code == 202 and notified.content == b""
    assert client.get("/api/v1/mcp", headers=bearer(token)).status_code == 405


def modern(
    client: TestClient,
    token: str,
    method: str,
    headers: dict[str, str] | None = None,
    version: str = "2026-07-28",
    **params: Any,
) -> httpx.Response:
    meta = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    return client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}},
        headers={
            **bearer(token),
            "MCP-Protocol-Version": version,
            "Mcp-Method": method,
            **(headers or {}),
        },
    )


def test_the_stateless_protocol(client: TestClient) -> None:
    token = make_token(client)
    found = modern(client, token, "server/discover").json()["result"]
    assert found["resultType"] == "complete" and "2026-07-28" in found["supportedVersions"]
    listed = modern(client, token, "tools/list").json()["result"]
    assert listed["cacheScope"] == "private" and len(listed["tools"]) == 6

    called = {"name": "list_documents", "arguments": {}}
    ok = modern(client, token, "tools/call", {"Mcp-Name": "list_documents"}, **called)
    assert ok.status_code == 200 and ok.json()["result"]["isError"] is False
    mismatch = modern(client, token, "tools/call", {"Mcp-Name": "get_document"}, **called)
    assert (mismatch.status_code, mismatch.json()["error"]["code"]) == (400, -32020)
    unknown = modern(client, token, "initialize")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, -32601)
    newer = modern(client, token, "tools/list", version="2030-01-01")
    assert (newer.status_code, newer.json()["error"]["code"]) == (400, -32022)
    assert "2026-07-28" in newer.json()["error"]["data"]["supported"]


def test_requests_from_other_websites_are_refused(client: TestClient) -> None:
    token = make_token(client)
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    headers = {**bearer(token), "Origin": "https://evil.example"}
    assert client.post("/api/v1/mcp", json=body, headers=headers).status_code == 403
    headers["Origin"] = config.app_base_url
    assert client.post("/api/v1/mcp", json=body, headers=headers).status_code == 200


def test_malformed_messages(client: TestClient) -> None:
    token = make_token(client)
    for content in (b"{", b"[]", b'"x"'):
        response = client.post("/api/v1/mcp", content=content, headers=bearer(token))
        assert response.status_code == 400 and "error" in response.json()
