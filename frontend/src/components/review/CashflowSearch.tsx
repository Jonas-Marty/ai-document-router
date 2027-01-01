import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useIsDesktop } from "@/hooks/useBreakpoint";
import { useCashflowSearch } from "@/hooks/useCashflow";
import { useDateFormat } from "@/hooks/useDateFormat";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { signedAmount, transactionTitle } from "@/lib/cashflow";
import { isIsoDate } from "@/lib/dateFormat";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api/errors";
import type { CashflowSettings, CashflowTransaction } from "@/services/api/types";

/** How far "Wider period" reaches past the suggestion window, each way. */
const WIDER_DAYS = 90;

/** The backend refuses a longer period. Mirrors MAX_WINDOW_DAYS. */
const MAX_DAYS = 365;

export interface CashflowSearchProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The document's, offered as a filter; null when it has none. */
  amount: string | null;
  windowFrom: string | null;
  windowTo: string | null;
  onPick: (transaction: CashflowTransaction) => void;
}

/** Find a transaction by hand when the suggestions miss it: a dialog on desktop, a sheet from
 * the bottom on a phone, like the folder picker. */
export function CashflowSearch(props: CashflowSearchProps) {
  const isDesktop = useIsDesktop();
  if (isDesktop) {
    return (
      <Dialog open={props.open} onOpenChange={props.onOpenChange}>
        <DialogContent className="flex h-[36rem] max-w-lg flex-col gap-0 p-0">
          <DialogHeader className="p-4 pb-2">
            <DialogTitle>Find in Cash-Flow</DialogTitle>
          </DialogHeader>
          {props.open && <SearchBody {...props} />}
        </DialogContent>
      </Dialog>
    );
  }
  return (
    <Sheet open={props.open} onOpenChange={props.onOpenChange}>
      <SheetContent side="bottom" className="flex h-[85dvh] flex-col gap-0 rounded-t-xl p-0">
        <SheetHeader className="p-4 pb-2">
          <SheetTitle>Find in Cash-Flow</SheetTitle>
        </SheetHeader>
        {props.open && <SearchBody {...props} />}
      </SheetContent>
    </Sheet>
  );
}

function SearchBody({ amount, windowFrom, windowTo, onPick }: CashflowSearchProps) {
  const format = useDateFormat();
  const [text, setText] = useState("");
  const [amountOnly, setAmountOnly] = useState(false);
  const [wider, setWider] = useState(true);
  const q = useDebouncedValue(text.trim(), 300);
  const [from, to] = period(windowFrom, windowTo, wider ? WIDER_DAYS : 0);
  const search = useCashflowSearch({
    from,
    to,
    ...(q ? { q } : {}),
    ...(amount && amountOnly ? { amount } : {}),
  });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-2.5 px-4 pb-3">
        <Input
          type="search"
          aria-label="Search description or note"
          placeholder="Search description or note"
          autoComplete="off"
          className="min-h-11"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <div className="flex flex-wrap gap-2">
          <Chip pressed={wider} onClick={() => setWider(!wider)}>
            {format.date(from)} to {format.date(to)}
          </Chip>
          {amount && (
            <Chip pressed={amountOnly} onClick={() => setAmountOnly(!amountOnly)}>
              {amountOnly ? `Only ${amount}` : "Any amount"}
            </Chip>
          )}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto border-t border-border">
        {search.isPending ? (
          <div className="space-y-2 p-4" aria-busy="true">
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        ) : search.isError ? (
          <p className="p-4 text-sm text-destructive">
            {search.error instanceof ApiError ? search.error.message : "Couldn't search Cash-Flow."}
          </p>
        ) : search.data.length === 0 ? (
          <p className="p-4 text-sm text-muted-foreground">Nothing found in this period.</p>
        ) : (
          <ul>
            {search.data.map((transaction) => (
              <li key={transaction.id} className="border-b border-border last:border-b-0">
                <button
                  type="button"
                  className="flex w-full flex-col gap-0.5 px-4 py-3 text-left hover:bg-accent/50 focus-visible:bg-accent/50 focus-visible:outline-none"
                  onClick={() => onPick(transaction)}
                >
                  <span className="flex justify-between gap-2 text-sm">
                    <span className="min-w-0 font-medium break-words">
                      {transactionTitle(transaction)}
                    </span>
                    <span className="shrink-0 font-medium tabular-nums">
                      {signedAmount(transaction)}
                    </span>
                  </span>
                  <span className="text-sm text-muted-foreground">
                    {[
                      format.date(transaction.occurred_on),
                      transaction.account_name,
                      transaction.split_parts.length > 0 ? "Split" : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                  {transaction.attachment_count > 0 && (
                    <span className="text-xs text-muted-foreground">
                      Already has {transaction.attachment_count}{" "}
                      {transaction.attachment_count === 1 ? "document" : "documents"}
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <p className="border-t border-border px-4 py-3 text-sm text-muted-foreground">
        Choose a transaction to link it.
      </p>
    </div>
  );
}

function Chip({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      type="button"
      variant={pressed ? "default" : "outline"}
      aria-pressed={pressed}
      className={cn("h-9 rounded-full px-3 text-sm font-normal")}
      onClick={onClick}
    >
      {children}
    </Button>
  );
}

/** The suggestion window, widened by up to `extraDays` each way; around today when there is
 * none. Never longer than the backend searches. */
export function period(
  windowFrom: string | null,
  windowTo: string | null,
  extraDays: number,
): [string, string] {
  const today = new Date().toISOString().slice(0, 10);
  const start = windowFrom ?? shift(today, -30);
  const end = windowTo ?? today;
  const span = Math.min((Date.parse(end) - Date.parse(start)) / 86_400_000, MAX_DAYS);
  const extra = Math.min(extraDays, Math.floor((MAX_DAYS - span) / 2));
  return [shift(start, -extra), shift(start, span + extra)];
}

/** The period the backend would suggest from (cashflow.window), for a document without an
 * amount, which it is not asked about. Nulls without a date to start from. */
export function documentWindow(
  documentDate: string,
  dueDate: string,
  settings: Pick<CashflowSettings, "days_before" | "days_after"> | undefined,
): [string | null, string | null] {
  const due = isIsoDate(dueDate) ? dueDate : null;
  const anchor = isIsoDate(documentDate) ? documentDate : due;
  if (!anchor || !settings) return [null, null];
  const end = shift(anchor, settings.days_after);
  return [shift(anchor, -settings.days_before), due && due > end ? due : end];
}

function shift(iso: string, days: number): string {
  const date = new Date(`${iso}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}
