import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentToken } from "@/services/api/types";
import { AgentSection } from "./AgentSection";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    getSettings: vi.fn(() => new Promise(() => {})),
    getAgentTokens: vi.fn(),
    createAgentToken: vi.fn(),
    revokeAgentToken: vi.fn(),
  },
}));

import { apiClient } from "@/services/api/client";

const MCP_URL = "https://docs.example.com/api/v1/mcp";
const existing: AgentToken = {
  id: "t1",
  name: "OpenCode",
  access: "upload",
  created_at: "2026-12-01T10:00:00+00:00",
  expires_at: "2099-12-01T10:00:00+00:00",
  last_used_at: null,
};

function renderSection(tokens: AgentToken[]) {
  vi.mocked(apiClient.getAgentTokens).mockResolvedValue({ mcp_url: MCP_URL, tokens });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onDirtyChange = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <AgentSection onDirtyChange={onDirtyChange} />
    </QueryClientProvider>,
  );
  return onDirtyChange;
}

afterEach(() => vi.clearAllMocks());

describe("AgentSection", () => {
  it("shows a new token once, with the command for OpenCode", async () => {
    vi.mocked(apiClient.createAgentToken).mockResolvedValue({
      ...existing,
      access: "file",
      token: "adr_secret",
    });
    const user = userEvent.setup();
    const onDirtyChange = renderSection([]);

    await user.click(await screen.findByRole("button", { name: "New token" }));
    expect(screen.getByRole("button", { name: "Create token" })).toBeDisabled();
    await user.type(screen.getByLabelText("Name"), "OpenCode");
    await user.click(screen.getByRole("button", { name: "Create token" }));

    expect(apiClient.createAgentToken).toHaveBeenCalledWith({
      name: "OpenCode",
      access: "file",
      expires_in_days: 365,
    });
    expect(
      await screen.findByText(
        `opencode mcp add document-router --url ${MCP_URL} --header "Authorization=Bearer adr_secret"`,
      ),
    ).toBeInTheDocument();
    // Leaving now would lose it.
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByText(/adr_secret/)).not.toBeInTheDocument();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  });

  it("revokes only after asking", async () => {
    vi.mocked(apiClient.revokeAgentToken).mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderSection([existing]);

    expect(await screen.findByText("Read and upload")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Revoke OpenCode" }));
    expect(apiClient.revokeAgentToken).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(apiClient.revokeAgentToken).toHaveBeenCalledWith("t1"));
  });

  it("marks an expired token", async () => {
    renderSection([{ ...existing, expires_at: "2020-01-01T00:00:00+00:00" }]);
    expect(await screen.findByText("Expired")).toBeInTheDocument();
  });
});
