import { Loader2 } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useActivity, useEndpointStatuses } from "@/hooks/useInbox";
import { cn } from "@/lib/utils";

function Dot({ reachable, busy }: { reachable: boolean; busy: boolean }) {
  // A call in flight proves the connection answers, whatever the last probe said.
  if (busy) {
    return (
      <Loader2
        aria-hidden="true"
        className="size-3 shrink-0 animate-spin text-emerald-600 dark:text-emerald-400"
      />
    );
  }
  return (
    <span
      aria-hidden="true"
      className={cn(
        "size-2 shrink-0 rounded-full",
        reachable ? "bg-emerald-500" : "bg-muted-foreground/40",
      )}
    />
  );
}

function describe(reachable: boolean, busy: boolean): string {
  if (busy) return "working";
  return reachable ? "reachable" : "not reachable";
}

/** SPEC 8.6: which connections answer, and which are working right now. Names from 1024 px;
 * below that one dot that is green only while every connection answers and spins while any
 * of them works, with the details in its tooltip. */
export function ConnectionStatus() {
  const statuses = useEndpointStatuses().data ?? [];
  const activity = useActivity().data;
  const busy = new Set(activity?.busy_connections ?? []);
  // Below 640 px the header has no room for both: the activity pill stands in for the
  // summary dot while it shows, and says more than the dot would.
  const pillShown = activity ? activity.analysing + activity.queued + activity.waiting > 0 : false;
  if (statuses.length === 0) return null;
  const up = statuses.filter((row) => row.reachable || busy.has(row.id)).length;
  const anyBusy = statuses.some((row) => busy.has(row.id));
  const summary = statuses
    .map((row) => `${row.name}: ${describe(row.reachable, busy.has(row.id))}`)
    .join(", ");

  return (
    <>
      <ul aria-label="Connections" className="hidden items-center gap-3 text-xs lg:flex">
        {statuses.map((row) => (
          <li
            key={row.id}
            className={cn(
              "flex items-center gap-1.5",
              busy.has(row.id) ? "font-medium text-foreground" : "text-muted-foreground",
            )}
            title={describe(row.reachable, busy.has(row.id))}
          >
            <Dot reachable={row.reachable} busy={busy.has(row.id)} />
            <span className="max-w-32 truncate">{row.name}</span>
            <span className="sr-only">{describe(row.reachable, busy.has(row.id))}</span>
          </li>
        ))}
      </ul>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            className={cn(
              "size-9 items-center justify-center rounded-md hover:bg-accent lg:hidden",
              pillShown ? "hidden sm:flex" : "flex",
            )}
            aria-label={`Connections: ${up} of ${statuses.length} reachable. ${summary}`}
          >
            <Dot reachable={up === statuses.length} busy={anyBusy} />
          </button>
        </TooltipTrigger>
        <TooltipContent>{summary}</TooltipContent>
      </Tooltip>
    </>
  );
}
