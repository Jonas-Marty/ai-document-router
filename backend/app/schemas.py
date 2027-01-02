from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_serializer

from app.models import (
    AgentAccess,
    AiJsonMode,
    AiThinking,
    AuditEvent,
    Document,
    DocumentStatus,
    FilingStrategy,
    HistoryAction,
    HistoryEntry,
    OcrStatus,
    ProposalStatus,
    ReadingMethod,
)
from app.services.ai import SYSTEM_PROMPT, UsageSummary
from app.services.extraction import extension_of
from app.services.times import from_storage


class NameFieldsBody(BaseModel):
    """SPEC 7.1a. Optional fields are null; the service trims and checks every one."""

    sender: str
    account: str | None = None
    title: str
    period: str | None = None
    number: str | None = None


class PaymentRead(BaseModel):
    """What the document asks to be paid; never part of the name."""

    # A decimal string ("79.90"): money does not travel as a float.
    amount: str | None = None
    currency: str | None = None
    due_date: date | None = None


class StatementRead(BaseModel):
    """Set when the document is a bank or card statement (SPEC 6.4e). Its numbers are not
    here: the import panel asks for them cleaned up, with the accounts they lead to."""

    kind: Literal["bank", "card"]


class AIProposalRead(BaseModel):
    suggested_name: str
    # None for a proposal from before fields existed; its name is a whole, free name.
    fields: NameFieldsBody | None = None
    payment: PaymentRead | None = None
    statement: StatementRead | None = None
    target_folder_path: str
    document_date: date | None
    confidence_score: float
    reasoning_text: str
    model_name: str
    connection_name: str | None = None
    # What produced it (SPEC 6.3a); None on proposals from before configurations.
    configuration_name: str | None = None
    reading_label: str | None = None
    # SPEC 8.3.5a: what was actually sent for this proposal, so the review screen can show it.
    # prompt_text is None for proposals stored before this field existed. system_prompt falls
    # back to the built-in one, which every proposal from before configurations was sent.
    prompt_text: str | None = None
    system_prompt: str = SYSTEM_PROMPT


class StageUsageRead(BaseModel):
    model_label: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    calls: int
    unreported_calls: int
    # Usage stored before costs, or their currency, were kept has none.
    cost: float | None = None
    currency: str | None = None


class UsageSummaryRead(BaseModel):
    """Tokens one analysis spent, per task. A task that made no calls is null."""

    extraction: StageUsageRead | None
    filing: StageUsageRead | None
    total_tokens: int
    cost: float | None = None
    currency: str | None = None

    @classmethod
    def from_summary(cls, summary: UsageSummary | None) -> "UsageSummaryRead | None":
        return cls.model_validate(summary.to_json()) if summary else None


class EmailAttachmentRead(BaseModel):
    name: str
    # 0 when the size isn't known: an email attached to a .msg is not a plain file inside it.
    size_bytes: int


class EmailRead(BaseModel):
    """An email document's content, for the review preview (SPEC 8.3)."""

    subject: str
    sender: str
    to: str
    cc: str
    sent_at: datetime | None
    # Untrusted markup, None for a plain-text email. Pictures of its own are data: URLs.
    html: str | None
    text: str
    attachments: list[EmailAttachmentRead]


class DocumentRead(BaseModel):
    id: str
    # What the analysis is doing right now, while the poller works on it; else None.
    analysis_stage: str | None = None
    original_filename: str
    extension: str
    mime_type: str
    file_size_bytes: int
    page_count: int | None
    scanned_at: datetime
    status: DocumentStatus
    # Its file was deleted in Nextcloud (SPEC 6.2e).
    gone: bool = False
    skip_count: int
    proposal_status: ProposalStatus
    proposal: AIProposalRead | None
    proposal_error: str | None
    ocr_status: OcrStatus
    ocr_error: str | None
    analysis_usage: UsageSummaryRead | None = None
    # Why a pending analysis waits (SPEC 6.3a), and a configuration picked for this document.
    waiting_reason: str | None = None
    configuration_name: str | None = None
    # The reading the latest analysis filed from, so the person can see what filing saw.
    reading: "DocumentReadingRead | None" = None
    # When the latest analysis finished, successfully or not.
    analysed_at: datetime | None = None
    # How it was filed before it was put back for review (SPEC 6.4), so the form reopens on
    # that rather than on the AI's proposal. None unless that filing is newer than the proposal.
    last_filed: "LastFiledRead | None" = None
    # An earlier document with exactly these bytes, whose analysis this one reused.
    same_file_as: "SameFileRead | None" = None
    # Its page in Nextcloud; None when the file is gone or the server isn't a Nextcloud.
    nextcloud_url: str | None = None

    @field_serializer("scanned_at")
    def _serialize_scanned_at(self, value: datetime) -> str:
        """SQLite drops tzinfo, so re-attach UTC on the way out.

        Without this the frontend would read a UTC instant as local time.
        """
        return from_storage(value).isoformat()

    @field_serializer("analysed_at")
    def _serialize_analysed_at(self, value: datetime | None) -> str | None:
        return from_storage(value).isoformat() if value else None

    @classmethod
    def from_models(
        cls,
        document: Document,
        proposal: AIProposalRead | None,
        analysis_stage: str | None = None,
        *,
        reading: "DocumentReadingRead | None" = None,
        configuration_name: str | None = None,
        last_filed: "LastFiledRead | None" = None,
        same_file_as: "SameFileRead | None" = None,
        nextcloud_url: str | None = None,
    ) -> "DocumentRead":
        return cls(
            last_filed=last_filed,
            same_file_as=same_file_as,
            nextcloud_url=nextcloud_url,
            analysis_stage=analysis_stage,
            id=document.id,
            original_filename=document.original_filename,
            extension=extension_of(document.original_filename),
            mime_type=document.mime_type,
            file_size_bytes=document.file_size_bytes,
            page_count=document.page_count,
            scanned_at=document.scanned_at,
            status=document.status,
            gone=document.gone_since is not None,
            skip_count=document.skip_count,
            proposal_status=document.proposal_status,
            proposal=proposal,
            proposal_error=document.proposal_error,
            ocr_status=document.ocr_status,
            ocr_error=document.ocr_error,
            waiting_reason=document.waiting_reason,
            configuration_name=configuration_name,
            reading=reading,
            analysed_at=document.analysed_at,
            analysis_usage=(
                UsageSummaryRead.model_validate(document.analysis_usage)
                if document.analysis_usage
                else None
            ),
        )


class LocalOpenRead(BaseModel):
    # nc://open/..., for the Nextcloud desktop client. Good for one use within ten minutes.
    url: str


class LastFiledRead(BaseModel):
    final_folder_path: str
    # The name without its extension, as the form's name field holds it.
    final_name: str
    # The fields it was built from; None for a hand-written name.
    name_fields: "NameFieldsBody | None"


class SameFileRead(BaseModel):
    id: str
    original_filename: str
    # Where that document is now: where it was filed, the trash, or still the inbox.
    status: DocumentStatus
    path: str
    discovered_at: datetime
    # Its file was deleted in Nextcloud; `path` is where it last was.
    gone: bool = False

    @field_serializer("discovered_at")
    def _serialize_discovered_at(self, value: datetime) -> str:
        return from_storage(value).isoformat()


class SimilarDocumentRead(BaseModel):
    """What the document in review may be a second scan of (SPEC 6.2c)."""

    # None for a file in the target folder that never was a document here: only its name
    # was compared.
    id: str | None = None
    path: str
    status: DocumentStatus | None = None
    discovered_at: datetime | None = None
    filed_at: datetime | None = None
    gone: bool = False

    @field_serializer("discovered_at", "filed_at")
    def _serialize_times(self, value: datetime | None) -> str | None:
        return from_storage(value).isoformat() if value else None


class DocumentReadingRead(BaseModel):
    label: str
    text: str


DocumentRead.model_rebuild()


class RegenerateRequest(BaseModel):
    """Optional: analyse with this configuration from now on (SPEC 6.3a)."""

    configuration_id: str | None = None


class RetriedResponse(BaseModel):
    retried: int


# --- Inbox (SPEC 6.4b) ---


class InboxCardRead(BaseModel):
    id: str
    original_filename: str
    name: str | None
    folder: str | None
    sender: str | None
    document_date: date | None
    scanned_at: datetime
    configuration_name: str | None
    proposal_status: ProposalStatus
    later: bool
    flags: list[str]
    analysis_stage: str | None
    waiting_reason: str | None
    queued: bool
    queue_position: int | None
    error: str | None
    history_entry_id: str | None
    revertible: bool
    gone: bool
    processed_at: datetime | None

    @field_serializer("scanned_at")
    def _serialize_scanned_at(self, value: datetime) -> str:
        return from_storage(value).isoformat()

    @field_serializer("processed_at")
    def _serialize_processed_at(self, value: datetime | None) -> str | None:
        return from_storage(value).isoformat() if value else None


class ActivityRead(BaseModel):
    """What analysis is doing right now, for the header pill and connection spinners."""

    analysing: int
    queued: int
    waiting: int
    waiting_reason: str | None
    busy_connections: list[str]


class InboxCounts(BaseModel):
    analyse: int
    ready: int
    done: int
    trashed: int


class InboxPageRead(BaseModel):
    items: list[InboxCardRead]
    total: int
    counts: InboxCounts
    senders: list[str]
    folders: list[str]
    analysing: int
    # Off: To analyse holds documents until someone asks for them (SPEC 6.2).
    auto_analyse: bool
    # Open documents outside the current watch folder, by the folder they wait in (6.4c).
    former_folders: list["FormerFolderRead"]


class FormerFolderRead(BaseModel):
    folder: str
    count: int


class DismissFormerRequest(BaseModel):
    folder: str = Field(min_length=1, max_length=1000)


class CheckResponse(BaseModel):
    found: int
    gone: int
    arriving: int


class DismissedResponse(BaseModel):
    dismissed: int


class DocumentIdsRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=500)


class AnalyseRequest(DocumentIdsRequest):
    configuration_id: str | None = None


class EstimateRequest(DocumentIdsRequest):
    configuration_id: str


class AnalysedResponse(BaseModel):
    queued: int


class TrashFailureRead(BaseModel):
    id: str
    message: str


class BulkTrashResponse(BaseModel):
    trashed: int
    failed: list[TrashFailureRead]


class AnalysisEstimateRead(BaseModel):
    documents: int
    readings_needed: int
    prompt_tokens: int | None
    completion_tokens: int | None
    cost: float | None
    currency: str | None
    connections: list[str]


class EndpointStatusRead(BaseModel):
    id: str
    name: str
    reachable: bool


class DocumentResponse(BaseModel):
    document: DocumentRead


class HealthResponse(BaseModel):
    status: str
    # Whether the signed-in user has connected a Nextcloud. False without a session.
    webdav_configured: bool
    # None when there is nothing to probe: no session, or no connection yet.
    webdav_reachable: bool | None
    queue_depth: int


class AuthConfig(BaseModel):
    """What the sign-in screen needs before anyone is signed in."""

    oidc_enabled: bool
    oidc_provider_name: str
    registration_open: bool
    has_users: bool  # false = fresh instance, so the screen offers "create the first account"


class UserRead(BaseModel):
    id: str
    email: str
    is_admin: bool


class CredentialsRequest(BaseModel):
    email: str
    password: str


class SettingsRead(BaseModel):
    allowed_root_folders: list[str]
    trash_folder_path: str
    watch_folder_path: str
    filename_pattern: str | None
    filename_pattern_hint: str | None
    store_ocr_text: bool
    proposal_batch_size: int
    auto_analyse: bool
    date_format: str


class SettingsUpdate(BaseModel):
    allowed_root_folders: list[str]
    trash_folder_path: str
    watch_folder_path: str
    filename_pattern: str | None = None
    filename_pattern_hint: str | None = None
    store_ocr_text: bool = True
    proposal_batch_size: int = 10
    auto_analyse: bool = True
    date_format: str = "yyyy-MM-dd"


class NextcloudRead(BaseModel):
    """CLAUDE.md rule 5: the password never leaves the backend, only whether one is set."""

    base_url: str
    username: str
    password_set: bool


class NextcloudWrite(BaseModel):
    base_url: str
    username: str
    # Blank keeps the stored password.
    password: str | None = None


# ai.CURRENCIES as a type, so a currency outside it is refused before the service sees it.
Currency = Literal["CHF", "EUR", "USD", "GBP"]


class AiModelPrice(BaseModel):
    model_name: str
    price_input_per_million: float | None = None
    price_output_per_million: float | None = None


class AiEndpointRead(BaseModel):
    """CLAUDE.md rule 5: the key itself never leaves the backend, only whether one is set."""

    id: str
    name: str
    base_url: str
    api_key_set: bool
    timeout_seconds: int
    context_limit: int | None
    json_mode: AiJsonMode
    model_prices: list[AiModelPrice]
    currency: Currency
    # Names of the configurations that use it; it cannot be removed while any do.
    used_by: list[str]


class AiEndpointWrite(BaseModel):
    name: str
    base_url: str
    # Omitted or empty on an update means "keep the stored key", because the form is never
    # given the key back and so cannot send it again.
    api_key: str | None = None
    # Omitted keeps the stored value (or the default, for a new endpoint).
    timeout_seconds: int | None = None
    # Replaced as sent, like the rest of a PUT: the form always sends all of them, null is
    # how it says "no limit known", and the price list replaces the stored one whole.
    context_limit: int | None = None
    json_mode: AiJsonMode = AiJsonMode.auto
    model_prices: list[AiModelPrice] = []
    currency: Currency = "USD"


class AiModelsRequest(BaseModel):
    """The endpoint under test may be one being typed into the add form, so it is described
    by URL rather than by id. A blank key on a saved endpoint means "use the stored one"."""

    base_url: str
    api_key: str | None = None
    endpoint_id: str | None = None


class AiModelsResponse(BaseModel):
    models: list[str]


class ConfigurationStepBody(BaseModel):
    """One step of a configuration. endpoint_name is filled in on the way out and ignored
    on the way in."""

    endpoint_id: str | None = None
    endpoint_name: str | None = None
    model_name: str | None = None
    system_prompt: str | None = None
    instructions: str | None = None
    temperature: float
    max_tokens: int
    thinking: AiThinking = AiThinking.default


class ConfigurationWrite(BaseModel):
    name: str
    reading_method: ReadingMethod
    reading_layout: bool = False
    reading: ConfigurationStepBody
    filing_strategy: FilingStrategy
    filing: ConfigurationStepBody
    folder_system_prompt: str | None = None
    max_examples: int
    max_folders: int
    max_text_chars: int


class ConfigurationRead(ConfigurationWrite):
    id: str
    is_default: bool


class StepLimitRead(BaseModel):
    """One model step against its connection's window (SPEC 6.3d)."""

    configuration_id: str
    configuration_name: str
    is_default: bool
    step: Literal["reading", "filing"]
    endpoint_id: str
    model_name: str | None
    output_limit: int
    context_limit: int | None
    typical_prompt: int | None
    calls: int
    ran_out: int
    suggested: int | None


class OutputLimitWrite(BaseModel):
    step: Literal["reading", "filing"]
    max_tokens: int


class BuiltinPromptsRead(BaseModel):
    reading: str
    filing_one_call: str
    filing_fields: str
    filing_folder: str


class ConfigurationPreviewRead(BaseModel):
    """What one call of a configuration is sent, the document left as a placeholder."""

    step: str
    model_label: str | None
    system_prompt: str | None
    user_prompt: str | None
    note: str


class StatementImportRequest(BaseModel):
    """The Cash-Flow account a statement belongs to, and the numbers to remember for it."""

    account_id: str = Field(min_length=1, max_length=100)
    numbers: list[Annotated[str, Field(max_length=100)]] = Field(
        default_factory=list, max_length=20
    )


class ApproveRequest(BaseModel):
    """SPEC 5 deliberately omits the original suggestion: the backend already has the
    proposal and computes `was_overridden` itself, so the client cannot misreport it."""

    # Exactly one of these two (SPEC 5): fields the backend assembles, or a hand-written name.
    name_fields: NameFieldsBody | None = None
    final_name: str | None = None
    final_folder_path: str
    document_date: date | None = None
    # SPEC 6.4: learn the sender / the account with the approval. Only with name_fields.
    remember_sender: bool = False
    remember_account: bool = False
    # Link the filed document to this Cash-Flow transaction once it has moved.
    cashflow_transaction_id: str | None = Field(default=None, min_length=1, max_length=100)
    # That transaction's description as the panel showed it; only ranks the next suggestion.
    cashflow_description: str | None = Field(default=None, max_length=500)
    # Import the filed document into Cash-Flow as a statement of this account (SPEC 6.4e).
    statement_import: StatementImportRequest | None = None


class ArchiveKnowledgeRead(BaseModel):
    name_template: list[str]
    filing_rules: str | None


class ArchiveKnowledgeWrite(BaseModel):
    name_template: list[str]
    filing_rules: str | None = None


class KnownAccountRead(BaseModel):
    id: str
    value: str


class KnownSenderRead(BaseModel):
    id: str
    short_name: str
    aliases: list[str]
    accounts: list[KnownAccountRead]


class UsedNameFieldsRead(BaseModel):
    sender: str
    account: str | None
    title: str | None
    count: int


class KnownSenderWrite(BaseModel):
    short_name: str
    aliases: list[str] = []


class HistoryEntryRead(BaseModel):
    id: str
    document_id: str
    original_filename: str
    final_filename: str
    final_folder_path: str
    action: HistoryAction
    was_overridden: bool
    processed_at: datetime
    revertible: bool

    @field_serializer("processed_at")
    def _serialize_processed_at(self, value: datetime) -> str:
        return from_storage(value).isoformat()

    @classmethod
    def from_model(cls, entry: HistoryEntry) -> "HistoryEntryRead":
        return cls(
            id=entry.id,
            document_id=entry.document_id,
            original_filename=entry.original_filename,
            final_filename=entry.final_filename,
            final_folder_path=entry.final_folder_path,
            action=entry.action,
            was_overridden=entry.was_overridden,
            processed_at=entry.processed_at,
            revertible=entry.revertible,
        )


class CashflowLinkRead(BaseModel):
    """How linking to Cash-Flow went. A failed link never undoes the filing."""

    status: Literal["linked", "failed"]
    transaction_id: str
    message: str | None = None


class StatementImportRead(BaseModel):
    """How starting the import went. Cash-Flow reads the statement afterwards, on its own;
    a failure to start never undoes the filing."""

    status: Literal["started", "failed"]
    account_id: str
    import_id: str | None = None
    message: str | None = None


class StatementAccountsResponse(BaseModel):
    """What the import panel needs: the accounts to pick from, the document's own numbers as
    Cash-Flow would store them, and the one account they lead to."""

    accounts: list["CashflowAccountRead"]
    numbers: list[str]
    # None when no account fits, or several do: never a guess.
    account_id: str | None = None


class RoutedResponse(BaseModel):
    document: DocumentRead
    history_entry: HistoryEntryRead
    cashflow_link: CashflowLinkRead | None = None
    statement_import: StatementImportRead | None = None


class CashflowSettingsRead(BaseModel):
    """CLAUDE.md rule 5: the token never leaves the backend, only whether one is set."""

    base_url: str
    token_set: bool
    days_before: int
    days_after: int
    preselect: bool
    close_amounts: bool
    account_ids: list[str]


class CashflowSettingsWrite(BaseModel):
    base_url: str
    # Blank keeps the stored token.
    token: str | None = None
    days_before: int = 3
    days_after: int = 45
    preselect: bool = True
    close_amounts: bool = True
    account_ids: list[str] = Field(default_factory=list)


class CashflowConnectionWrite(BaseModel):
    """What Test connection sends: the typed URL, and a token or blank for the stored one."""

    base_url: str
    token: str | None = None


class CashflowTestRead(BaseModel):
    account_count: int


class CashflowAccountRead(BaseModel):
    id: str
    name: str
    currency_code: str | None = None


class CashflowAccountsResponse(BaseModel):
    accounts: list[CashflowAccountRead]


class CashflowSplitPartRead(BaseModel):
    description: str | None
    amount: str
    category_name: str | None


class CashflowTransactionRead(BaseModel):
    id: str
    occurred_on: date
    amount: str
    type: str
    description: str | None
    note: str | None
    account_name: str | None
    category_name: str | None
    currency_code: str | None
    attachment_count: int
    # Every part of a split transaction; empty for any other. The fields above name only the
    # part a document gets attached to, while the amount is the whole split's.
    split_parts: list[CashflowSplitPartRead] = Field(default_factory=list)


class CashflowTransactionsResponse(BaseModel):
    transactions: list[CashflowTransactionRead]


class CashflowCandidateRead(BaseModel):
    transaction: CashflowTransactionRead
    match: Literal["exact", "close"]
    # Days from the document date to the payment; negative when paid before it.
    days_from_document: int | None
    linked_before: bool


class CashflowCandidatesResponse(BaseModel):
    # False when no Cash-Flow is connected: the review screen then shows no panel at all.
    connected: bool
    window_from: date | None = None
    window_to: date | None = None
    candidates: list[CashflowCandidateRead] = Field(default_factory=list)
    # The single exact match Approve links unless the user picks otherwise.
    preselected_id: str | None = None


class CashflowLinkRequest(BaseModel):
    transaction_id: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class AgentTokenWrite(BaseModel):
    name: str = Field(max_length=200)
    access: AgentAccess
    # None: until it is revoked.
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class AgentTokenRead(BaseModel):
    id: str
    name: str
    access: AgentAccess
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None

    @field_serializer("created_at", "expires_at", "last_used_at")
    def _serialize_times(self, value: datetime | None) -> str | None:
        return from_storage(value).isoformat() if value else None


class AgentTokensRead(BaseModel):
    # Built from APP_BASE_URL, like the upload command an agent is given.
    mcp_url: str
    tokens: list[AgentTokenRead]


class AgentTokenCreated(AgentTokenRead):
    # The only time the token is returned; the database has just its hash.
    token: str


class AuditEventRead(BaseModel):
    id: str
    occurred_at: datetime
    actor_label: str
    action: str
    document_id: str | None
    summary: str
    details: dict[str, object]
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None

    @field_serializer("occurred_at")
    def _serialize_occurred_at(self, value: datetime) -> str:
        return from_storage(value).isoformat()

    @classmethod
    def from_model(cls, event: AuditEvent) -> "AuditEventRead":
        return cls(
            id=event.id,
            occurred_at=event.occurred_at,
            actor_label=event.actor_label,
            action=event.action,
            document_id=event.document_id,
            summary=event.summary,
            details=event.details or {},
            prompt_tokens=event.prompt_tokens,
            completion_tokens=event.completion_tokens,
            total_tokens=event.total_tokens,
        )


class AuditPage(BaseModel):
    items: list[AuditEventRead]
    next_cursor: str | None


class ModelUsageRead(BaseModel):
    task: str
    model_label: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    calls: int


class AuditUsageRead(BaseModel):
    """Tokens spent over the window, from analyses and comparisons."""

    days: int
    analyses: int
    comparisons: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    by_model: list[ModelUsageRead]


class AiUsageRowRead(BaseModel):
    """One day, connection, model and feature, summed. See services/ai_usage.py."""

    day: str
    endpoint_id: str | None
    connection: str
    connection_exists: bool
    model: str
    model_configured: bool
    feature: str
    requests: int
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    without_usage: int
    failed: int
    fallback: int
    duration_ms: int
    timed: int
    cost: float | None
    currency: str | None


class AiUsageRead(BaseModel):
    rows: list[AiUsageRowRead]
    analyses: int
    comparisons: int


class CostSpreadRead(BaseModel):
    count: int  # analyses (or filed documents) in the period
    priced: int  # of them, how many had a cost in the report's currency
    average: float | None
    minimum: float | None
    maximum: float | None


class DayCostRead(BaseModel):
    day: str
    first: float
    reanalysis: float
    failed: float
    other: float


class ConfigurationCostRead(BaseModel):
    configuration_id: str | None
    name: str
    is_default: bool
    analyses: int
    failed: int
    priced: int
    cost: float | None
    average: float | None
    tokens: int
    approvals: int
    approved_unchanged: int


class DocumentCostRead(BaseModel):
    document_id: str
    name: str
    open: bool
    attempts: int
    failed: int
    page_count: int | None
    cost: float


class OtherCurrencyRead(BaseModel):
    currency: str | None
    amount: float


class CostReportRead(BaseModel):
    """SPEC 8.11: what an analysis costs over a period, in the period's main currency."""

    currency: str | None
    priced: bool
    spent: float
    split: dict[str, float]
    days: list[DayCostRead]
    others: list[OtherCurrencyRead]
    analyses: CostSpreadRead
    filed_documents: int
    filed: CostSpreadRead
    configurations: list[ConfigurationCostRead]
    expensive: list[DocumentCostRead]


class AnalysisCostRead(BaseModel):
    run_id: str
    occurred_at: datetime
    document_id: str | None
    document_name: str
    document_open: bool
    kind: str
    configuration_name: str | None
    reading_cost: float | None
    filing_cost: float | None
    cost: float | None
    currency: str | None
    tokens: int

    @field_serializer("occurred_at")
    def _aware(self, value: datetime) -> str:
        return from_storage(value).isoformat()


class AnalysisCostPageRead(BaseModel):
    items: list[AnalysisCostRead]
    total: int


class RevertResponse(BaseModel):
    history_entry: HistoryEntryRead
    document: DocumentRead


class FolderNode(BaseModel):
    path: str
    name: str
    has_children: bool
    children: list["FolderNode"] | None
    file_count: int
    # Newest first, capped; the picker shows them for the highlighted folder.
    recent_files: list[str]


class CreateFolderRequest(BaseModel):
    parent_path: str
    name: str


class CreateFolderPathRequest(BaseModel):
    path: str


class SiblingFile(BaseModel):
    filename: str
    created_at: str | None
    size_bytes: int


class SimilarFile(SiblingFile):
    # Files named the same apart from dates and numbers, this one included.
    alike_count: int


class FolderContext(BaseModel):
    path: str
    exists: bool
    # What creating this folder would add, outermost first; empty when it exists.
    missing_folders: list[str]
    siblings: list[SiblingFile]
    similar: list[SimilarFile]
    total_file_count: int
    filename_collision: bool


# --- Lab (SPEC 6.4a) ---------------------------------------------------------------------


class LabFieldsRead(BaseModel):
    """Name fields as approved or proposed; any may be empty."""

    sender: str | None = None
    account: str | None = None
    title: str | None = None
    period: str | None = None
    number: str | None = None


class TestSetWrite(BaseModel):
    name: str


class TestSetRead(BaseModel):
    id: str
    name: str
    case_count: int
    created_at: datetime

    @field_serializer("created_at")
    def _serialize_created_at(self, value: datetime) -> str:
        return from_storage(value).isoformat()


class TestCaseRead(BaseModel):
    id: str
    source: str
    path: str
    original_filename: str
    expected_name: str
    expected_date: date | None
    expected_fields: LabFieldsRead | None
    expected_folder: str


class TestSetDetailRead(TestSetRead):
    cases: list[TestCaseRead]


class AddCasesRequest(BaseModel):
    """Exactly one of the two: Done documents, or an archive folder."""

    document_ids: list[str] | None = Field(default=None, max_length=500)
    folder_path: str | None = None


class AddedCasesResponse(BaseModel):
    added: int
    skipped: int


class StartRunRequest(BaseModel):
    test_set_id: str
    configuration_ids: list[str] = Field(max_length=20)


class LabConfigurationSummaryRead(BaseModel):
    configuration_id: str
    configuration_name: str
    documents: int
    finished: int
    failed: int
    accuracy: dict[str, float]
    fully_correct: float
    average_ms: float | None
    prompt_tokens: int
    completion_tokens: int
    cost: float | None
    currency: str | None


class LabRunRead(BaseModel):
    id: str
    test_set_id: str
    test_set_name: str
    status: str
    total: int
    finished: int
    waiting_reason: str | None
    stage: str | None
    remaining_seconds: float | None
    created_at: datetime
    finished_at: datetime | None
    summaries: list[LabConfigurationSummaryRead]

    @field_serializer("created_at")
    def _serialize_created_at(self, value: datetime) -> str:
        return from_storage(value).isoformat()

    @field_serializer("finished_at")
    def _serialize_finished_at(self, value: datetime | None) -> str | None:
        return from_storage(value).isoformat() if value else None


class LabResultRead(BaseModel):
    id: str
    test_case_id: str
    position: int
    configuration_id: str
    configuration_name: str
    original_filename: str
    expected_name: str
    expected_date: date | None
    expected_folder: str
    expected_fields: LabFieldsRead | None
    status: str
    error: str | None
    predicted_name: str | None
    predicted_date: date | None
    predicted_fields: LabFieldsRead | None
    predicted_folder: str | None
    reading_label: str | None
    duration_ms: int | None
    verdicts: dict[str, float]
    overrides: dict[str, float]


class LabRunDetailRead(LabRunRead):
    results: list[LabResultRead]


class VerdictRequest(BaseModel):
    field: str
    score: float | None
