import type { ReviewFormValues } from "@/components/review/reviewFormSchema";
import type { Document, StatementImportRequest } from "@/services/api/types";
import { useCashflowSettings, useStatementAccounts } from "./useCashflow";

/** What Approve will import into Cash-Flow (SPEC 6.4e), worked out from the form and what
 * Cash-Flow suggests rather than copied into the form when the suggestion arrives: a form
 * reset can then never lose it. Used by the panel and by the page's Approve. */
export function useStatementImport(
  document: Document,
  values: Pick<ReviewFormValues, "importStatement" | "statementAccountId" | "removedNumbers">,
) {
  const settings = useCashflowSettings();
  const connected = !!settings.data?.base_url && settings.data.token_set;
  const on = connected && values.importStatement;
  const query = useStatementAccounts(document.id, document.analysed_at, on);

  const accounts = query.data?.accounts ?? [];
  const chosen = values.statementAccountId ?? query.data?.account_id ?? null;
  const accountId = accounts.some((account) => account.id === chosen) ? chosen : null;
  const numbers = (query.data?.numbers ?? []).filter((n) => !values.removedNumbers.includes(n));
  const request: StatementImportRequest | null =
    on && accountId !== null ? { account_id: accountId, numbers } : null;

  return {
    query,
    accounts,
    accountId,
    numbers,
    request,
    /** Approve would do what the form says. Not yet while the settings load, or a detected
     * statement could be filed without the import nobody switched off. */
    ready: !values.importStatement || (settings.isPending ? false : !on || request !== null),
    needsAccount: on && !query.isPending && request === null,
  };
}
