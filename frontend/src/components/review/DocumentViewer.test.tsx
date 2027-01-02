import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render as renderBare, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FieldMatch } from "@/lib/fieldMatch";
import { DesktopDocumentPane } from "./DesktopDocumentPane";
import { DocumentViewer } from "./DocumentViewer";

// pdf.js can't render in jsdom, so Page stands in as a marker that records whether it was
// asked for a text layer. react-pdf renders one unless renderTextLayer is false.
vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: {} },
  Document: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  // The first text item of every page reads "ZKB"; what the custom renderer makes of it is
  // recorded so the marks can be checked without pdf.js.
  Page: ({
    pageNumber,
    renderTextLayer,
    customTextRenderer,
  }: {
    pageNumber: number;
    renderTextLayer?: boolean;
    customTextRenderer?: (item: { pageIndex: number; itemIndex: number; str: string }) => string;
  }) => (
    <div
      data-testid="pdf-page"
      data-page={pageNumber}
      data-text-layer={String(renderTextLayer !== false)}
      data-first-item={customTextRenderer?.({
        pageIndex: pageNumber - 1,
        itemIndex: 0,
        str: "ZKB",
      })}
    />
  ),
}));

// The no-op ResizeObserver in setup reports no width, and the viewers only render pages once
// they know how wide to draw them.
vi.mock("@/hooks/useElementWidth", () => ({
  useElementWidth: () => ({ ref: { current: null }, width: 600 }),
}));

afterEach(() => {
  window.getSelection()?.removeAllRanges();
  vi.unstubAllGlobals();
});

function render(ui: ReactNode) {
  const client = new QueryClient();
  return renderBare(ui, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

const props = {
  documentId: "doc-1",
  filename: "invoice.pdf",
  nextcloudUrl: "https://cloud.example.com/f/42",
  mimeType: "application/pdf",
  fileSizeBytes: 12_345,
  pageCount: 2,
};

describe("DocumentViewer", () => {
  it("shows the compact card with filename and page count", () => {
    render(<DocumentViewer {...props} />);
    expect(screen.getByText("invoice.pdf")).toBeInTheDocument();
    expect(screen.getByText(/2 pages/)).toBeInTheDocument();
  });

  it("opens the full-screen viewer on tap and closes on X", async () => {
    const user = userEvent.setup();
    render(<DocumentViewer {...props} />);

    await user.click(screen.getByRole("button", { name: /invoice\.pdf/i }));
    expect(await screen.findByRole("button", { name: /close viewer/i })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /close viewer/i }));
    expect(screen.queryByRole("button", { name: /close viewer/i })).not.toBeInTheDocument();
  });

  it("falls back to an <img> for a non-PDF mime type", async () => {
    const user = userEvent.setup();
    render(<DocumentViewer {...props} mimeType="image/jpeg" filename="scan.jpg" />);

    await user.click(screen.getByRole("button", { name: /scan\.jpg/i }));
    expect(await screen.findByAltText("scan.jpg")).toBeInTheDocument();
    // Paging and zoom/rotate controls are PDF-only.
    expect(screen.queryByRole("button", { name: /zoom in/i })).not.toBeInTheDocument();
  });

  it("renders the full-screen page with a selectable text layer", async () => {
    const user = userEvent.setup();
    render(<DocumentViewer {...props} />);

    await user.click(screen.getByRole("button", { name: /invoice\.pdf/i }));
    await screen.findByRole("button", { name: /close viewer/i });
    const pages = screen.getAllByTestId("pdf-page");
    const fullPage = pages.find((p) => p.closest("[role=dialog]") !== null);
    expect(fullPage).toHaveAttribute("data-text-layer", "true");
  });

  it("doesn't turn the page on a horizontal drag while text is selected", async () => {
    const user = userEvent.setup();
    render(<DocumentViewer {...props} />);
    await user.click(screen.getByRole("button", { name: /invoice\.pdf/i }));
    const dialog = await screen.findByRole("dialog");
    const surface = dialog.querySelector("[data-testid=pdf-page]")?.parentElement?.parentElement;
    if (!surface) throw new Error("page surface not found");

    window.getSelection()?.selectAllChildren(screen.getByText(/page 1 of 2/i));
    fireEvent.touchStart(surface, {
      touches: [{ clientX: 300 }],
      changedTouches: [{ clientX: 300 }],
    });
    fireEvent.touchEnd(surface, {
      touches: [{ clientX: 100 }],
      changedTouches: [{ clientX: 100 }],
    });
    expect(screen.getByText(/page 1 of 2/i)).toBeInTheDocument();

    window.getSelection()?.removeAllRanges();
    fireEvent.touchStart(surface, {
      touches: [{ clientX: 300 }],
      changedTouches: [{ clientX: 300 }],
    });
    fireEvent.touchEnd(surface, {
      touches: [{ clientX: 100 }],
      changedTouches: [{ clientX: 100 }],
    });
    expect(screen.getByText(/page 2 of 2/i)).toBeInTheDocument();
  });
});

describe("DesktopDocumentPane", () => {
  it("renders every page with a selectable text layer", () => {
    // The pane watches which page is in view; jsdom has no IntersectionObserver.
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    render(<DesktopDocumentPane {...props} />);
    const pages = screen.getAllByTestId("pdf-page");
    expect(pages).toHaveLength(2);
    for (const page of pages) expect(page).toHaveAttribute("data-text-layer", "true");
  });
});

const senderOnPage2: FieldMatch[] = [
  { field: "sender", page: 1, ranges: [{ item: 0, start: 0, end: 3 }] },
];

describe("field highlights", () => {
  it("marks matched text on its page only, and lights up the focused field", () => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    const { container } = render(
      <DesktopDocumentPane {...props} highlights={senderOnPage2} activeField="sender" />,
    );
    const pages = screen.getAllByTestId("pdf-page");
    expect(pages[0]).toHaveAttribute("data-first-item", "ZKB");
    expect(pages[1]).toHaveAttribute("data-first-item", '<mark data-fields="sender">ZKB</mark>');
    expect(container.querySelector('[data-active-field="sender"]')).not.toBeNull();
  });

  it("lets the phone viewer pick a field, turning to the page it is on", async () => {
    const user = userEvent.setup();
    render(
      <DocumentViewer
        {...props}
        highlights={senderOnPage2}
        found={{ sender: true, number: false }}
      />,
    );
    await user.click(screen.getByRole("button", { name: /invoice\.pdf/i }));

    expect(screen.getByText("Number · not on page")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Number" })).not.toBeInTheDocument();
    expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();

    const sender = screen.getByRole("button", { name: "Sender" });
    await user.click(sender);
    expect(sender).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Page 2 of 2")).toBeInTheDocument();
  });
});
