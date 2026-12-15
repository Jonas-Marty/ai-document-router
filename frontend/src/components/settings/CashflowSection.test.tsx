import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api/errors";
import type { CashflowSettings } from "@/services/api/types";
import { CashflowSection } from "./CashflowSection";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    getCashflowSettings: vi.fn(),
    updateCashflowSettings: vi.fn(),
    disconnectCashflow: vi.fn(),
    testCashflow: vi.fn(),
    getCashflowAccounts: vi.fn(),
  },
}));

import { apiClient } from "@/services/api/client";

const connected: CashflowSettings = {
  base_url: "https://cash.example.com",
  token_set: true,
  days_before: 3,
  days_after: 45,
  preselect: true,
  close_amounts: true,
  account_ids: [],
};

function renderSection(settings: CashflowSettings) {
  vi.mocked(apiClient.getCashflowSettings).mockResolvedValue(settings);
  vi.mocked(apiClient.getCashflowAccounts).mockResolvedValue([
    { id: "a1", name: "ZKB Privatkonto", currency_code: "CHF" },
    { id: "a2", name: "Revolut", currency_code: "CHF" },
  ]);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CashflowSection onDirtyChange={() => {}} />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("CashflowSection", () => {
  it("never shows the token, and saves a blank one as 'keep the stored one'", async () => {
    vi.mocked(apiClient.updateCashflowSettings).mockResolvedValue({ ...connected, days_after: 30 });
    renderSection(connected);

    const token = await screen.findByLabelText("API token");
    expect(token).toHaveValue("");
    expect(token).toHaveAttribute("placeholder", "••••••••  (saved)");
    expect(screen.getByText("Connected")).toBeInTheDocument();

    const after = screen.getByLabelText("Days after");
    await userEvent.clear(after);
    await userEvent.type(after, "30");
    await userEvent.click(await screen.findByLabelText("Revolut"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(apiClient.updateCashflowSettings).toHaveBeenCalledWith({
      base_url: "https://cash.example.com",
      days_before: 3,
      days_after: 30,
      preselect: true,
      close_amounts: true,
      account_ids: ["a2"],
    });
  });

  it("asks for the token again before sending it to a different URL", async () => {
    renderSection(connected);
    const url = await screen.findByLabelText("Server URL");
    await userEvent.clear(url);
    await userEvent.type(url, "https://elsewhere.example.com");
    await userEvent.click(screen.getByRole("button", { name: "Test connection" }));
    expect(
      await screen.findByText("Enter the API token again for a different Cash-Flow URL."),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(apiClient.testCashflow).not.toHaveBeenCalled();
    expect(apiClient.updateCashflowSettings).not.toHaveBeenCalled();
  });

  it("asks for a token on the first connection", async () => {
    renderSection({ ...connected, base_url: "", token_set: false });
    await userEvent.type(await screen.findByLabelText("Server URL"), "https://cash.example.com");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Enter an API token.")).toBeInTheDocument();
    expect(apiClient.updateCashflowSettings).not.toHaveBeenCalled();
    expect(screen.getByText("Not connected")).toBeInTheDocument();
  });

  it("tests what is typed and says what it found, or why not", async () => {
    vi.mocked(apiClient.testCashflow).mockResolvedValueOnce({ account_count: 7 });
    renderSection(connected);
    await userEvent.click(await screen.findByRole("button", { name: "Test connection" }));
    expect(apiClient.testCashflow).toHaveBeenCalledWith({ base_url: "https://cash.example.com" });
    expect(await screen.findByText("Reached Cash-Flow · 7 accounts.")).toBeInTheDocument();

    vi.mocked(apiClient.testCashflow).mockRejectedValueOnce(
      new ApiError("cashflow_error", "Cash-Flow refused the API token.", 502),
    );
    await userEvent.type(screen.getByLabelText("API token"), "cfjm_new");
    await userEvent.click(screen.getByRole("button", { name: "Test connection" }));
    expect(apiClient.testCashflow).toHaveBeenLastCalledWith({
      base_url: "https://cash.example.com",
      token: "cfjm_new",
    });
    expect(await screen.findByText("Cash-Flow refused the API token.")).toBeInTheDocument();
  });
});
