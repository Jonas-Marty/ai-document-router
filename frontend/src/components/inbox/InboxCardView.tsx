import {
  AlertTriangle,
  Clock,
  FileText,
  FileX,
  Loader2,
  Mail,
  PauseCircle,
  PenLine,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useDateFormat } from "@/hooks/useDateFormat";
import { isEmailFilename } from "@/lib/email";
import { relativeTime } from "@/lib/relativeTime";
import { cn } from "@/lib/utils";
import { apiClient } from "@/services/api/client";
import type { CheckFlag, InboxCard, InboxGroup } from "@/services/api/types";

/** SPEC 6.4b: what each "needs a check" flag means, in the words a badge has room for. */
export const FLAG_LABELS: Record<CheckFlag, string> = {
  new_sender: "New sender",
  new_account: "New account",
  near_match_account: "Account almost matches",
  missing_sender: "No sender",
  missing_title: "No title",
  missing_date: "No date",
  unusual_folder: "Unusual folder",
  new_folder: "New folder",
  name_taken: "Name taken",
};

/** The first page, small. A document with no thumbnail (an image the server can't render,
 * a file gone from the Nextcloud) shows a plain icon instead of a broken image; an email never
 * has one. */
export function Thumbnail({
  id,
  filename,
  className,
}: {
  id: string;
  filename: string;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <div
      className={cn(
        "flex aspect-[3/4] shrink-0 items-center justify-center overflow-hidden rounded border border-border bg-muted",
        className ?? "w-20 sm:w-24",
      )}
    >
      {isEmailFilename(filename) ? (
        <Mail className="size-1/2 max-h-8 max-w-8 text-muted-foreground" aria-hidden="true" />
      ) : failed ? (
        <FileText className="size-1/2 max-h-8 max-w-8 text-muted-foreground" aria-hidden="true" />
      ) : (
        <img
          src={apiClient.getThumbnailUrl(id)}
          alt=""
          loading="lazy"
          className="size-full object-cover object-top"
          onError={() => setFailed(true)}
        />
      )}
    </div>
  );
}

function AnalysisStatus({ card }: { card: InboxCard }) {
  if (card.proposal_status === "failed") {
    return (
      <p className="flex items-start gap-1 text-sm text-destructive">
        <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
        <span className="break-words">{card.error ?? "The analysis failed."}</span>
      </p>
    );
  }
  if (card.analysis_stage) {
    return (
      <p className="flex items-start gap-1 text-sm text-muted-foreground">
        <Loader2 className="mt-0.5 size-3.5 shrink-0 animate-spin" aria-hidden="true" />
        <span className="break-words">{card.analysis_stage}</span>
      </p>
    );
  }
  if (card.waiting_reason) {
    return (
      <p className="flex items-start gap-1 text-sm text-muted-foreground">
        <PauseCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
        <span className="break-words">{card.waiting_reason}</span>
      </p>
    );
  }
  if (card.queued) {
    return (
      <p className="flex items-start gap-1 text-sm text-muted-foreground">
        <Clock className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
        <span className="break-words">
          {card.queue_position === null
            ? "Queued"
            : `Queued · ${ordinal(card.queue_position)} in line`}
        </span>
      </p>
    );
  }
  return <p className="text-sm text-muted-foreground">Not requested</p>;
}

const ORDINAL_SUFFIXES: Record<number, string> = { 1: "st", 2: "nd", 3: "rd" };

function ordinal(place: number): string {
  const tens = place % 100;
  if (tens >= 11 && tens <= 13) return `${place}th`;
  const suffix = ORDINAL_SUFFIXES[place % 10] ?? "th";
  return `${place}${suffix}`;
}

/** SPEC 8.6: one document in the grid. Open groups link to the review screen and can be
 * selected; Done and Trashed show where the file went and offer revert. */
export function InboxCardView({
  card,
  group,
  selected,
  onSelectedChange,
  onReviewAgain,
}: {
  card: InboxCard;
  group: InboxGroup;
  selected: boolean;
  onSelectedChange?: (selected: boolean) => void;
  /** Done and Trashed: revert, then open it for review on how it was filed (SPEC 8.6). */
  onReviewAgain?: () => void;
}) {
  const { dateTime } = useDateFormat();
  const open = group === "analyse" || group === "ready";
  const filedAt = open ? null : card.processed_at;
  const title = card.name ?? card.original_filename;
  const titleId = `card-title-${card.id}`;

  return (
    <li
      aria-labelledby={titleId}
      className={cn(
        "relative flex gap-3 rounded-lg border border-border bg-card p-3 text-card-foreground",
        selected && "border-primary ring-1 ring-primary",
        // Dashed rather than the accent colour, which belongs to selection.
        group === "analyse" && card.analysis_stage && "border-dashed border-foreground/50",
      )}
    >
      {onSelectedChange && (
        <input
          type="checkbox"
          className="absolute top-2 left-2 z-10 size-5 accent-primary"
          aria-label={`Select ${title}`}
          checked={selected}
          onChange={(event) => onSelectedChange(event.target.checked)}
        />
      )}
      <div className="relative shrink-0">
        <Thumbnail id={card.id} filename={card.original_filename} />
        {group === "analyse" && card.analysis_stage && (
          <Badge variant="secondary" className="absolute bottom-1 left-1/2 -translate-x-1/2">
            Analysing
          </Badge>
        )}
      </div>
      <div className="min-w-0 flex-1 space-y-1">
        {open ? (
          <Link
            id={titleId}
            to={`/review/${card.id}`}
            className="block font-medium break-words hover:underline focus-visible:underline"
          >
            {title}
          </Link>
        ) : (
          <p id={titleId} className="font-medium break-words">
            {title}
          </p>
        )}
        {card.name && card.name !== card.original_filename && (
          <p className="text-xs break-all text-muted-foreground">{card.original_filename}</p>
        )}
        {card.gone && (
          <p className="flex items-start gap-1 text-sm text-amber-800 dark:text-amber-300">
            <FileX className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <span>No longer in Nextcloud</span>
          </p>
        )}
        {card.folder &&
          (open ? (
            <p className="font-mono text-xs break-all text-muted-foreground">{card.folder}</p>
          ) : (
            // Where it is now, said in words: a bare path read as a note, not a destination.
            <p className="text-xs break-all text-muted-foreground">
              {card.gone ? "Last in" : group === "done" ? "Filed in" : "In the trash folder"}{" "}
              <span className="font-mono text-foreground">{card.folder}</span>
            </p>
          ))}
        {group === "analyse" && <AnalysisStatus card={card} />}
        {(card.later || card.flags.length > 0) && (
          <ul className="flex flex-wrap gap-1" aria-label="Needs a check">
            {card.later && (
              <li>
                <Badge variant="outline">Later</Badge>
              </li>
            )}
            {card.flags.map((flag) => (
              <li key={flag}>
                <Badge
                  variant="secondary"
                  className="bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200"
                >
                  {FLAG_LABELS[flag]}
                </Badge>
              </li>
            ))}
          </ul>
        )}
        <p className="text-xs text-muted-foreground">
          {card.configuration_name && <span>{card.configuration_name} · </span>}
          {filedAt ? (
            // Done and Trashed sort by this, so it is the time they show.
            <time dateTime={filedAt} title={dateTime(filedAt)}>
              {group === "done" ? "Approved" : "Trashed"} {relativeTime(filedAt)}
            </time>
          ) : (
            <time dateTime={card.scanned_at} title={dateTime(card.scanned_at)}>
              {relativeTime(card.scanned_at)}
            </time>
          )}
        </p>
        {onReviewAgain && (
          <Button
            type="button"
            size="sm"
            disabled={!card.revertible}
            title={
              card.revertible
                ? undefined
                : card.gone
                  ? "Restore the file in Nextcloud first."
                  : "Already put back."
            }
            onClick={onReviewAgain}
          >
            <PenLine aria-hidden="true" />
            Review again
          </Button>
        )}
      </div>
    </li>
  );
}
