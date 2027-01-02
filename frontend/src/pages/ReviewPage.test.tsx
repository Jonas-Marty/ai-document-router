import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api/errors";
import type {
  Configuration,
  Document,
  FolderContext,
  InboxCard,
  InboxPage,
  Settings,
  StatementAccounts,
  StatementImportResult,
} from "@/services/api/types";
import ReviewPage from "./ReviewPage";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    getInbox: vi.fn(),
    getDocument: vi.fn(),
    getThumbnailUrl: (id: string) => `/thumb/${id}`,
    getFolderContext: vi.fn(),
    getSettings: vi.fn(),
    getDocumentContentUrl: (id: string) => `/api/v1/documents/${id}/content`,
    approveDocument: vi.fn(),
    skipDocument: vi.fn(),
    trashDocument: vi.fn(),
    revertHistoryEntry: vi.fn(),
    regenerateDocument: vi.fn(),
    listConfigurations: vi.fn(),
    getFolderTree: vi.fn(),
    getSimilarDocuments: vi.fn(() => Promise.resolve([])),
    getSimilarNames: vi.fn(() => Promise.resolve([])),
    createFolderPath: vi.fn(),
    getCashflowSettings: vi.fn(),
    getStatementAccounts: vi.fn(),
    importStatement: vi.fn(),
  },
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), dismiss: vi.fn() } }));

import { toast } from "sonner";
import { apiClient } from "@/services/api/client";

function configuration(id: string, name: string, isDefault: boolean): Configuration {
  const step = {
    endpoint_id: null,
    endpoint_name: null,
    model_name: null,
    system_prompt: null,
    instructions: null,
    temperature: 0.1,
    max_tokens: 2048,
    thinking: "default" as const,
  };
  return {
    id,
    name,
    is_default: isDefault,
    reading_method: "text_layer",
    reading_layout: false,
    reading: step,
    filing_strategy: "one_call",
    filing: { ...step, endpoint_id: "ep1", endpoint_name: "Workshop PC", model_name: "qwen3" },
    folder_system_prompt: null,
    max_examples: 8,
    max_folders: 250,
    max_text_chars: 6000,
  };
}

function doc(id: string, suggestedName: string, overrides: Partial<Document> = {}): Document {
  return {
    id,
    original_filename: `scan_${id}.pdf`,
    extension: ".pdf",
    mime_type: "application/pdf",
    file_size_bytes: 1200,
    page_count: 1,
    scanned_at: "2026-05-18T10:00:00Z",
    status: "pending",
    gone: false,
    skip_count: 0,
    proposal_status: "ready",
    analysis_stage: null,
    proposal: {
      suggested_name: suggestedName,
      fields: null,
      target_folder_path: "/Documents/Finance",
      document_date: "2026-05-18",
      confidence_score: 0.9,
      reasoning_text: "Invoice header.",
      model_name: "test-model",
      connection_name: null,
      configuration_name: null,
      reading_label: null,
      prompt_text: null,
      system_prompt: "You file scanned documents.",
    },
    proposal_error: null,
    ocr_status: "not_needed",
    ocr_error: null,
    analysis_usage: null,
    waiting_reason: null,
    configuration_name: null,
    reading: null,
    analysed_at: null,
    last_filed: null,
    same_file_as: null,
    nextcloud_url: null,
    ...overrides,
  };
}

const SETTINGS: Settings = {
  allowed_root_folders: ["/Documents"],
  trash_folder_path: "/Trash",
  watch_folder_path: "/Scans/Inbox",
  filename_pattern: null,
  filename_pattern_hint: null,
  store_ocr_text: true,
  proposal_batch_size: 10,
  auto_analyse: true,
  date_format: "yyyy-MM-dd",
};

const FOLDER_CONTEXT: FolderContext = {
  path: "/Documents/Finance",
  exists: true,
  missing_folders: [],
  siblings: [],
  similar: [],
  total_file_count: 0,
  filename_collision: false,
};

function cardOf(document: Document): InboxCard {
  return {
    id: document.id,
    original_filename: document.original_filename,
    name: document.proposal ? `${document.proposal.suggested_name}.pdf` : null,
    folder: document.proposal?.target_folder_path ?? null,
    sender: null,
    document_date: null,
    scanned_at: document.scanned_at,
    configuration_name: null,
    proposal_status: document.proposal_status,
    later: document.status === "skipped",
    flags: [],
    analysis_stage: null,
    waiting_reason: null,
    queued: false,
    queue_position: null,
    error: null,
    history_entry_id: null,
    revertible: false,
    gone: false,
    processed_at: null,
  };
}

function pageOf(list: Document[]): InboxPage {
  return {
    items: list.map(cardOf),
    total: list.length,
    counts: { analyse: 0, ready: list.length, done: 0, trashed: 0 },
    senders: [],
    folders: [],
    analysing: 0,
    former_folders: [],
    auto_analyse: true,
  };
}

function Where() {
  return <output aria-label="Location">{useLocation().pathname}</output>;
}

/** `ready` is the list; `extra` are documents only reachable by URL (To analyse, filed). */
function renderReview(ready: Document[], { path = "/review", extra = [] as Document[] } = {}) {
  const byId = new Map([...ready, ...extra].map((d) => [d.id, d]));
  vi.mocked(apiClient.getInbox).mockResolvedValue(pageOf(ready));
  vi.mocked(apiClient.getDocument).mockImplementation(async (id) => {
    const found = byId.get(id);
    if (!found) throw new ApiError("not_found", "That document no longer exists.", 404);
    return found;
  });
  vi.mocked(apiClient.getSettings).mockResolvedValue(SETTINGS);
  vi.mocked(apiClient.getFolderContext).mockResolvedValue(FOLDER_CONTEXT);
  vi.mocked(apiClient.getFolderTree).mockResolvedValue([]);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/review/:id?" element={<ReviewPage />} />
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function location() {
  return screen.getByRole("status", { name: "Location" });
}

const SWISSCOM = doc("1", "2026.05.18 Swisscom Rechnung");
const SAC = doc("2", "2026.05.19 SAC Spendenbescheinigung");
const HELVETIA = doc("3", "2026.04.16 Helvetia Police");

function filed(document: Document): Document {
  return { ...document, status: "moved" };
}

function routed(document: Document) {
  return {
    document: filed(document),
    history_entry: {
      id: `h${document.id}`,
      document_id: document.id,
      original_filename: document.original_filename,
      final_filename: "x.pdf",
      final_folder_path: "/Documents/Finance",
      action: "moved" as const,
      was_overridden: false,
      processed_at: "2026-05-18T10:00:00Z",
      revertible: true,
    },
  };
}

describe("ReviewPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it("opens the first ready row and puts it in the URL", async () => {
    renderReview([SWISSCOM, SAC]);

    expect(await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung")).toBeInTheDocument();
    await waitFor(() => expect(location()).toHaveTextContent("/review/1"));
    expect(screen.getByRole("button", { name: /ready/i })).toHaveTextContent("2");
    expect(apiClient.getInbox).toHaveBeenCalledWith(expect.objectContaining({ group: "ready" }));
  });

  it("says there is nothing to review and leads back to the Inbox", async () => {
    renderReview([]);

    expect(await screen.findByText("Nothing to review.")).toBeInTheDocument();
    expect(screen.getByText("New scans appear in the Inbox automatically.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to the Inbox" })).toBeInTheDocument();
  });

  it("opens the row picked in the list, marks it current and closes the list", async () => {
    renderReview([SWISSCOM, SAC]);
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung");

    await user.click(screen.getByRole("button", { name: /ready/i }));
    const list = await screen.findByRole("list", { name: "Ready for review" });
    expect(within(list).getByRole("link", { name: /Swisscom/ })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await user.click(within(list).getByRole("link", { name: /SAC/ }));

    expect(
      await screen.findByDisplayValue("2026.05.19 SAC Spendenbescheinigung"),
    ).toBeInTheDocument();
    expect(location()).toHaveTextContent("/review/2");
    await waitFor(() =>
      expect(screen.queryByRole("list", { name: "Ready for review" })).not.toBeInTheDocument(),
    );
  });

  it("shares no id between the list's filters and the form, whose labels rely on them", async () => {
    renderReview([SWISSCOM, SAC]);
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung");
    await user.click(screen.getByRole("button", { name: /ready/i }));
    await screen.findByRole("list", { name: "Ready for review" });

    const ids = [...document.querySelectorAll("[id]")].map((element) => element.id);
    expect(ids.filter((id, index) => ids.indexOf(id) !== index)).toEqual([]);
  });

  it("moves to the row below after an approve", async () => {
    renderReview([SWISSCOM, SAC, HELVETIA], { path: "/review/2" });
    vi.mocked(apiClient.approveDocument).mockResolvedValue(routed(SAC));
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.19 SAC Spendenbescheinigung");

    await user.click(screen.getByRole("button", { name: /approve & move/i }));

    await waitFor(() => expect(location()).toHaveTextContent("/review/3"));
    expect(await screen.findByDisplayValue("2026.04.16 Helvetia Police")).toBeInTheDocument();
    expect(toast.success).toHaveBeenCalledWith(
      "Moved to /Documents/Finance",
      expect.objectContaining({ action: expect.objectContaining({ label: "Undo" }) }),
    );
  });

  it("waits with the folders to create until the suggestion list closes", async () => {
    renderReview([SWISSCOM]);
    vi.mocked(apiClient.getFolderTree).mockImplementation(async (path) =>
      path === "/Documents/Finance"
        ? [
            {
              path: "/Documents/Finance/Swisscom",
              name: "Swisscom",
              has_children: false,
              children: null,
              file_count: 3,
              recent_files: [],
            },
          ]
        : [],
    );
    vi.mocked(apiClient.getFolderContext).mockImplementation(async (path) =>
      path === "/Documents/Finance/S"
        ? { ...FOLDER_CONTEXT, path, exists: false, missing_folders: ["/Documents/Finance/S"] }
        : FOLDER_CONTEXT,
    );
    const user = userEvent.setup();
    const field = await screen.findByLabelText("Target folder");

    await user.clear(field);
    await user.type(field, "/Documents/Finance/S");

    expect(await screen.findByRole("listbox", { name: "Matching folders" })).toBeInTheDocument();
    await waitFor(() =>
      expect(apiClient.getFolderContext).toHaveBeenCalledWith(
        "/Documents/Finance/S",
        expect.anything(),
      ),
    );
    // Let the answer render, so the box's absence is the list holding it back.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/would need to be created/)).not.toBeInTheDocument();

    await user.keyboard("{Escape}");

    expect(await screen.findByText("1 folder would need to be created")).toBeInTheDocument();
  });

  it("holds Approve until a typed folder that doesn't exist is created", async () => {
    renderReview([SWISSCOM]);
    const missing = ["/Documents/Finance/Sunrise", "/Documents/Finance/Sunrise/2026"];
    vi.mocked(apiClient.getFolderContext).mockImplementation(async (path) =>
      path === "/Documents/Finance/Sunrise/2026"
        ? { ...FOLDER_CONTEXT, path, exists: false, missing_folders: missing }
        : FOLDER_CONTEXT,
    );
    const user = userEvent.setup();
    const field = await screen.findByLabelText("Target folder");

    await user.clear(field);
    await user.type(field, "\\Documents\\Finance\\Sunrise\\2026\\");

    expect(await screen.findByText("2 folders would need to be created")).toBeInTheDocument();
    const approve = screen.getByRole("button", { name: /approve & move/i });
    expect(approve).toBeDisabled();

    vi.mocked(apiClient.createFolderPath).mockResolvedValue({
      path: "/Documents/Finance/Sunrise/2026",
      name: "2026",
      has_children: false,
      children: null,
      file_count: 0,
      recent_files: [],
    });
    vi.mocked(apiClient.getFolderContext).mockImplementation(async (path) => ({
      ...FOLDER_CONTEXT,
      path,
    }));
    await user.click(screen.getByRole("button", { name: "Create 2 folders" }));

    expect(apiClient.createFolderPath).toHaveBeenCalledWith({
      path: "/Documents/Finance/Sunrise/2026",
    });
    await waitFor(() => expect(approve).toBeEnabled());
    expect(screen.queryByText(/would need to be created/)).not.toBeInTheDocument();
  });

  it("holds Approve on a new folder the AI suggests until it is created", async () => {
    renderReview([SWISSCOM]);
    vi.mocked(apiClient.getFolderContext).mockImplementation(async (path) => ({
      ...FOLDER_CONTEXT,
      path,
      exists: false,
      missing_folders: [path],
    }));

    expect(await screen.findByText("The AI suggests a new folder")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create 1 folder" })).toBeEnabled();
    expect(screen.getByRole("button", { name: /approve & move/i })).toBeDisabled();
    expect(apiClient.createFolderPath).not.toHaveBeenCalled();
  });

  it("keeps the similar names but holds Approve while a changed name is checked", async () => {
    renderReview([SWISSCOM]);
    const similar = [
      { filename: "2026.04.18 Swiscom.pdf", created_at: null, size_bytes: 1, alike_count: 1 },
    ];
    let answer: (context: FolderContext) => void = () => {};
    vi.mocked(apiClient.getFolderContext).mockImplementation((_path, filename) =>
      filename === "taken.pdf"
        ? new Promise((resolve) => {
            answer = resolve;
          })
        : Promise.resolve({ ...FOLDER_CONTEXT, similar }),
    );
    const user = userEvent.setup();
    const field = await screen.findByLabelText("File name");
    const approve = screen.getByRole("button", { name: /approve & move/i });
    await waitFor(() => expect(approve).toBeEnabled());

    await user.clear(field);
    await user.type(field, "taken");
    await waitFor(() =>
      expect(apiClient.getFolderContext).toHaveBeenCalledWith("/Documents/Finance", "taken.pdf"),
    );

    expect(approve).toBeDisabled();
    expect(screen.getByText("2026.04.18 Swiscom.pdf")).toBeInTheDocument();

    answer({ ...FOLDER_CONTEXT, similar, filename_collision: true });
    expect(await screen.findByText(/already exists in this folder/)).toBeInTheDocument();
    expect(approve).toBeDisabled();
  });

  it("names the allowed folders when a typed folder is outside them", async () => {
    renderReview([SWISSCOM]);
    vi.mocked(apiClient.getFolderContext).mockImplementation(async (path) => {
      if (path === "/Photos/2026") {
        throw new ApiError("outside_allowed_roots", "'/Photos/2026' is outside.", 403);
      }
      return FOLDER_CONTEXT;
    });
    const user = userEvent.setup();
    const field = await screen.findByLabelText("Target folder");

    await user.clear(field);
    await user.type(field, "/Photos/2026");

    expect(
      await screen.findByText(
        "This folder is outside the folders you allowed in Settings: /Documents.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /approve & move/i })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /create/i })).not.toBeInTheDocument();
  });

  it("keeps a server problem with the folder visible, with Try again", async () => {
    renderReview([SWISSCOM]);
    vi.mocked(apiClient.getFolderContext).mockImplementation(async (path) => {
      if (path === "/Documents/Locked") {
        throw new ApiError("webdav_conflict", "That folder is locked on the server.", 409);
      }
      return FOLDER_CONTEXT;
    });
    const user = userEvent.setup();
    const field = await screen.findByLabelText("Target folder");

    await user.clear(field);
    await user.type(field, "/Documents/Locked");

    expect(await screen.findByText("That folder is locked on the server.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("puts a filed document back and reopens it on how it was filed when Undo is pressed", async () => {
    renderReview([SWISSCOM, SAC, HELVETIA], { path: "/review/2" });
    vi.mocked(apiClient.approveDocument).mockResolvedValue(routed(SAC));
    const reopened: Document = {
      ...SAC,
      last_filed: {
        final_folder_path: "/Documents/Spenden",
        final_name: "2026.05.19 SAC Spende",
        name_fields: null,
      },
    };
    vi.mocked(apiClient.revertHistoryEntry).mockResolvedValue({
      document: reopened,
      history_entry: { ...routed(SAC).history_entry, revertible: false },
    });
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.19 SAC Spendenbescheinigung");
    await user.click(screen.getByRole("button", { name: /approve & move/i }));
    await waitFor(() => expect(location()).toHaveTextContent("/review/3"));

    const options = vi.mocked(toast.success).mock.calls[0]?.[1] as unknown as {
      action: { onClick: () => void };
    };
    options.action.onClick();

    await waitFor(() => expect(location()).toHaveTextContent("/review/2"));
    expect(apiClient.revertHistoryEntry).toHaveBeenCalledWith("h2");
    expect(await screen.findByDisplayValue("2026.05.19 SAC Spende")).toBeInTheDocument();
    expect(screen.getByLabelText("Target folder")).toHaveValue("/Documents/Spenden");
  });

  it("undoes the last approve with Ctrl+Z outside a text field", async () => {
    renderReview([SWISSCOM, SAC, HELVETIA], { path: "/review/2" });
    vi.mocked(apiClient.approveDocument).mockResolvedValue(routed(SAC));
    vi.mocked(apiClient.revertHistoryEntry).mockResolvedValue({
      document: SAC,
      history_entry: { ...routed(SAC).history_entry, revertible: false },
    });
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.19 SAC Spendenbescheinigung");
    await user.click(screen.getByRole("button", { name: /approve & move/i }));
    await waitFor(() => expect(location()).toHaveTextContent("/review/3"));

    (document.activeElement as HTMLElement | null)?.blur();
    await user.keyboard("{Control>}z{/Control}");

    await waitFor(() => expect(apiClient.revertHistoryEntry).toHaveBeenCalledWith("h2"));
    await waitFor(() => expect(location()).toHaveTextContent("/review/2"));
  });

  it("stays on the document with the edits kept when an approve fails", async () => {
    renderReview([SWISSCOM, SAC]);
    vi.mocked(apiClient.approveDocument).mockRejectedValue(
      new ApiError("collision", "A file with that name already exists.", 409),
    );
    const user = userEvent.setup();
    const name = await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung");
    await waitFor(() => expect(location()).toHaveTextContent("/review/1"));

    await user.clear(name);
    await user.type(name, "2026.05.18 Swisscom Mobile");
    await user.click(screen.getByRole("button", { name: /approve & move/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A file with that name already exists.",
    );
    expect(location()).toHaveTextContent("/review/1");
    expect(screen.getByDisplayValue("2026.05.18 Swisscom Mobile")).toBeInTheDocument();
  });

  it("puts the last row off and moves to the one above it", async () => {
    renderReview([SWISSCOM, SAC], { path: "/review/2" });
    vi.mocked(apiClient.skipDocument).mockResolvedValue({ ...SAC, status: "skipped" });
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.19 SAC Spendenbescheinigung");

    await user.click(screen.getByRole("button", { name: "Later" }));

    await waitFor(() => expect(apiClient.skipDocument).toHaveBeenCalledWith("2"));
    await waitFor(() => expect(location()).toHaveTextContent("/review/1"));
  });

  it("trashes after confirming and moves on", async () => {
    renderReview([SWISSCOM, SAC]);
    vi.mocked(apiClient.trashDocument).mockResolvedValue(routed(SWISSCOM));
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung");

    await user.click(screen.getByRole("button", { name: "Move to trash" }));
    await user.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Move to trash" }),
    );

    await waitFor(() => expect(location()).toHaveTextContent("/review/2"));
  });

  it("says when the file was deleted in Nextcloud meanwhile", async () => {
    renderReview([SWISSCOM], {
      path: "/review/9",
      extra: [{ ...doc("9", "Old"), status: "dismissed", gone: true }],
    });

    expect(await screen.findByText("This file is no longer in Nextcloud.")).toBeInTheDocument();
    expect(screen.getByText(/Restore the file and it comes back/)).toBeInTheDocument();
  });

  it("says when the document in the URL was filed meanwhile, and offers the list", async () => {
    renderReview([SWISSCOM], { path: "/review/9", extra: [filed(doc("9", "Old"))] });
    const user = userEvent.setup();

    expect(
      await screen.findByText("This document has already been filed or trashed."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Review the next one" }));

    expect(await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung")).toBeInTheDocument();
  });

  it("re-analyses with the document's own configuration and stays to show the result", async () => {
    renderReview([SWISSCOM, SAC]);
    vi.mocked(apiClient.regenerateDocument).mockResolvedValue({
      ...SWISSCOM,
      proposal_status: "pending",
      proposal: null,
    });
    const user = userEvent.setup();
    await screen.findByDisplayValue("2026.05.18 Swisscom Rechnung");

    const producedBy = screen.getByRole("region", { name: "Produced by" });
    expect(producedBy).toHaveTextContent("test-model");
    await user.click(within(producedBy).getByRole("button", { name: "Re-analyse" }));

    await waitFor(() => expect(apiClient.regenerateDocument).toHaveBeenCalledWith("1", undefined));
    // The person asked for this one again and waits for it here; nothing to approve meanwhile.
    expect(await screen.findByText("Waiting for the AI proposal…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /approve/i })).not.toBeInTheDocument();
    expect(location()).toHaveTextContent("/review/1");
  });

  it("stays on a failed document opened from To analyse when it is tried again", async () => {
    const broken = doc("7", "", {
      proposal_status: "failed",
      proposal: null,
      proposal_error: "No text layer found.",
    });
    renderReview([SWISSCOM], { path: "/review/7", extra: [broken] });
    vi.mocked(apiClient.regenerateDocument).mockResolvedValue({
      ...broken,
      proposal_status: "pending",
      proposal_error: null,
    });
    const user = userEvent.setup();

    expect(await screen.findByText("No text layer found.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(apiClient.regenerateDocument).toHaveBeenCalledWith("7", undefined));
    expect(location()).toHaveTextContent("/review/7");
  });

  it("says which step the analysis is on while the proposal is being made", async () => {
    // Opened from To analyse: outside the list, followed by its URL.
    renderReview([SWISSCOM], {
      path: "/review/5",
      extra: [
        doc("5", "scan.pdf", {
          proposal_status: "pending",
          proposal: null,
          analysis_stage: "Reading the document with Jonas-PC · chandra-ocr-2…",
        }),
      ],
    });

    expect(
      await screen.findByText("Reading the document with Jonas-PC · chandra-ocr-2…"),
    ).toBeInTheDocument();
  });

  it("re-analyses with the configuration picked in the dialog", async () => {
    // After a configuration changed in the Lab, a ready proposal is stale.
    renderReview([SWISSCOM]);
    vi.mocked(apiClient.listConfigurations).mockResolvedValue([
      configuration("c1", "Daily", true),
      configuration("c2", "Careful", false),
    ]);
    vi.mocked(apiClient.regenerateDocument).mockResolvedValue(
      doc("1", "2026.05.18 Swisscom Rechnung", { proposal_status: "pending", proposal: null }),
    );
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /re-analyse with/i }));
    const dialog = await screen.findByRole("dialog");

    // Starts on the default, which this document follows, so confirming alone repeats it.
    await waitFor(() =>
      expect(within(dialog).getByRole("combobox", { name: /configuration/i })).toHaveTextContent(
        "Daily (default)",
      ),
    );
    await user.click(within(dialog).getByRole("combobox", { name: /configuration/i }));
    await user.click(await screen.findByRole("option", { name: "Careful" }));
    await user.click(within(dialog).getByRole("button", { name: /run analysis/i }));

    await waitFor(() =>
      expect(apiClient.regenerateDocument).toHaveBeenCalledWith("1", { configuration_id: "c2" }),
    );
  });

  it("starts the dialog on the configuration picked for the document earlier", async () => {
    renderReview([doc("1", "2026.05.18 Swisscom Rechnung", { configuration_name: "Careful" })]);
    vi.mocked(apiClient.listConfigurations).mockResolvedValue([
      configuration("c1", "Daily", true),
      configuration("c2", "Careful", false),
    ]);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /re-analyse with/i }));
    const dialog = await screen.findByRole("dialog");

    await waitFor(() =>
      expect(within(dialog).getByRole("combobox", { name: /configuration/i })).toHaveTextContent(
        "Careful",
      ),
    );
  });

  it("says why a document is waiting rather than showing it as in progress", async () => {
    renderReview([], {
      path: "/review/1",
      extra: [
        doc("1", "unused", {
          proposal_status: "pending",
          proposal: null,
          waiting_reason: "Waiting for Tower to read",
        }),
      ],
    });

    expect(await screen.findAllByText("Waiting for Tower to read")).not.toHaveLength(0);
  });
});

describe("importing a statement into Cash-Flow", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  const STATEMENT = doc("9", "2026.10.31 ZKB Kontoauszug", {});
  if (STATEMENT.proposal) STATEMENT.proposal.statement = { kind: "bank" };
  const ACCOUNTS: StatementAccounts = {
    accounts: [
      { id: "acc-1", name: "ZKB Privatkonto", currency_code: "CHF" },
      { id: "acc-2", name: "Viseca", currency_code: "CHF" },
    ],
    numbers: ["CH93 0076 2011 6238 5295 7", "1234 56XX XXXX 1234"],
    account_id: "acc-1",
  };

  function renderConnected(document: Document, answer: StatementAccounts | ApiError = ACCOUNTS) {
    vi.mocked(apiClient.getCashflowSettings).mockResolvedValue({
      base_url: "https://cash.example.com",
      token_set: true,
      days_before: 3,
      days_after: 45,
      preselect: true,
      close_amounts: true,
      account_ids: [],
    });
    if (answer instanceof ApiError) {
      vi.mocked(apiClient.getStatementAccounts).mockRejectedValue(answer);
    } else {
      vi.mocked(apiClient.getStatementAccounts).mockResolvedValue(answer);
    }
    renderReview([document, SAC]);
  }

  const importSwitch = () =>
    screen.findByRole("checkbox", { name: "Import statement into Cash-Flow" });

  function approvedWith(result: StatementImportResult) {
    vi.mocked(apiClient.approveDocument).mockResolvedValue({
      ...routed(STATEMENT),
      statement_import: result,
    });
  }

  it("is on for a statement, with the account that fits, and leaves out a removed number", async () => {
    renderConnected(STATEMENT);
    approvedWith({ status: "started", account_id: "acc-1", import_id: "imp-1", message: null });
    const user = userEvent.setup();
    expect(await importSwitch()).toBeChecked();
    expect(await screen.findByRole("combobox", { name: "Account" })).toHaveTextContent(
      "ZKB Privatkonto · CHF",
    );

    await user.click(screen.getByRole("button", { name: "Don't remember 1234 56XX XXXX 1234" }));
    await user.click(screen.getByRole("button", { name: "Approve, move & import" }));

    await waitFor(() => expect(location()).toHaveTextContent("/review/2"));
    expect(apiClient.approveDocument).toHaveBeenCalledWith(
      "9",
      expect.objectContaining({
        statement_import: { account_id: "acc-1", numbers: ["CH93 0076 2011 6238 5295 7"] },
      }),
    );
    expect(toast.success).toHaveBeenCalledWith(
      "Cash-Flow is reading the statement.",
      expect.anything(),
    );
  });

  it("holds Approve back until an account is chosen or the import is off", async () => {
    renderConnected(STATEMENT, { ...ACCOUNTS, account_id: null });
    vi.mocked(apiClient.approveDocument).mockResolvedValue(routed(STATEMENT));
    const user = userEvent.setup();
    expect(
      await screen.findByText("Choose a Cash-Flow account, or turn the import off."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /approve/i })).toBeDisabled();

    await user.click(await importSwitch());
    await waitFor(() => expect(screen.getByRole("button", { name: /approve/i })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Approve & move" }));

    await waitFor(() => expect(apiClient.approveDocument).toHaveBeenCalled());
    expect(vi.mocked(apiClient.approveDocument).mock.calls[0]?.[1]).not.toHaveProperty(
      "statement_import",
    );
  });

  it("uses an account picked by hand", async () => {
    renderConnected(STATEMENT, { ...ACCOUNTS, account_id: null });
    approvedWith({ status: "started", account_id: "acc-2", import_id: "imp-1", message: null });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("combobox", { name: "Account" }));
    await user.click(await screen.findByRole("option", { name: "Viseca · CHF" }));
    await user.click(screen.getByRole("button", { name: "Approve, move & import" }));

    await waitFor(() =>
      expect(apiClient.approveDocument).toHaveBeenCalledWith(
        "9",
        expect.objectContaining({
          statement_import: { account_id: "acc-2", numbers: ACCOUNTS.numbers },
        }),
      ),
    );
  });

  it("says why Cash-Flow can't, and still files with the import off", async () => {
    renderConnected(STATEMENT, new ApiError("cashflow_error", "Update Cash-Flow.", 502));
    const user = userEvent.setup();
    expect(await screen.findByText("Update Cash-Flow.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /approve/i })).toBeDisabled();
    await user.click(await importSwitch());
    await waitFor(() => expect(screen.getByRole("button", { name: /approve/i })).toBeEnabled());
  });

  it("is off for any other document, and asks Cash-Flow nothing", async () => {
    renderConnected(SWISSCOM);
    expect(await importSwitch()).not.toBeChecked();
    await waitFor(() => expect(screen.getByRole("button", { name: /approve/i })).toBeEnabled());
    expect(apiClient.getStatementAccounts).not.toHaveBeenCalled();
  });

  it("never holds a statement back when Cash-Flow isn't connected", async () => {
    vi.mocked(apiClient.getCashflowSettings).mockRejectedValue(new ApiError("x", "down", 500));
    renderReview([STATEMENT]);
    await screen.findByDisplayValue("2026.10.31 ZKB Kontoauszug");
    await waitFor(() => expect(screen.getByRole("button", { name: /approve/i })).toBeEnabled());
  });

  it("offers a retry when the document was filed but the import did not start", async () => {
    renderConnected(STATEMENT);
    approvedWith({ status: "failed", account_id: "acc-1", import_id: null, message: "Down." });
    vi.mocked(apiClient.importStatement).mockResolvedValue({
      status: "started",
      account_id: "acc-1",
      import_id: "imp-1",
      message: null,
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Approve, move & import" }));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Filed, but couldn't import into Cash-Flow: Down.",
        expect.anything(),
      ),
    );
    await waitFor(() => expect(location()).toHaveTextContent("/review/2"));
    const options = vi.mocked(toast.error).mock.calls[0]?.[1] as unknown as {
      action: { onClick: () => void };
    };
    options.action.onClick();
    await waitFor(() =>
      expect(apiClient.importStatement).toHaveBeenCalledWith("9", {
        account_id: "acc-1",
        numbers: ACCOUNTS.numbers,
      }),
    );
  });
});
