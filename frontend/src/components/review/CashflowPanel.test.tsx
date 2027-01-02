import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { FormProvider, useForm } from "react-hook-form";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api/errors";
import type {
  CashflowCandidate,
  CashflowCandidates,
  CashflowTransaction,
} from "@/services/api/types";
import { CashflowPanel } from "./CashflowPanel";
import { documentWindow, period } from "./CashflowSearch";
import { formValuesFor, type ReviewFormValues } from "./reviewFormSchema";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    getSettings: vi.fn(),
    getCashflowSettings: vi.fn(),
    getCashflowCandidates: vi.fn(),
    searchCashflowTransactions: vi.fn(),
  },
}));

import { apiClient } from "@/services/api/client";

function transaction(overrides: Partial<CashflowTransaction> = {}): CashflowTransaction {
  return {
    id: "t1",
    occurred_on: "2026-11-12",
    amount: "79.90",
    type: "expense",
    description: "SWISSCOM (SCHWEIZ) AG",
    note: null,
    account_name: "ZKB Privatkonto",
    category_name: "Telefon",
    currency_code: "CHF",
    attachment_count: 0,
    split_parts: [],
    ...overrides,
  };
}

function candidate(overrides: Partial<CashflowTransaction> = {}): CashflowCandidate {
  return {
    transaction: transaction(overrides),
    match: "exact",
    days_from_document: 2,
    linked_before: false,
  };
}

function answer(overrides: Partial<CashflowCandidates> = {}): CashflowCandidates {
  return {
    connected: true,
    window_from: "2026-10-27",
    window_to: "2026-12-14",
    candidates: [candidate()],
    preselected_id: "t1",
    ...overrides,
  };
}

let latest: ReviewFormValues | null = null;

function Harness({ amount = "79.90", children }: { amount?: string; children?: ReactNode }) {
  const methods = useForm<ReviewFormValues>({
    defaultValues: {
      ...formValuesFor(null),
      documentDate: "2026-10-30",
      sender: "Swisscom",
      title: "Rechnung Oktober",
      period: "2026.10",
      number: "4711",
      amount,
      currency: "CHF",
    },
  });
  latest = methods.watch();
  return (
    <FormProvider {...methods}>
      <input aria-label="Amount" {...methods.register("amount")} />
      <CashflowPanel documentId="doc-1" />
      {children}
    </FormProvider>
  );
}

function renderPanel(amount?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(apiClient.getSettings).mockResolvedValue({
    allowed_root_folders: [],
    trash_folder_path: "",
    watch_folder_path: "",
    filename_pattern: null,
    filename_pattern_hint: null,
    store_ocr_text: true,
    proposal_batch_size: 10,
    auto_analyse: true,
    date_format: "dd.MM.yyyy",
  });
  vi.mocked(apiClient.getCashflowSettings).mockResolvedValue({
    base_url: "https://cash.example.com",
    token_set: true,
    days_before: 3,
    days_after: 45,
    preselect: true,
    close_amounts: true,
    account_ids: [],
  });
  return render(
    <QueryClientProvider client={client}>
      <Harness amount={amount} />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.clearAllMocks();
  latest = null;
});

describe("CashflowPanel", () => {
  it("asks with the form's amount, date and sender, and preselects a single exact match", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(answer());
    renderPanel();

    expect(await screen.findByText("SWISSCOM (SCHWEIZ) AG")).toBeInTheDocument();
    expect(apiClient.getCashflowCandidates).toHaveBeenCalledWith("doc-1", {
      amount: "79.90",
      currency: "CHF",
      document_date: "2026-10-30",
      sender: "Swisscom",
    });
    expect(screen.getByRole("radio", { name: /SWISSCOM/ })).toBeChecked();
    expect(screen.getByText("2 days later ·")).toBeInTheDocument();
    await waitFor(() => expect(latest?.cashflowTransactionId).toBe("t1"));
    expect(latest?.cashflowDescription).toBe("SWISSCOM (SCHWEIZ) AG");
  });

  it("leaves Don't link chosen when nothing is preselected, and links what is picked", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({
        candidates: [candidate(), candidate({ id: "t2", description: "Coop Pronto" })],
        preselected_id: null,
      }),
    );
    renderPanel();

    expect(await screen.findByText("2 payments of CHF 79.90")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Don't link" })).toBeChecked();
    expect(latest?.cashflowTransactionId).toBe("");

    await userEvent.click(screen.getByRole("radio", { name: /Coop Pronto/ }));
    expect(latest?.cashflowTransactionId).toBe("t2");

    await userEvent.click(screen.getByRole("radio", { name: "Don't link" }));
    expect(latest?.cashflowTransactionId).toBe("");
  });

  const split = {
    id: "s1",
    description: "Milk",
    split_parts: [
      { description: "Milk", amount: "9.90", category_name: "Groceries" },
      { description: null, amount: "70.00", category_name: "Household" },
    ],
  };

  it("names every part of a split with its amount", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({ candidates: [candidate(split)], preselected_id: null }),
    );
    renderPanel();
    expect(await screen.findByText("Milk (9.90), Household (70.00)")).toBeInTheDocument();
    expect(screen.getByText("−79.90")).toBeInTheDocument();
    expect(screen.getByText("12.11.2026 · ZKB Privatkonto · Split")).toBeInTheDocument();
  });

  it("names every part of a split in Search too", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({ candidates: [], preselected_id: null }),
    );
    vi.mocked(apiClient.searchCashflowTransactions).mockResolvedValue([transaction(split)]);
    renderPanel();
    await userEvent.click(await screen.findByRole("button", { name: "Search Cash-Flow" }));
    expect(await screen.findByText("Milk (9.90), Household (70.00)")).toBeInTheDocument();
  });

  it("opens a transaction in Cash-Flow without choosing it", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({
        candidates: [candidate(), candidate({ id: "t2", description: "Coop Pronto" })],
        preselected_id: null,
      }),
    );
    renderPanel();

    const link = await screen.findByRole("link", { name: "Open Coop Pronto in Cash-Flow" });
    expect(link).toHaveAttribute("href", "https://cash.example.com/edit/t2");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    await userEvent.click(link);
    expect(screen.getByRole("radio", { name: "Don't link" })).toBeChecked();
    expect(latest?.cashflowTransactionId).toBe("");
  });

  it("says when the bill has not been paid yet", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({ candidates: [], preselected_id: null }),
    );
    renderPanel();
    expect(
      await screen.findByText("No payment of CHF 79.90 since 27.10.2026 yet."),
    ).toBeInTheDocument();
  });

  it("offers a filled-in new transaction when none matches", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({ candidates: [], preselected_id: null }),
    );
    renderPanel();
    const link = await screen.findByRole("link", { name: "Create in Cash-Flow" });
    const url = new URL(link.getAttribute("href") ?? "");
    expect(url.origin + url.pathname).toBe("https://cash.example.com/add");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      type: "expense",
      amount: "79.90",
      description: "Swisscom Rechnung Oktober",
      note: "2026.10, 4711 #swisscom",
      occurred_on: "2026-10-30",
      return_to: window.location.origin,
      return_ref: "doc-1",
    });
  });

  it("chooses the transaction Cash-Flow reports as saved, even outside the suggestions", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({ candidates: [], preselected_id: null }),
    );
    vi.mocked(apiClient.searchCashflowTransactions).mockResolvedValue([
      transaction({ id: "t8" }),
      transaction({ id: "t9", description: "Swisscom Rechnung Oktober", amount: "81.00" }),
    ]);
    renderPanel();
    await screen.findByRole("link", { name: "Create in Cash-Flow" });
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "https://cash.example.com",
        data: {
          type: "cashflow:transaction-created",
          ref: "doc-1",
          transaction_id: "t9",
          occurred_on: "2026-06-01",
        },
      }),
    );

    expect(await screen.findByRole("radio", { name: /Swisscom Rechnung Oktober/ })).toBeChecked();
    expect(apiClient.searchCashflowTransactions).toHaveBeenCalledWith({
      from: "2026-06-01",
      to: "2026-06-01",
    });
    expect(screen.getByText("Just created")).toBeInTheDocument();
    expect(latest?.cashflowTransactionId).toBe("t9");
    expect(latest?.cashflowDescription).toBe("Swisscom Rechnung Oktober");
  });

  it("offers it beside close amounts, until one of them is chosen", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({
        candidates: [{ ...candidate({ amount: "80.15" }), match: "close" }],
        preselected_id: null,
      }),
    );
    renderPanel();
    expect(await screen.findByRole("link", { name: "Create in Cash-Flow" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: /SWISSCOM/ }));
    expect(screen.queryByRole("link", { name: "Create in Cash-Flow" })).not.toBeInTheDocument();
  });

  it("does not offer a new transaction when one matches exactly", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(answer({ preselected_id: null }));
    renderPanel();
    expect(await screen.findByText("SWISSCOM (SCHWEIZ) AG")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Create in Cash-Flow" })).not.toBeInTheDocument();
  });

  it("shows nothing without Cash-Flow connected", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue({
      connected: false,
      window_from: null,
      window_to: null,
      candidates: [],
      preselected_id: null,
    });
    renderPanel();
    await waitFor(() => expect(apiClient.getCashflowCandidates).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText("Link to Cash-Flow")).not.toBeInTheDocument());
  });

  it("links a transaction found through Search when there is no amount", async () => {
    vi.mocked(apiClient.searchCashflowTransactions).mockResolvedValue([transaction({ id: "t7" })]);
    renderPanel("");

    expect(await screen.findByText("No amount to find suggestions by.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Search Cash-Flow" }));
    await userEvent.click(await screen.findByRole("button", { name: /SWISSCOM/ }));

    // Around the document's date, as the suggestions would be: 3 days before to 45 after,
    // and the wider period's 90 days each way.
    expect(apiClient.searchCashflowTransactions).toHaveBeenCalledWith({
      from: "2026-07-29",
      to: "2027-03-14",
    });
    expect(screen.getByRole("radio", { name: /SWISSCOM/ })).toBeChecked();
    expect(latest?.cashflowTransactionId).toBe("t7");
    expect(latest?.cashflowDescription).toBe("SWISSCOM (SCHWEIZ) AG");
    expect(apiClient.getCashflowCandidates).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("radio", { name: "Don't link" }));
    expect(latest?.cashflowTransactionId).toBe("");
  });

  it("offers no amount filter in Search without an amount", async () => {
    vi.mocked(apiClient.searchCashflowTransactions).mockResolvedValue([]);
    renderPanel("");
    await userEvent.click(await screen.findByRole("button", { name: "Search Cash-Flow" }));
    expect(await screen.findByText("Nothing found in this period.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Any amount" })).not.toBeInTheDocument();
  });

  it("drops a chosen suggestion, but not one from Search, when the amount is cleared", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(answer());
    vi.mocked(apiClient.searchCashflowTransactions).mockResolvedValue([
      transaction({ id: "t7", description: "Coop Pronto" }),
    ]);
    renderPanel();
    await waitFor(() => expect(latest?.cashflowTransactionId).toBe("t1"));
    await userEvent.click(screen.getByRole("button", { name: "Search Cash-Flow" }));
    await userEvent.click(await screen.findByRole("button", { name: /Coop Pronto/ }));
    await userEvent.click(screen.getByRole("radio", { name: /SWISSCOM/ }));
    expect(latest?.cashflowTransactionId).toBe("t1");

    await userEvent.clear(screen.getByLabelText("Amount"));
    await waitFor(() => expect(latest?.cashflowTransactionId).toBe(""));
    expect(screen.queryByRole("radio", { name: /SWISSCOM/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: /Coop Pronto/ }));
    expect(latest?.cashflowTransactionId).toBe("t7");
  });

  it("shows why Cash-Flow could not be asked, with a way to try again", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockRejectedValue(
      new ApiError("cashflow_unreachable", "Can't reach Cash-Flow.", 503),
    );
    renderPanel();
    expect(await screen.findByText("Can't reach Cash-Flow.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("marks a close amount and a transaction that already has a document", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({
        candidates: [
          {
            ...candidate({ amount: "80.15", attachment_count: 1 }),
            match: "close",
            days_from_document: -2,
            linked_before: true,
          },
        ],
        preselected_id: null,
      }),
    );
    renderPanel();
    expect(await screen.findByText("2 days before ·")).toHaveClass("bg-orange-50");
    expect(screen.getByText("Close amount")).toHaveClass("bg-orange-50");
    expect(screen.getByText("Linked to Swisscom before")).toBeInTheDocument();
    expect(screen.getByText("Already has 1 document")).toBeInTheDocument();
    expect(screen.getByText("−80.15")).toBeInTheDocument();
  });

  it("marks a payment more than three days from the document in orange, the amount in green", async () => {
    vi.mocked(apiClient.getCashflowCandidates).mockResolvedValue(
      answer({
        candidates: [
          { ...candidate({ id: "near" }), days_from_document: 3 },
          { ...candidate({ id: "far" }), days_from_document: 23 },
        ],
        preselected_id: null,
      }),
    );
    renderPanel();
    expect(await screen.findByText("3 days later ·")).toHaveClass("bg-green-50");
    expect(screen.getByText("23 days later ·")).toHaveClass("bg-orange-50");
    for (const amount of screen.getAllByText("Exact amount")) {
      expect(amount).toHaveClass("bg-green-50");
    }
  });
});

describe("the period Search covers", () => {
  const settings = { days_before: 3, days_after: 45 };

  it("starts from the document date, or the due date without one", () => {
    expect(documentWindow("2026-10-30", "", settings)).toEqual(["2026-10-27", "2026-12-14"]);
    expect(documentWindow("", "2026-10-30", settings)).toEqual(["2026-10-27", "2026-12-14"]);
    expect(documentWindow("2026-10-30", "2026-12-31", settings)[1]).toBe("2026-12-31");
    expect(documentWindow("", "", settings)).toEqual([null, null]);
  });

  it("never asks for more than the 365 days the backend searches", () => {
    expect(period("2026-01-01", "2026-11-27", 90)).toEqual(["2025-12-15", "2026-12-14"]);
    expect(period("2026-01-01", "2027-06-01", 90)).toEqual(["2026-01-01", "2027-01-01"]);
  });
});
