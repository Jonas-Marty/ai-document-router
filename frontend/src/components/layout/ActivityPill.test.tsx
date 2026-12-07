import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { NavigationGuardProvider } from "@/hooks/useNavigationGuard";
import type { Activity } from "@/services/api/types";
import { ActivityPill } from "./ActivityPill";
import { ConnectionStatus } from "./ConnectionStatus";

vi.mock("@/services/api/client", () => ({
  apiClient: { getActivity: vi.fn(), getEndpointStatuses: vi.fn() },
}));

import { apiClient } from "@/services/api/client";

const IDLE: Activity = {
  analysing: 0,
  queued: 0,
  waiting: 0,
  waiting_reason: null,
  busy_connections: [],
};

function renderHeader() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <NavigationGuardProvider>
        <TooltipProvider>
          <MemoryRouter>
            <ActivityPill />
            <ConnectionStatus />
          </MemoryRouter>
        </TooltipProvider>
      </NavigationGuardProvider>
    </QueryClientProvider>,
  );
}

describe("header activity", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("shows running and queued counts and opens To analyse", async () => {
    vi.mocked(apiClient.getActivity).mockResolvedValue({ ...IDLE, analysing: 2, queued: 7 });
    vi.mocked(apiClient.getEndpointStatuses).mockResolvedValue([]);
    renderHeader();

    const pill = await screen.findByRole("link", { name: "Analysing 2 · 7 queued" });
    expect(pill).toHaveAttribute("href", "/?tab=analyse");
  });

  it("says what the queue waits for when nothing can run", async () => {
    vi.mocked(apiClient.getActivity).mockResolvedValue({
      ...IDLE,
      waiting: 9,
      waiting_reason: "Waiting for Tower to read",
    });
    vi.mocked(apiClient.getEndpointStatuses).mockResolvedValue([]);
    renderHeader();

    expect(
      await screen.findByRole("link", { name: "9 waiting. Waiting for Tower to read" }),
    ).toBeInTheDocument();
  });

  it("adds nothing to the header while idle", async () => {
    vi.mocked(apiClient.getActivity).mockResolvedValue(IDLE);
    vi.mocked(apiClient.getEndpointStatuses).mockResolvedValue([]);
    renderHeader();

    await vi.waitFor(() => expect(apiClient.getActivity).toHaveBeenCalled());
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("marks the connection a call is running on as working", async () => {
    vi.mocked(apiClient.getActivity).mockResolvedValue({
      ...IDLE,
      analysing: 1,
      busy_connections: ["ep2"],
    });
    vi.mocked(apiClient.getEndpointStatuses).mockResolvedValue([
      { id: "ep1", name: "OpenAI", reachable: true },
      { id: "ep2", name: "Tower", reachable: true },
    ]);
    renderHeader();

    expect(await screen.findByTitle("working")).toHaveTextContent("Tower");
    expect(screen.getByTitle("reachable")).toHaveTextContent("OpenAI");
    expect(
      screen.getByRole("button", { name: /OpenAI: reachable, Tower: working/ }),
    ).toBeInTheDocument();
  });
});
