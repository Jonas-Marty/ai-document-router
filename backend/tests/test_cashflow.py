"""Suggesting and linking Cash-Flow transactions.

Cash-Flow is mocked with respx at the HTTP boundary and WebDAV with a fake at the
services/webdav.py boundary, so nothing here touches a real server.
"""

import json
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.config import settings as config
from app.models import (
    AppSettings,
    CashflowLink,
    Document,
    DocumentStatus,
    HistoryAction,
    HistoryEntry,
    ProposalStatus,
)
from app.schemas import CashflowConnectionWrite, CashflowSettingsWrite
from app.services import ai, crypto
from app.services import cashflow as cashflow_service
from app.services import documents as documents_service
from app.services.audit import Actor
from app.services.cashflow import CashflowError, DocumentFacts
from app.services.errors import NotFoundError, ValidationError

OWNER = "owner-1"
ACTOR = Actor(user_id=None, label="test@example.com")
CF = "https://cash.example.com"
NEXTCLOUD = "https://cloud.example.com/remote.php/dav/files/me"


def tx(
    tx_id: str,
    amount: float,
    occurred_on: str = "2026-11-12",
    description: str = "SWISSCOM (SCHWEIZ) AG",
    currency: str = "CHF",
) -> dict[str, object]:
    return {
        "id": tx_id,
        "occurred_on": occurred_on,
        "amount": amount,
        "type": "expense",
        "source_account_id": "acc-1",
        "source_account_name": "ZKB Privatkonto",
        "destination_account_id": None,
        "destination_account_name": None,
        "category_id": None,
        "category_name": "Telefon",
        "description": description,
        "note": None,
        "currency_code": currency,
        "split_group_id": None,
        "attachment_count": 0,
    }


class FakeWebDav:
    def __init__(self, file_id: str | None = "4711") -> None:
        self.ids = file_id

    def file_id(self, path: str) -> str | None:
        return self.ids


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
                webdav_base_url=NEXTCLOUD,
                cashflow_base_url=CF,
                cashflow_token_encrypted=crypto.encrypt(config.secret_key, "cfjm_secret"),
            )
        )
        s.commit()
        yield s


@pytest.fixture
def app_settings(session: Session) -> AppSettings:
    found = session.get(AppSettings, 1)
    assert found is not None
    return found


def make_document(
    session: Session, status: DocumentStatus = DocumentStatus.pending, owner: str = OWNER
) -> Document:
    document = Document(
        user_id=owner,
        webdav_path=f"/Finance/{status}/2026.10.30 Swisscom Rechnung.pdf",
        original_filename="scan.pdf",
        mime_type="application/pdf",
        file_size_bytes=1,
        content_hash=f"hash-{owner}-{status}",
        scanned_at=datetime(2026, 10, 30),
        discovered_at=datetime(2026, 10, 30),
        status=status,
        proposal_status=ProposalStatus.ready,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def file_it(session: Session, document: Document, sender: str = "Swisscom") -> None:
    session.add(
        HistoryEntry(
            document_id=document.id,
            original_filename=document.original_filename,
            final_filename="2026.10.30 Swisscom Rechnung.pdf",
            final_folder_path="/Finance",
            source_folder_path="/Scans",
            action=HistoryAction.moved,
            was_overridden=False,
            suggestion_snapshot={},
            name_fields={"sender": sender, "title": "Rechnung"},
            processed_at=datetime(2026, 12, 1),
            revertible=True,
        )
    )
    session.commit()


FACTS = DocumentFacts(
    amount=Decimal("79.90"),
    currency="CHF",
    document_date=date(2026, 10, 30),
    due_date=date(2026, 11, 29),
    sender="Swisscom",
)


class TestPaymentFromTheModel:
    def test_reads_amount_currency_and_due_date(self) -> None:
        payment = ai._validate_payment(
            {"amount": "1'234.50", "currency": "Fr.", "due_date": "2026-11-29"}
        )
        assert payment == ai.Payment(Decimal("1234.50"), "CHF", date(2026, 11, 29))

    def test_a_json_number_is_an_amount(self) -> None:
        payment = ai._validate_payment({"amount": 79.9, "currency": "chf"})
        assert payment is not None and payment.amount == Decimal("79.90")

    @pytest.mark.parametrize("amount", ["abc", 0, -5, True, "79.999", "null", None])
    def test_an_unreadable_amount_is_dropped_not_rejected(self, amount: object) -> None:
        assert ai._validate_payment({"amount": amount, "due_date": "soon"}) is None

    def test_a_proposal_carries_its_payment(self) -> None:
        reply = {
            "reasoning_text": "Bill.",
            "document_date": "2026-10-30",
            "sender": "Swisscom",
            "account": None,
            "title": "Rechnung",
            "period": None,
            "number": None,
            "amount": "79.90",
            "currency": "CHF",
            "due_date": "2026-11-29",
            "target_folder_path": "/Finance",
            "confidence_score": 0.9,
        }
        with respx.mock:
            respx.post("https://llm.example.com/v1/chat/completions").respond(
                json={"choices": [{"message": {"content": json.dumps(reply)}}]}
            )
            proposal = ai.request_proposal(
                endpoint_url="https://llm.example.com/v1",
                model_name="m",
                api_key=None,
                prompt="text",
                allowed_roots=["/Finance"],
            )
        assert proposal.payment == ai.Payment(Decimal("79.90"), "CHF", date(2026, 11, 29))


class TestSettings:
    def test_the_token_is_never_read_back(self, app_settings: AppSettings) -> None:
        read = cashflow_service.read_settings(app_settings)
        assert read.token_set is True
        assert "cfjm_secret" not in read.model_dump_json()

    def test_a_blank_token_keeps_the_stored_one(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        cashflow_service.update_settings(
            session,
            app_settings,
            CashflowSettingsWrite(base_url=f"{CF}/", token="", days_after=30),
            actor=ACTOR,
        )
        connection = cashflow_service.require_connection(app_settings)
        assert connection == cashflow_service.Connection(CF, "cfjm_secret")
        assert app_settings.cashflow_days_after == 30

    def test_a_first_connection_needs_a_token(self, session: Session) -> None:
        fresh = AppSettings(id=2, user_id="owner-2")
        session.add(fresh)
        session.commit()
        with pytest.raises(ValidationError):
            cashflow_service.update_settings(
                session, fresh, CashflowSettingsWrite(base_url=CF), actor=ACTOR
            )

    def test_plain_http_to_a_public_host_is_refused(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        with pytest.raises(ValidationError):
            cashflow_service.update_settings(
                session,
                app_settings,
                CashflowSettingsWrite(base_url="http://cash.example.com"),
                actor=ACTOR,
            )

    @respx.mock
    def test_test_uses_the_stored_token_for_the_saved_url(self, app_settings: AppSettings) -> None:
        route = respx.get(f"{CF}/api/public/accounts").respond(
            json={"accounts": [{"id": "a", "name": "ZKB"}, {"id": "b", "name": "Revolut"}]}
        )
        count = cashflow_service.test_connection(app_settings, CashflowConnectionWrite(base_url=CF))
        assert count == 2
        assert route.calls.last.request.headers["Authorization"] == "Bearer cfjm_secret"

    @respx.mock
    def test_test_never_sends_the_stored_token_to_a_new_url(
        self, app_settings: AppSettings
    ) -> None:
        route = respx.get("https://typed.example.com/api/public/accounts").respond(
            json={"accounts": []}
        )
        with pytest.raises(ValidationError, match="token again"):
            cashflow_service.test_connection(
                app_settings, CashflowConnectionWrite(base_url="https://typed.example.com")
            )
        assert not route.called

    @respx.mock
    def test_test_sends_a_typed_token_to_a_new_url(self, app_settings: AppSettings) -> None:
        route = respx.get("https://typed.example.com/api/public/accounts").respond(
            json={"accounts": []}
        )
        cashflow_service.test_connection(
            app_settings,
            CashflowConnectionWrite(base_url="https://typed.example.com", token="cfjm_new"),
        )
        assert route.calls.last.request.headers["Authorization"] == "Bearer cfjm_new"

    def test_saving_a_new_url_needs_the_token_again(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        with pytest.raises(ValidationError, match="token again"):
            cashflow_service.update_settings(
                session,
                app_settings,
                CashflowSettingsWrite(base_url="https://typed.example.com"),
                actor=ACTOR,
            )
        assert app_settings.cashflow_base_url == CF

    @respx.mock
    def test_a_refused_token_says_so(self, app_settings: AppSettings) -> None:
        respx.get(f"{CF}/api/public/accounts").respond(401, json={"error": "Unauthorized"})
        with pytest.raises(CashflowError, match="refused the API token"):
            cashflow_service.test_connection(app_settings, CashflowConnectionWrite(base_url=CF))

    def test_disconnect_forgets_url_and_token(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        cashflow_service.disconnect(session, app_settings, actor=ACTOR)
        assert cashflow_service.connection_for(app_settings) is None


class TestWindow:
    def test_runs_from_before_the_date_to_the_later_of_days_after_and_due_date(
        self, app_settings: AppSettings
    ) -> None:
        start, end = cashflow_service.window(app_settings, FACTS, date(2026, 12, 15))
        assert start == date(2026, 10, 27)
        assert end == date(2026, 12, 14)  # 45 days after, later than the due date

        late_due = DocumentFacts(Decimal("1"), None, date(2026, 10, 30), date(2027, 1, 31), None)
        assert cashflow_service.window(app_settings, late_due, date(2026, 12, 15))[1] == date(
            2027, 1, 31
        )

    def test_without_any_date_it_looks_around_today(self, app_settings: AppSettings) -> None:
        facts = DocumentFacts(Decimal("1"), None, None, None, None)
        assert cashflow_service.window(app_settings, facts, date(2026, 12, 15))[0] == date(
            2026, 12, 12
        )


class TestCandidates:
    def test_not_connected_is_an_answer_not_an_error(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        app_settings.cashflow_token_encrypted = None
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert result.connected is False
        assert result.candidates == []

    def test_someone_elses_document_is_missing(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        document = make_document(session, owner="intruder")
        with pytest.raises(NotFoundError):
            cashflow_service.candidates(session, app_settings, document.id, FACTS)

    @respx.mock
    def test_a_split_carries_every_part_and_a_broken_list_carries_none(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        good = tx("t1", 79.9, occurred_on="2026-11-02") | {
            "split_parts": [
                {"id": "t1", "description": "Milk", "amount": 9.9, "category_name": "Food"},
                {"id": "t2", "description": None, "amount": 70, "category_name": "Household"},
            ]
        }
        broken = tx("t3", 79.9, occurred_on="2026-11-03") | {
            "split_parts": [{"description": "Milk", "amount": 9.9}, {"description": "Soap"}]
        }
        respx.get(f"{CF}/api/public/transactions").respond(
            json={"transactions": [good, broken, tx("t4", 79.9, occurred_on="2026-11-04")]}
        )
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        parts = {
            c.transaction.id: [
                (p.description, p.amount, p.category_name) for p in c.transaction.split_parts
            ]
            for c in result.candidates
        }
        assert parts == {
            "t1": [("Milk", "9.90", "Food"), (None, "70.00", "Household")],
            "t3": [],
            "t4": [],
        }

    @respx.mock
    def test_a_single_exact_match_is_preselected(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.get(f"{CF}/api/public/transactions").respond(
            json={"transactions": [tx("t1", 79.9, occurred_on="2026-11-02")]}
        )
        document = make_document(session)
        result = cashflow_service.candidates(
            session, app_settings, document.id, FACTS, today=date(2026, 12, 15)
        )
        assert result.preselected_id == "t1"
        assert [c.match for c in result.candidates] == ["exact"]
        assert result.candidates[0].transaction.amount == "79.90"
        assert result.candidates[0].days_from_document == 3
        params = route.calls.last.request.url.params
        assert params["amount"] == "79.90"
        assert (params["from"], params["to"]) == ("2026-10-27", "2026-12-14")

    @respx.mock
    @pytest.mark.parametrize("occurred_on", ["2026-11-03", "2026-10-26"])
    def test_a_single_exact_match_more_than_three_days_away_is_not_preselected(
        self, session: Session, app_settings: AppSettings, occurred_on: str
    ) -> None:
        respx.get(f"{CF}/api/public/transactions").respond(
            json={"transactions": [tx("t1", 79.9, occurred_on=occurred_on)]}
        )
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert [c.transaction.id for c in result.candidates] == ["t1"]
        assert result.preselected_id is None

    @respx.mock
    def test_two_exact_matches_preselect_nothing(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.get(f"{CF}/api/public/transactions").respond(
            json={"transactions": [tx("t1", 79.9), tx("t2", 79.9, description="Coop")]}
        )
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert result.preselected_id is None
        # The one that reads like the sender comes first.
        assert [c.transaction.id for c in result.candidates] == ["t1", "t2"]

    @respx.mock
    def test_preselecting_can_be_turned_off(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        app_settings.cashflow_preselect = False
        respx.get(f"{CF}/api/public/transactions").respond(json={"transactions": [tx("t1", 79.9)]})
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert result.preselected_id is None

    @respx.mock
    def test_without_an_exact_match_close_amounts_are_offered_unselected(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.get(f"{CF}/api/public/transactions")
        route.side_effect = [
            httpx.Response(200, json={"transactions": []}),
            httpx.Response(200, json={"transactions": [tx("t9", 80.15)]}),
        ]
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert [(c.transaction.id, c.match) for c in result.candidates] == [("t9", "close")]
        assert result.preselected_id is None
        params = route.calls.last.request.url.params
        assert (params["amount_min"], params["amount_max"]) == ("77.50", "82.30")

    @respx.mock
    def test_close_amounts_can_be_turned_off(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        app_settings.cashflow_close_amounts = False
        route = respx.get(f"{CF}/api/public/transactions").respond(json={"transactions": []})
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert result.candidates == []
        assert route.call_count == 1

    @respx.mock
    def test_another_currency_is_neither_exact_nor_close(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.get(f"{CF}/api/public/transactions").mock(
            side_effect=[
                httpx.Response(200, json={"transactions": [tx("eur", 79.9, currency="EUR")]}),
                httpx.Response(
                    200,
                    json={
                        "transactions": [
                            tx("eur", 79.9, currency="EUR"),
                            tx("chf", 80.5, currency="CHF"),
                        ]
                    },
                ),
            ]
        )
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert result.preselected_id is None
        assert [(c.transaction.id, c.match) for c in result.candidates] == [("chf", "close")]

    @respx.mock
    def test_the_payee_linked_before_for_this_sender_ranks_first(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        earlier = make_document(session, DocumentStatus.moved)
        session.add(
            CashflowLink(
                user_id=OWNER,
                document_id=earlier.id,
                transaction_id="old",
                sender="Swisscom",
                description="TWINT *Mobile Abo",
                linked_at=datetime(2026, 10, 1),
            )
        )
        session.commit()
        respx.get(f"{CF}/api/public/transactions").respond(
            json={
                "transactions": [
                    tx("t1", 79.9),
                    tx("t2", 79.9, description="twint *mobile abo"),
                ]
            }
        )
        document = make_document(session)
        result = cashflow_service.candidates(session, app_settings, document.id, FACTS)
        assert [c.transaction.id for c in result.candidates] == ["t2", "t1"]
        assert result.candidates[0].linked_before is True

    @respx.mock
    def test_an_old_cash_flow_without_search_says_what_is_missing(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.get(f"{CF}/api/public/transactions").respond(404)
        document = make_document(session)
        with pytest.raises(CashflowError, match="can't search transactions yet"):
            cashflow_service.candidates(session, app_settings, document.id, FACTS)

    @respx.mock
    def test_an_unreachable_cash_flow_is_503(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.get(f"{CF}/api/public/transactions").mock(side_effect=httpx.ConnectError("down"))
        document = make_document(session)
        with pytest.raises(cashflow_service.CashflowUnreachable):
            cashflow_service.candidates(session, app_settings, document.id, FACTS)


class TestLinking:
    @respx.mock
    def test_links_the_nextcloud_permalink_and_remembers_it(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.post(f"{CF}/api/public/attachments").respond(
            201, json={"attachment": {"id": "att-1"}}
        )
        document = make_document(session, DocumentStatus.moved)
        file_it(session, document)
        link = cashflow_service.link_document(
            session,
            FakeWebDav(),  # type: ignore[arg-type]
            app_settings,
            document.id,
            "t1",
            actor=ACTOR,
            description="SWISSCOM (SCHWEIZ) AG",
        )
        sent = json.loads(route.calls.last.request.content)
        assert sent == {
            "transaction_id": "t1",
            "link_url": "https://cloud.example.com/f/4711",
            "display_name": "2026.10.30 Swisscom Rechnung.pdf",
            "source": "nextcloud",
            "external_id": "4711",
            "external_path": "/Finance/moved/2026.10.30 Swisscom Rechnung.pdf",
        }
        assert (link.attachment_id, link.sender, link.description) == (
            "att-1",
            "Swisscom",
            "SWISSCOM (SCHWEIZ) AG",
        )

    @respx.mock
    def test_linking_again_keeps_one_record(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.post(f"{CF}/api/public/attachments").respond(
            200, json={"attachment": {"id": "att-1"}, "deduplicated": True}
        )
        document = make_document(session, DocumentStatus.moved)
        for _ in range(2):
            cashflow_service.link_document(
                session,
                FakeWebDav(),  # type: ignore[arg-type]
                app_settings,
                document.id,
                "t1",
                actor=ACTOR,
            )
        assert len(session.exec(select(CashflowLink)).all()) == 1

    @respx.mock
    def test_without_a_file_id_it_still_sends_a_stable_dedupe_key(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.post(f"{CF}/api/public/attachments").respond(
            201, json={"attachment": {"id": "att-1"}}
        )
        document = make_document(session, DocumentStatus.moved)
        keys = []
        for _ in range(2):
            cashflow_service.link_document(
                session,
                FakeWebDav(file_id=None),  # type: ignore[arg-type]
                app_settings,
                document.id,
                "t1",
                actor=ACTOR,
            )
            keys.append(json.loads(route.calls.last.request.content).get("external_id"))
        assert keys[0] == keys[1]
        assert keys[0].startswith("path:") and len(keys[0]) <= 100

    def test_without_a_file_id_it_links_the_folder_view(self) -> None:
        url = documents_service.nextcloud_link(NEXTCLOUD, "/Finance/a b.pdf", None)
        assert url == "https://cloud.example.com/apps/files/?dir=%2FFinance&scrollto=a%20b.pdf"

    def test_only_a_filed_document_can_be_linked(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        document = make_document(session, DocumentStatus.pending)
        with pytest.raises(ValidationError):
            cashflow_service.link_document(
                session,
                FakeWebDav(),  # type: ignore[arg-type]
                app_settings,
                document.id,
                "t1",
                actor=ACTOR,
            )

    @respx.mock
    def test_a_failed_link_after_filing_is_reported_not_raised(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.post(f"{CF}/api/public/attachments").respond(404, json={"error": "nope"})
        document = make_document(session, DocumentStatus.moved)
        result = cashflow_service.link_after_filing(
            session,
            FakeWebDav(),  # type: ignore[arg-type]
            app_settings,
            document.id,
            "gone",
            actor=ACTOR,
        )
        assert result.status == "failed"
        assert result.message == "That transaction is no longer in Cash-Flow."
        assert session.exec(select(CashflowLink)).all() == []
        assert session.get(Document, document.id).status is DocumentStatus.moved  # type: ignore[union-attr]


class TestApi:
    def test_settings_never_return_the_token(self, client: TestClient) -> None:
        response = client.put(
            "/api/v1/settings/cashflow", json={"base_url": CF, "token": "cfjm_typed"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["token_set"] is True
        assert "cfjm_typed" not in response.text
        assert "cfjm_typed" not in client.get("/api/v1/settings/cashflow").text

    def test_candidates_for_an_unknown_document_are_404(self, client: TestClient) -> None:
        response = client.get(
            "/api/v1/documents/nope/cashflow/candidates", params={"amount": "79.90"}
        )
        assert response.status_code == 404

    @pytest.mark.parametrize("amount", ["-1", "0", "abc", "NaN", "sNaN", "Infinity"])
    def test_candidates_need_a_positive_amount(self, client: TestClient, amount: str) -> None:
        response = client.get(
            "/api/v1/documents/nope/cashflow/candidates", params={"amount": amount}
        )
        assert response.status_code == 422
