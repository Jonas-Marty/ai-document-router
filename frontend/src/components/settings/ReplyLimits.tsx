import { Loader2 } from "lucide-react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { WindowBar, windowParts } from "@/components/shared/WindowBar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useSetOutputLimit } from "@/hooks/useAiConfig";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api/errors";
import type { StepLimit } from "@/services/api/types";

const STEP_LABELS = { reading: "Reading", filing: "Filing" } as const;
const n = (value: number) => value.toLocaleString();

/** Each configuration step on one connection, its output limit drawn inside the connection's
 * context limit (SPEC 6.3d). Set per step in the Lab; shown here because the context limit,
 * which people raise first when replies get cut off, lives here. */
export function ReplyLimits({ limits }: { limits: StepLimit[] }) {
  if (limits.length === 0) return null;
  return (
    <section className="space-y-2 border-t border-border pt-3">
      <h3 className="text-sm font-medium">How long a reply may be, per step</h3>
      <p className="text-sm text-muted-foreground">
        The context limit is the whole request, prompt and reply; each step's output limit is the
        part the model may write, thinking included. Set on each configuration in the Lab.
      </p>
      <ul className="divide-y divide-border rounded-md border border-border">
        {limits.map((limit) => (
          <ReplyLimitRow key={`${limit.configuration_id}-${limit.step}`} limit={limit} />
        ))}
      </ul>
    </section>
  );
}

function ReplyLimitRow({ limit }: { limit: StepLimit }) {
  const raise = useSetOutputLimit();
  const stepName = STEP_LABELS[limit.step];
  const editUrl = `/lab/configurations/${limit.configuration_id}`;
  const room =
    limit.context_limit !== null && limit.typical_prompt !== null
      ? windowParts(limit.context_limit, limit.typical_prompt, limit.output_limit)
      : null;
  const flagged = limit.suggested !== null;

  function onRaise(to: number) {
    raise.mutate(
      { id: limit.configuration_id, step: limit.step, maxTokens: to },
      {
        onSuccess: () =>
          toast.success(
            `${limit.configuration_name}: ${stepName.toLowerCase()} output limit raised to ${n(to)}`,
          ),
        onError: (error) =>
          toast.error(
            error instanceof ApiError ? error.message : "Couldn't change the output limit.",
          ),
      },
    );
  }

  return (
    <li className={cn("space-y-2 p-3", flagged && "bg-amber-50 dark:bg-amber-950/40")}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <span className="min-w-0 text-sm">
          <Link to={editUrl} className="font-medium underline-offset-4 hover:underline">
            {limit.configuration_name}
          </Link>
          {` · ${stepName}`}
          {limit.model_name && <span className="break-all">{` · ${limit.model_name}`}</span>}
          {limit.is_default && (
            <Badge variant="outline" className="ml-2">
              Default
            </Badge>
          )}
        </span>
        <strong className="text-sm font-semibold tabular-nums">
          {n(limit.output_limit)} output
        </strong>
      </div>

      {limit.context_limit === null ? (
        <p className="text-sm text-muted-foreground">
          Set this connection's context limit to see how much of its window this step takes.
        </p>
      ) : (
        <WindowBar
          context={limit.context_limit}
          prompt={limit.typical_prompt}
          output={limit.output_limit}
        />
      )}

      {limit.ran_out > 0 && (
        <p className="text-sm text-amber-800 dark:text-amber-300">
          {limit.ran_out === 1 ? "1 reply" : `${limit.ran_out} replies`} in the last 7 days used all{" "}
          {n(limit.output_limit)} tokens and got cut off.
          {room && room.beyond === 0
            ? ` About ${n(limit.typical_prompt ?? 0)} of the window is prompt, so up to ${n(room.sent + room.free)} fits.`
            : ""}
        </p>
      )}
      {room && room.beyond > 0 && (
        <p className="text-sm text-muted-foreground">
          More than the window leaves: replies get about {n(room.sent)} here, whatever the limit
          says.
        </p>
      )}

      {limit.suggested !== null && (
        <div className="flex flex-col gap-2 sm:flex-row">
          <Button
            type="button"
            size="sm"
            className="h-11 sm:h-8"
            disabled={raise.isPending}
            onClick={() => limit.suggested !== null && onRaise(limit.suggested)}
          >
            {raise.isPending && <Loader2 className="animate-spin" aria-hidden="true" />}
            Raise to {n(limit.suggested)}
          </Button>
          <Button asChild size="sm" variant="outline" className="h-11 sm:h-8">
            <Link to={editUrl}>Edit in the Lab</Link>
          </Button>
        </div>
      )}
    </li>
  );
}
