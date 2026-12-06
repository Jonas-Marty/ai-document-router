import { Clock, Loader2, PauseCircle } from "lucide-react";
import { Link } from "react-router-dom";
import { useActivity } from "@/hooks/useInbox";
import { useConfirmNavigation } from "@/hooks/useNavigationGuard";
import { cn } from "@/lib/utils";
import type { Activity } from "@/services/api/types";

type Look = { icon: typeof Loader2; text: string; short: string; label: string; held: boolean };

function look(activity: Activity): Look | null {
  const { analysing, queued, waiting } = activity;
  const total = analysing + queued + waiting;
  if (total === 0) return null;
  const parts = [
    analysing > 0 && `Analysing ${analysing}`,
    queued > 0 && `${queued} queued`,
    waiting > 0 && `${waiting} waiting`,
  ].filter((part): part is string => Boolean(part));
  const text = parts.join(" · ");
  if (analysing > 0) {
    return { icon: Loader2, text, short: String(total), label: text, held: false };
  }
  if (queued > 0) {
    return { icon: Clock, text, short: String(total), label: text, held: false };
  }
  // Only waiting: nothing will move until a connection answers, which is worth a colour.
  const reason = activity.waiting_reason ?? "Waiting for a connection";
  return {
    icon: PauseCircle,
    text: `${waiting} waiting`,
    short: String(waiting),
    label: `${waiting} waiting. ${reason}`,
    held: true,
  };
}

/** Header pill: what analysis is doing, on every page. Absent while idle, so the normal
 * case adds nothing to the header. Opens Inbox › To analyse. */
export function ActivityPill() {
  const confirmNavigation = useConfirmNavigation();
  const activity = useActivity().data;
  const shown = activity ? look(activity) : null;
  if (!activity || !shown) return null;
  const Icon = shown.icon;

  return (
    <Link
      to="/?tab=analyse"
      aria-label={shown.label}
      title={shown.held ? shown.label : undefined}
      onClick={(event) => {
        if (!confirmNavigation()) event.preventDefault();
      }}
      className={cn(
        "flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        shown.held
          ? "border-orange-600 text-orange-800 dark:border-orange-400 dark:text-orange-300"
          : "border-border text-foreground hover:bg-accent",
      )}
    >
      <Icon
        className={cn("size-3.5 shrink-0", activity.analysing > 0 && "animate-spin")}
        aria-hidden="true"
      />
      <span className="hidden tabular-nums sm:inline">{shown.text}</span>
      <span className="tabular-nums sm:hidden">{shown.short}</span>
    </Link>
  );
}
