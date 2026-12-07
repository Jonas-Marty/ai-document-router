import { type InfiniteData, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Activity, InboxPage, InboxQuery, RoutedResponse } from "@/services/api/types";
import { queryKeys } from "./queryKeys";
import { useApproveDocument, useTrashDocument } from "./useDocument";

vi.mock("@/services/api/client", () => ({
  apiClient: { approveDocument: vi.fn(), trashDocument: vi.fn() },
}));

import { apiClient } from "@/services/api/client";

const READY: InboxQuery = { group: "ready" };
const response = { document: { id: "doc-1" }, history_entry: {} } as unknown as RoutedResponse;

function inboxPageWith(ids: string[]): InboxPage {
  return {
    items: ids.map((id) => ({ id })),
    total: ids.length,
  } as unknown as InboxPage;
}

// The header's activity pill caches its query under the Inbox prefix, so anything that
// patches "every Inbox page" also meets a cache entry that is not a page at all.
function seededClient(): QueryClient {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  queryClient.setQueryData<InfiniteData<InboxPage>>(queryKeys.inboxPage(READY), {
    pages: [inboxPageWith(["doc-1", "doc-2"])],
    pageParams: [0],
  });
  queryClient.setQueryData<Activity>(queryKeys.inboxActivity, {
    analysing: 0,
    queued: 0,
    waiting: 0,
    waiting_reason: null,
    busy_connections: [],
  });
  return queryClient;
}

function wrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

describe("filing a document with the activity pill cached", () => {
  afterEach(() => vi.clearAllMocks());

  it("reports a successful approve as a success and drops the row", async () => {
    vi.mocked(apiClient.approveDocument).mockResolvedValue(response);
    const queryClient = seededClient();
    const { result } = renderHook(() => useApproveDocument(), {
      wrapper: wrapper(queryClient),
    });

    act(() => result.current.mutate({ id: "doc-1", body: {} as never }));

    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const inbox = queryClient.getQueryData<InfiniteData<InboxPage>>(queryKeys.inboxPage(READY));
    expect(inbox?.pages[0]?.items.map((card) => card.id)).toEqual(["doc-2"]);
  });

  it("reports a successful trash as a success", async () => {
    vi.mocked(apiClient.trashDocument).mockResolvedValue(response);
    const { result } = renderHook(() => useTrashDocument(), {
      wrapper: wrapper(seededClient()),
    });

    act(() => result.current.mutate("doc-1"));

    await waitFor(() => expect(result.current.isSuccess).toBe(true));
  });
});
