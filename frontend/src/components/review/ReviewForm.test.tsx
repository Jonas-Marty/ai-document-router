import { zodResolver } from "@hookform/resolvers/zod";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { FormProvider, useForm } from "react-hook-form";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFolderContext } from "@/hooks/useFolders";
import type { HighlightField } from "@/lib/fieldMatch";
import type { Document, FolderContext, Settings } from "@/services/api/types";
import { ReviewForm } from "./ReviewForm";
import {
  formValuesFor,
  makeReviewFormSchema,
  type ReviewFormValues,
  reviewFormSchema,
} from "./reviewFormSchema";

vi.mock("@/services/api/client", () => ({
  apiClient: {
    getFolderContext: vi.fn(),
    getSettings: vi.fn(),
    getKnowledge: vi.fn(),
    listKnownSenders: vi.fn(),
    listUsedNameFields: vi.fn(),
    getFolderTree: vi.fn(),
    getSimilarDocuments: vi.fn(() => Promise.resolve([])),
    getSimilarNames: vi.fn(() => Promise.resolve([])),
    getDocumentContentUrl: (id: string) => `/documents/${id}/content`,
    getFileUrl: (path: string) => `/file?path=${path}`,
  },
}));

import { apiClient } from "@/services/api/client";

const baseDocument: Document = {
  id: "doc-1",
  original_filename: "invoice.pdf",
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
    suggested_name: "2026.05.18 Test Invoice",
    fields: null,
    target_folder_path: "/Documents/Finance",
    document_date: "2026-05-18",
    confidence_score: 0.92,
    reasoning_text: "Looks like an invoice.",
    model_name: "test-model",
    connection_name: null,
    configuration_name: null,
    reading_label: null,
    prompt_text: "Folders available (choose exactly one):\n/Documents/Finance",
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
};

const fieldDocument: Document = {
  ...baseDocument,
  proposal: baseDocument.proposal && {
    ...baseDocument.proposal,
    suggested_name: "2026.05.18 Swisscom Rechnung",
    fields: {
      sender: "Swisscom",
      account: null,
      title: "Rechnung",
      period: null,
      number: null,
    },
  },
};

const emptySettings: Settings = {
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

function folderContextOf(overrides: Partial<FolderContext> = {}): FolderContext {
  return {
    path: "/Documents/Finance",
    exists: true,
    missing_folders: [],
    siblings: [],
    similar: [],
    total_file_count: 0,
    filename_collision: false,
    ...overrides,
  };
}

function Harness({
  document,
  schema = reviewFormSchema,
  fieldsFound,
}: {
  document: Document;
  schema?: typeof reviewFormSchema;
  fieldsFound?: Partial<Record<HighlightField, boolean>> | null;
}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const methods = useForm<ReviewFormValues>({
    resolver: zodResolver(schema),
    mode: "onChange",
    defaultValues: formValuesFor(document.proposal),
  });
  return (
    <QueryClientProvider client={queryClient}>
      <FormProvider {...methods}>
        <ConnectedReviewForm document={document} fieldsFound={fieldsFound} />
      </FormProvider>
    </QueryClientProvider>
  );
}

function ConnectedReviewForm({
  document,
  fieldsFound,
}: {
  document: Document;
  fieldsFound?: Partial<Record<HighlightField, boolean>> | null;
}) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const folderContext = useFolderContext(
    document.proposal?.target_folder_path ?? "",
    document.proposal ? `${document.proposal.suggested_name}${document.extension}` : "",
  );
  return (
    <ReviewForm
      document={document}
      folderContext={folderContext}
      folderPickerOpen={pickerOpen}
      onFolderPickerOpenChange={setPickerOpen}
      fieldsFound={fieldsFound}
    />
  );
}

describe("ReviewForm", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it("shows the confidence badge and prefilled fields for a ready proposal", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    render(<Harness document={baseDocument} />);

    expect(screen.getByText(/high confidence/i)).toBeInTheDocument();
    expect(screen.getByDisplayValue("2026.05.18 Test Invoice")).toBeInTheDocument();
    expect(screen.getByText(".pdf")).toBeInTheDocument();
    expect(screen.getByLabelText("Target folder")).toHaveValue("/Documents/Finance");
  });

  it("marks the fields found on the page and names only the ones that aren't", () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const { container } = render(
      <Harness
        document={fieldDocument}
        fieldsFound={{ documentDate: true, sender: true, title: false }}
      />,
    );

    expect(container.querySelector('label[for="review-sender"] .field-dot')).not.toBeNull();
    expect(container.querySelector('label[for="review-document-date"] .field-dot')).not.toBeNull();
    expect(container.querySelector('label[for="review-title"] .field-dot')).toBeNull();
    expect(screen.getAllByText("Not on page")).toHaveLength(1);
  });

  it("says nothing about the page when its text isn't known", () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const { container } = render(<Harness document={fieldDocument} fieldsFound={null} />);

    expect(container.querySelector(".field-dot")).toBeNull();
    expect(screen.queryByText("Not on page")).not.toBeInTheDocument();
  });

  it("shows the text filing read, and what read it, only once asked", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const user = userEvent.setup();
    render(
      <Harness
        document={{
          ...baseDocument,
          reading: { label: "Jonas-PC · chandra-ocr-2", text: "# Swisscom\nRechnung Mai" },
        }}
      />,
    );

    expect(screen.queryByText(/Rechnung Mai/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /show the text filing read/i }));
    expect(screen.getByText(/Rechnung Mai/)).toBeInTheDocument();
    expect(screen.getByText("Read by Jonas-PC · chandra-ocr-2")).toBeInTheDocument();
  });

  it("offers no reading when there is none", () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    render(<Harness document={baseDocument} />);

    expect(screen.queryByRole("button", { name: /text filing read/i })).not.toBeInTheDocument();
  });

  it("shows the SPEC 7.4 low-confidence banner below the 0.60 threshold", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const lowConfidence: Document = {
      ...baseDocument,
      proposal: {
        suggested_name: "2026.05.18 Test Invoice",
        fields: null,
        target_folder_path: "/Documents/Finance",
        document_date: "2026-05-18",
        confidence_score: 0.4,
        reasoning_text: "Looks like an invoice.",
        model_name: "test-model",
        connection_name: null,
        configuration_name: null,
        reading_label: null,
        prompt_text: "Folders available (choose exactly one):\n/Documents/Finance",
        system_prompt: "You file scanned documents.",
      },
    };
    render(<Harness document={lowConfidence} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /low confidence — check the folder and date/i,
    );
  });

  it("shows proposal_error instead of a confidence badge when the proposal failed", () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const failed: Document = {
      ...baseDocument,
      proposal_status: "failed",
      proposal: null,
      proposal_error: "The AI endpoint timed out.",
    };
    render(<Harness document={failed} />);

    expect(screen.getByText("The AI endpoint timed out.")).toBeInTheDocument();
    expect(screen.queryByText(/confidence/i)).not.toBeInTheDocument();
    // The time beside the error is the scan's, and says so.
    const scanned = screen.getByText((_, element) => element?.tagName === "TIME");
    expect(scanned).toHaveAttribute("dateTime", "2026-05-18T10:00:00Z");
    expect(scanned.parentElement).toHaveTextContent(/^Scanned /);
    // SPEC 8.8: "full manual approvability" -- fields are present and editable even without
    // a proposal.
    expect(screen.getByLabelText(/file name/i)).toBeEnabled();
  });

  it("says a searchable copy will be filed when one is ready, and stays quiet otherwise", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const { unmount } = render(<Harness document={baseDocument} />);
    expect(screen.queryByText(/searchable copy/i)).not.toBeInTheDocument();
    unmount();

    render(<Harness document={{ ...baseDocument, ocr_status: "ready" }} />);
    expect(await screen.findByText(/a searchable copy is filed in its place/i)).toBeInTheDocument();
  });

  it("says nothing about a searchable copy when the setting is off", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue({
      ...emptySettings,
      store_ocr_text: false,
    });
    render(<Harness document={{ ...baseDocument, ocr_status: "ready" }} />);

    // The copy exists -- it was made before the setting was turned off -- but approve will
    // not upload it, so promising the person a searchable file would be a lie.
    await screen.findByLabelText(/file name/i);
    expect(screen.queryByText(/a searchable copy is filed in its place/i)).not.toBeInTheDocument();
  });

  it("explains an OCR failure and that the document is filed as it is", () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    render(
      <Harness
        document={{
          ...baseDocument,
          ocr_status: "failed",
          ocr_error: "This PDF is encrypted, so it can't be OCR'd.",
        }}
      />,
    );

    expect(screen.getByText(/This PDF is encrypted, so it can't be OCR'd\./)).toBeInTheDocument();
  });

  it("says where the same file went before, and nothing for an ordinary document", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const { rerender } = render(
      <Harness
        document={{
          ...baseDocument,
          same_file_as: {
            id: "doc-0",
            original_filename: "scan-old.pdf",
            status: "moved",
            gone: false,
            path: "/Documents/Bank/2026-11 Statement.pdf",
            discovered_at: "2026-12-04T08:00:00Z",
          },
        }}
      />,
    );

    const link = await screen.findByRole("link", { name: /2026-11 Statement\.pdf/ });
    expect(link).toHaveAttribute("href", "/documents/doc-0/content");
    expect(link).toHaveAttribute("target", "_blank");
    expect(screen.getByRole("status")).toHaveTextContent(/Found on 2026-12-04 and already filed/);

    rerender(<Harness document={baseDocument} />);
    expect(screen.queryByText(/Same file as/)).not.toBeInTheDocument();
  });

  it("links the document a re-scan repeats, opening in a new tab", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    vi.mocked(apiClient.getSimilarDocuments).mockResolvedValueOnce([
      {
        id: "doc-0",
        path: "/Documents/Bank/2026.01.18 TopCard.pdf",
        status: "moved",
        discovered_at: "2026-01-20T08:00:00Z",
        filed_at: "2026-01-21T08:00:00Z",
        gone: false,
      },
    ]);
    render(
      <Harness document={{ ...baseDocument, reading: { label: "Tesseract", text: "Text" } }} />,
    );

    expect(await screen.findByText("Looks like a re-scan")).toBeInTheDocument();
    expect(screen.getByText(/as a document filed on 2026-01-21/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Open 2026.01.18 TopCard.pdf in a new tab" });
    expect(link).toHaveAttribute("href", "/documents/doc-0/content");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("warns that a re-scan may be the only copy when the filed one was deleted", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    vi.mocked(apiClient.getSimilarDocuments).mockResolvedValueOnce([
      {
        id: "doc-0",
        path: "/Documents/Bank/2026.01.18 TopCard.pdf",
        status: "moved",
        discovered_at: "2026-01-20T08:00:00Z",
        filed_at: "2026-01-21T08:00:00Z",
        gone: true,
      },
    ]);
    render(
      <Harness document={{ ...baseDocument, reading: { label: "Tesseract", text: "Text" } }} />,
    );

    expect(await screen.findByText(/this may be your only copy/)).toBeInTheDocument();
    expect(screen.getByText("No longer in Nextcloud, last in /Documents/Bank")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /TopCard/ })).not.toBeInTheDocument();
  });

  it("says when only the name of a file in the folder matches", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    vi.mocked(apiClient.getSimilarNames).mockResolvedValueOnce([
      {
        id: null,
        path: "/Bank/old.pdf",
        status: null,
        discovered_at: null,
        filed_at: null,
        gone: false,
      },
    ]);
    render(<Harness document={fieldDocument} />);

    expect(await screen.findByText("Might already be filed")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open old\.pdf/ })).toHaveAttribute(
      "href",
      "/file?path=/Bank/old.pdf",
    );
  });

  describe("name fields (SPEC 7.1a)", () => {
    it("prefills each field and shows the assembled name as it is typed", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);

      expect(screen.getByLabelText("Sender")).toHaveValue("Swisscom");
      expect(screen.getByLabelText("Title")).toHaveValue("Rechnung");
      const name = screen.getByLabelText("File name");
      expect(name).toHaveValue("2026.05.18 Swisscom Rechnung");
      expect(screen.getByText("Built from the fields below")).toBeVisible();

      await user.type(screen.getByLabelText(/Number/), "9291491");
      expect(name).toHaveValue("2026.05.18 Swisscom Rechnung 9291491");
    });

    it("says which required field is missing", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);

      await user.clear(screen.getByLabelText("Sender"));

      expect(await screen.findByText("Sender is required.")).toBeInTheDocument();
    });

    it("locks the fields once the name is typed in, and rebuilds it from them", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);

      const name = screen.getByLabelText("File name");
      await user.type(name, " Mai");

      expect(name).toHaveValue("2026.05.18 Swisscom Rechnung Mai");
      expect(screen.getByText("Written by hand")).toBeVisible();
      // Still shown, so it is clear what the name no longer follows.
      expect(screen.getByLabelText("Sender")).toBeDisabled();
      expect(screen.getByLabelText("Sender")).toHaveValue("Swisscom");

      await user.click(screen.getByRole("button", { name: "Rebuild from the fields" }));

      expect(name).toHaveValue("2026.05.18 Swisscom Rechnung");
      expect(screen.getByLabelText("Sender")).toBeEnabled();
    });

    it("keeps a pasted line break out of the name", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);

      const name = screen.getByLabelText("File name");
      await user.clear(name);
      await user.click(name);
      await user.paste("Swisscom\nRechnung");

      expect(name).toHaveValue("Swisscom Rechnung");
    });

    it("asks to remember a new sender and account, unticked, and not what is known", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      vi.mocked(apiClient.listKnownSenders).mockResolvedValue([
        { id: "s1", short_name: "Swisscom", aliases: [], accounts: [] },
      ]);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);

      // A known sender with no account: nothing to ask yet.
      await waitFor(() => expect(apiClient.listKnownSenders).toHaveBeenCalled());
      expect(screen.queryByLabelText(/^Remember/)).not.toBeInTheDocument();

      await user.type(screen.getByLabelText(/Account/), "CH33 0070");
      const account = await screen.findByLabelText("Remember CH33 0070 for Swisscom");
      expect(account).not.toBeChecked();
      expect(screen.queryByLabelText(/as a sender/)).not.toBeInTheDocument();

      await user.clear(screen.getByLabelText("Sender"));
      await user.type(screen.getByLabelText("Sender"), "Salt");
      expect(screen.getByLabelText("Remember “Salt” as a sender")).not.toBeChecked();
    });

    it("explains what remembering a sender does when the ⓘ is tapped", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      vi.mocked(apiClient.listKnownSenders).mockResolvedValue([]);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);

      const info = await screen.findByRole("button", { name: "What remembering a sender does" });
      expect(info).toHaveAttribute("aria-expanded", "false");
      await user.click(info);

      expect(info).toHaveAttribute("aria-expanded", "true");
      expect(screen.getByRole("note")).toHaveTextContent("Adds “Swisscom” to your known senders.");
    });

    it("orders the fields and the name as the owner's template says", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      vi.mocked(apiClient.getKnowledge).mockResolvedValue({
        name_template: ["sender", "title", "date"],
        filing_rules: null,
      });
      const { container } = render(<Harness document={fieldDocument} />);

      const name = screen.getByLabelText("File name");
      await waitFor(() => expect(name).toHaveValue("Swisscom Rechnung 2026.05.18"));
      const labels = [
        ...container.querySelectorAll(
          "#review-name, #review-document-date, fieldset input:not([type=checkbox])",
        ),
      ].map((input) => input.id);
      expect(labels).toEqual([
        "review-name",
        "review-document-date",
        "review-sender",
        "review-title",
      ]);
    });
  });

  it("opens a proposal from before name fields on its whole name, hand-written", () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    render(<Harness document={baseDocument} />);

    expect(screen.getByLabelText("File name")).toHaveValue("2026.05.18 Test Invoice");
    expect(screen.getByText("Written by hand")).toBeVisible();
    expect(screen.getByLabelText("Sender")).toBeDisabled();
  });

  it("chooses the folder in the page and folds the picker back with Done", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    vi.mocked(apiClient.getFolderTree).mockImplementation(async (path?: string) =>
      path === undefined
        ? [
            {
              path: "/Documents",
              name: "Documents",
              has_children: true,
              children: null,
              file_count: 0,
              recent_files: [],
            },
          ]
        : [
            {
              path: "/Documents/Finance",
              name: "Finance",
              has_children: false,
              children: null,
              file_count: 0,
              recent_files: [],
            },
            {
              path: "/Documents/Health",
              name: "Health",
              has_children: false,
              children: null,
              file_count: 0,
              recent_files: [],
            },
          ],
    );
    const user = userEvent.setup();
    render(<Harness document={baseDocument} />);

    await user.click(screen.getByRole("button", { name: "Browse folders" }));

    const picker = await screen.findByRole("region", { name: "Target folder" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(picker).toHaveTextContent("/Documents/FinanceSuggested");
    await user.click(await screen.findByText("Health"));
    expect(picker).toHaveTextContent("/Documents/Health");
    expect(picker).not.toHaveTextContent("Suggested");

    await user.click(screen.getByRole("button", { name: "Done" }));

    expect(screen.queryByRole("region", { name: "Target folder" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Target folder")).toHaveValue("/Documents/Health");
    expect(screen.getByRole("button", { name: "Browse folders" })).toHaveFocus();
  });

  describe("folder suggestions while typing", () => {
    function folderNode(path: string, has_children = false, file_count = 0) {
      return {
        path,
        name: path.slice(path.lastIndexOf("/") + 1),
        has_children,
        children: null,
        file_count,
        recent_files: [],
      };
    }

    async function typeFolder(value: string) {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      vi.mocked(apiClient.getFolderTree).mockImplementation(async (path?: string) =>
        path === "/Finanzen"
          ? [
              folderNode("/Finanzen/Quittungen", false, 2),
              folderNode("/Finanzen/Quellensteuer", true),
              folderNode("/Finanzen/Rechnungen", false, 14),
            ]
          : [],
      );
      const user = userEvent.setup();
      render(<Harness document={baseDocument} />);
      const field = screen.getByLabelText("Target folder");
      await user.clear(field);
      await user.type(field, value);
      return { user, field };
    }

    it("lists only the folders that start with what was typed", async () => {
      await typeFolder("/Finanzen/q");

      const list = await screen.findByRole("listbox", { name: "Matching folders" });
      const options = screen.getAllByRole("option");
      expect(options.map((option) => option.textContent)).toEqual([
        "/Finanzen/Quittungen2 files",
        "/Finanzen/Quellensteuer0 files",
      ]);
      expect(options[0]).toHaveAttribute("aria-selected", "true");
      expect(list).not.toHaveTextContent("Rechnungen");
    });

    it("accepts the highlighted folder with Tab and keeps the cursor in the field", async () => {
      const { user, field } = await typeFolder("/Finanzen/Q");
      await screen.findByRole("listbox", { name: "Matching folders" });

      await user.keyboard("{ArrowDown}");
      expect(screen.getAllByRole("option")[1]).toHaveAttribute("aria-selected", "true");
      await user.keyboard("{Tab}");

      // It has subfolders, so the slash is added for the next level.
      expect(field).toHaveValue("/Finanzen/Quellensteuer/");
      expect(field).toHaveFocus();
    });

    it("accepts with Enter, and a folder without subfolders closes the list", async () => {
      const { user, field } = await typeFolder("/Finanzen/Qu");
      await screen.findByRole("listbox", { name: "Matching folders" });

      await user.keyboard("{Enter}");

      expect(field).toHaveValue("/Finanzen/Quittungen");
      expect(field).toHaveFocus();
      expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    });

    it("previews what Tab adds, slash included, also for a path typed without its slash", async () => {
      const { user } = await typeFolder("Finanzen/Q");
      await screen.findByRole("listbox", { name: "Matching folders" });

      await user.keyboard("{ArrowDown}");

      expect(screen.getByText("uellensteuer/")).toBeInTheDocument();
    });

    it("closes with Escape and leaves Tab to move on", async () => {
      const { user, field } = await typeFolder("/Finanzen/Q");
      await screen.findByRole("listbox", { name: "Matching folders" });

      await user.keyboard("{Escape}");
      expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
      expect(field).toHaveValue("/Finanzen/Q");

      await user.keyboard("{Tab}");
      expect(field).not.toHaveFocus();
    });
  });

  describe("past values suggested in the name fields", () => {
    async function openForm() {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
      vi.mocked(apiClient.getKnowledge).mockResolvedValue({
        name_template: ["date", "sender", "account", "title", "period", "number"],
        filing_rules: null,
      });
      vi.mocked(apiClient.listUsedNameFields).mockResolvedValue([
        { sender: "Swisslos", account: null, title: "Gewinn", count: 5 },
        { sender: "Swisscom", account: "1234 5678", title: "Rechnung", count: 3 },
        { sender: "ZKB", account: "1299 0000", title: "Zins", count: 9 },
      ]);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} />);
      await waitFor(() => expect(apiClient.listUsedNameFields).toHaveBeenCalled());
      return user;
    }

    it("suggests past senders, and Tab accepts without leaving the field", async () => {
      const user = await openForm();
      const field = screen.getByLabelText("Sender");
      await user.clear(field);
      expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
      await user.type(field, "swiss");

      await screen.findByRole("listbox", { name: "Senders used before" });
      expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
        "Swisslos5 files",
        "Swisscom3 files",
      ]);
      await user.keyboard("{ArrowDown}{Tab}");

      expect(field).toHaveValue("Swisscom");
      expect(field).toHaveFocus();
      expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
      expect(screen.getByLabelText("File name")).toHaveValue("2026.05.18 Swisscom Rechnung");
      await user.keyboard("{Tab}");
      expect(field).not.toHaveFocus();
    });

    it("puts the accounts used with this sender first", async () => {
      const user = await openForm();
      await user.type(screen.getByLabelText(/^Account/), "12");

      await screen.findByRole("listbox", { name: "Accounts used before" });
      expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
        "1234 56783 files",
        "1299 00009 files",
      ]);
    });

    it("suggests past titles", async () => {
      const user = await openForm();
      const field = screen.getByLabelText("Title");
      await user.clear(field);
      await user.type(field, "zi");
      await screen.findByRole("listbox", { name: "Titles used before" });
      await user.keyboard("{Enter}");

      expect(field).toHaveValue("Zins");
    });
  });

  describe("document date in the owner's format (SPEC 8.7)", () => {
    const swiss = { ...emptySettings, date_format: "dd.MM.yyyy" };
    const schema = makeReviewFormSchema(undefined, "dd.MM.yyyy");

    it("shows the proposal's date in the owner's format, not the browser's", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(swiss);
      render(<Harness document={fieldDocument} schema={schema} />);

      const field = screen.getByLabelText("Document date");
      await waitFor(() => expect(field).toHaveValue("18.05.2026"));
      expect(field).toHaveAttribute("placeholder", "dd.MM.yyyy");
    });

    it("reads a date typed in that format into the name", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(swiss);
      vi.mocked(apiClient.getKnowledge).mockResolvedValue({
        name_template: ["date", "sender", "account", "title", "period", "number"],
        filing_rules: null,
      });
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} schema={schema} />);
      const field = screen.getByLabelText("Document date");
      await waitFor(() => expect(field).toHaveValue("18.05.2026"));

      await user.clear(field);
      await user.type(field, "1.6.2026");
      expect(field).toHaveValue("1.6.2026");
      await user.tab();

      expect(field).toHaveValue("01.06.2026");
      expect(screen.getByLabelText("File name")).toHaveValue("2026.06.01 Swisscom Rechnung");
    });

    it("says how to write a date it cannot read", async () => {
      vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
      vi.mocked(apiClient.getSettings).mockResolvedValue(swiss);
      const user = userEvent.setup();
      render(<Harness document={fieldDocument} schema={schema} />);
      const field = screen.getByLabelText("Document date");
      await waitFor(() => expect(field).toHaveValue("18.05.2026"));

      await user.clear(field);
      await user.type(field, "31.06.2026");

      expect(await screen.findByText("Enter the date as dd.MM.yyyy.")).toBeInTheDocument();
      expect(field).toHaveAttribute("aria-invalid", "true");
    });
  });

  it("shows a blocking error for a forbidden character as the user types (mode: onChange)", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const user = userEvent.setup();
    render(<Harness document={baseDocument} />);

    const nameInput = screen.getByLabelText(/file name/i);
    await user.clear(nameInput);
    await user.type(nameInput, "bad/name");

    expect(await screen.findByText(/can't contain \//)).toBeInTheDocument();
  });

  it("shows the blocking collision message when the folder context reports one", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(
      folderContextOf({ filename_collision: true }),
    );
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    render(<Harness document={baseDocument} />);

    expect(await screen.findByText(/already exists in this folder/i)).toBeInTheDocument();
  });

  it("shows a non-blocking pattern-mismatch warning without disabling anything", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    vi.mocked(apiClient.getSettings).mockResolvedValue({
      ...emptySettings,
      filename_pattern: "^\\d{4}\\.\\d{2}\\.\\d{2} ",
      filename_pattern_hint: "Expected YYYY.MM.DD prefix",
    });
    const user = userEvent.setup();
    render(<Harness document={baseDocument} />);

    const nameInput = screen.getByLabelText(/file name/i);
    await user.clear(nameInput);
    await user.type(nameInput, "no date prefix");

    await waitFor(() => {
      expect(screen.getByText(/doesn't match your naming pattern/)).toBeInTheDocument();
    });
    // The hint itself waits behind a click: it can be the whole naming guide.
    expect(screen.getByText("Expected YYYY.MM.DD prefix")).not.toBeVisible();
    await user.click(screen.getByText(/show the pattern/i));
    expect(screen.getByText("Expected YYYY.MM.DD prefix")).toBeVisible();
    expect(nameInput).toBeEnabled();
  });

  it("lists similar names apart from the newest files, and nothing when there are none", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(
      folderContextOf({
        similar: [
          {
            filename: "2026.01.01 Sunrize Rechnung.pdf",
            created_at: null,
            size_bytes: 100,
            alike_count: 1,
          },
          {
            filename: "2025.12.01 Sunrise Rechnung.pdf",
            created_at: null,
            size_bytes: 100,
            alike_count: 12,
          },
        ],
      }),
    );
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    const { unmount } = render(<Harness document={baseDocument} />);

    const section = await screen.findByRole("region", { name: "Similar names in this folder" });
    expect(section).toHaveTextContent("2026.01.01 Sunrize Rechnung.pdf");
    expect(section).toHaveTextContent("12 files like this");
    unmount();

    vi.mocked(apiClient.getFolderContext).mockResolvedValue(folderContextOf());
    render(<Harness document={baseDocument} />);
    expect(await screen.findByText("This folder is empty.")).toBeInTheDocument();
    expect(screen.queryByText("Similar names in this folder")).not.toBeInTheDocument();
  });

  it("renders siblings from the shared folder context query, not a second fetch", async () => {
    vi.mocked(apiClient.getFolderContext).mockResolvedValue(
      folderContextOf({
        siblings: [{ filename: "2026.01.01 Old Invoice.pdf", created_at: null, size_bytes: 100 }],
      }),
    );
    vi.mocked(apiClient.getSettings).mockResolvedValue(emptySettings);
    render(<Harness document={baseDocument} />);

    expect(await screen.findByText("2026.01.01 Old Invoice.pdf")).toBeInTheDocument();
    expect(apiClient.getFolderContext).toHaveBeenCalledTimes(1);
  });
});
