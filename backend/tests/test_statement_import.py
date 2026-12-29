"""Recognising bank and card statements, and importing them into Cash-Flow (SPEC 6.4e).

Cash-Flow is mocked with respx and WebDAV with a fake, as in test_cashflow.py. All numbers
are published examples or made up.
"""

import json
from collections.abc import Iterator
from datetime import datetime

import pytest
import respx
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.config import settings as config
from app.models import (
    AppSettings,
    AuditEvent,
    Document,
    DocumentStatus,
    Proposal,
    ProposalStatus,
)
from app.schemas import StatementImportRequest
from app.services import ai, crypto
from app.services import cashflow as cashflow_service
from app.services import documents as documents_service
from app.services.audit import Actor
from app.services.cashflow import CashflowError, CashflowNotConfigured
from app.services.errors import NotFoundError, ValidationError

OWNER = "owner-1"
ACTOR = Actor(user_id=None, label="test@example.com")
CF = "https://cash.example.com"
IBAN = "CH93 0076 2011 6238 5295 7"
REQUEST = StatementImportRequest(account_id="acc-1", numbers=[IBAN])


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
                webdav_base_url="https://cloud.example.com/remote.php/dav/files/me",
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
    session: Session,
    status: DocumentStatus = DocumentStatus.pending,
    *,
    owner: str = OWNER,
    kind: str | None = "bank",
    numbers: list[str] | None = None,
) -> Document:
    document = Document(
        user_id=owner,
        webdav_path="/Finance/2026.10.31 ZKB Kontoauszug.pdf",
        original_filename="scan.pdf",
        mime_type="application/pdf",
        file_size_bytes=1,
        content_hash=f"hash-{owner}-{status}",
        scanned_at=datetime(2026, 10, 31),
        discovered_at=datetime(2026, 10, 31),
        status=status,
        proposal_status=ProposalStatus.ready,
    )
    session.add(document)
    session.commit()
    session.add(
        Proposal(
            document_id=document.id,
            suggested_name="2026.10.31 ZKB Kontoauszug",
            target_folder_path="/Finance",
            confidence_score=0.9,
            reasoning_text="",
            model_name="m",
            created_at=datetime(2026, 10, 31),
            currency="CHF" if kind else None,
            statement_kind=kind,
            statement_numbers=numbers if numbers is not None else ([IBAN] if kind else None),
        )
    )
    session.commit()
    session.refresh(document)
    return document


def mock_matches(numbers: list[str], account_ids: list[str]) -> respx.Route:
    respx.get(f"{CF}/api/public/accounts").respond(
        json={
            "accounts": [
                {"id": "acc-1", "name": "ZKB Privatkonto", "currency_code": "CHF"},
                {"id": "acc-2", "name": "Viseca", "currency_code": "CHF"},
                {"id": "old", "name": "Closed", "currency_code": "CHF", "archived": True},
            ]
        }
    )
    return respx.post(f"{CF}/api/public/account-matches").respond(
        json={"numbers": numbers, "account_ids": account_ids}
    )


class TestReadingTheReply:
    def test_reads_kind_numbers_and_a_currency_without_an_amount(self) -> None:
        reply = {"statement_kind": "Bank", "statement_numbers": [f" {IBAN} "], "currency": "Fr."}
        assert ai._validate_payment(reply) is None
        assert ai._validate_statement(reply) == ai.Statement("bank", (IBAN,), "CHF")

    @pytest.mark.parametrize("kind", [None, "", "invoice", 1, ["bank"]])
    def test_anything_else_is_not_a_statement(self, kind: object) -> None:
        assert ai._validate_statement({"statement_kind": kind, "statement_numbers": [IBAN]}) is None

    @pytest.mark.parametrize("numbers", [None, "CH93", {}, [None, True, "", "n/a", "9" * 101]])
    def test_unreadable_numbers_are_dropped_not_rejected(self, numbers: object) -> None:
        reply = {"statement_kind": "card", "statement_numbers": numbers}
        assert ai._validate_statement(reply) == ai.Statement("card")

    def test_a_full_card_number_is_masked_and_repeats_dropped(self) -> None:
        reply = {
            "statement_kind": "card",
            "statement_numbers": [
                "4111 1111 1111 1111",
                "4111-1111-1111-1111",
                "4111 1111 1111 1112",
                "1234 56XX XXXX 1234",
                IBAN,
            ],
        }
        statement = ai._validate_statement(reply)
        assert statement is not None
        assert statement.numbers == (
            "411111XXXXXX1111",
            "411111XXXXXX1112",
            "1234 56XX XXXX 1234",
            IBAN,
        )

    @pytest.mark.parametrize(
        "printed",
        [
            "4111\u00a01111\u00a01111\u00a01112",
            "4111  1111  1111  1112",
            "Visa 4111 1111 1111 1112 (Gold)",
            "4111-1111-1111-1112",
        ],
    )
    def test_a_card_number_with_a_misread_digit_is_masked_too(self, printed: str) -> None:
        assert ai.mask_card(printed) == "411111XXXXXX1112"

    @pytest.mark.parametrize("number", [IBAN, "1234 56XX XXXX 1234", "60-123456-7", "738.953-48"])
    def test_other_numbers_stay_as_printed(self, number: str) -> None:
        assert ai.mask_card(number) == number

    def test_both_prompts_describe_every_field_the_schema_asks_for(self) -> None:
        for prompt, schema in (
            (ai.SYSTEM_PROMPT, ai.proposal_schema()),
            (ai.FIELDS_SYSTEM_PROMPT, ai.fields_schema()),
        ):
            for key in schema["required"]:  # type: ignore[attr-defined]
                assert f"- {key}: " in prompt

    def test_the_review_learns_the_kind_but_not_the_numbers(self, session: Session) -> None:
        read = documents_service.read_proposal(session, make_document(session).id)
        assert read is not None and read.statement is not None
        assert read.statement.kind == "bank"
        assert read.payment is None
        assert "0076" not in read.model_dump_json()


class TestStatementAccounts:
    @respx.mock
    def test_the_one_account_that_fits_is_prefilled(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = mock_matches(["CH93 CLEAN"], ["acc-1"])
        answer = cashflow_service.statement_accounts(
            session, app_settings, make_document(session).id
        )
        assert json.loads(route.calls.last.request.content) == {
            "numbers": [IBAN],
            "currency": "CHF",
        }
        assert answer.account_id == "acc-1"
        assert answer.numbers == ["CH93 CLEAN"]
        # An archived account takes no new statement.
        assert [account.id for account in answer.accounts] == ["acc-1", "acc-2"]

    @respx.mock
    @pytest.mark.parametrize("ids", [[], ["acc-1", "acc-2"], ["old"], "acc-1"])
    def test_none_or_several_prefill_nothing(
        self, session: Session, app_settings: AppSettings, ids: list[str]
    ) -> None:
        mock_matches([IBAN], ids)
        answer = cashflow_service.statement_accounts(
            session, app_settings, make_document(session).id
        )
        assert answer.account_id is None

    @respx.mock
    def test_a_document_not_read_as_a_statement_can_still_be_imported_by_hand(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = mock_matches([], [])
        document = make_document(session, kind=None)
        answer = cashflow_service.statement_accounts(session, app_settings, document.id)
        assert json.loads(route.calls.last.request.content) == {"numbers": [], "currency": None}
        assert len(answer.accounts) == 2

    @respx.mock
    def test_an_older_cashflow_says_to_update(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        respx.post(f"{CF}/api/public/account-matches").respond(404)
        with pytest.raises(CashflowError, match="Update it"):
            cashflow_service.statement_accounts(session, app_settings, make_document(session).id)

    def test_another_users_document_is_404(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        document = make_document(session, owner="someone-else")
        with pytest.raises(NotFoundError):
            cashflow_service.statement_accounts(session, app_settings, document.id)

    def test_needs_a_connection(self, session: Session, app_settings: AppSettings) -> None:
        app_settings.cashflow_token_encrypted = None
        with pytest.raises(CashflowNotConfigured):
            cashflow_service.statement_accounts(session, app_settings, make_document(session).id)


class TestImporting:
    @respx.mock
    def test_sends_the_filed_file_and_the_confirmed_numbers(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.post(f"{CF}/api/public/statement-imports").respond(
            202, json={"import": {"id": "imp-1", "state": "processing"}, "deduplicated": False}
        )
        document = make_document(session, DocumentStatus.moved)
        result = cashflow_service.import_statement(
            session,
            FakeWebDav(),  # type: ignore[arg-type]
            app_settings,
            document.id,
            REQUEST,
            actor=ACTOR,
        )
        assert json.loads(route.calls.last.request.content) == {
            "account_id": "acc-1",
            "path": "/Finance/2026.10.31 ZKB Kontoauszug.pdf",
            "file_id": "4711",
            "external_id": "4711",
            "name": "2026.10.31 ZKB Kontoauszug.pdf",
            "account_numbers": [IBAN],
        }
        assert (result.status, result.import_id) == ("started", "imp-1")
        entry = session.exec(select(AuditEvent)).one()
        assert "0076" not in json.dumps(entry.details)

    @respx.mock
    def test_a_full_card_number_in_the_request_never_leaves(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.post(f"{CF}/api/public/statement-imports").respond(
            202, json={"import": {"id": "imp-1"}}
        )
        cashflow_service.import_statement(
            session,
            FakeWebDav(),  # type: ignore[arg-type]
            app_settings,
            make_document(session, DocumentStatus.moved).id,
            StatementImportRequest(account_id="acc-1", numbers=["4111 1111 1111 1111 "]),
            actor=ACTOR,
        )
        sent = json.loads(route.calls.last.request.content)
        assert sent["account_numbers"] == ["411111XXXXXX1111"]

    @respx.mock
    def test_without_a_file_id_the_key_comes_from_the_path(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        route = respx.post(f"{CF}/api/public/statement-imports").respond(
            202, json={"import": {"id": "imp-1"}}
        )
        cashflow_service.import_statement(
            session,
            FakeWebDav(file_id=None),  # type: ignore[arg-type]
            app_settings,
            make_document(session, DocumentStatus.moved).id,
            REQUEST,
            actor=ACTOR,
        )
        sent = json.loads(route.calls.last.request.content)
        assert sent["file_id"] is None
        assert sent["external_id"].startswith("path:") and len(sent["external_id"]) <= 100

    def test_only_a_filed_document_can_be_imported(
        self, session: Session, app_settings: AppSettings
    ) -> None:
        with pytest.raises(ValidationError):
            cashflow_service.import_statement(
                session,
                FakeWebDav(),  # type: ignore[arg-type]
                app_settings,
                make_document(session).id,
                REQUEST,
                actor=ACTOR,
            )

    @respx.mock
    @pytest.mark.parametrize(
        ("status", "body", "message"),
        [
            (404, {"error": "Account not found"}, "no longer in Cash-Flow"),
            (409, {"error": "Nextcloud is not connected in Cash-Flow."}, "Nextcloud is not"),
            (202, {"import": None}, "expected shape"),
        ],
    )
    def test_a_failure_after_filing_is_reported_not_raised(
        self,
        session: Session,
        app_settings: AppSettings,
        status: int,
        body: dict[str, object],
        message: str,
    ) -> None:
        respx.post(f"{CF}/api/public/statement-imports").respond(status, json=body)
        document = make_document(session, DocumentStatus.moved)
        result = cashflow_service.import_after_filing(
            session,
            FakeWebDav(),  # type: ignore[arg-type]
            app_settings,
            document.id,
            REQUEST,
            actor=ACTOR,
        )
        assert result.status == "failed"
        assert message in (result.message or "")
        session.refresh(document)
        assert document.status is DocumentStatus.moved
