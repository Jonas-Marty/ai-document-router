import { FileText, Mail, RotateCw, X, ZoomIn, ZoomOut } from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { useRef, useState } from "react";
import { Document, Page } from "react-pdf";
import { ErrorState } from "@/components/shared/ErrorState";
import { LoadingState } from "@/components/shared/LoadingState";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { documentContentUrl } from "@/hooks/useDocument";
import { useElementWidth } from "@/hooks/useElementWidth";
import { isEmail } from "@/lib/email";
import { type FieldMatch, HIGHLIGHT_FIELDS, type HighlightField } from "@/lib/fieldMatch";
import { formatSize } from "@/lib/fileSize";
import { cn } from "@/lib/utils";
import { DocumentActions } from "./DocumentActions";
import { EmailPreview } from "./EmailPreview";
import { HIGHLIGHT_LABELS, scrollToField, useFieldTextRenderer } from "./fieldHighlightLayer";
import "./pdfWorker";
import "react-pdf/dist/Page/TextLayer.css";

export interface DocumentViewerProps {
  documentId: string;
  filename: string;
  /** Its page in Nextcloud, or null when there is none to open. */
  nextcloudUrl: string | null;
  mimeType: string;
  fileSizeBytes: number;
  pageCount: number | null;
  /** Where the review fields appear, marked on the text layer. */
  highlights?: readonly FieldMatch[];
  /** Which filled-in fields were found; null when that isn't known. */
  found?: Partial<Record<HighlightField, boolean>> | null;
  onPdfLoaded?: (pdf: PDFDocumentProxy) => void;
}

const NO_MATCHES: readonly FieldMatch[] = [];

const SWIPE_THRESHOLD_PX = 50;

function isPdf(mimeType: string): boolean {
  return mimeType === "application/pdf";
}

/** SPEC 8.3/8.4: the document viewer. A PDF renders via react-pdf (pdf.js); anything else
 * than an email (SPEC scopes this to documents, so in practice images) falls back to a plain
 * <img>, sharing the same toolbar minus paging. */
export function DocumentViewer(props: DocumentViewerProps) {
  const [open, setOpen] = useState(false);

  return (
    <>
      <CompactCard {...props} onOpen={() => setOpen(true)} />
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="bottom" className="gap-0 rounded-none p-0 data-[side=bottom]:h-dvh">
          <SheetTitle className="sr-only">{props.filename}</SheetTitle>
          <FullScreenViewer {...props} onClose={() => setOpen(false)} />
        </SheetContent>
      </Sheet>
    </>
  );
}

function CompactCard(props: DocumentViewerProps & { onOpen: () => void }) {
  const { documentId, filename, fileSizeBytes, pageCount, mimeType, onOpen, onPdfLoaded } = props;
  const url = documentContentUrl(documentId);

  return (
    <button
      type="button"
      onClick={onOpen}
      className="flex w-full items-center gap-3 rounded-lg border border-border bg-card p-2 text-left transition-colors hover:bg-accent/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <div className="flex h-20 w-16 shrink-0 items-center justify-center overflow-hidden rounded border border-border bg-muted">
        {isPdf(mimeType) ? (
          <Document
            file={url}
            loading={<FileText className="size-6 text-muted-foreground" />}
            error={<FileText className="size-6 text-muted-foreground" />}
            onLoadSuccess={onPdfLoaded}
          >
            <Page pageNumber={1} width={64} renderTextLayer={false} renderAnnotationLayer={false} />
          </Document>
        ) : isEmail(mimeType) ? (
          <Mail className="size-6 text-muted-foreground" aria-hidden="true" />
        ) : (
          <img src={url} alt="" className="h-full w-full object-cover" />
        )}
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate font-mono text-sm">{filename}</p>
        <p className="text-xs text-muted-foreground">
          {pageCount !== null ? `${pageCount} page${pageCount === 1 ? "" : "s"} · ` : ""}
          {formatSize(fileSizeBytes)}
        </p>
      </div>
    </button>
  );
}

function FullScreenViewer(props: DocumentViewerProps & { onClose: () => void }) {
  const { documentId, filename, mimeType, pageCount, onClose, found } = props;
  const highlights = props.highlights ?? NO_MATCHES;
  const url = documentContentUrl(documentId);
  const [page, setPage] = useState(1);
  const [numPages, setNumPages] = useState(pageCount ?? 1);
  const [rotation, setRotation] = useState(0);
  const [scale, setScale] = useState(1);
  const [loadError, setLoadError] = useState(false);
  const [touchStartX, setTouchStartX] = useState<number | null>(null);
  const { ref: containerRef, width: containerWidth } = useElementWidth<HTMLDivElement>();
  // The form is hidden under this sheet, so the fields are picked here instead.
  const [activeField, setActiveField] = useState<HighlightField | null>(null);
  // Set by a tap that turned the page: scroll once the new page's text layer is drawn.
  const scrollPending = useRef(false);
  const textRenderer = useFieldTextRenderer(highlights);
  const chips = HIGHLIGHT_FIELDS.filter((field) => found?.[field] !== undefined);

  function showField(field: HighlightField) {
    if (activeField === field) {
      setActiveField(null);
      return;
    }
    setActiveField(field);
    const first = highlights.find((match) => match.field === field);
    if (!first) return;
    if (first.page + 1 === page) {
      scrollToField(containerRef.current, field);
    } else {
      scrollPending.current = true;
      setPage(first.page + 1);
    }
  }

  function goToPage(next: number) {
    setPage(Math.min(Math.max(next, 1), numPages));
  }

  // SPEC 8.4: "swipe paging". Pinch-zoom is left to the browser's native viewport gesture
  // (index.html's <meta viewport> doesn't disable user scaling) rather than a hand-rolled
  // gesture handler -- SPEC doesn't ask for a custom pinch implementation, and the native one
  // is the simpler option for a sheet the user can already scroll and dismiss by swipe-down.
  function onTouchStart(e: React.TouchEvent) {
    setTouchStartX(e.touches[0]?.clientX ?? null);
  }
  function onTouchEnd(e: React.TouchEvent) {
    if (touchStartX === null) return;
    const endX = e.changedTouches[0]?.clientX ?? touchStartX;
    const delta = endX - touchStartX;
    // Dragging a selection handle across the text layer is a horizontal swipe too; turning
    // the page under it would throw the selection away.
    const selecting = !(window.getSelection()?.isCollapsed ?? true);
    if (!selecting && Math.abs(delta) > SWIPE_THRESHOLD_PX) {
      goToPage(delta < 0 ? page + 1 : page - 1);
    }
    setTouchStartX(null);
  }

  return (
    <div className="flex h-full flex-col bg-background">
      <div className="flex items-center justify-between gap-2 border-b border-border p-2">
        <p className="min-w-0 truncate font-mono text-sm">{filename}</p>
        <div className="flex shrink-0 items-center gap-1">
          {isPdf(mimeType) && (
            <>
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
            nextcloudUrl={props.nextcloudUrl}
          />
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close viewer">
            <X />
          </Button>
        </div>
      </div>
      <div
        ref={containerRef}
        data-active-field={activeField ?? undefined}
        className={cn(
          "flex min-h-0 flex-1 items-center justify-center overflow-auto",
          !isEmail(mimeType) && "p-4",
        )}
        onTouchStart={onTouchStart}
        onTouchEnd={onTouchEnd}
      >
        {isEmail(mimeType) ? (
          <EmailPreview documentId={documentId} />
        ) : loadError ? (
          <ErrorState message="Couldn't load the file." onRetry={() => setLoadError(false)} />
        ) : isPdf(mimeType) ? (
          <Document
            file={url}
            loading={<LoadingState />}
            onLoadSuccess={({ numPages: n }) => setNumPages(n)}
            onLoadError={() => setLoadError(true)}
          >
            {containerWidth > 0 && (
              <Page
                pageNumber={page}
                width={containerWidth * scale}
                rotate={rotation}
                renderAnnotationLayer={false}
                customTextRenderer={textRenderer}
                onRenderTextLayerSuccess={() => {
                  if (scrollPending.current && activeField) {
                    scrollPending.current = false;
                    scrollToField(containerRef.current, activeField);
                  }
                }}
              />
            )}
          </Document>
        ) : (
          <img
            src={url}
            alt={filename}
            className={cn("max-h-full max-w-full object-contain")}
            style={{ transform: `scale(${scale}) rotate(${rotation}deg)` }}
            onError={() => setLoadError(true)}
          />
        )}
      </div>
      {isPdf(mimeType) && chips.length > 0 && (
        <div className="border-t border-border px-3 pt-2.5 pb-1">
          <p className="mb-2 text-xs text-muted-foreground">Show on page</p>
          <div className="flex flex-wrap gap-1.5">
            {chips.map((field) =>
              found?.[field] ? (
                <button
                  key={field}
                  type="button"
                  aria-pressed={activeField === field}
                  onClick={() => showField(field)}
                  className={cn(
                    "inline-flex min-h-11 items-center gap-1.5 rounded-full border px-3 text-sm font-medium",
                    activeField === field
                      ? "border-foreground bg-foreground text-background"
                      : "border-border bg-background",
                  )}
                >
                  <span className="field-dot" data-field={field} aria-hidden="true" />
                  {HIGHLIGHT_LABELS[field]}
                </button>
              ) : (
                <span
                  key={field}
                  className="inline-flex min-h-11 items-center rounded-full border border-dashed border-border px-3 text-sm text-muted-foreground"
                >
                  {HIGHLIGHT_LABELS[field]} · not on page
                </span>
              ),
            )}
          </div>
        </div>
      )}
      {isPdf(mimeType) && numPages > 1 && (
        <div className="flex items-center justify-center gap-3 border-t border-border p-2 text-sm">
          <Button
            variant="outline"
            size="sm"
            onClick={() => goToPage(page - 1)}
            disabled={page <= 1}
          >
            Prev
          </Button>
          <span className="tabular-nums">
            Page {page} of {numPages}
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => goToPage(page + 1)}
            disabled={page >= numPages}
          >
            Next
          </Button>
        </div>
      )}
    </div>
  );
}
