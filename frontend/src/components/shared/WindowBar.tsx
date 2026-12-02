import { cn } from "@/lib/utils";

/** How one request divides a connection's window (SPEC 6.3d). */
export interface WindowParts {
  prompt: number;
  // What the app actually sends as max_tokens: the output limit, or what the window leaves.
  sent: number;
  free: number;
  // Asked for by the output limit but past the end of the window, so never sent.
  beyond: number;
}

export function windowParts(context: number, prompt: number, output: number): WindowParts {
  const room = Math.max(0, context - prompt);
  const sent = Math.min(output, room);
  return { prompt, sent, free: room - sent, beyond: Math.max(0, output - room) };
}

const n = (value: number) => value.toLocaleString();

/** The whole bar is the context limit, with what an output limit asks for past its end drawn
 * outside the bracket -- the two limits on one scale, which is the point of it. */
export function WindowBar({
  context,
  prompt,
  output,
}: {
  context: number;
  prompt: number | null;
  output: number;
}) {
  const parts = windowParts(context, prompt ?? 0, output);
  const scale = parts.prompt + parts.sent + parts.free + parts.beyond;
  const pct = (value: number) => `${(value / scale) * 100}%`;
  const caption = [
    prompt !== null ? `≈${n(prompt)} prompt` : "prompt not measured yet",
    parts.beyond > 0 ? `${n(parts.sent)} of ${n(output)} output sent` : `${n(parts.sent)} output`,
    parts.beyond > 0 ? `${n(parts.beyond)} beyond the window` : `${n(parts.free)} free`,
  ].join(" · ");

  return (
    <div className="space-y-1">
      <div style={{ width: pct(context) }} className="min-w-0 space-y-0.5 text-center">
        <span className="text-xs text-muted-foreground">Context limit {n(context)}</span>
        <div aria-hidden="true" className="h-1.5 border-x-2 border-t-2 border-foreground/60" />
      </div>
      <div aria-hidden="true" className="flex h-3 w-full overflow-hidden rounded-sm">
        {parts.prompt > 0 && (
          <div style={{ width: pct(parts.prompt) }} className="bg-muted-foreground/50" />
        )}
        <div
          style={{ width: pct(parts.sent) }}
          className={cn(parts.beyond > 0 ? "bg-blue-300 dark:bg-blue-800" : "bg-blue-600")}
        />
        {parts.free > 0 && (
          <div
            style={{ width: pct(parts.free) }}
            className="border border-dashed border-muted-foreground/50"
          />
        )}
        {parts.beyond > 0 && (
          <div
            style={{
              width: pct(parts.beyond),
              backgroundImage:
                "repeating-linear-gradient(135deg, var(--destructive) 0 2px, transparent 2px 7px)",
            }}
            className="border-2 border-l-0 border-dashed border-destructive"
          />
        )}
      </div>
      <p className="text-xs text-muted-foreground">{caption}</p>
    </div>
  );
}
