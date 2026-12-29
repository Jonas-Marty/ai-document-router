import { X } from "lucide-react";
import { useFormContext } from "react-hook-form";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useStatementImport } from "@/hooks/useStatementImport";
import { ApiError } from "@/services/api/errors";
import type { Document } from "@/services/api/types";
import type { ReviewFormValues } from "./reviewFormSchema";

/** Import a bank or card statement into Cash-Flow with Approve (SPEC 6.4e). On by itself for
 * a document read as a statement; for any other it stays one line, to switch on by hand. */
export function StatementPanel({ document }: { document: Document }) {
  const { register, watch, setValue } = useFormContext<ReviewFormValues>();
  const on = watch("importStatement");
  const removed = watch("removedNumbers");
  const statement = useStatementImport(document, {
    importStatement: on,
    statementAccountId: watch("statementAccountId"),
    removedNumbers: removed,
  });
  const { query, accounts, accountId, numbers } = statement;
  const account = accounts.find((a) => a.id === accountId);

  return (
    <section aria-label="Import statement into Cash-Flow" className="rounded-lg border">
      <label className="flex min-h-11 cursor-pointer items-center gap-3 px-4 py-2 text-sm font-semibold">
        <input
          type="checkbox"
          className="size-4 shrink-0 accent-primary"
          {...register("importStatement", {
            // Switching it off and on again starts over, with every number back.
            onChange: () => setValue("removedNumbers", []),
          })}
        />
        Import statement into Cash-Flow
      </label>
      {on && (
        <div className="space-y-4 px-4 pb-4">
          {query.isPending ? (
            <Skeleton className="h-11 w-full" />
          ) : query.isError ? (
            <div className="space-y-2">
              <p className="text-sm text-destructive">
                {query.error instanceof ApiError
                  ? query.error.message
                  : "Couldn't ask Cash-Flow for its accounts."}
              </p>
              <Button
                type="button"
                variant="outline"
                className="min-h-11 sm:min-h-9"
                onClick={() => query.refetch()}
              >
                Try again
              </Button>
            </div>
          ) : (
            <>
              <div className="space-y-1.5">
                <Label htmlFor="review-statement-account">Account</Label>
                <Select
                  value={accountId ?? ""}
                  onValueChange={(value) => {
                    // Radix reports "" when its hidden native select has no such option.
                    if (value) setValue("statementAccountId", value, { shouldDirty: true });
                  }}
                >
                  <SelectTrigger
                    id="review-statement-account"
                    className="min-h-11 w-full sm:min-h-9"
                    aria-invalid={statement.needsAccount}
                  >
                    <SelectValue placeholder="Choose an account" />
                  </SelectTrigger>
                  <SelectContent>
                    {accounts.map((a) => (
                      <SelectItem key={a.id} value={a.id}>
                        {[a.name, a.currency_code].filter(Boolean).join(" · ")}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              {numbers.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-sm text-muted-foreground">
                    Approve remembers {numbers.length === 1 ? "this number" : "these numbers"} for{" "}
                    {account?.name ?? "the account"}:
                  </p>
                  <ul className="flex flex-wrap gap-1.5">
                    {numbers.map((number) => (
                      <li
                        key={number}
                        className="flex max-w-full items-center rounded-md bg-muted pl-2.5 text-sm tabular-nums"
                      >
                        <span className="min-w-0 break-words">{number}</span>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="size-11 shrink-0 text-muted-foreground sm:size-8"
                          aria-label={`Don't remember ${number}`}
                          onClick={() => setValue("removedNumbers", [...removed, number])}
                        >
                          <X aria-hidden="true" />
                        </Button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
