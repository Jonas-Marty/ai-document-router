// biome-ignore-all lint/suspicious/noArrayIndexKey: PDF pages are an immutable, order-stable
// 1..numPages range for a document's lifetime -- there is no other identity to key them on.
import { RotateCw, ZoomIn, ZoomOut } from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { Document, Page } from "react-pdf";
import { ErrorState } from "@/components/shared/ErrorState";
import { LoadingState } from "@/components/shared/LoadingState";
import { Button } from "@/components/ui/button";
import { documentContentUrl } from "@/hooks/useDocument";
import { useElementWidth } from "@/hooks/useElementWidth";
import { isEmail } from "@/lib/email";
import type { FieldMatch, HighlightField } from "@/lib/fieldMatch";
import { formatSize } from "@/lib/fileSize";
import { cn } from "@/lib/utils";
import { DocumentActions } from "./DocumentActions";
import { EmailPreview } from "./EmailPreview";
import { scrollToField, useFieldTextRenderer } from "./fieldHighlightLayer";
import "./pdfWorker";
import "react-pdf/dist/Page/TextLayer.css";

export interface DesktopDocumentPaneHandle {
  nextPage: () => void;
  prevPage: () => void;
}

export interface DesktopDocumentPaneProps {
  documentId: string;
  filename: string;
  /** Its page in Nextcloud, or null when there is none to open. */
  nextcloudUrl: string | null;
  mimeType: string;
  fileSizeBytes: number;
  pageCount: number | null;
  /** Where the review fields appear, marked on the text layer. */
  highlights?: readonly FieldMatch[];
  /** The field being edited: its marks glow, and the first is scrolled into view. */
  activeField?: HighlightField | null;
  onPdfLoaded?: (pdf: PDFDocumentProxy) => void;
}

const NO_MATCHES: readonly FieldMatch[] = [];

function isPdf(mimeType: string): boolean {
  return mimeType === "application/pdf";
}

/** SPEC 8.3's left pane: "react-pdf continuous scroll with a toolbar -- page indicator,
 * prev/next, zoom out/in, fit width, rotate. Images use the same toolbar minus paging.
 * Source filename and size shown above, muted." Continuous scroll (all pages stacked) is a
 * real difference from the mobile viewer's one-page-at-a-time sheet, not just a resize, so
 * this is its own component rather than a breakpoint branch inside DocumentViewer. */
export const DesktopDocumentPane = forwardRef<DesktopDocumentPaneHandle, DesktopDocumentPaneProps>(
  function DesktopDocumentPane(
    {
      documentId,
      filename,
      nextcloudUrl,
      mimeType,
      fileSizeBytes,
      pageCount,
      highlights = NO_MATCHES,
      activeField = null,
      onPdfLoaded,
    },
    ref,
  ) {
    const url = documentContentUrl(documentId);
    const [numPages, setNumPages] = useState(pageCount ?? 1);
    const [currentPage, setCurrentPage] = useState(1);
    const [rotation, setRotation] = useState(0);
    const [scale, setScale] = useState(1);
    const [loadError, setLoadError] = useState(false);
    const { ref: containerRef, width: containerWidth } = useElementWidth<HTMLDivElement>();
    const pageRefs = useRef<(HTMLDivElement | null)[]>([]);
    const textRenderer = useFieldTextRenderer(highlights);

    // Focusing a field shows where it is. Only on a change of field: typing in the focused
    // field must not keep pulling the page back to it.
    // biome-ignore lint/correctness/useExhaustiveDependencies: see comment above
    useEffect(() => {
      if (activeField) scrollToField(containerRef.current, activeField);
    }, [activeField]);

    function scrollToPage(page: number) {
      const clamped = Math.min(Math.max(page, 1), numPages);
      pageRefs.current[clamped - 1]?.scrollIntoView({ behavior: "smooth", block: "start" });
      setCurrentPage(clamped);
    }

    useImperativeHandle(ref, () => ({
      nextPage: () => scrollToPage(currentPage + 1),
      prevPage: () => scrollToPage(currentPage - 1),
    }));

    // Keeps the page indicator in sync with manual scrolling, not just the prev/next buttons.
    // containerRef.current is read fresh inside the effect rather than listed as a dependency
    // (it's a stable ref object); this must re-run when numPages changes (new page elements
    // to observe) but not on every scale/rotation change.
    // biome-ignore lint/correctness/useExhaustiveDependencies: see comment above
    useEffect(() => {
      const container = containerRef.current;
      if (!container || !isPdf(mimeType)) return;
      const observer = new IntersectionObserver(
        (entries) => {
          const mostVisible = entries
            .filter((e) => e.isIntersecting)
            .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
          if (mostVisible) {
            const index = pageRefs.current.indexOf(mostVisible.target as HTMLDivElement);
            if (index !== -1) setCurrentPage(index + 1);
          }
        },
        { root: container, threshold: [0.5] },
      );
      for (const el of pageRefs.current) {
        if (el) observer.observe(el);
      }
      return () => observer.disconnect();
    }, [numPages, mimeType]);

    return (
      <div className="flex h-full flex-col">
        {/* Wraps, so a narrow pane puts the toolbar under the name instead of squeezing it. */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border p-2">
          <div className="min-w-32 flex-1">
            <p className="truncate font-mono text-sm text-muted-foreground">{filename}</p>
            <p className="text-xs text-muted-foreground">{formatSize(fileSizeBytes)}</p>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {isPdf(mimeType) && (
              <>
                <span className="mr-1 text-sm tabular-nums text-muted-foreground">
                  Page {currentPage} of {numPages}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={currentPage <= 1}
                  onClick={() => scrollToPage(currentPage - 1)}
                >
                  Prev
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={currentPage >= numPages}
                  onClick={() => scrollToPage(currentPage + 1)}
                >
                  Next
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => setScale((s) => Math.max(0.5, s - 0.25))}
                  aria-label="Zoom out"
                >
                  <ZoomOut />
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => setScale((s) => Math.min(3, s + 0.25))}
                  aria-label="Zoom in"
                >
                  <ZoomIn />
                </Button>
                <Button variant="outline" size="sm" onClick={() => setScale(1)}>
                  Fit width
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => setRotation((r) => (r + 90) % 360)}
                  aria-label="Rotate"
                >
                  <RotateCw />
                </Button>
              </>
            )}
            <DocumentActions
              documentId={documentId}
              filename={filename}
              nextcloudUrl={nextcloudUrl}
              canOpenLocally
            />
          </div>
        </div>
        <div
          ref={containerRef}
          data-active-field={activeField ?? undefined}
          className={cn("flex-1 overflow-auto", isEmail(mimeType) ? "min-h-0" : "bg-muted/20 p-4")}
        >
          {isEmail(mimeType) ? (
            <EmailPreview documentId={documentId} />
          ) : loadError ? (
            <ErrorState message="Couldn't load the file." onRetry={() => setLoadError(false)} />
          ) : isPdf(mimeType) ? (
            <Document
              file={url}
              loading={<LoadingState />}
              onLoadSuccess={(pdf) => {
                setNumPages(pdf.numPages);
                onPdfLoaded?.(pdf);
              }}
              onLoadError={() => setLoadError(true)}
            >
              {containerWidth > 0 &&
                // Pages are an immutable, order-stable 1..numPages range for this document's
                // lifetime -- there is no other identity for a PDF page to key on.
                Array.from({ length: numPages }, (_, i) => (
                  <div
                    key={`page-${i + 1}`}
                    ref={(el) => {
                      pageRefs.current[i] = el;
                    }}
                    className="mb-4 flex justify-center last:mb-0"
                  >
                    <Page
                      pageNumber={i + 1}
                      width={containerWidth * scale}
                      rotate={rotation}
                      renderAnnotationLayer={false}
                      customTextRenderer={textRenderer}
                    />
                  </div>
                ))}
            </Document>
          ) : (
            <img
              src={url}
              alt={filename}
              className="mx-auto max-w-full object-contain"
              style={{ transform: `scale(${scale}) rotate(${rotation}deg)` }}
              onError={() => setLoadError(true)}
            />
          )}
        </div>
      </div>
    );
  },
);
