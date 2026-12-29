import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef } from "react";
import { toast } from "sonner";
import { statementImportUrl } from "@/lib/cashflow";
import { apiClient } from "@/services/api/client";
import { ApiError } from "@/services/api/errors";
import type {
  CashflowCandidatesQuery,
  CashflowConnectionWrite,
  CashflowLinkResult,
  CashflowSearchQuery,
  CashflowSettingsWrite,
  StatementImportRequest,
  StatementImportResult,
} from "@/services/api/types";
import { queryKeys } from "./queryKeys";

export function useCashflowSettings() {
  return useQuery({
    queryKey: queryKeys.cashflowSettings,
    queryFn: () => apiClient.getCashflowSettings(),
  });
}

export function useUpdateCashflowSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CashflowSettingsWrite) => apiClient.updateCashflowSettings(body),
    onSuccess: (settings) => {
      queryClient.setQueryData(queryKeys.cashflowSettings, settings);
      // Another server, token or window means other suggestions.
      queryClient.invalidateQueries({ queryKey: queryKeys.cashflow });
    },
  });
}

export function useDisconnectCashflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => apiClient.disconnectCashflow(),
    onSuccess: (settings) => {
      queryClient.setQueryData(queryKeys.cashflowSettings, settings);
      queryClient.removeQueries({ queryKey: queryKeys.cashflow });
    },
  });
}

/** Signs in with what is typed, not what is saved: a mutation, like the Nextcloud test. */
export function useTestCashflow() {
  return useMutation({
    mutationFn: (body: CashflowConnectionWrite) => apiClient.testCashflow(body),
  });
}

export function useCashflowAccounts(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.cashflowAccounts,
    queryFn: () => apiClient.getCashflowAccounts(),
    enabled,
  });
}

/** The transactions a document most likely belongs to. Asked when the review opens, so a
 * payment booked after the scan still shows up; `null` params ask nothing. */
export function useCashflowCandidates(documentId: string, params: CashflowCandidatesQuery | null) {
  return useQuery({
    queryKey: queryKeys.cashflowCandidates(documentId, params ?? { amount: "" }),
    queryFn: () => apiClient.getCashflowCandidates(documentId, params as CashflowCandidatesQuery),
    enabled: params !== null,
    // Editing the amount keeps the last list in view instead of flashing empty.
    placeholderData: keepPreviousData,
    // Cash-Flow being down is not worth three tries while someone reviews.
    retry: false,
  });
}

export function useCashflowSearch(params: CashflowSearchQuery | null) {
  return useQuery({
    queryKey: queryKeys.cashflowSearch(params ?? { from: "", to: "" }),
    queryFn: () => apiClient.searchCashflowTransactions(params as CashflowSearchQuery),
    enabled: params !== null,
    placeholderData: keepPreviousData,
    retry: false,
  });
}

/** The accounts a statement can be imported into, and the one its numbers lead to. */
export function useStatementAccounts(
  documentId: string,
  analysedAt: string | null,
  enabled: boolean,
) {
  return useQuery({
    queryKey: queryKeys.statementAccounts(documentId, analysedAt),
    queryFn: () => apiClient.getStatementAccounts(documentId),
    enabled,
    // An approval may just have taught Cash-Flow this account's number.
    staleTime: 0,
    retry: false,
  });
}

/** Says how starting an import went: a way to open it, or Retry. Lives on the review page
 * for the same reason as useCashflowLinkRetry. */
export function useStatementImportNotice() {
  const baseUrl = useCashflowSettings().data?.base_url ?? "";
  const start = useMutation({
    mutationFn: (args: { documentId: string; body: StatementImportRequest }) =>
      apiClient.importStatement(args.documentId, args.body),
  });
  const current = useRef({ baseUrl, start });
  current.current = { baseUrl, start };

  return useCallback(
    (documentId: string, body: StatementImportRequest, result: StatementImportResult) => {
      const toastId = `statement-import-${documentId}`;
      const started = (importId: string) =>
        toast.success("Cash-Flow is reading the statement.", {
          id: toastId,
          duration: 10_000,
          action: {
            label: "Open",
            onClick: () =>
              window.open(
                statementImportUrl(current.current.baseUrl, importId),
                "_blank",
                "noopener",
              ),
          },
        });
      const failed = (message: string) =>
        toast.error(message, {
          id: toastId,
          duration: Number.POSITIVE_INFINITY,
          action: { label: "Retry import", onClick: retry },
        });
      const retry = () => {
        current.current.start
          .mutateAsync({ documentId, body })
          .then((again) => again.import_id && started(again.import_id))
          .catch((error: unknown) => {
            const reason = error instanceof ApiError ? error.message : "Couldn't start it.";
            failed(`Couldn't import into Cash-Flow: ${reason}`);
          });
      };
      if (result.status === "started" && result.import_id) started(result.import_id);
      else
        failed(`Filed, but couldn't import into Cash-Flow: ${result.message ?? "unknown error"}`);
    },
    [],
  );
}

export function useLinkToCashflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: {
      documentId: string;
      transactionId: string;
      description?: string | null;
    }) => apiClient.linkToCashflow(args.documentId, args.transactionId, args.description),
    onSuccess: () => {
      // The transaction now has one more document.
      queryClient.invalidateQueries({ queryKey: queryKeys.cashflow });
    },
  });
}

/** Retry for a link that failed after filing. Lives on the review page, like Undo: by the
 * time the notice shows, the queue has moved on to the next document. */
export function useCashflowLinkRetry() {
  const link = useLinkToCashflow();
  const linkRef = useRef(link);
  linkRef.current = link;

  return useCallback((documentId: string, failed: CashflowLinkResult, description: string) => {
    const toastId = `cashflow-link-${documentId}`;
    const retry = () => {
      linkRef.current
        .mutateAsync({ documentId, transactionId: failed.transaction_id, description })
        .then(() => toast.success("Linked in Cash-Flow.", { id: toastId }))
        .catch((error: unknown) => {
          const message = error instanceof ApiError ? error.message : "Couldn't link it.";
          toast.error(`Couldn't link to Cash-Flow: ${message}`, {
            id: toastId,
            duration: Number.POSITIVE_INFINITY,
            action: { label: "Retry link", onClick: retry },
          });
        });
    };
    toast.error(`Filed, but couldn't link to Cash-Flow: ${failed.message ?? "unknown error"}`, {
      id: toastId,
      duration: Number.POSITIVE_INFINITY,
      action: { label: "Retry link", onClick: retry },
    });
  }, []);
}
