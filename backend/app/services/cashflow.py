"""Cash-Flow, the owner's personal finance app: finding the transaction a document belongs
to, and linking the filed document to it.

Matching is done here, in code, not by a model, the same way Cash-Flow's own statement import
matches (an exact amount inside a date window; the description only ranks). The model's part
is reading the amount off the document (ai.Payment); once the amount agrees to the cent there
is little left to decide.

The token is Fernet-encrypted like the Nextcloud app password and never returned
(CLAUDE.md rule 5). Only this backend talks to Cash-Flow (rule 4).
"""

import difflib
import hashlib
import logging
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx
from sqlmodel import Session, col, select

from app.config import settings as config
from app.models import (
    AppSettings,
    AuditAction,
    CashflowLink,
    Document,
    DocumentStatus,
    HistoryEntry,
    Proposal,
)
from app.schemas import (
    CashflowAccountRead,
    CashflowCandidateRead,
    CashflowCandidatesResponse,
    CashflowConnectionWrite,
    CashflowLinkRead,
    CashflowSettingsRead,
    CashflowSettingsWrite,
    CashflowSplitPartRead,
    CashflowTransactionRead,
    StatementAccountsResponse,
    StatementImportRead,
    StatementImportRequest,
)
from app.services import ai, audit, crypto, locate, urls
from app.services.audit import Actor
from app.services.documents import get_document
from app.services.errors import AppError, ValidationError
from app.services.times import to_storage, utc_now
from app.services.webdav import WebDavService

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0
# A wider window than this is a search, not a suggestion; Cash-Flow refuses past 400 days.
MAX_WINDOW_DAYS = 365
# "Close amount": within this share of the document's amount, for fees and rounding.
CLOSE_AMOUNT_SHARE = Decimal("0.03")
MAX_CANDIDATES = 8
# Paid further than this from the document's date, a match is shown but never preselected:
# an exact amount weeks away is as often another purchase as this one.
PRESELECT_MAX_DAYS = 3
SOURCE = "ai-document-router"


class CashflowNotConfigured(AppError):
    code = "cashflow_not_configured"
    status_code = 409


class CashflowUnreachable(AppError):
    code = "cashflow_unreachable"
    status_code = 503


class CashflowError(AppError):
    """Cash-Flow answered, but not with what was asked for."""

    code = "cashflow_error"
    status_code = 502


@dataclass(frozen=True)
class Connection:
    base_url: str
    token: str


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    currency_code: str | None
    archived: bool = False


@dataclass(frozen=True)
class SplitPart:
    description: str | None
    amount: Decimal
    category_name: str | None


@dataclass(frozen=True)
class Transaction:
    id: str
    occurred_on: date
    amount: Decimal
    type: str
    description: str | None
    note: str | None
    account_name: str | None
    category_name: str | None
    currency_code: str | None
    attachment_count: int
    split_parts: tuple[SplitPart, ...] = ()

    def to_read(self) -> CashflowTransactionRead:
        return CashflowTransactionRead(
            id=self.id,
            occurred_on=self.occurred_on,
            amount=f"{self.amount:.2f}",
            type=self.type,
            description=self.description,
            note=self.note,
            account_name=self.account_name,
            category_name=self.category_name,
            currency_code=self.currency_code,
            attachment_count=self.attachment_count,
            split_parts=[
                CashflowSplitPartRead(
                    description=part.description,
                    amount=f"{part.amount:.2f}",
                    category_name=part.category_name,
                )
                for part in self.split_parts
            ],
        )


# -- settings ---------------------------------------------------------------------------


def connection_for(settings: AppSettings) -> Connection | None:
    if not (settings.cashflow_base_url and settings.cashflow_token_encrypted):
        return None
    return Connection(
        base_url=settings.cashflow_base_url,
        token=crypto.decrypt(config.secret_key, settings.cashflow_token_encrypted),
    )


def require_connection(settings: AppSettings) -> Connection:
    connection = connection_for(settings)
    if connection is None:
        raise CashflowNotConfigured("Connect Cash-Flow in Settings first.")
    return connection


def read_settings(settings: AppSettings) -> CashflowSettingsRead:
    return CashflowSettingsRead(
        base_url=settings.cashflow_base_url,
        token_set=settings.cashflow_token_encrypted is not None,
        days_before=settings.cashflow_days_before,
        days_after=settings.cashflow_days_after,
        preselect=settings.cashflow_preselect,
        close_amounts=settings.cashflow_close_amounts,
        account_ids=list(settings.cashflow_account_ids),
    )


def update_settings(
    session: Session, settings: AppSettings, payload: CashflowSettingsWrite, *, actor: Actor
) -> AppSettings:
    """A blank token keeps the stored one: the form is never given it back to resend."""
    base_url = _validate_url(payload.base_url)
    token = (payload.token or "").strip()
    if not token and settings.cashflow_token_encrypted is None:
        raise ValidationError("Enter an API token. Create one in Cash-Flow under Settings.")
    _require_token_for_new_url(settings, base_url, token)
    for value, label in ((payload.days_before, "Days before"), (payload.days_after, "Days after")):
        if not 0 <= value <= MAX_WINDOW_DAYS:
            raise ValidationError(f"{label} must be between 0 and {MAX_WINDOW_DAYS}.")
    account_ids = [item.strip() for item in payload.account_ids if item.strip()]

    settings.cashflow_base_url = base_url
    if token:
        settings.cashflow_token_encrypted = crypto.encrypt(config.secret_key, token)
    settings.cashflow_days_before = payload.days_before
    settings.cashflow_days_after = payload.days_after
    settings.cashflow_preselect = payload.preselect
    settings.cashflow_close_amounts = payload.close_amounts
    settings.cashflow_account_ids = account_ids
    session.add(settings)
    audit.record(
        session,
        AuditAction.settings_updated,
        actor=actor,
        summary="Changed the Cash-Flow connection",
        # That the token changed, and nothing else about it (rule 5).
        details={"base_url": base_url, "token_changed": bool(token)},
    )
    session.commit()
    session.refresh(settings)
    return settings


def disconnect(session: Session, settings: AppSettings, *, actor: Actor) -> AppSettings:
    """Forget the URL and token. Links already made stay in Cash-Flow."""
    settings.cashflow_base_url = ""
    settings.cashflow_token_encrypted = None
    settings.cashflow_account_ids = []
    session.add(settings)
    audit.record(
        session, AuditAction.settings_updated, actor=actor, summary="Disconnected Cash-Flow"
    )
    session.commit()
    session.refresh(settings)
    return settings


def test_connection(
    settings: AppSettings, payload: CashflowConnectionWrite, client: httpx.Client | None = None
) -> int:
    """Sign in with what is typed, not what is saved; a blank token means the stored one.
    Returns how many accounts Cash-Flow listed."""
    base_url = _validate_url(payload.base_url)
    token = (payload.token or "").strip()
    _require_token_for_new_url(settings, base_url, token)
    if not token:
        stored = connection_for(settings)
        token = stored.token if stored else ""
    if not token:
        raise ValidationError("Enter an API token to test.")
    connection = Connection(base_url=base_url, token=token)
    return len(list_accounts(connection, client=client))


def _require_token_for_new_url(settings: AppSettings, base_url: str, token: str) -> None:
    urls.require_secret_for_new_url(
        typed_url=base_url,
        saved_url=settings.cashflow_base_url,
        secret_typed=bool(token),
        secret_stored=settings.cashflow_token_encrypted is not None,
        message="Enter the API token again for a different Cash-Flow URL.",
    )


def _validate_url(url: str) -> str:
    return urls.validate_service_url(url, "Cash-Flow URL").rstrip("/")


# -- the API ----------------------------------------------------------------------------


def list_accounts(connection: Connection, client: httpx.Client | None = None) -> list[Account]:
    body = _request(connection, "GET", "/api/public/accounts", client=client)
    rows = body.get("accounts")
    if not isinstance(rows, list):
        raise CashflowError("Cash-Flow's account list was not in the expected shape.")
    accounts = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            accounts.append(
                Account(
                    id=row["id"],
                    name=str(row.get("name") or ""),
                    currency_code=_optional_str(row.get("currency_code")),
                    archived=row.get("archived") is True,
                )
            )
    return accounts


def search_transactions(
    connection: Connection,
    *,
    date_from: date,
    date_to: date,
    amount: Decimal | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    query: str | None = None,
    account_ids: list[str] | None = None,
    limit: int = 50,
    client: httpx.Client | None = None,
) -> list[Transaction]:
    if date_to < date_from:
        raise ValidationError("The end of the period is before its start.")
    if (date_to - date_from).days > MAX_WINDOW_DAYS:
        raise ValidationError(f"Search at most {MAX_WINDOW_DAYS} days at a time.")
    params: dict[str, str] = {
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "limit": str(max(1, min(limit, 200))),
    }
    if amount is not None:
        params["amount"] = f"{amount:.2f}"
    if amount_min is not None:
        params["amount_min"] = f"{amount_min:.2f}"
    if amount_max is not None:
        params["amount_max"] = f"{amount_max:.2f}"
    if query and query.strip():
        params["q"] = query.strip()[:200]
    if account_ids:
        params["account_id"] = ",".join(account_ids)
    body = _request(
        connection,
        "GET",
        "/api/public/transactions",
        params=params,
        client=client,
        not_found=(
            "This Cash-Flow can't search transactions yet. Update it to a version with "
            "GET /api/public/transactions."
        ),
    )
    rows = body.get("transactions")
    if not isinstance(rows, list):
        raise CashflowError("Cash-Flow's transaction list was not in the expected shape.")
    transactions = [parsed for row in rows if (parsed := _parse_transaction(row)) is not None]
    return transactions


def _parse_transaction(row: object) -> Transaction | None:
    """One transaction, or None for a row too broken to show. Lenient about everything but
    the id, the date and the amount, which a suggestion cannot do without."""
    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
        return None
    try:
        occurred_on = date.fromisoformat(str(row.get("occurred_on")))
        amount = Decimal(str(row.get("amount"))).quantize(Decimal("0.01"))
    except (ValueError, InvalidOperation):
        return None
    count = row.get("attachment_count")
    return Transaction(
        id=row["id"],
        occurred_on=occurred_on,
        amount=amount,
        type=str(row.get("type") or "expense"),
        description=_optional_str(row.get("description")),
        note=_optional_str(row.get("note")),
        account_name=_optional_str(row.get("source_account_name"))
        or _optional_str(row.get("destination_account_name")),
        category_name=_optional_str(row.get("category_name")),
        currency_code=_optional_str(row.get("currency_code")),
        attachment_count=count if isinstance(count, int) and count >= 0 else 0,
        split_parts=_parse_split_parts(row.get("split_parts")),
    )


def _parse_split_parts(value: object) -> tuple[SplitPart, ...]:
    """The parts of a split. All or nothing: a list with a part missing would not add up to
    the amount beside it. Older Cash-Flow versions send none."""
    if not isinstance(value, list):
        return ()
    parts = []
    for item in value:
        if not isinstance(item, dict):
            return ()
        try:
            amount = Decimal(str(item.get("amount"))).quantize(Decimal("0.01"))
        except InvalidOperation:
            return ()
        parts.append(
            SplitPart(
                description=_optional_str(item.get("description")),
                amount=amount,
                category_name=_optional_str(item.get("category_name")),
            )
        )
    return tuple(parts)


def _optional_str(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _request(
    connection: Connection,
    method: str,
    path: str,
    *,
    params: Mapping[str, str] | None = None,
    json: Mapping[str, object] | None = None,
    client: httpx.Client | None = None,
    not_found: str = "Cash-Flow didn't find that.",
) -> dict[str, object]:
    with _client(client) as http:
        try:
            response = http.request(
                method,
                f"{connection.base_url}{path}",
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {connection.token}"},
            )
        except httpx.TransportError as exc:
            logger.info("Cash-Flow %s %s unreachable: %s", method, path, exc)
            raise CashflowUnreachable(
                "Can't reach Cash-Flow. Check that it's up and the URL is right."
            ) from exc
    if response.status_code in (401, 403):
        raise CashflowError(
            "Cash-Flow refused the API token. It may have been revoked: create a new one in "
            "Cash-Flow under Settings → API tokens."
        )
    if response.status_code == 404:
        raise CashflowError(not_found)
    if response.status_code >= 400:
        raise CashflowError(f"Cash-Flow answered {response.status_code}: {_error_of(response)}")
    try:
        body = response.json()
    except ValueError as exc:
        raise CashflowError("Cash-Flow's answer was not JSON. Is the URL right?") from exc
    if not isinstance(body, dict):
        raise CashflowError("Cash-Flow's answer was not in the expected shape.")
    return body


def _error_of(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.reason_phrase
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        return str(body["error"])[:200]
    return response.reason_phrase


@contextmanager
def _client(client: httpx.Client | None) -> Iterator[httpx.Client]:
    if client is not None:
        yield client
        return
    with httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False) as owned:
        yield owned


# -- suggestions ------------------------------------------------------------------------


@dataclass(frozen=True)
class DocumentFacts:
    """What the review form currently says, which may differ from the stored proposal."""

    amount: Decimal
    currency: str | None
    document_date: date | None
    due_date: date | None
    sender: str | None


def window(settings: AppSettings, facts: DocumentFacts, today: date) -> tuple[date, date]:
    """Where to look for the payment: from a few days before the document to well after it,
    or to the due date when that is later. A bill is often paid weeks after it is dated."""
    anchor = facts.document_date or facts.due_date or today
    start = anchor - timedelta(days=settings.cashflow_days_before)
    end = anchor + timedelta(days=settings.cashflow_days_after)
    if facts.due_date is not None and facts.due_date > end:
        end = facts.due_date
    if (end - start).days > MAX_WINDOW_DAYS:
        end = start + timedelta(days=MAX_WINDOW_DAYS)
    return start, end


def candidates(
    session: Session,
    settings: AppSettings,
    document_id: str,
    facts: DocumentFacts,
    *,
    today: date | None = None,
    client: httpx.Client | None = None,
) -> CashflowCandidatesResponse:
    """The transactions this document most likely belongs to, best first."""
    get_document(session, settings.user_id, document_id)
    connection = connection_for(settings)
    if connection is None:
        return CashflowCandidatesResponse(connected=False)

    start, end = window(settings, facts, today or date.today())
    account_ids = list(settings.cashflow_account_ids) or None
    found = search_transactions(
        connection,
        date_from=start,
        date_to=end,
        amount=facts.amount,
        account_ids=account_ids,
        client=client,
    )
    # The same figure in another currency is a coincidence, not a payment of this bill.
    exact = [tx for tx in found if _same_currency(facts.currency, tx.currency_code)]
    close: list[Transaction] = []
    if not exact and settings.cashflow_close_amounts:
        margin = (facts.amount * CLOSE_AMOUNT_SHARE).quantize(Decimal("0.01"))
        nearby = search_transactions(
            connection,
            date_from=start,
            date_to=end,
            amount_min=facts.amount - margin,
            amount_max=facts.amount + margin,
            account_ids=account_ids,
            client=client,
        )
        close = [tx for tx in nearby if _same_currency(facts.currency, tx.currency_code)]

    known = _descriptions_linked_before(session, settings.user_id, facts.sender)
    ranked = sorted(
        [(tx, "exact") for tx in exact] + [(tx, "close") for tx in close],
        key=lambda pair: _rank(pair[0], pair[1], facts, known),
    )[:MAX_CANDIDATES]
    preselected = (
        exact[0].id
        if settings.cashflow_preselect
        and len(exact) == 1
        and _near_document(exact[0], facts.document_date)
        else None
    )
    return CashflowCandidatesResponse(
        connected=True,
        window_from=start,
        window_to=end,
        candidates=[
            CashflowCandidateRead(
                transaction=tx.to_read(),
                match="exact" if kind == "exact" else "close",
                days_from_document=(
                    (tx.occurred_on - facts.document_date).days if facts.document_date else None
                ),
                linked_before=_normalize(tx.description) in known,
            )
            for tx, kind in ranked
        ],
        preselected_id=preselected,
    )


def _near_document(transaction: Transaction, document_date: date | None) -> bool:
    if document_date is None:
        return True
    return abs((transaction.occurred_on - document_date).days) <= PRESELECT_MAX_DAYS


def _same_currency(document_currency: str | None, account_currency: str | None) -> bool:
    return (
        document_currency is None
        or account_currency is None
        or (document_currency == account_currency)
    )


def _rank(
    tx: Transaction, kind: str, facts: DocumentFacts, known: set[str]
) -> tuple[int, int, float, int, int]:
    days = abs((tx.occurred_on - facts.document_date).days) if facts.document_date else 0
    return (
        0 if kind == "exact" else 1,
        0 if _normalize(tx.description) in known else 1,
        -similarity(facts.sender, tx.description),
        abs(int((tx.amount - facts.amount) * 100)),
        days,
    )


def similarity(sender: str | None, description: str | None) -> float:
    """How much a transaction's description looks like the document's sender, 0 to 1.

    Banks write the legal name ("SWISSCOM (SCHWEIZ) AG") where the document has the short
    one ("Swisscom"), so a sender word found in the description counts fully.
    """
    sender_words = _words(sender)
    description_words = _words(description)
    if not sender_words or not description_words:
        return 0.0
    if any(
        word in description_words or _prefix_of_any(word, description_words)
        for word in sender_words
        if len(word) >= 3
    ):
        return 1.0
    return difflib.SequenceMatcher(
        None, " ".join(sender_words), " ".join(description_words)
    ).ratio()


def _prefix_of_any(word: str, words: list[str]) -> bool:
    return any(candidate.startswith(word) for candidate in words)


def _words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9äöüéèàç]+", (text or "").lower())


def _normalize(text: str | None) -> str:
    return " ".join(_words(text))


def _descriptions_linked_before(session: Session, user_id: str, sender: str | None) -> set[str]:
    """How transactions read that documents from this sender were linked to before."""
    if not sender or not sender.strip():
        return set()
    rows = session.exec(
        select(CashflowLink.sender, CashflowLink.description).where(CashflowLink.user_id == user_id)
    ).all()
    wanted = sender.strip().lower()
    return {
        _normalize(description)
        for linked_sender, description in rows
        if linked_sender and linked_sender.strip().lower() == wanted and description
    }


# -- linking ----------------------------------------------------------------------------


def _path_key(path: str) -> str:
    return "path:" + hashlib.sha256(path.encode()).hexdigest()


def link_document(
    session: Session,
    webdav: WebDavService,
    settings: AppSettings,
    document_id: str,
    transaction_id: str,
    *,
    actor: Actor,
    description: str | None = None,
    client: httpx.Client | None = None,
) -> CashflowLink:
    """Attach a filed document to a Cash-Flow transaction, by Nextcloud's permalink.

    Safe to repeat: Cash-Flow returns the existing attachment for the same external id (the
    file id, or the path when the server reports none) rather than adding a second one, so
    Retry after a timeout cannot double the link.

    `description` is the transaction's as the review screen showed it. It is only remembered
    to rank the same payee first for this sender next time, so trusting the client with it
    risks nothing but a worse ranking.
    """
    document = get_document(session, settings.user_id, document_id)
    if document.status is not DocumentStatus.moved:
        raise ValidationError("Only a filed document can be linked to Cash-Flow.")
    connection = require_connection(settings)
    locate.follow(session, webdav, document)
    path = document.webdav_path
    file_id = webdav.file_id(path)
    name = path.rsplit("/", 1)[-1]
    body = _request(
        connection,
        "POST",
        "/api/public/attachments",
        json={
            "transaction_id": transaction_id,
            "link_url": nextcloud_link(settings.webdav_base_url, path, file_id),
            "display_name": name[:255],
            "source": "nextcloud",
            # Cash-Flow dedupes on this key, which is what makes Retry safe; a server that
            # hides the file id still gets a stable key, from the filed path (hashed, as
            # Cash-Flow caps the key at 100 characters).
            "external_id": file_id or _path_key(path),
            "external_path": path,
        },
        client=client,
        not_found="That transaction is no longer in Cash-Flow.",
    )
    attachment = body.get("attachment")
    attachment_id = (
        attachment.get("id")
        if isinstance(attachment, dict) and isinstance(attachment.get("id"), str)
        else None
    )
    link = session.exec(
        select(CashflowLink).where(
            CashflowLink.document_id == document.id,
            CashflowLink.transaction_id == transaction_id,
        )
    ).first() or CashflowLink(
        user_id=settings.user_id,
        document_id=document.id,
        transaction_id=transaction_id,
        linked_at=to_storage(utc_now()),
    )
    link.attachment_id = attachment_id
    link.sender = _sender_of(session, document)
    link.description = (description or "").strip()[:500] or None
    session.add(link)
    audit.record(
        session,
        AuditAction.document_cashflow_linked,
        actor=actor,
        document_id=document.id,
        summary=f"Linked {name} to a Cash-Flow transaction",
        details={"transaction_id": transaction_id, "file_id": file_id},
    )
    session.commit()
    session.refresh(link)
    return link


def link_after_filing(
    session: Session,
    webdav: WebDavService,
    settings: AppSettings,
    document_id: str,
    transaction_id: str,
    *,
    actor: Actor,
    description: str | None = None,
    client: httpx.Client | None = None,
) -> CashflowLinkRead:
    """Link a document approve has just filed. Never raises: the file has moved and the
    approval is committed, so a failed link is reported for a retry, not as a failed approve
    (which would have the review screen keep a document that is no longer in the inbox)."""
    try:
        link_document(
            session,
            webdav,
            settings,
            document_id,
            transaction_id,
            actor=actor,
            description=description,
            client=client,
        )
    except AppError as exc:
        session.rollback()
        logger.info("Linking %s to Cash-Flow failed: %s", document_id, exc.message)
        return CashflowLinkRead(status="failed", transaction_id=transaction_id, message=exc.message)
    except Exception:  # noqa: BLE001 - the approval already happened; it must still be reported
        session.rollback()
        logger.exception("Linking %s to Cash-Flow failed unexpectedly", document_id)
        return CashflowLinkRead(
            status="failed",
            transaction_id=transaction_id,
            message="Something went wrong while linking to Cash-Flow.",
        )
    return CashflowLinkRead(status="linked", transaction_id=transaction_id)


# -- statements -------------------------------------------------------------------------


def statement_accounts(
    session: Session,
    settings: AppSettings,
    document_id: str,
    *,
    client: httpx.Client | None = None,
) -> StatementAccountsResponse:
    """The accounts a statement can be imported into, and the one its numbers lead to.

    Which numbers mean the same account is Cash-Flow's to decide: the lists live on its
    accounts, where they are also edited, so a second set of rules here could only disagree.
    """
    document = get_document(session, settings.user_id, document_id)
    connection = require_connection(settings)
    proposal = session.exec(select(Proposal).where(Proposal.document_id == document.id)).first()
    printed = list(proposal.statement_numbers or []) if proposal is not None else []
    # Asked without numbers too: a Cash-Flow too old to import says so now, not on approve.
    body = _request(
        connection,
        "POST",
        "/api/public/account-matches",
        json={
            "numbers": printed[: ai.STATEMENT_NUMBERS_MAX],
            "currency": proposal.currency if proposal is not None else None,
        },
        client=client,
        not_found=(
            "This Cash-Flow can't import statements yet. Update it to a version with "
            "POST /api/public/statement-imports."
        ),
    )
    accounts = [a for a in list_accounts(connection, client=client) if not a.archived]
    known = {account.id for account in accounts}
    matches = [item for item in _str_list(body.get("account_ids")) if item in known]
    return StatementAccountsResponse(
        accounts=[
            CashflowAccountRead(id=a.id, name=a.name, currency_code=a.currency_code)
            for a in accounts
        ],
        numbers=_str_list(body.get("numbers")),
        account_id=matches[0] if len(matches) == 1 else None,
    )


def _str_list(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def import_statement(
    session: Session,
    webdav: WebDavService,
    settings: AppSettings,
    document_id: str,
    request: StatementImportRequest,
    *,
    actor: Actor,
    client: httpx.Client | None = None,
) -> StatementImportRead:
    """Have Cash-Flow read a filed statement. It fetches the file from Nextcloud itself and
    answers before it has read it, so this only starts the import.

    Safe to repeat for the same reason as link_document: Cash-Flow keeps one import per
    external id, and reads a failed one again.
    """
    document = get_document(session, settings.user_id, document_id)
    if document.status is not DocumentStatus.moved:
        raise ValidationError("Only a filed document can be imported into Cash-Flow.")
    connection = require_connection(settings)
    locate.follow(session, webdav, document)
    path = document.webdav_path
    file_id = webdav.file_id(path)
    name = path.rsplit("/", 1)[-1]
    body = _request(
        connection,
        "POST",
        "/api/public/statement-imports",
        json={
            "account_id": request.account_id,
            "path": path,
            "file_id": file_id if file_id and file_id.isdecimal() else None,
            "external_id": file_id or _path_key(path),
            "name": name[:200],
            # Masked again: the request may hold anything, whatever the panel offered.
            "account_numbers": [ai.mask_card(number.strip()) for number in request.numbers],
        },
        client=client,
        not_found="That account is no longer in Cash-Flow.",
    )
    started = body.get("import")
    import_id = _optional_str(started.get("id")) if isinstance(started, dict) else None
    if import_id is None:
        raise CashflowError("Cash-Flow's answer was not in the expected shape.")
    audit.record(
        session,
        AuditAction.document_statement_imported,
        actor=actor,
        document_id=document.id,
        summary=f"Started importing {name} into Cash-Flow",
        # How many numbers were remembered, not which: the log is no place for them.
        details={
            "account_id": request.account_id,
            "import_id": import_id,
            "numbers": len(request.numbers),
        },
    )
    session.commit()
    return StatementImportRead(status="started", account_id=request.account_id, import_id=import_id)


def import_after_filing(
    session: Session,
    webdav: WebDavService,
    settings: AppSettings,
    document_id: str,
    request: StatementImportRequest,
    *,
    actor: Actor,
    client: httpx.Client | None = None,
) -> StatementImportRead:
    """Import a statement approve has just filed. Never raises, as link_after_filing."""
    try:
        return import_statement(
            session, webdav, settings, document_id, request, actor=actor, client=client
        )
    except AppError as exc:
        session.rollback()
        logger.info("Importing %s into Cash-Flow failed: %s", document_id, exc.message)
        message = exc.message
    except Exception:  # noqa: BLE001 - the approval already happened; it must still be reported
        session.rollback()
        logger.exception("Importing %s into Cash-Flow failed unexpectedly", document_id)
        message = "Something went wrong while importing into Cash-Flow."
    return StatementImportRead(status="failed", account_id=request.account_id, message=message)


def nextcloud_link(webdav_base_url: str, path: str, file_id: str | None) -> str:
    """The link Cash-Flow stores, built as Cash-Flow builds its own: the /f/<fileid>
    permalink, which survives renames, else the folder view."""
    base = webdav_base_url.split("/remote.php", 1)[0].rstrip("/")
    if file_id:
        return f"{base}/f/{quote(file_id, safe='')}"
    folder, _, name = path.rpartition("/")
    return f"{base}/apps/files/?dir={quote(folder or '/', safe='')}&scrollto={quote(name, safe='')}"


def _sender_of(session: Session, document: Document) -> str | None:
    """The sender the document was filed under, from its newest filing."""
    entry = session.exec(
        select(HistoryEntry)
        .where(HistoryEntry.document_id == document.id)
        .order_by(col(HistoryEntry.processed_at).desc())
    ).first()
    fields = entry.name_fields if entry is not None else None
    sender = fields.get("sender") if isinstance(fields, dict) else None
    return sender if isinstance(sender, str) else None
