import { Loader2, RefreshCw, RotateCcw, Sparkles, Trash2, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { AnalyseWithDialog } from "@/components/inbox/AnalyseWithDialog";
import { FormerFolderBanner } from "@/components/inbox/FormerFolderBanner";
import { InboxCardView } from "@/components/inbox/InboxCardView";
import { InboxFilters, useFilterState } from "@/components/inbox/InboxFilters";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useRetryFailedProposals } from "@/hooks/useDocument";
import {
  useActivity,
  useAnalyseDocuments,
  useCheckWatchFolder,
  useInbox,
  useRevertHistoryEntry,
  useTrashDocuments,
} from "@/hooks/useInbox";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api/errors";
import type { Activity, CheckResult, InboxCard, InboxGroup } from "@/services/api/types";

const GROUPS: { value: InboxGroup; label: string }[] = [
  { value: "analyse", label: "To analyse" },
  { value: "ready", label: "Ready for review" },
  { value: "done", label: "Done" },
  { value: "trashed", label: "Trashed" },
];

const EMPTY: Record<InboxGroup, { title: string; description?: string }> = {
  analyse: { title: "Nothing waiting for analysis." },
  ready: { title: "Nothing to review.", description: "New scans appear here automatically." },
  done: { title: "Nothing filed yet." },
  trashed: { title: "Nothing in the trash." },
};

function isGroup(value: string | null): value is InboxGroup {
  return GROUPS.some((group) => group.value === value);
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

/** SPEC 8.6: every document in four groups, searchable, with bulk analyse and trash. */
export default function InboxPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get("tab");
  const group: InboxGroup = isGroup(tabParam) ? tabParam : "ready";

  const filters = useFilterState(
    group === "done" ? "Approved" : group === "trashed" ? "Trashed" : false,
  );
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [analyseWithOpen, setAnalyseWithOpen] = useState(false);
  const [confirmTrash, setConfirmTrash] = useState(false);
  const navigate = useNavigate();
  const inbox = useInbox({ group, ...filters.query });
  const pages = inbox.data?.pages ?? [];
  const latest = pages[pages.length - 1];
  const cards = useMemo(() => pages.flatMap((page) => page.items), [pages]);
  const counts = latest?.counts;
  const selectable = group === "analyse" || group === "ready";
  const chosen = cards.filter((card) => selected.has(card.id)).map((card) => card.id);

  const analyse = useAnalyseDocuments();
  const activity = useActivity().data;
  const trash = useTrashDocuments();
  const revert = useRevertHistoryEntry();
  const retryFailed = useRetryFailedProposals();
  const check = useCheckWatchFolder();

  function runCheck() {
    if (check.isPending) return;
    check.mutate(undefined, {
      onSuccess: (result) => toast.success(checkSummary(result)),
      onError: (error) => toast.error(errorMessage(error, "Couldn't check Nextcloud.")),
    });
  }

  function runRetryFailed() {
    retryFailed.mutate(undefined, {
      // The count is the server's: failures beyond the loaded page are retried too.
      onSuccess: ({ retried }) =>
        toast.success(
          `Asked for ${plural(retried, "proposal", "proposals")} again. They appear as the poller gets to them.`,
        ),
      onError: (error) => toast.error(errorMessage(error, "Couldn't retry the failed proposals.")),
    });
  }

  function switchGroup(next: InboxGroup) {
    setSearchParams(next === "ready" ? {} : { tab: next });
    filters.clearFacets();
    setSelected(new Set());
  }

  function toggle(id: string, on: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  const allSelected = cards.length > 0 && cards.every((card) => selected.has(card.id));

  function runAnalysis(configurationId?: string) {
    analyse.mutate(
      { document_ids: chosen, configuration_id: configurationId },
      {
        onSuccess: ({ queued }) => {
          toast.success(`Queued ${plural(queued, "document", "documents")} for analysis`);
          setSelected(new Set());
          setAnalyseWithOpen(false);
        },
        onError: (error) => toast.error(errorMessage(error, "Couldn't queue the analysis.")),
      },
    );
  }

  function runTrash() {
    trash.mutate(chosen, {
      onSuccess: ({ trashed, failed }) => {
        if (trashed > 0)
          toast.success(`Moved ${plural(trashed, "document", "documents")} to trash`);
        for (const failure of failed) toast.error(failure.message);
        setSelected(new Set());
      },
      onError: (error) => toast.error(errorMessage(error, "Couldn't trash the documents.")),
      onSettled: () => setConfirmTrash(false),
    });
  }

  /** Reverts without asking: nothing is lost, since the file only goes back into the watch
   * folder and the form opens on how it was filed, ready to approve again. */
  function reviewAgain(card: InboxCard) {
    const entryId = card.history_entry_id;
    if (!entryId) return;
    revert.mutate(entryId, {
      onSuccess: (response) => navigate(`/review/${response.document.id}`),
      onError: (error) => toast.error(errorMessage(error, "Couldn't put this back for review.")),
    });
  }

  return (
    <div className={cn("mx-auto max-w-7xl space-y-4 p-4", chosen.length > 0 && "pb-24")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-semibold">Inbox</h1>
        <WaitingBanner group={group} counts={counts} onOpen={switchGroup} />
      </div>

      <FormerFolderBanner folders={latest?.former_folders ?? []} />

      <GroupTabs
        group={group}
        counts={counts}
        analysing={(activity?.analysing ?? 0) > 0}
        onChange={switchGroup}
      />

      <InboxFilters
        idPrefix="inbox"
        state={filters}
        senders={latest?.senders ?? []}
        folders={latest?.folders ?? []}
      />

      {group === "analyse" && (
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground" aria-live="polite">
            {latest && latest.total > 0 && analyseSummary(activity)}
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={check.isPending}
            onClick={runCheck}
          >
            <RefreshCw className={cn(check.isPending && "animate-spin")} aria-hidden="true" />
            Check Nextcloud
          </Button>
        </div>
      )}

      {group === "analyse" && latest && !latest.auto_analyse && (
        <p className="rounded-lg border bg-muted/40 px-3 py-2.5 text-sm">
          Automatic analysis is off: new documents wait here until you select them and press
          Analyse. Turn it back on under{" "}
          <Link to="/settings" className="underline underline-offset-4">
            Settings → Analysis
          </Link>
          .
        </p>
      )}

      {group === "analyse" && cards.some((card) => card.proposal_status === "failed") && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={retryFailed.isPending}
          onClick={runRetryFailed}
        >
          {retryFailed.isPending ? (
            <Loader2 className="animate-spin" aria-hidden="true" />
          ) : (
            <RotateCcw aria-hidden="true" />
          )}
          Retry failed
        </Button>
      )}

      {selectable && cards.length > 0 && (
        <label className="flex w-fit items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={allSelected}
            onChange={(event) =>
              setSelected(event.target.checked ? new Set(cards.map((card) => card.id)) : new Set())
            }
          />
          Select all on page
        </label>
      )}

      {inbox.isLoading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((key) => (
            <Skeleton key={key} className="h-36 w-full" />
          ))}
        </div>
      ) : inbox.isError ? (
        <ErrorState
          message={errorMessage(inbox.error, "Couldn't load the Inbox.")}
          onRetry={() => inbox.refetch()}
        />
      ) : cards.length === 0 ? (
        filters.filtered ? (
          <EmptyState
            title="No documents match."
            action={{ label: "Clear filters", onClick: filters.clear }}
          />
        ) : (
          <EmptyState
            title={EMPTY[group].title}
            description={EMPTY[group].description}
            action={
              group === "ready"
                ? { label: "Check for new documents", onClick: runCheck }
                : undefined
            }
          />
        )
      ) : (
        <>
          <ul
            aria-label={GROUPS.find((row) => row.value === group)?.label}
            className="grid gap-3 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
          >
            {cards.map((card) => (
              <InboxCardView
                key={card.id}
                card={card}
                group={group}
                selected={selected.has(card.id)}
                onSelectedChange={selectable ? (on) => toggle(card.id, on) : undefined}
                onReviewAgain={
                  !selectable && card.history_entry_id ? () => reviewAgain(card) : undefined
                }
              />
            ))}
          </ul>
          {inbox.hasNextPage && (
            <div className="flex justify-center">
              <Button
                type="button"
                variant="outline"
                disabled={inbox.isFetchingNextPage}
                onClick={() => inbox.fetchNextPage()}
              >
                {inbox.isFetchingNextPage && (
                  <Loader2 className="animate-spin" aria-hidden="true" />
                )}
                Load more
              </Button>
            </div>
          )}
        </>
      )}

      {selectable && chosen.length > 0 && (
        <div
          role="toolbar"
          aria-label="Selected documents"
          className="fixed inset-x-0 bottom-0 z-20 border-t border-border bg-background/95 p-3 backdrop-blur"
        >
          <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-2">
            <span className="mr-auto text-sm font-medium">{chosen.length} selected</span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="Clear selection"
              onClick={() => setSelected(new Set())}
            >
              <X aria-hidden="true" />
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={analyse.isPending}
              onClick={() => runAnalysis()}
            >
              <Sparkles aria-hidden="true" />
              {group === "ready" ? "Re-analyse" : "Analyse"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => setAnalyseWithOpen(true)}
            >
              Analyse with…
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="text-destructive hover:bg-destructive/10 hover:text-destructive"
              onClick={() => setConfirmTrash(true)}
            >
              <Trash2 aria-hidden="true" />
              Trash
            </Button>
          </div>
        </div>
      )}

      {/* Mounted only while open: the configurations and the estimate are not worth fetching
          for a dialog nobody opened. */}
      {analyseWithOpen && (
        <AnalyseWithDialog
          documentIds={chosen}
          open
          onOpenChange={setAnalyseWithOpen}
          isPending={analyse.isPending}
          onRun={runAnalysis}
        />
      )}

      <Dialog
        open={confirmTrash}
        onOpenChange={(open) => !trash.isPending && setConfirmTrash(open)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Trash {plural(chosen.length, "document", "documents")}?</DialogTitle>
            <DialogDescription>
              They move to the trash folder. Nothing is deleted, and each can be reverted from the
              Trashed tab.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setConfirmTrash(false)}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              disabled={trash.isPending}
              onClick={runTrash}
            >
              {trash.isPending && <Loader2 className="animate-spin" aria-hidden="true" />}
              Trash
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function GroupTabs({
  group,
  counts,
  analysing,
  onChange,
}: {
  group: InboxGroup;
  counts: Record<InboxGroup, number> | undefined;
  /** Spins on To analyse, so the work shows from the other tabs too. */
  analysing: boolean;
  onChange: (group: InboxGroup) => void;
}) {
  const label = (row: (typeof GROUPS)[number]) =>
    counts ? `${row.label} (${counts[row.value]})` : row.label;
  return (
    <>
      <div
        role="tablist"
        aria-label="Groups"
        className="hidden gap-1 border-b border-border sm:flex"
      >
        {GROUPS.map((row) => (
          <button
            key={row.value}
            type="button"
            role="tab"
            aria-selected={row.value === group}
            className={cn(
              "-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm font-medium",
              row.value === group
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
            onClick={() => onChange(row.value)}
          >
            {row.value === "analyse" && analysing && (
              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
            )}
            {row.label}
            {counts && (
              <span className="rounded bg-secondary px-1.5 py-0.5 text-xs tabular-nums text-secondary-foreground">
                {counts[row.value]}
              </span>
            )}
          </button>
        ))}
      </div>
      <div className="sm:hidden">
        <Label htmlFor="inbox-group" className="sr-only">
          Group
        </Label>
        <Select value={group} onValueChange={(value) => onChange(value as InboxGroup)}>
          <SelectTrigger id="inbox-group" className="w-full" aria-label="Group">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {GROUPS.map((row) => (
              <SelectItem key={row.value} value={row.value}>
                {label(row)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </>
  );
}

/** SPEC 8.6: while another tab is open, say what is waiting in the open groups. */
function WaitingBanner({
  group,
  counts,
  onOpen,
}: {
  group: InboxGroup;
  counts: Record<InboxGroup, number> | undefined;
  onOpen: (group: InboxGroup) => void;
}) {
  if (!counts) return null;
  const parts: { group: InboxGroup; text: string }[] = [];
  if (group !== "ready" && counts.ready > 0) {
    parts.push({ group: "ready", text: `${counts.ready} ready for review` });
  }
  if (group !== "analyse" && counts.analyse > 0) {
    parts.push({ group: "analyse", text: `${counts.analyse} to analyse` });
  }
  if (parts.length === 0) return null;
  return (
    <p className="flex flex-wrap items-center gap-x-1 rounded-md bg-accent px-3 py-1.5 text-sm text-accent-foreground">
      {parts.map((part, index) => (
        <span key={part.group}>
          {index > 0 && " · "}
          <Link
            to={part.group === "ready" ? "/" : `/?tab=${part.group}`}
            className="font-medium underline-offset-4 hover:underline"
            onClick={(event) => {
              event.preventDefault();
              onOpen(part.group);
            }}
          >
            {part.text}
          </Link>
        </span>
      ))}
    </p>
  );
}

function checkSummary({ found, gone, arriving }: CheckResult): string {
  const parts = [
    found > 0 && `Found ${plural(found, "new document", "new documents")}`,
    gone > 0 && `${plural(gone, "document is", "documents are")} no longer in Nextcloud`,
    arriving > 0 &&
      `${plural(arriving, "file is", "files are")} still arriving and will show up in a minute`,
  ].filter((part): part is string => Boolean(part));
  return parts.length > 0 ? parts.join(" · ") : "No new documents";
}

/** What the To analyse tab is doing, at a glance: the same counts as the header pill, so
 * the two never disagree. Documents nobody asked for say so on their own cards. */
function analyseSummary(activity: Activity | undefined): string {
  if (!activity) return "";
  const parts = [
    activity.analysing > 0 && `Analysing ${activity.analysing} now`,
    activity.queued > 0 && `${activity.queued} queued`,
    activity.waiting > 0 && `${activity.waiting} waiting for a connection`,
  ].filter((part): part is string => Boolean(part));
  return parts.length > 0 ? parts.join(" · ") : "Nothing is being analysed right now";
}
