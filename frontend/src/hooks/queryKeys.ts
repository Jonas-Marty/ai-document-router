import type {
  CashflowCandidatesQuery,
  CashflowSearchQuery,
  InboxQuery,
  SimilarNamesQuery,
} from "@/services/api/types";

/** Central query-key factory. One source of truth so invalidation calls can't drift out of
 * sync with the keys queries actually use. */
export const queryKeys = {
  health: ["health"] as const,
  document: (id: string) => ["document", id] as const,
  documentEmail: (id: string) => ["document", id, "email"] as const,
  similarDocuments: (id: string, readingAt: string | null) =>
    ["document", id, "similar", readingAt] as const,
  similarNames: (id: string, params: SimilarNamesQuery) =>
    ["document", id, "similar-names", params] as const,
  // The text of the file the viewer shows, read in the browser, keyed by the loaded file's
  // own fingerprint: the searchable copy that replaces a scan is another file under the same id.
  pdfText: (id: string, fingerprint: string) => ["document", id, "pdf-text", fingerprint] as const,
  folderTree: (path?: string) => ["folders", "tree", path ?? null] as const,
  folderBrowse: (path?: string) => ["folders", "browse", path ?? null] as const,
  folderContext: (path: string, filename?: string) =>
    ["folders", "context", path, filename ?? null] as const,
  folderFiles: (path: string) => ["folders", "files", path] as const,
  // Prefix of every Inbox page, for invalidating them all after anything moves a document.
  inbox: ["inbox"] as const,
  // Prefix of the paged Inbox lists alone. Patching cached pages must use this, not `inbox`:
  // the activity query below also lives under `inbox` and is not a page.
  inboxPages: ["inbox", "pages"] as const,
  inboxPage: (params: InboxQuery) => ["inbox", "pages", params] as const,
  // Under inbox, so pressing Analyse refetches it at once.
  inboxActivity: ["inbox", "activity"] as const,
  audit: (category?: string) => ["audit", "events", category ?? "all"] as const,
  auditUsage: ["audit", "usage"] as const,
  aiUsage: (start: string, end: string) => ["ai", "usage", start, end] as const,
  aiCosts: (start: string, end: string) => ["ai", "costs", start, end] as const,
  aiCostAnalyses: (start: string, end: string) => ["ai", "costs", start, end, "analyses"] as const,
  settings: ["settings"] as const,
  nextcloud: ["settings", "nextcloud"] as const,
  cashflowSettings: ["settings", "cashflow"] as const,
  agentTokens: ["settings", "agent-tokens"] as const,
  // Prefix of every Cash-Flow read, for refetching them all after the connection changes.
  cashflow: ["cashflow"] as const,
  cashflowAccounts: ["cashflow", "accounts"] as const,
  cashflowCandidates: (documentId: string, params: CashflowCandidatesQuery) =>
    ["cashflow", "candidates", documentId, params] as const,
  // With the analysis time: a fresh reading may find other numbers.
  statementAccounts: (documentId: string, analysedAt: string | null) =>
    ["cashflow", "statement", documentId, analysedAt] as const,
  cashflowSearch: (params: CashflowSearchQuery) => ["cashflow", "search", params] as const,
  aiEndpoints: ["ai", "endpoints"] as const,
  endpointStatuses: ["ai", "endpoints", "status"] as const,
  configurations: ["configurations"] as const,
  builtinPrompts: ["builtin-prompts"] as const,
  // Under configurations, so every configuration or connection write refetches it.
  replyLimits: ["configurations", "reply-limits"] as const,
  // Prefix of every configuration preview, for invalidating them all at once.
  configurationPreviews: ["configurations", "preview"] as const,
  configurationPreview: (id: string) => ["configurations", "preview", id] as const,
  // Prefix of every Lab query: a run's scores and a set's cases change together.
  lab: ["lab"] as const,
  labRuns: ["lab", "runs"] as const,
  labRun: (id: string) => ["lab", "runs", id] as const,
  testSets: ["lab", "test-sets"] as const,
  testSet: (id: string) => ["lab", "test-sets", id] as const,
  knowledge: ["knowledge"] as const,
  knownSenders: ["knowledge", "senders"] as const,
  usedNameFields: ["knowledge", "used-fields"] as const,
  authConfig: ["auth", "config"] as const,
  currentUser: ["auth", "me"] as const,
};
