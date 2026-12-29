from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Query

from app.deps import AppSettingsDep, CurrentUserDep, SessionDep, WebDavDep
from app.schemas import (
    CashflowAccountRead,
    CashflowAccountsResponse,
    CashflowCandidatesResponse,
    CashflowConnectionWrite,
    CashflowLinkRead,
    CashflowLinkRequest,
    CashflowSettingsRead,
    CashflowSettingsWrite,
    CashflowTestRead,
    CashflowTransactionsResponse,
    StatementAccountsResponse,
    StatementImportRead,
    StatementImportRequest,
)
from app.services import cashflow as cashflow_service
from app.services.audit import Actor
from app.services.errors import ValidationError

router = APIRouter()


@router.get("/settings/cashflow")
def read_cashflow_settings(app_settings: AppSettingsDep) -> CashflowSettingsRead:
    return cashflow_service.read_settings(app_settings)


@router.put("/settings/cashflow")
def write_cashflow_settings(
    payload: CashflowSettingsWrite,
    session: SessionDep,
    user: CurrentUserDep,
    app_settings: AppSettingsDep,
) -> CashflowSettingsRead:
    settings = cashflow_service.update_settings(
        session, app_settings, payload, actor=Actor.from_user(user)
    )
    return cashflow_service.read_settings(settings)


@router.delete("/settings/cashflow")
def disconnect_cashflow(
    session: SessionDep, user: CurrentUserDep, app_settings: AppSettingsDep
) -> CashflowSettingsRead:
    settings = cashflow_service.disconnect(session, app_settings, actor=Actor.from_user(user))
    return cashflow_service.read_settings(settings)


@router.post("/settings/cashflow/test")
def test_cashflow(
    payload: CashflowConnectionWrite, app_settings: AppSettingsDep
) -> CashflowTestRead:
    return CashflowTestRead(account_count=cashflow_service.test_connection(app_settings, payload))


@router.get("/cashflow/accounts")
def list_cashflow_accounts(app_settings: AppSettingsDep) -> CashflowAccountsResponse:
    connection = cashflow_service.require_connection(app_settings)
    return CashflowAccountsResponse(
        accounts=[
            CashflowAccountRead(id=a.id, name=a.name, currency_code=a.currency_code)
            for a in cashflow_service.list_accounts(connection)
        ]
    )


@router.get("/cashflow/transactions")
def search_cashflow_transactions(
    app_settings: AppSettingsDep,
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    q: str | None = Query(default=None, max_length=200),
    amount: str | None = Query(default=None, max_length=20),
) -> CashflowTransactionsResponse:
    connection = cashflow_service.require_connection(app_settings)
    transactions = cashflow_service.search_transactions(
        connection,
        date_from=date_from,
        date_to=date_to,
        amount=_amount(amount) if amount else None,
        query=q,
        account_ids=list(app_settings.cashflow_account_ids) or None,
    )
    return CashflowTransactionsResponse(transactions=[tx.to_read() for tx in transactions])


@router.get("/documents/{document_id}/cashflow/candidates")
def cashflow_candidates(
    document_id: str,
    session: SessionDep,
    app_settings: AppSettingsDep,
    amount: str = Query(max_length=20),
    currency: str | None = Query(default=None, max_length=3),
    document_date: date | None = None,
    due_date: date | None = None,
    sender: str | None = Query(default=None, max_length=200),
) -> CashflowCandidatesResponse:
    """Asked when the review screen opens, not at analysis time: a payment booked after the
    scan arrived still shows up."""
    return cashflow_service.candidates(
        session,
        app_settings,
        document_id,
        cashflow_service.DocumentFacts(
            amount=_amount(amount),
            currency=currency.upper() if currency else None,
            document_date=document_date,
            due_date=due_date,
            sender=sender,
        ),
    )


@router.post("/documents/{document_id}/cashflow/link")
def link_to_cashflow(
    document_id: str,
    payload: CashflowLinkRequest,
    session: SessionDep,
    user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
) -> CashflowLinkRead:
    """Retry for a link that failed after filing. Unlike approve, a failure here is an error."""
    cashflow_service.link_document(
        session,
        webdav,
        app_settings,
        document_id,
        payload.transaction_id,
        actor=Actor.from_user(user),
        description=payload.description,
    )
    return CashflowLinkRead(status="linked", transaction_id=payload.transaction_id)


@router.get("/documents/{document_id}/cashflow/statement")
def statement_accounts(
    document_id: str, session: SessionDep, app_settings: AppSettingsDep
) -> StatementAccountsResponse:
    """Takes no numbers: they are the proposal's, and a URL ends up in access logs."""
    return cashflow_service.statement_accounts(session, app_settings, document_id)


@router.post("/documents/{document_id}/cashflow/statement")
def import_statement(
    document_id: str,
    payload: StatementImportRequest,
    session: SessionDep,
    user: CurrentUserDep,
    webdav: WebDavDep,
    app_settings: AppSettingsDep,
) -> StatementImportRead:
    """Retry for an import that could not be started after filing."""
    return cashflow_service.import_statement(
        session, webdav, app_settings, document_id, payload, actor=Actor.from_user(user)
    )


def _amount(value: str) -> Decimal:
    try:
        amount = Decimal(value.strip())
        # NaN survives quantize and only fails at the comparison below, as a 500.
        if not amount.is_finite():
            raise InvalidOperation
        amount = amount.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValidationError("Amount must be a number like 79.90.") from exc
    if amount <= 0:
        raise ValidationError("Amount must be more than zero.")
    return amount
