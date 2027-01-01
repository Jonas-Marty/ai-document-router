import { ExternalLink, Plus, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Controller, useFormContext } from "react-hook-form";
import { DateInput } from "@/components/shared/DateInput";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useCashflowCandidates,
  useCashflowSettings,
  useCreatedTransaction,
} from "@/hooks/useCashflow";
import { useDateFormat } from "@/hooks/useDateFormat";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import {
  isDistant,
  newTransactionUrl,
  signedAmount,
  timing,
  transactionTitle,
  transactionUrl,
} from "@/lib/cashflow";
import { isIsoDate } from "@/lib/dateFormat";
import type { TemplateField } from "@/lib/naming";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api/errors";
import type {
  CashflowCandidate,
  CashflowCandidatesQuery,
  CashflowTransaction,
} from "@/services/api/types";
import { CashflowSearch, documentWindow } from "./CashflowSearch";
import { nameWithoutDate, parseAmount, type ReviewFormValues } from "./reviewFormSchema";

/** The amount and due date the analysis read. Shown only with Cash-Flow connected: they feed
 * its suggestions and are never part of the name. */
export function PaymentFields() {
  const {
    register,
    control,
    watch,
    formState: { errors },
  } = useFormContext<ReviewFormValues>();
  const currency = watch("currency");

  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="space-y-1.5">
        <Label htmlFor="review-amount">
          Amount <span className="font-normal text-muted-foreground">(optional)</span>
        </Label>
        <div className="flex overflow-hidden rounded-lg border border-input focus-within:ring-2 focus-within:ring-ring">
          {currency && (
            <span className="flex items-center border-r border-input bg-muted px-2.5 text-sm text-muted-foreground">
              {currency}
            </span>
          )}
          <Input
            id="review-amount"
            inputMode="decimal"
            autoComplete="off"
            className="min-w-0 flex-1 rounded-none border-0 focus-visible:ring-0"
            aria-invalid={!!errors.amount}
            {...register("amount")}
          />
        </div>
        {errors.amount && <p className="text-sm text-destructive">{errors.amount.message}</p>}
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="review-due-date">
          Due date <span className="font-normal text-muted-foreground">(optional)</span>
        </Label>
        <Controller
          control={control}
          name="dueDate"
          render={({ field }) => (
            <DateInput
              id="review-due-date"
              ref={field.ref}
              value={field.value}
              onChange={field.onChange}
              onBlur={field.onBlur}
              aria-invalid={!!errors.dueDate}
            />
          )}
        />
        {errors.dueDate && <p className="text-sm text-destructive">{errors.dueDate.message}</p>}
      </div>
    </div>
  );
}

/** What the suggestions are asked with: the form as it stands, so a corrected amount or date
 * asks again. Null without a usable amount: there is then nothing to match by, only Search. */
function useCandidatesQuery(): CashflowCandidatesQuery | null {
  const { watch } = useFormContext<ReviewFormValues>();
  const amount = parseAmount(watch("amount"));
  const currency = watch("currency");
  const documentDate = watch("documentDate");
  const dueDate = watch("dueDate");
  const sender = watch("sender").trim();
  const params = useMemo<CashflowCandidatesQuery | null>(() => {
    if (amount === null) return null;
    return {
      amount,
      ...(currency ? { currency } : {}),
      ...(isIsoDate(documentDate) ? { document_date: documentDate } : {}),
      ...(isIsoDate(dueDate) ? { due_date: dueDate } : {}),
      ...(sender ? { sender } : {}),
    };
  }, [amount, currency, documentDate, dueDate, sender]);
  return useDebouncedValue(params, 400);
}

/** Pick the Cash-Flow transaction this document belongs to; Approve then links it. Matching
 * is the backend's: an exact amount inside a date window, the description only ranks. Without
 * an amount nothing is suggested and the transaction is found through Search. Rendered only
 * with Cash-Flow connected. */
export function CashflowPanel({
  documentId,
  template,
}: {
  documentId: string;
  template?: readonly TemplateField[];
}) {
  const { watch, setValue } = useFormContext<ReviewFormValues>();
  const format = useDateFormat();
  const params = useCandidatesQuery();
  const candidates = useCashflowCandidates(documentId, params);
  const settings = useCashflowSettings().data;
  const baseUrl = settings?.base_url;
  const chosen = watch("cashflowTransactionId");
  const sender = watch("sender").trim();
  // Until the person picks, the panel follows the backend's preselection; afterwards their
  // choice stands, even when a corrected amount brings a new list.
  const [touched, setTouched] = useState(false);
  // A transaction found through Search, kept in the list once picked.
  const [picked, setPicked] = useState<CashflowTransaction | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [searchOpen, setSearchOpen] = useState(false);

  // Without params the query still holds the last amount's list as a placeholder.
  const data = params ? candidates.data : undefined;
  const listed = useMemo(() => {
    const rows: { transaction: CashflowTransaction; candidate: CashflowCandidate | null }[] = (
      data?.candidates ?? []
    ).map((candidate) => ({ transaction: candidate.transaction, candidate }));
    if (picked && !rows.some((row) => row.transaction.id === picked.id)) {
      rows.unshift({ transaction: picked, candidate: null });
    }
    return rows;
  }, [data, picked]);

  function choose(transaction: CashflowTransaction | null) {
    setTouched(true);
    const options = { shouldDirty: true, shouldValidate: true };
    setValue("cashflowTransactionId", transaction?.id ?? "", options);
    setValue("cashflowDescription", transaction?.description ?? "", options);
  }

  // Chosen like one from Search: linking still waits for Approve.
  useCreatedTransaction(documentId, baseUrl, (transaction) => {
    setCreatedId(transaction.id);
    setPicked(transaction);
    choose(transaction);
  });

  // biome-ignore lint/correctness/useExhaustiveDependencies: setValue is stable (RHF)
  useEffect(() => {
    if (!data?.connected) return;
    if (!touched) {
      const preselected = data.candidates.find((c) => c.transaction.id === data.preselected_id);
      setValue("cashflowTransactionId", preselected?.transaction.id ?? "");
      setValue("cashflowDescription", preselected?.transaction.description ?? "");
    }
  }, [data, touched]);

  // Without an amount the suggestions are gone, and so must be one that was chosen: Approve
  // should never link to a transaction the person can no longer see.
  // biome-ignore lint/correctness/useExhaustiveDependencies: setValue is stable (RHF)
  useEffect(() => {
    if (params !== null || (picked !== null && picked.id === chosen)) return;
    setValue("cashflowTransactionId", "");
    setValue("cashflowDescription", "");
  }, [params, picked, chosen]);

  if (params && candidates.isPending) {
    return (
      <section aria-label="Link to Cash-Flow" className="space-y-2 rounded-lg border p-4">
        <p className="text-sm font-semibold">Link to Cash-Flow</p>
        <Skeleton className="h-12 w-full" />
      </section>
    );
  }
  if (params && candidates.isError) {
    return (
      <section aria-label="Link to Cash-Flow" className="space-y-2 rounded-lg border p-4">
        <p className="text-sm font-semibold">Link to Cash-Flow</p>
        <p className="text-sm text-destructive">
          {candidates.error instanceof ApiError
            ? candidates.error.message
            : "Couldn't ask Cash-Flow for transactions."}
        </p>
        <Button
          type="button"
          variant="outline"
          className="min-h-11 sm:min-h-9"
          onClick={() => candidates.refetch()}
        >
          Try again
        </Button>
      </section>
    );
  }
  if (params && !data?.connected) return null;

  const values = watch();
  const [windowFrom, windowTo] = data
    ? [data.window_from, data.window_to]
    : documentWindow(values.documentDate, values.dueDate, settings);
  const money = params ? `${params.currency ?? ""} ${params.amount}`.trim() : "";
  const since = windowFrom ? format.date(windowFrom) : null;
  const span =
    windowFrom && windowTo ? `${format.date(windowFrom)} to ${format.date(windowTo)}` : null;
  const suggestions = data?.candidates ?? [];
  const exactCount = suggestions.filter((c) => c.match === "exact").length;
  const summary = !params
    ? "No amount to find suggestions by."
    : exactCount > 1
      ? `${exactCount} payments of ${money}`
      : suggestions.length > 0 && exactCount === 0
        ? `${money} · no exact match`
        : [money, span].filter(Boolean).join(" · ");

  // Close amounts may be listed and still all be other payments, so only an exact match, or
  // one picked from Search, makes a new transaction pointless.
  const createUrl =
    params && baseUrl && exactCount === 0 && chosen === ""
      ? newTransactionUrl(
          baseUrl,
          {
            amount: params.amount,
            description: nameWithoutDate(values, template),
            sender,
            documentDate: isIsoDate(values.documentDate) ? values.documentDate : null,
          },
          { origin: window.location.origin, documentId },
        )
      : null;

  return (
    <section aria-labelledby="cashflow-title" className="rounded-lg border border-border">
      <div
        className={cn(
          "flex items-center justify-between gap-2 px-4 pt-3",
          !params && listed.length === 0 ? "pb-3" : "pb-1",
        )}
      >
        <div className="min-w-0">
          <p id="cashflow-title" className="text-sm font-semibold">
            Link to Cash-Flow
          </p>
          <p className="text-sm text-muted-foreground">{summary}</p>
        </div>
        <Button
          type="button"
          variant="outline"
          className="min-h-11 shrink-0 sm:min-h-9"
          aria-label="Search Cash-Flow"
          onClick={() => setSearchOpen(true)}
        >
          <Search aria-hidden="true" />
          {/* Spelled out on a phone too when it is the only way to a transaction. */}
          <span className={cn(params && "hidden sm:inline")}>Search</span>
        </Button>
      </div>
      {listed.length === 0 ? (
        params && (
          <p className="px-4 pt-1 pb-4 text-sm text-muted-foreground">
            No payment of {money}
            {since ? ` since ${since}` : ""} yet.
          </p>
        )
      ) : (
        <div role="radiogroup" aria-labelledby="cashflow-title" className="flex flex-col p-2">
          {listed.map(({ transaction, candidate }) => (
            <TransactionOption
              key={transaction.id}
              transaction={transaction}
              candidate={candidate}
              created={transaction.id === createdId}
              sender={sender}
              url={baseUrl ? transactionUrl(baseUrl, transaction.id) : null}
              checked={chosen === transaction.id}
              onChoose={() => choose(transaction)}
            />
          ))}
          <label
            className={cn(
              "flex min-h-11 cursor-pointer items-center gap-3 rounded-md px-2 text-sm text-muted-foreground",
              chosen === "" && "bg-muted",
            )}
          >
            <input
              type="radio"
              name="cashflow-transaction"
              className="size-4 accent-foreground"
              checked={chosen === ""}
              onChange={() => choose(null)}
            />
            Don't link
          </label>
        </div>
      )}
      {createUrl && (
        <div className="px-4 pb-4">
          <Button asChild variant="outline" className="min-h-11 w-full sm:min-h-9 sm:w-auto">
            {/* Opened by script: Cash-Flow's tab then keeps its opener, which it reports the
                saved transaction to, and is allowed to close itself. Without the script it is
                a plain link, and the suggestions find the transaction on the way back. */}
            <a
              href={createUrl}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(event) => {
                if (window.open(createUrl, "_blank")) event.preventDefault();
              }}
            >
              <Plus aria-hidden="true" />
              Create in Cash-Flow
              <ExternalLink className="text-muted-foreground" aria-hidden="true" />
            </a>
          </Button>
        </div>
      )}
      <CashflowSearch
        open={searchOpen}
        onOpenChange={setSearchOpen}
        amount={params?.amount ?? null}
        windowFrom={windowFrom}
        windowTo={windowTo}
        onPick={(transaction) => {
          setPicked(transaction);
          choose(transaction);
          setSearchOpen(false);
        }}
      />
    </section>
  );
}

function TransactionOption({
  transaction,
  candidate,
  created,
  sender,
  url,
  checked,
  onChoose,
}: {
  transaction: CashflowTransaction;
  candidate: CashflowCandidate | null;
  created: boolean;
  sender: string;
  url: string | null;
  checked: boolean;
  onChoose: () => void;
}) {
  const format = useDateFormat();
  return (
    <div className={cn("flex items-start gap-1 rounded-md pr-1", checked && "bg-muted")}>
      <label className="flex min-w-0 flex-1 cursor-pointer items-start gap-3 py-2.5 pl-2">
        <input
          type="radio"
          name="cashflow-transaction"
          className="mt-1 size-4 shrink-0 accent-foreground"
          checked={checked}
          onChange={onChoose}
        />
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex justify-between gap-2 text-sm">
            <span className="min-w-0 font-medium break-words">{transactionTitle(transaction)}</span>
            <span className="shrink-0 font-medium tabular-nums">{signedAmount(transaction)}</span>
          </span>
          <span className="text-sm text-muted-foreground">
            {[
              format.date(transaction.occurred_on),
              transaction.account_name,
              // Like the description, a split's category is only one part's.
              transaction.split_parts.length > 0 ? "Split" : transaction.category_name,
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
          <TransactionNotes
            candidate={candidate}
            created={created}
            transaction={transaction}
            sender={sender}
          />
        </span>
      </label>
      {/* Beside the label, not in it: looking a transaction up must not also choose it. */}
      {url && (
        <Button
          asChild
          variant="ghost"
          size="icon"
          className="mt-1 size-11 text-muted-foreground sm:size-9"
        >
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            title="Open in Cash-Flow"
            aria-label={`Open ${transactionTitle(transaction)} in Cash-Flow`}
          >
            <ExternalLink aria-hidden="true" />
          </a>
        </Button>
      )}
    </div>
  );
}

type Tone = "good" | "warn" | "plain";

const toneClass: Record<Tone, string> = {
  good: "bg-green-50 text-green-800 dark:bg-green-950 dark:text-green-300",
  warn: "bg-orange-50 text-orange-800 dark:bg-orange-950 dark:text-orange-300",
  plain: "border border-border text-muted-foreground",
};

/** One badge in two halves, when and how much, each coloured on its own: an exact amount
 * paid weeks away is green for the amount and orange for the date. */
function MatchBadge({ candidate }: { candidate: CashflowCandidate }) {
  const when = timing(candidate.days_from_document);
  const exact = candidate.match === "exact";
  const amount = exact ? "Exact amount" : "Close amount";
  const amountTone: Tone = exact ? "good" : "warn";
  if (!when) {
    return <span className={cn("rounded px-1.5 text-xs", toneClass[amountTone])}>{amount}</span>;
  }
  const whenTone: Tone = isDistant(candidate.days_from_document) ? "warn" : amountTone;
  return (
    <span className="flex overflow-hidden rounded text-xs">
      <span className={cn("pr-1 pl-1.5", toneClass[whenTone])}>{when} ·</span>
      <span className={cn("pr-1.5", toneClass[amountTone])}>{amount}</span>
    </span>
  );
}

function TransactionNotes({
  candidate,
  created,
  transaction,
  sender,
}: {
  candidate: CashflowCandidate | null;
  created: boolean;
  transaction: CashflowTransaction;
  sender: string;
}) {
  const notes: { text: string; tone: Tone }[] = [];
  if (created) notes.push({ text: "Just created", tone: "plain" });
  if (candidate) {
    if (candidate.linked_before && sender) {
      notes.push({ text: `Linked to ${sender} before`, tone: "plain" });
    }
  } else if (!created) {
    notes.push({ text: "Picked from search", tone: "plain" });
  }
  if (transaction.attachment_count > 0) {
    const count = transaction.attachment_count;
    notes.push({
      text: `Already has ${count} ${count === 1 ? "document" : "documents"}`,
      tone: "plain",
    });
  }
  return (
    <span className="mt-0.5 flex flex-wrap gap-1.5">
      {candidate && <MatchBadge candidate={candidate} />}
      {notes.map((note) => (
        <span key={note.text} className={cn("rounded px-1.5 text-xs", toneClass[note.tone])}>
          {note.text}
        </span>
      ))}
    </span>
  );
}
