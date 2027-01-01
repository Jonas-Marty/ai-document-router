import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { INBOX_PAGE_LIMIT } from "@/lib/constants";
import { apiClient } from "@/services/api/client";
import type { AnalyseRequest, InboxQuery } from "@/services/api/types";
import { queryKeys } from "./queryKeys";

const IDLE_INTERVAL_MS = 60_000;
// While something is being analysed, often enough to follow it from card to card.
const ANALYSING_INTERVAL_MS = 3_000;
// Catches analyses started elsewhere, such as Analyse again on the review screen.
const ACTIVITY_IDLE_INTERVAL_MS = 15_000;

export type InboxFilters = Omit<InboxQuery, "offset" | "limit">;

/** SPEC 8.6: one group's cards, `Load more` by offset. Every page carries the counts, so the
 * tabs always read from the newest page fetched. */
export function useInbox(filters: InboxFilters) {
  return useInfiniteQuery({
    queryKey: queryKeys.inboxPage(filters),
    queryFn: ({ pageParam }) =>
      apiClient.getInbox({ ...filters, offset: pageParam, limit: INBOX_PAGE_LIMIT }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0);
      return loaded < lastPage.total ? loaded : undefined;
    },
    // Typing in the search box must not blank the grid between keystrokes.
    placeholderData: keepPreviousData,
    refetchInterval: (query) => {
      const pages = query.state.data?.pages ?? [];
      const waiting = pages.some((page) => page.counts.analyse > 0);
      return waiting ? ANALYSING_INTERVAL_MS : IDLE_INTERVAL_MS;
    },
  });
}

/** Anything that moves a document between groups invalidates every Inbox page, the review
 * list among them: which page a card was on is not worth tracking. */
function useInvalidateDocuments() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: queryKeys.inbox });
}

export function useAnalyseDocuments() {
  const invalidate = useInvalidateDocuments();
  return useMutation({
    mutationFn: (body: AnalyseRequest) => apiClient.analyseDocuments(body),
    onSuccess: invalidate,
  });
}

export function useTrashDocuments() {
  const invalidate = useInvalidateDocuments();
  return useMutation({
    mutationFn: (ids: string[]) => apiClient.trashDocuments(ids),
    // Even a partly failed batch moved some files.
    onSettled: invalidate,
  });
}

/** SPEC 6.2: looks at the watch folder now instead of at the poller's next pass. */
export function useCheckWatchFolder() {
  const invalidate = useInvalidateDocuments();
  return useMutation({
    mutationFn: () => apiClient.checkWatchFolder(),
    onSuccess: invalidate,
  });
}

/** SPEC 6.4c: takes a former watch folder's documents out of the queue; files stay put. */
export function useDismissFormerFolder() {
  const invalidate = useInvalidateDocuments();
  return useMutation({
    mutationFn: (folder: string) => apiClient.dismissFormerFolder(folder),
    onSuccess: invalidate,
  });
}

/** SPEC 6.4b: puts a filed or trashed document back in the queue. The document's own cache
 * entry is replaced too, so opening it for review right away does not show it as filed. */
export function useRevertHistoryEntry() {
  const queryClient = useQueryClient();
  const invalidate = useInvalidateDocuments();
  return useMutation({
    mutationFn: (id: string) => apiClient.revertHistoryEntry(id),
    onSuccess: (response) => {
      queryClient.setQueryData(queryKeys.document(response.document.id), response.document);
      // A reverted filing no longer counts as a past use of its sender, account and title.
      queryClient.invalidateQueries({ queryKey: queryKeys.usedNameFields });
      return invalidate();
    },
  });
}

/** What "Analyse with…" would cost. A query, not a mutation: it changes nothing, and the
 * dialog wants it re-asked whenever the configuration select changes. */
export function useAnalysisEstimate(ids: string[], configurationId: string | undefined) {
  return useQuery({
    queryKey: ["inbox-estimate", configurationId ?? null, ids] as const,
    queryFn: () => apiClient.estimateAnalysis(ids, configurationId as string),
    enabled: configurationId !== undefined && ids.length > 0,
  });
}

/** What analysis is doing, for the header on every page. Polled more often than the
 * connection probes: the endpoint only reads the database, and a pill that lags a minute
 * behind pressing Analyse would answer "did it start?" with "no". */
export function useActivity() {
  return useQuery({
    queryKey: queryKeys.inboxActivity,
    queryFn: () => apiClient.getActivity(),
    refetchInterval: (query) => {
      const data = query.state.data;
      const active = data && data.analysing + data.queued + data.waiting > 0;
      return active ? ANALYSING_INTERVAL_MS : ACTIVITY_IDLE_INTERVAL_MS;
    },
  });
}

/** SPEC 8.6: connection reachability for the header, polled every minute. */
export function useEndpointStatuses() {
  return useQuery({
    queryKey: queryKeys.endpointStatuses,
    queryFn: () => apiClient.getEndpointStatuses(),
    refetchInterval: IDLE_INTERVAL_MS,
  });
}
