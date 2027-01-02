import { zodResolver } from "@hookform/resolvers/zod";
import { ListChecks } from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { useEffect, useMemo, useRef, useState } from "react";
import { FormProvider, useForm } from "react-hook-form";
import { useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";
import { ActionBar } from "@/components/review/ActionBar";
import type { DesktopDocumentPaneHandle } from "@/components/review/DesktopDocumentPane";
import { DesktopDocumentPane } from "@/components/review/DesktopDocumentPane";
import { DocumentViewer } from "@/components/review/DocumentViewer";
import { ProducedBy } from "@/components/review/ProducedBy";
import { RerunDialog } from "@/components/review/RerunDialog";
import { ResizableSplit } from "@/components/review/ResizableSplit";
import { ReviewForm } from "@/components/review/ReviewForm";
import { ReviewList } from "@/components/review/ReviewList";
import {
  approveRequestFor,
  effectiveName,
  formValuesFor,
  makeReviewFormSchema,
  type ReviewFormValues,
  rememberPrompts,
} from "@/components/review/reviewFormSchema";
import { ShortcutCheatSheet } from "@/components/review/ShortcutCheatSheet";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useIsDesktop, useIsWide } from "@/hooks/useBreakpoint";
import { useCashflowLinkRetry, useStatementImportNotice } from "@/hooks/useCashflow";
import { useDateFormat } from "@/hooks/useDateFormat";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import {
  useApproveDocument,
  useRegenerateDocument,
  useSkipDocument,
  useTrashDocument,
} from "@/hooks/useDocument";
import { useFieldHighlights, usePdfText } from "@/hooks/useFieldHighlights";
import { useFolderContext } from "@/hooks/useFolders";
import { useKnowledge, useKnownSenders } from "@/hooks/useKnowledge";
import { useReviewList } from "@/hooks/useReviewList";
import { useReviewShortcuts } from "@/hooks/useReviewShortcuts";
import { useStatementImport } from "@/hooks/useStatementImport";
import { useUndoFiling } from "@/hooks/useUndoFiling";
import { HIGHLIGHT_FIELDS, type HighlightField } from "@/lib/fieldMatch";
import { tidyFolderPath } from "@/lib/folderPath";
import { ApiError } from "@/services/api/errors";
import type {
  CashflowLinkResult,
  Document,
  RoutedResponse,
  StatementImportRequest,
  StatementImportResult,
} from "@/services/api/types";

/** The review field an element edits, by the ids ReviewForm gives its inputs. */
function highlightFieldOf(element: EventTarget): HighlightField | null {
  if (!(element instanceof HTMLElement)) return null;
  if (element.id === "review-document-date") return "documentDate";
  const field = element.id.replace(/^review-/, "");
  return HIGHLIGHT_FIELDS.find((key) => key === field) ?? null;
}

function isOpen(document: Document): boolean {
  return document.status === "pending" || document.status === "skipped";
}

export default function ReviewPage() {
  const { id: requestedId } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const review = useReviewList(requestedId);
  const isWide = useIsWide();
  const [listOpen, setListOpen] = useState(false);
  const { list, document, currentId } = review;
  const { offerUndo } = useUndoFiling();
  const offerLinkRetry = useCashflowLinkRetry();
  const showStatementImport = useStatementImportNotice();

  // SPEC 8.8: a reload or a shared link lands on the same document, so the URL names the
  // current one as soon as there is one.
  useEffect(() => {
    if (requestedId === undefined && currentId !== undefined) review.show(currentId);
  }, [requestedId, currentId, review.show]);

  const firstId = review.cards.find((card) => card.id !== currentId)?.id;
  let body: React.ReactNode;
  if (list.isLoading || (currentId !== undefined && document.isLoading)) {
    body = <ReviewSkeleton />;
  } else if (currentId === undefined) {
    body = list.isError ? (
      <div className="p-4">
        <ErrorState
          message={list.error instanceof ApiError ? list.error.message : "Couldn't load the list."}
          onRetry={() => list.refetch()}
        />
      </div>
    ) : (
      <div className="p-4">
        <EmptyState
          title={review.filters.filtered ? "Nothing matches these filters." : "Nothing to review."}
          description="New scans appear in the Inbox automatically."
          action={{ label: "Back to the Inbox", onClick: () => navigate("/") }}
        />
      </div>
    );
  } else if (document.isError || (document.data && !isOpen(document.data))) {
    // SPEC 8.8: filed or trashed meanwhile -- in another tab, by another device -- or never
    // the person's to see. A 404 answers both, and neither is worth more than this.
    const gone =
      document.isError && !(document.error instanceof ApiError && document.error.status === 404);
    body = (
      <div className="p-4">
        {gone ? (
          <ErrorState
            message={
              document.error instanceof ApiError
                ? document.error.message
                : "Couldn't load this document."
            }
            onRetry={() => document.refetch()}
          />
        ) : (
          <EmptyState
            title={
              document.data?.gone
                ? "This file is no longer in Nextcloud."
                : "This document has already been filed or trashed."
            }
            description={
              document.data?.gone && document.data.status === "dismissed"
                ? "It left the inbox. Restore the file and it comes back."
                : undefined
            }
            action={
              firstId
                ? { label: "Review the next one", onClick: () => review.show(firstId) }
                : { label: "Back to the Inbox", onClick: () => navigate("/") }
            }
          />
        )}
      </div>
    );
  } else if (document.data) {
    body = (
      <DocumentReview
        key={document.data.id}
        document={document.data}
        review={review}
        onFiled={offerUndo}
        onLinkFailed={offerLinkRetry}
        onStatementImport={showStatementImport}
      />
    );
  }

  return (
    <div className="flex h-full min-h-0">
      {isWide && (
        <aside
          aria-label="Ready for review"
          className="flex w-80 shrink-0 flex-col border-r border-border"
        >
          <ReviewList review={review} />
        </aside>
      )}
      <div className="mx-auto flex h-full min-w-0 max-w-6xl flex-1 flex-col lg:max-w-none">
        <div className="flex items-center justify-between gap-2 p-4 pb-0">
          <h1 className="text-lg font-semibold">Review</h1>
          {/* The count is in the label rather than behind the click: "what is still open?"
              is answered without opening anything. */}
          {!isWide && (
            <Button variant="outline" size="sm" onClick={() => setListOpen(true)}>
              <ListChecks className="size-4" aria-hidden="true" />
              Ready
              <span className="rounded bg-secondary px-1.5 py-0.5 text-xs font-medium tabular-nums text-secondary-foreground">
                {review.readyCount}
              </span>
            </Button>
          )}
        </div>
        {body}
      </div>
      {!isWide && (
        <Sheet open={listOpen} onOpenChange={setListOpen}>
          <SheetContent
            side="left"
            className="flex flex-col gap-0 p-0 data-[side=left]:w-full data-[side=left]:sm:max-w-sm"
            // Focusing the search box would raise the phone keyboard over the list.
            onOpenAutoFocus={(event) => event.preventDefault()}
          >
            <SheetHeader className="p-4 pb-3">
              <SheetTitle>Ready for review ({review.readyCount})</SheetTitle>
            </SheetHeader>
            {/* Closing on a pick: left open, the list would cover the document just chosen. */}
            <ReviewList review={review} onPick={() => setListOpen(false)} />
          </SheetContent>
        </Sheet>
      )}
    </div>
  );
}

function ReviewSkeleton() {
  return (
    <div className="space-y-4 p-4" aria-busy="true">
      <Skeleton className="h-20 w-full" />
      <Skeleton className="h-8 w-1/3" />
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-9 w-full" />
    </div>
  );
}

/** Everything for one document: the form instance, the debounced folder-context query (SPEC
 * 8.3: shared between the sibling list and the blocking collision check), the mutations, and
 * -- desktop only -- the resizable split and keyboard shortcuts. Keyed by document id from
 * the parent so switching documents gets a clean useForm/useState lifecycle rather than
 * fighting stale state across a shared instance. */
function DocumentReview({
  document,
  review,
  onFiled,
  onLinkFailed,
  onStatementImport,
}: {
  document: Document;
  review: ReturnType<typeof useReviewList>;
  /** Offers Undo for what was just filed (useUndoFiling). */
  onFiled: (response: RoutedResponse, message: string) => void;
  /** Offers Retry for a Cash-Flow link that failed after filing (useCashflowLinkRetry). */
  onLinkFailed: (documentId: string, failed: CashflowLinkResult, description: string) => void;
  /** Says how starting a Cash-Flow import went (useStatementImportNotice). */
  onStatementImport: (
    documentId: string,
    request: StatementImportRequest,
    result: StatementImportResult,
  ) => void;
}) {
  const isDesktop = useIsDesktop();
  const [pickerOpen, setPickerOpen] = useState(false);
  const [cheatSheetOpen, setCheatSheetOpen] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);
  const viewerRef = useRef<DesktopDocumentPaneHandle>(null);
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [activeField, setActiveField] = useState<HighlightField | null>(null);

  const template = useKnowledge().data?.name_template;
  const knownSenders = useKnownSenders().data;
  const dateFormat = useDateFormat().pattern;
  const schema = useMemo(() => makeReviewFormSchema(template, dateFormat), [template, dateFormat]);
  // useForm keeps the resolver it was first given; the template arrives after the first
  // render, so the resolver reads the current schema through a ref.
  const schemaRef = useRef(schema);
  schemaRef.current = schema;
  const methods = useForm<ReviewFormValues>({
    resolver: (values, context, options) =>
      zodResolver(schemaRef.current)(values, context, options),
    // ActionBar disables Approve on formState.isValid with no separate submit step -- see
    // reviewFormSchema.ts for why this must be "onChange".
    mode: "onChange",
    defaultValues: formValuesFor(document.proposal, document.last_filed),
  });

  // Regenerate can turn a "failed" proposal into a "ready" one for the *same* document (same
  // key), so the reset also has to watch proposal_status, not just re-run on mount.
  // biome-ignore lint/correctness/useExhaustiveDependencies: methods.reset is stable (RHF)
  useEffect(() => {
    methods.reset(formValuesFor(document.proposal, document.last_filed));
  }, [document.proposal_status]);

  const values = methods.watch();
  const statement = useStatementImport(document, values);
  const pdfText = usePdfText(document.id, pdf);
  const highlights = useFieldHighlights(pdfText.data, values, knownSenders);
  const folderPath = values.folderPath;
  const name = effectiveName(values, template);
  // A typed path is checked as it will be filed: tidied, after a pause in typing.
  const tidiedFolderPath = tidyFolderPath(folderPath);
  const debouncedFolderPath = useDebouncedValue(tidiedFolderPath, 300);
  const debouncedFilename = useDebouncedValue(`${name}${document.extension}`, 300);
  const folderContext = useFolderContext(debouncedFolderPath, debouncedFilename);

  const approveMutation = useApproveDocument();
  const skipMutation = useSkipDocument();
  const trashMutation = useTrashDocument();
  const regenerateMutation = useRegenerateDocument();
  const [rerunOpen, setRerunOpen] = useState(false);
  /** SPEC 8.8: on success the next row becomes current -- picked now, while this row is
   * still in the list to count from. A failure never gets to `moveOn`. */
  function moveOnFrom(id: string) {
    const next = review.nextAfter(id);
    return () => review.show(next);
  }

  function handleApprove(values: ReviewFormValues) {
    setApproveError(null);
    const moveOn = moveOnFrom(document.id);
    const statementImport = statement.request;
    approveMutation.mutate(
      {
        id: document.id,
        body: approveRequestFor(values, rememberPrompts(values, knownSenders), statementImport),
      },
      {
        onSuccess: (response) => {
          const linked = response.cashflow_link?.status === "linked";
          onFiled(
            response,
            `Moved to ${response.history_entry.final_folder_path}${linked ? " and linked in Cash-Flow" : ""}`,
          );
          if (response.cashflow_link?.status === "failed") {
            onLinkFailed(document.id, response.cashflow_link, values.cashflowDescription);
          }
          if (statementImport && response.statement_import) {
            onStatementImport(document.id, statementImport, response.statement_import);
          }
          moveOn();
        },
        onError: (error) => {
          const message =
            error instanceof ApiError ? error.message : "Couldn't approve this document.";
          setApproveError(message);
          toast.error(message);
        },
      },
    );
  }
  const submitApprove = methods.handleSubmit(handleApprove);

  function handleLater() {
    const moveOn = moveOnFrom(document.id);
    skipMutation.mutate(document.id, {
      onSuccess: moveOn,
      onError: (error) => {
        toast.error(error instanceof ApiError ? error.message : "Couldn't put this off.");
      },
    });
  }

  function handleTrash() {
    const moveOn = moveOnFrom(document.id);
    trashMutation.mutate(document.id, {
      onSuccess: (response) => {
        onFiled(response, "Moved to trash");
        moveOn();
      },
      onError: (error) => {
        toast.error(error instanceof ApiError ? error.message : "Couldn't trash this document.");
      },
    });
  }

  /** SPEC 8.8: the document stays current while it is analysed again -- the person asked
   * for this one and wants to see what comes back. It leaves the Ready list meanwhile, and the
   * pending view stands in for the form and the action bar, so nothing can be approved on
   * the proposal being replaced. */
  function reanalyse(configurationId?: string) {
    regenerateMutation.mutate(
      {
        id: document.id,
        choice: configurationId ? { configuration_id: configurationId } : undefined,
      },
      {
        onSuccess: () => setRerunOpen(false),
        onError: (error) => {
          toast.error(
            error instanceof ApiError ? error.message : "Couldn't ask for a new analysis.",
          );
        },
      },
    );
  }

  const isPendingProposal = document.proposal_status === "pending";
  const collision =
    !folderContext.isPlaceholderData && (folderContext.data?.filename_collision ?? false);
  // A folder that doesn't exist is created on purpose, with the form's Create button, so a
  // typo in a typed path can't quietly make a new folder. Until the check for what is typed
  // now has answered, the folder isn't known to be there either, nor the name to be free.
  const folderReady =
    debouncedFolderPath === tidiedFolderPath &&
    !folderContext.isPlaceholderData &&
    folderContext.data?.path === tidiedFolderPath &&
    folderContext.data.exists;
  const canApprove = methods.formState.isValid && !collision && folderReady && statement.ready;

  // SPEC 8.4: no keyboard shortcuts on mobile at all. Also suppressed while the folder
  // picker is open (its tree has arrow keys and Enter of its own) or the cheat sheet has
  // focus trapped, so their key handling isn't fought by this global listener.
  useReviewShortcuts(isDesktop && !isPendingProposal && !pickerOpen && !cheatSheetOpen, {
    onApprove: () => canApprove && submitApprove(),
    onLater: handleLater,
    onOpenFolderPicker: () => setPickerOpen(true),
    onFocusName: () => methods.setFocus("name"),
    onPrevPage: () => viewerRef.current?.prevPage(),
    onNextPage: () => viewerRef.current?.nextPage(),
    onOpenCheatSheet: () => setCheatSheetOpen(true),
  });

  const form = !isPendingProposal && (
    <FormProvider {...methods}>
      <ReviewForm
        fieldsFound={highlights.found}
        document={document}
        folderContext={folderContext}
        folderPickerOpen={pickerOpen}
        onFolderPickerOpenChange={setPickerOpen}
        producedBy={
          <ProducedBy
            document={document}
            isReanalysing={regenerateMutation.isPending}
            onReanalyse={() => reanalyse()}
            onReanalyseWith={() => setRerunOpen(true)}
          />
        }
      />
    </FormProvider>
  );

  const pendingSkeleton = (
    <div className="space-y-3" aria-busy="true">
      <p className="text-sm text-muted-foreground" aria-live="polite">
        {document.analysis_stage ?? document.waiting_reason ?? "Waiting for the AI proposal…"}
      </p>
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-9 w-full" />
      <Skeleton className="h-9 w-full" />
    </div>
  );

  const actionBar = !isPendingProposal && (
    <ActionBar
      canApprove={canApprove}
      isApproving={approveMutation.isPending}
      isLater={skipMutation.isPending}
      isTrashing={trashMutation.isPending}
      approveError={approveError}
      onApprove={submitApprove}
      willLink={values.cashflowTransactionId !== ""}
      willImport={statement.request !== null}
      hint={statement.needsAccount ? "Choose a Cash-Flow account, or turn the import off." : null}
      onLater={handleLater}
      onTrash={handleTrash}
    />
  );

  const dialogs = (
    <>
      <RerunDialog
        open={rerunOpen}
        onOpenChange={setRerunOpen}
        isPending={regenerateMutation.isPending}
        currentConfigurationName={document.configuration_name}
        onRun={(choice) => reanalyse(choice.configuration_id)}
      />
      <ShortcutCheatSheet open={cheatSheetOpen} onOpenChange={setCheatSheetOpen} />
    </>
  );

  if (isDesktop) {
    return (
      <div className="min-h-0 flex-1">
        <ResizableSplit
          left={
            <DesktopDocumentPane
              ref={viewerRef}
              documentId={document.id}
              filename={document.original_filename}
              nextcloudUrl={document.nextcloud_url}
              mimeType={document.mime_type}
              fileSizeBytes={document.file_size_bytes}
              pageCount={document.page_count}
              highlights={highlights.matches}
              activeField={activeField}
              onPdfLoaded={setPdf}
            />
          }
          right={
            <div className="flex h-full flex-col">
              <div
                className="flex-1 space-y-4 overflow-y-auto p-4"
                onFocusCapture={(e) => setActiveField(highlightFieldOf(e.target))}
                onBlurCapture={() => setActiveField(null)}
              >
                {isPendingProposal ? pendingSkeleton : form}
              </div>
              {actionBar}
            </div>
          }
        />
        {dialogs}
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="flex-1 space-y-4 p-4">
        <DocumentViewer
          documentId={document.id}
          filename={document.original_filename}
          nextcloudUrl={document.nextcloud_url}
          mimeType={document.mime_type}
          fileSizeBytes={document.file_size_bytes}
          pageCount={document.page_count}
          highlights={highlights.matches}
          found={highlights.found}
          onPdfLoaded={setPdf}
        />
        {isPendingProposal ? pendingSkeleton : form}
      </div>
      {actionBar}
      {dialogs}
    </div>
  );
}
