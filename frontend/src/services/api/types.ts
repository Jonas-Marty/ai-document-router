// Mirrors backend/app/schemas.py and backend/app/models.py exactly. Keys stay snake_case —
// no case-transform layer (CLAUDE.md).

export type DocumentStatus = "pending" | "skipped" | "moved" | "trashed" | "failed" | "dismissed";
export type ProposalStatus = "pending" | "ready" | "failed";
/** `not_needed` covers both "already has a text layer" and "not a PDF": either way there is
 * nothing to add and nothing to wait for. */
export type OcrStatus = "not_needed" | "pending" | "ready" | "failed";
export type HistoryAction = "moved" | "trashed";

/** The name's parts besides the date (SPEC 7.1a). Optional ones are null, never "". */
export interface NameFields {
  sender: string;
  account: string | null;
  title: string;
  period: string | null;
  number: string | null;
}

/** What the document asks to be paid. Never part of the name: it only feeds the Cash-Flow
 * suggestions. */
export interface Payment {
  amount: string | null; // decimal string, "79.90"
  currency: string | null; // ISO code
  due_date: string | null; // "YYYY-MM-DD"
}

export interface AIProposal {
  suggested_name: string; // no extension; assembled from document_date + fields
  fields: NameFields | null; // null: a whole name from before fields existed
  // Null when the document shows no amount, and on proposals from before it was read.
  payment?: Payment | null;
  // Set when the document is a bank or card statement (SPEC 6.4e).
  statement?: { kind: "bank" | "card" } | null;
  target_folder_path: string;
  document_date: string | null; // "YYYY-MM-DD"
  confidence_score: number; // 0.0-1.0
  reasoning_text: string; // plain text, may contain newlines -- not markdown
  model_name: string;
  // Who answered. connection_name is null for proposals stored before it was recorded.
  connection_name: string | null;
  // What produced it (SPEC 6.3a); null on proposals from before configurations.
  configuration_name: string | null;
  reading_label: string | null; // "Text layer", "Tesseract", or the vision model's label
  // What was actually sent for this proposal (SPEC 8.3.5a). prompt_text is null for
  // proposals stored before this field existed.
  prompt_text: string | null;
  system_prompt: string;
}

export interface EmailAttachment {
  name: string;
  size_bytes: number; // 0 when unknown
}

/** An email document's content, for the preview. */
export interface EmailContent {
  subject: string;
  sender: string;
  to: string;
  cc: string;
  sent_at: string | null;
  // Untrusted markup: only ever shown through EmailPreview's sandboxed frame.
  html: string | null;
  text: string;
  attachments: EmailAttachment[];
}

export interface Document {
  id: string;
  analysis_stage: string | null; // what the analysis is doing right now, while it runs
  original_filename: string;
  extension: string; // ".pdf", lowercase, includes the dot
  mime_type: string;
  file_size_bytes: number;
  page_count: number | null;
  scanned_at: string; // ISO 8601 with UTC offset
  status: DocumentStatus;
  gone: boolean; // its file was deleted in Nextcloud
  skip_count: number;
  proposal_status: ProposalStatus;
  proposal: AIProposal | null;
  proposal_error: string | null;
  ocr_status: OcrStatus;
  ocr_error: string | null;
  analysis_usage: UsageSummary | null; // tokens the most recent analysis spent, success or not
  // Why a pending analysis is waiting, e.g. "Waiting for Tower to read"; null otherwise.
  waiting_reason: string | null;
  // The configuration picked for this document; null means it follows the default.
  configuration_name: string | null;
  reading: DocumentReading | null; // what the latest analysis filed from
  analysed_at: string | null; // when the latest analysis finished, successfully or not
  // How it was filed before it was put back for review; the form reopens on this rather
  // than on the proposal. null unless that filing is newer than the proposal (6.4).
  last_filed: LastFiled | null;
  // An earlier document with exactly these bytes; its proposal was reused if it had one.
  same_file_as: SameFile | null;
  // Its page in Nextcloud; null when the file is gone or the server isn't a Nextcloud.
  nextcloud_url: string | null;
}

export interface SameFile {
  id: string;
  original_filename: string;
  status: DocumentStatus; // where that one is now: filed, trashed, or still in the inbox
  path: string;
  discovered_at: string; // ISO 8601 with UTC offset
  gone: boolean; // its file was deleted in Nextcloud; `path` is where it last was
}

/** What the document in review may be a second scan of. `id` is null for a file in the target
 * folder that never was a document here; only its name was compared. */
export interface SimilarDocument {
  id: string | null;
  path: string;
  status: DocumentStatus | null;
  discovered_at: string | null; // ISO 8601 with UTC offset
  filed_at: string | null;
  gone: boolean;
}

export interface SimilarNamesQuery {
  folder_path: string;
  name: string; // without the extension
  sender: string;
}

export interface LastFiled {
  final_folder_path: string;
  final_name: string; // without the extension
  name_fields: NameFields | null; // null: it was filed under a hand-written name
}

export interface DocumentReading {
  label: string;
  text: string;
}

/** Every call one task made during one analysis, added up. */
export interface StageUsage {
  model_label: string; // "Endpoint · model" of the last call
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  calls: number;
  unreported_calls: number; // calls whose server sent no usage -- the totals are "at least"
  cost: number | null; // of the calls whose model had a price; null when none had one
  currency: string | null; // ISO code, "mixed" when costs in two currencies met; null before currencies were kept
}

/** A task that made no calls this time (unconfigured, or its reading was reused) is null. */
export interface UsageSummary {
  extraction: StageUsage | null;
  filing: StageUsage | null;
  total_tokens: number;
  cost: number | null;
  currency: string | null; // ISO code, "mixed" when costs in two currencies met; null before currencies were kept
}

export interface RetriedResponse {
  retried: number;
}

/** SPEC 6.4b. The Inbox's four groups. */
export type InboxGroup = "analyse" | "ready" | "done" | "trashed";
// "filed": when it was approved or trashed, newest first; Done and Trashed only.
export type InboxSort = "newest" | "document_date" | "sender" | "needs_check" | "filed";
export type CheckFlag =
  | "new_sender"
  | "new_account"
  | "near_match_account"
  | "missing_sender"
  | "missing_title"
  | "missing_date"
  | "unusual_folder"
  | "new_folder"
  | "name_taken";

export interface InboxCard {
  id: string;
  original_filename: string;
  name: string | null;
  folder: string | null;
  sender: string | null;
  document_date: string | null;
  scanned_at: string;
  configuration_name: string | null;
  proposal_status: ProposalStatus;
  later: boolean;
  flags: CheckFlag[];
  analysis_stage: string | null;
  waiting_reason: string | null;
  /** The poller will pick it up without anyone pressing Analyse. */
  queued: boolean;
  /** 1-based place among the queued documents that have not started; null otherwise. */
  queue_position: number | null;
  error: string | null;
  history_entry_id: string | null;
  revertible: boolean;
  /** Its file was deleted in Nextcloud; `folder` is where it last was. */
  gone: boolean;
  processed_at: string | null;
}

export interface InboxQuery {
  group: InboxGroup;
  q?: string;
  sender?: string;
  folder?: string;
  sort?: InboxSort;
  offset?: number;
  limit?: number;
}

export interface InboxPage {
  items: InboxCard[];
  total: number;
  counts: Record<InboxGroup, number>;
  senders: string[];
  folders: string[];
  analysing: number; // To analyse only: how many are being worked on right now
  auto_analyse: boolean;
  /** Open documents outside the current watch folder, by the folder they wait in (6.4c). */
  former_folders: FormerFolder[];
}

export interface FormerFolder {
  folder: string;
  count: number;
}

export interface AnalyseRequest {
  document_ids: string[];
  configuration_id?: string | null;
}

export interface AnalysisEstimate {
  documents: number;
  readings_needed: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  cost: number | null;
  currency: string | null; // ISO code, "mixed" when costs in two currencies met; null before currencies were kept
  connections: string[];
}

export interface BulkTrashResponse {
  trashed: number;
  failed: { id: string; message: string }[];
}

/** What a check of the watch folder turned up. */
export interface CheckResult {
  found: number;
  /** Waiting documents whose file was deleted in Nextcloud. */
  gone: number;
  /** Files possibly still being uploaded, taken in by a later check. */
  arriving: number;
}

/** What analysis is doing right now, for the header. */
export interface Activity {
  analysing: number;
  queued: number;
  waiting: number;
  waiting_reason: string | null;
  /** Ids of the connections a call is in flight on. */
  busy_connections: string[];
}

export interface EndpointStatus {
  id: string;
  name: string;
  reachable: boolean;
}

/** Exactly one of `name_fields` (assembled by the backend) or a hand-written `final_name`. */
export type ApproveRequest = {
  final_folder_path: string;
  document_date: string | null;
  // Link the filed document to this Cash-Flow transaction once it has moved.
  cashflow_transaction_id?: string | null;
  cashflow_description?: string | null;
  // Import the filed document into Cash-Flow as a statement of this account.
  statement_import?: StatementImportRequest;
} & (
  | {
      name_fields: NameFields;
      // SPEC 6.4: learn the sender / the account with the approval (6.3c).
      remember_sender?: boolean;
      remember_account?: boolean;
    }
  | { final_name: string }
);

export interface HistoryEntry {
  id: string;
  document_id: string;
  original_filename: string;
  final_filename: string;
  final_folder_path: string;
  action: HistoryAction;
  was_overridden: boolean;
  processed_at: string; // ISO 8601 with UTC offset
  revertible: boolean;
}

export interface RoutedResponse {
  document: Document;
  history_entry: HistoryEntry;
  // How linking to Cash-Flow went, when approve was asked to link. A failure never undoes
  // the filing.
  cashflow_link?: CashflowLinkResult | null;
  statement_import?: StatementImportResult | null;
}

export interface StatementImportRequest {
  account_id: string;
  numbers: string[]; // remembered for that account in Cash-Flow
}

/** Whether Cash-Flow started reading the statement; how that goes shows on its own page. */
export interface StatementImportResult {
  status: "started" | "failed";
  account_id: string;
  import_id: string | null;
  message: string | null;
}

export interface StatementAccounts {
  accounts: CashflowAccount[];
  numbers: string[]; // the document's own, as Cash-Flow would store them
  account_id: string | null; // only when exactly one account fits
}

export interface CashflowLinkResult {
  status: "linked" | "failed";
  transaction_id: string;
  message: string | null;
}

export const AGENT_ACCESS_LEVELS = ["read", "upload", "file"] as const;
/** What an agent token may do; each level includes the ones before it. */
export type AgentAccess = (typeof AGENT_ACCESS_LEVELS)[number];

export interface AgentToken {
  id: string;
  name: string;
  access: AgentAccess;
  created_at: string;
  expires_at: string | null; // null: until it is revoked
  last_used_at: string | null;
}

export interface AgentTokens {
  mcp_url: string;
  tokens: AgentToken[];
}

export interface AgentTokenWrite {
  name: string;
  access: AgentAccess;
  expires_in_days: number | null;
}

/** The answer to making one: the only time the token itself is sent. */
export interface CreatedAgentToken extends AgentToken {
  token: string;
}

/** The Cash-Flow connection. The token is write-only (CLAUDE.md rule 5). */
export interface CashflowSettings {
  base_url: string;
  token_set: boolean;
  days_before: number;
  days_after: number;
  preselect: boolean;
  close_amounts: boolean;
  account_ids: string[]; // empty: every account
}

export interface CashflowSettingsWrite {
  base_url: string;
  token?: string | null; // blank keeps the stored token
  days_before: number;
  days_after: number;
  preselect: boolean;
  close_amounts: boolean;
  account_ids: string[];
}

export interface CashflowConnectionWrite {
  base_url: string;
  token?: string | null;
}

export interface CashflowAccount {
  id: string;
  name: string;
  currency_code: string | null;
}

export interface CashflowTransaction {
  id: string;
  occurred_on: string; // "YYYY-MM-DD"
  amount: string; // decimal string, positive
  type: string; // "expense", "income", "transfer"
  description: string | null;
  note: string | null;
  account_name: string | null;
  category_name: string | null;
  currency_code: string | null;
  attachment_count: number;
  split_parts: CashflowSplitPart[]; // empty unless it is a split
}

export interface CashflowSplitPart {
  description: string | null;
  amount: string; // decimal string, positive
  category_name: string | null;
}

export interface CashflowCandidate {
  transaction: CashflowTransaction;
  match: "exact" | "close";
  days_from_document: number | null; // negative when paid before the document's date
  linked_before: boolean; // this sender's documents were linked to this payee before
}

export interface CashflowCandidates {
  connected: boolean; // false: no Cash-Flow connected, so no panel
  window_from: string | null;
  window_to: string | null;
  candidates: CashflowCandidate[];
  preselected_id: string | null;
}

export interface CashflowCandidatesQuery {
  amount: string;
  currency?: string;
  document_date?: string;
  due_date?: string;
  sender?: string;
}

export interface CashflowSearchQuery {
  from: string;
  to: string;
  q?: string;
  amount?: string;
}

export interface RevertResponse {
  history_entry: HistoryEntry;
  document: Document;
}

export interface FolderNode {
  path: string; // absolute; the node id
  name: string; // leaf segment
  has_children: boolean;
  children: FolderNode[] | null; // null = not loaded (lazy)
  file_count: number;
  recent_files: string[]; // newest first, capped by the backend
}

export interface CreateFolderRequest {
  parent_path: string;
  name: string;
}

export interface CreateFolderPathRequest {
  path: string;
}

export interface SiblingFile {
  filename: string; // with extension
  created_at: string | null;
  size_bytes: number;
}

export interface SimilarFile extends SiblingFile {
  alike_count: number; // files named the same apart from dates and numbers, this one included
}

export interface FolderContext {
  path: string;
  exists: boolean;
  missing_folders: string[]; // what creating it would add, outermost first; [] if it exists
  siblings: SiblingFile[]; // newest first, max 5
  similar: SimilarFile[]; // names like the queried filename, closest first, max 5
  total_file_count: number;
  filename_collision: boolean; // true if the queried filename already exists there
}

export interface Settings {
  allowed_root_folders: string[];
  trash_folder_path: string;
  watch_folder_path: string;
  filename_pattern: string | null;
  filename_pattern_hint: string | null;
  store_ocr_text: boolean; // file a searchable copy of a scan instead of the original
  proposal_batch_size: number; // documents read, then filed, per poll tick; 1-50
  auto_analyse: boolean;
  date_format: string; // how every date is shown and typed, e.g. "dd.MM.yyyy" (8.7) // off: only documents someone asked for are analysed (SPEC 6.2)
}

export type SettingsUpdate = Settings;

export interface AiEndpoint {
  id: string;
  name: string;
  base_url: string;
  api_key_set: boolean; // never the key itself
  timeout_seconds: number; // how long to wait for a reply before the call fails
  context_limit: number | null; // tokens the server holds per request; null = unknown (SPEC 6.3b)
  json_mode: AiJsonMode;
  model_prices: AiModelPrice[]; // a model without an entry shows no cost (SPEC 6.3b)
  currency: Currency; // what model_prices are in
  used_by: string[]; // names of the configurations using it; it can't be deleted while any do
}

/** What a connection's prices can be in (SPEC 6.3b); the backend refuses any other. */
export const CURRENCIES = ["CHF", "EUR", "USD", "GBP"] as const;
export type Currency = (typeof CURRENCIES)[number];

/** How filing asks the endpoint for JSON (SPEC 6.3). */
export type AiJsonMode = "auto" | "json_schema" | "json_object" | "none";

export interface AiEndpointWrite {
  name: string;
  base_url: string;
  api_key?: string; // omitted or empty = leave the stored key unchanged
  timeout_seconds?: number; // omitted = keep the stored value (120 for a new endpoint)
  context_limit: number | null;
  json_mode: AiJsonMode;
  model_prices: AiModelPrice[]; // replaces the stored list whole
  currency: Currency;
}

/** SPEC 6.3d. The parts a name is assembled from, in the order a template may give. */
export type TemplateField = "date" | "sender" | "account" | "title" | "period" | "number";

export interface ArchiveKnowledge {
  name_template: TemplateField[]; // date, sender and title are always in
  filing_rules: string | null;
}

/** Learned from approvals, never entered beforehand (SPEC 6.3d). */
export interface KnownSender {
  id: string;
  short_name: string;
  aliases: string[]; // how it is written in documents
  accounts: KnownAccount[];
}

export interface KnownAccount {
  id: string;
  value: string;
}

/** A sender, account and title used together before; `count` is 0 for one only remembered. */
export interface UsedNameFields {
  sender: string;
  account: string | null;
  title: string | null;
  count: number;
}

export interface KnownSenderWrite {
  short_name: string;
  aliases: string[];
}

/** What one model on a connection costs per million tokens, in the provider's currency. */
export interface AiModelPrice {
  model_name: string;
  price_input_per_million: number | null;
  price_output_per_million: number | null;
}

export type ReadingMethod = "text_layer" | "tesseract" | "vision";
export type FilingStrategy = "one_call" | "two_calls";
/** Sent as reasoning_effort; "default" sends nothing and leaves it to the model. */
export type AiThinking = "default" | "off" | "low" | "medium" | "high";

/** One step of a configuration. A null prompt means the built-in one; a reading that needs
 * no model has no connection or model. */
export interface ConfigurationStep {
  endpoint_id: string | null;
  endpoint_name: string | null; // filled in on the way out, ignored on the way in
  model_name: string | null;
  system_prompt: string | null;
  instructions: string | null;
  temperature: number; // 0-2
  max_tokens: number; // 256-2000000
  thinking: AiThinking;
}

export interface ConfigurationWrite {
  name: string;
  reading_method: ReadingMethod;
  reading_layout: boolean; // text_layer only: keep columns and table alignment
  reading: ConfigurationStep;
  filing_strategy: FilingStrategy;
  filing: ConfigurationStep;
  folder_system_prompt: string | null; // the second call's prompt, for two_calls
  max_examples: number; // 0-20
  max_folders: number; // 10-1000
  max_text_chars: number; // 1000-30000
}

/** A named way of reading and filing a document (SPEC 6.3a). Exactly one is the default. */
export interface Configuration extends ConfigurationWrite {
  id: string;
  is_default: boolean;
}

export type ConfigurationStepName = "reading" | "filing";

/** One model step against its connection's window (SPEC 6.3d). The context limit is the
 * whole request, prompt and reply; the output limit is the part the model may write. */
export interface StepLimit {
  configuration_id: string;
  configuration_name: string;
  is_default: boolean;
  step: ConfigurationStepName;
  endpoint_id: string;
  model_name: string | null;
  output_limit: number;
  context_limit: number | null;
  typical_prompt: number | null; // measured from recent calls; null before the first
  calls: number;
  ran_out: number; // replies in the last 7 days that used the whole output limit
  suggested: number | null;
}

/** What a configuration without its own system prompt is sent. */
export interface BuiltinPrompts {
  reading: string;
  filing_one_call: string;
  filing_fields: string;
  filing_folder: string;
}

/** What one call of a configuration is sent, the document left as a placeholder. */
export interface ConfigurationPreviewCall {
  step: string; // "Reading", "Filing", "Fields" or "Folder"
  model_label: string | null; // null when the step needs no model
  system_prompt: string | null;
  user_prompt: string | null;
  note: string;
}

/** Re-analyse, optionally with another configuration from now on. */
export interface RegenerateChoice {
  configuration_id: string;
}

/** One entry in the audit log (SPEC 6.7). `action` is dotted, e.g. "document.approved". */
export interface AuditEvent {
  id: string;
  occurred_at: string; // ISO 8601 with UTC offset
  actor_label: string; // the email, or "system" for the poller
  action: string;
  document_id: string | null;
  summary: string;
  details: Record<string, unknown>;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
}

export type AuditCategory = "documents" | "ai" | "settings" | "auth";

export interface AuditPage {
  items: AuditEvent[];
  next_cursor: string | null;
}

export interface ModelUsage {
  task: string;
  model_label: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  calls: number;
}

export interface AuditUsage {
  days: number;
  analyses: number;
  comparisons: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  by_model: ModelUsage[]; // largest first
}

export interface AuthConfig {
  oidc_enabled: boolean;
  oidc_provider_name: string;
  registration_open: boolean;
  has_users: boolean; // false = nobody has claimed this instance yet
}

export interface AuthUser {
  id: string;
  email: string;
  is_admin: boolean;
}

export interface Credentials {
  email: string;
  password: string;
}

export interface AiModelsRequest {
  base_url: string; // the URL in the form, which may not be saved yet
  api_key?: string; // omitted or empty = test with the saved endpoint's key
  endpoint_id?: string; // set once the endpoint is saved, so the stored key can be used
}

export interface AiModelsResponse {
  models: string[]; // ids from the endpoint's /models, sorted
}

// One day, connection, model and feature, summed (GET /ai/usage).
export type AiUsageFeature = "extraction" | "filing" | "comparison";

export interface AiUsageRow {
  day: string; // YYYY-MM-DD, UTC
  endpoint_id: string | null; // null for usage carried over from an endpoint since renamed or deleted
  connection: string;
  connection_exists: boolean;
  model: string;
  model_configured: boolean;
  feature: AiUsageFeature | string;
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  cached_tokens: number;
  without_usage: number; // replied, but sent no token counts
  failed: number; // got no reply
  fallback: number; // from before configurations: made by a later step of a chain
  duration_ms: number; // summed over `timed`
  timed: number;
  cost: number | null; // from the connection's prices; null when no call in the row had one
  currency: string | null; // ISO code, "mixed" when costs in two currencies met; null before currencies were kept
}

/** SPEC 8.11: how an analysis's cost is counted. "other" is the Lab, comparisons, and calls
 * recorded before the source of a call was kept. */
export type CostKind = "first" | "reanalysis" | "failed" | "other";

export interface CostSpread {
  count: number; // analyses (or filed documents) in the period
  priced: number; // of them, how many had a cost in the report's currency
  average: number | null;
  minimum: number | null;
  maximum: number | null;
}

export interface DayCost {
  day: string; // YYYY-MM-DD, UTC; only days with a cost
  first: number;
  reanalysis: number;
  failed: number;
  other: number;
}

export interface ConfigurationCost {
  configuration_id: string | null;
  name: string; // the current name, else the one stored with the calls
  is_default: boolean;
  analyses: number;
  failed: number;
  priced: number;
  cost: number | null;
  average: number | null; // per priced analysis
  tokens: number;
  approvals: number; // proposals from it filed in the period
  approved_unchanged: number;
}

export interface DocumentCost {
  document_id: string;
  name: string; // as filed, else as scanned
  open: boolean; // still waiting for review
  attempts: number;
  failed: number;
  page_count: number | null;
  cost: number;
}

/** Every amount is in `currency`, the one most of the period's priced calls were billed in;
 * `others` holds what was spent in any other, since currencies are never added. */
export interface CostReport {
  currency: string | null; // null also for costs from before currencies were kept
  priced: boolean; // any call in the period had a cost
  spent: number;
  split: Record<CostKind, number>;
  days: DayCost[];
  others: { currency: string | null; amount: number }[];
  analyses: CostSpread;
  filed_documents: number;
  filed: CostSpread; // per filed document, all its analyses included
  configurations: ConfigurationCost[];
  expensive: DocumentCost[];
}

export interface AnalysisCost {
  run_id: string;
  occurred_at: string;
  document_id: string | null;
  document_name: string;
  document_open: boolean;
  kind: Exclude<CostKind, "other">;
  configuration_name: string | null;
  reading_cost: number | null;
  filing_cost: number | null;
  cost: number | null;
  currency: string | null; // this analysis's own
  tokens: number;
}

export interface AnalysisCostPage {
  items: AnalysisCost[];
  total: number;
}

export interface AiUsageReport {
  rows: AiUsageRow[];
  analyses: number;
  comparisons: number;
}

export interface HealthResponse {
  status: string;
  webdav_configured: boolean; // false until this account has connected its Nextcloud
  webdav_reachable: boolean | null; // null when there is nothing to probe
  queue_depth: number;
}

// CLAUDE.md rule 5 applies to the app password as to API keys: it goes in, never comes back.
export interface NextcloudConnection {
  base_url: string;
  username: string;
  password_set: boolean;
}

export interface NextcloudWrite {
  base_url: string;
  username: string;
  password?: string; // omitted or empty = keep the stored one
}

// SPEC 5: non-2xx responses always take this shape.
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
  };
}

/** Name fields as approved or proposed in the Lab; a model may leave any of them out. */
export interface LabNameFields {
  sender: string | null;
  account: string | null;
  title: string | null;
  period: string | null;
  number: string | null;
}

export interface TestSet {
  id: string;
  name: string;
  case_count: number;
  created_at: string;
}

export interface TestCase {
  id: string;
  source: "done" | "archive";
  path: string;
  original_filename: string;
  expected_name: string;
  expected_date: string | null;
  expected_fields: LabNameFields | null;
  expected_folder: string;
}

export interface TestSetDetail extends TestSet {
  cases: TestCase[];
}

export type AddCasesRequest = { document_ids: string[] } | { folder_path: string };

export interface AddedCases {
  added: number;
  skipped: number;
}

export type LabField =
  | "date"
  | "sender"
  | "account"
  | "title"
  | "period"
  | "number"
  | "name"
  | "folder";

export type LabScores = Partial<Record<LabField, number>>;

export interface LabConfigurationSummary {
  configuration_id: string;
  configuration_name: string;
  documents: number;
  finished: number;
  failed: number;
  accuracy: LabScores;
  fully_correct: number;
  average_ms: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  cost: number | null;
  currency: string | null; // ISO code, "mixed" when costs in two currencies met; null before currencies were kept
}

export interface LabRun {
  id: string;
  test_set_id: string;
  test_set_name: string;
  status: "running" | "done" | "cancelled";
  total: number;
  finished: number;
  waiting_reason: string | null;
  stage: string | null;
  remaining_seconds: number | null;
  created_at: string;
  finished_at: string | null;
  summaries: LabConfigurationSummary[];
}

export interface LabResult {
  id: string;
  test_case_id: string;
  position: number;
  configuration_id: string;
  configuration_name: string;
  original_filename: string;
  expected_name: string;
  expected_date: string | null;
  expected_folder: string;
  expected_fields: LabNameFields | null;
  status: "pending" | "done" | "failed" | "cancelled";
  error: string | null;
  predicted_name: string | null;
  predicted_date: string | null;
  predicted_fields: LabNameFields | null;
  predicted_folder: string | null;
  reading_label: string | null;
  duration_ms: number | null;
  verdicts: LabScores;
  overrides: LabScores;
}

export interface LabRunDetail extends LabRun {
  results: LabResult[];
}

export interface StartRunRequest {
  test_set_id: string;
  configuration_ids: string[];
}
