import { zodResolver } from "@hookform/resolvers/zod";
import { Loader2 } from "lucide-react";
import { forwardRef, useEffect, useMemo } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useCashflowAccounts,
  useCashflowSettings,
  useDisconnectCashflow,
  useTestCashflow,
  useUpdateCashflowSettings,
} from "@/hooks/useCashflow";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api/errors";
import type { CashflowSettings, CashflowSettingsWrite } from "@/services/api/types";
import { SectionCard } from "./SectionCard";
import { type CashflowFormValues, cashflowFormSchema } from "./settingsSchemas";

function formValuesOf(settings: CashflowSettings | undefined): CashflowFormValues {
  return {
    base_url: settings?.base_url ?? "",
    token: "",
    days_before: String(settings?.days_before ?? 3),
    days_after: String(settings?.days_after ?? 45),
    preselect: settings?.preselect ?? true,
    close_amounts: settings?.close_amounts ?? true,
    account_ids: settings?.account_ids ?? [],
  };
}

/** The owner's Cash-Flow: while reviewing, suggest the transaction a document belongs to, and
 * link the filed document to the one picked.
 *
 * CLAUDE.md rule 5: the token is write-only. The field always starts empty, and an empty field
 * on save or test means "use the stored one", never "clear it". */
export function CashflowSection({ onDirtyChange }: { onDirtyChange: (dirty: boolean) => void }) {
  const cashflow = useCashflowSettings();
  const update = useUpdateCashflowSettings();
  const disconnect = useDisconnectCashflow();
  const test = useTestCashflow();
  const tokenSet = cashflow.data?.token_set === true;
  const connected = tokenSet && !!cashflow.data?.base_url;
  const accounts = useCashflowAccounts(connected);

  const values = useMemo(() => formValuesOf(cashflow.data), [cashflow.data]);
  const {
    register,
    control,
    handleSubmit,
    getValues,
    reset,
    setError,
    formState: { errors, isDirty },
  } = useForm<CashflowFormValues>({
    resolver: zodResolver(cashflowFormSchema),
    values,
    resetOptions: { keepDirtyValues: true },
  });

  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);

  function toBody(form: CashflowFormValues): CashflowSettingsWrite {
    const token = form.token.trim();
    return {
      base_url: form.base_url.trim(),
      ...(token ? { token } : {}),
      days_before: Number(form.days_before),
      days_after: Number(form.days_after),
      preselect: form.preselect,
      close_amounts: form.close_amounts,
      account_ids: form.account_ids,
    };
  }

  /** The server only sends the saved token to the URL it was saved with (it would hand it to
   * any server otherwise), so a changed URL needs the token typed again. */
  function tokenMissing(form: CashflowFormValues): boolean {
    if (form.token.trim()) return false;
    if (!tokenSet) {
      setError("token", { message: "Enter an API token." });
      return true;
    }
    const saved = (cashflow.data?.base_url ?? "").replace(/\/+$/, "");
    if (form.base_url.trim().replace(/\/+$/, "") !== saved) {
      setError("token", { message: "Enter the API token again for a different Cash-Flow URL." });
      return true;
    }
    return false;
  }

  function onSubmit(form: CashflowFormValues) {
    if (tokenMissing(form)) return;
    test.reset();
    update.mutate(toBody(form), {
      onSuccess: (saved) => reset(formValuesOf(saved), { keepDirtyValues: false }),
      onError: (error) => {
        toast.error(error instanceof ApiError ? error.message : "Couldn't save the connection.");
      },
    });
  }

  function onTest() {
    const form = getValues();
    if (tokenMissing(form)) return;
    const token = form.token.trim();
    test.mutate({ base_url: form.base_url.trim(), ...(token ? { token } : {}) });
  }

  function onDisconnect() {
    disconnect.mutate(undefined, {
      onSuccess: (saved) => {
        test.reset();
        reset(formValuesOf(saved), { keepDirtyValues: false });
      },
      onError: (error) => {
        toast.error(error instanceof ApiError ? error.message : "Couldn't disconnect.");
      },
    });
  }

  if (cashflow.isLoading) return <Skeleton className="h-64 w-full" />;
  if (cashflow.isError) {
    return (
      <ErrorState
        message={
          cashflow.error instanceof ApiError
            ? cashflow.error.message
            : "Couldn't load the Cash-Flow connection."
        }
        onRetry={() => cashflow.refetch()}
      />
    );
  }

  return (
    <form onSubmit={handleSubmit(onSubmit)}>
      <SectionCard
        title="Cash-Flow"
        isDirty={isDirty}
        isSaving={update.isPending}
        onDiscard={() => reset(values, { keepDirtyValues: false })}
      >
        <span
          className={cn(
            "inline-block rounded-full border px-2 py-0.5 text-xs",
            connected
              ? "border-green-200 bg-green-50 text-green-800 dark:border-green-900 dark:bg-green-950 dark:text-green-300"
              : "border-border bg-muted text-muted-foreground",
          )}
        >
          {connected ? "Connected" : "Not connected"}
        </span>
        <p className="text-sm text-muted-foreground">
          While you review, suggest the Cash-Flow transaction a document belongs to, and link the
          filed document to the one you pick. Create a separate API token in Cash-Flow under
          Settings → API tokens.
        </p>
        <div className="space-y-1.5">
          <Label htmlFor="cashflow_base_url">Server URL</Label>
          <Input
            id="cashflow_base_url"
            className="font-mono"
            placeholder="https://cash-flow.example.com"
            aria-invalid={!!errors.base_url}
            {...register("base_url")}
          />
          {errors.base_url && <p className="text-sm text-destructive">{errors.base_url.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="cashflow_token">API token</Label>
          <Input
            id="cashflow_token"
            type="password"
            autoComplete="new-password"
            placeholder={tokenSet ? "••••••••  (saved)" : ""}
            aria-invalid={!!errors.token || test.isError}
            {...register("token")}
          />
          {errors.token ? (
            <p className="text-sm text-destructive">{errors.token.message}</p>
          ) : (
            tokenSet && (
              <p className="text-sm text-muted-foreground">
                Leave blank to keep the current token.
              </p>
            )
          )}
        </div>
        <div className="space-y-2">
          <Button type="button" variant="outline" disabled={test.isPending} onClick={onTest}>
            {test.isPending && <Loader2 className="animate-spin" />}
            Test connection
          </Button>
          {test.isSuccess && (
            <p className="text-sm text-green-700 dark:text-green-400">
              Reached Cash-Flow · {test.data.account_count}{" "}
              {test.data.account_count === 1 ? "account" : "accounts"}.
            </p>
          )}
          {test.isError && (
            <p className="text-sm text-destructive">
              {test.error instanceof ApiError ? test.error.message : "Couldn't reach Cash-Flow."}
            </p>
          )}
        </div>

        <div className="space-y-4 border-t border-border pt-4">
          <p className="text-sm font-semibold">Suggestions</p>
          <div className="space-y-1.5">
            <p className="text-sm font-medium">Payment window</p>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label htmlFor="cashflow_days_before" className="font-normal text-muted-foreground">
                  Days before
                </Label>
                <Input
                  id="cashflow_days_before"
                  inputMode="numeric"
                  aria-invalid={!!errors.days_before}
                  {...register("days_before")}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="cashflow_days_after" className="font-normal text-muted-foreground">
                  Days after
                </Label>
                <Input
                  id="cashflow_days_after"
                  inputMode="numeric"
                  aria-invalid={!!errors.days_after}
                  {...register("days_after")}
                />
              </div>
            </div>
            {(errors.days_before || errors.days_after) && (
              <p className="text-sm text-destructive">
                {errors.days_before?.message ?? errors.days_after?.message}
              </p>
            )}
            <p className="text-sm text-muted-foreground">
              Counted from the document date. When a bill shows a later due date, the window runs to
              the due date.
            </p>
          </div>
          <CheckboxRow
            id="cashflow_preselect"
            label="Preselect a single exact match"
            help="Approve then links it unless you choose otherwise. With two or more matches nothing is preselected."
            {...register("preselect")}
          />
          <CheckboxRow
            id="cashflow_close_amounts"
            label="Suggest close amounts"
            help="When nothing matches to the cent, show payments within 3%, for bills with fees or rounding."
            {...register("close_amounts")}
          />
          {connected && (
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Accounts to search</legend>
              <p className="text-sm text-muted-foreground">None ticked searches all of them.</p>
              {accounts.isLoading ? (
                <Skeleton className="h-16 w-full" />
              ) : accounts.isError ? (
                <p className="text-sm text-destructive">
                  {accounts.error instanceof ApiError
                    ? accounts.error.message
                    : "Couldn't load the accounts."}
                </p>
              ) : (
                <Controller
                  control={control}
                  name="account_ids"
                  render={({ field }) => (
                    <div className="grid gap-1 sm:grid-cols-2">
                      {(accounts.data ?? []).map((account) => (
                        <label
                          key={account.id}
                          className="flex min-h-11 items-center gap-3 text-sm sm:min-h-8"
                        >
                          <input
                            type="checkbox"
                            className="size-4 shrink-0 accent-primary"
                            checked={field.value.includes(account.id)}
                            onChange={(e) =>
                              field.onChange(
                                e.target.checked
                                  ? [...field.value, account.id]
                                  : field.value.filter((id) => id !== account.id),
                              )
                            }
                          />
                          {account.name}
                        </label>
                      ))}
                    </div>
                  )}
                />
              )}
            </fieldset>
          )}
        </div>

        {connected && (
          <div className="border-t border-border pt-3">
            <Button
              type="button"
              variant="ghost"
              className="min-h-11 px-2 text-destructive hover:text-destructive sm:min-h-9"
              disabled={disconnect.isPending}
              onClick={onDisconnect}
            >
              Disconnect
            </Button>
          </div>
        )}
      </SectionCard>
    </form>
  );
}

/** A native checkbox with its label and what it does, as the OCR section has it. */
const CheckboxRow = forwardRef<
  HTMLInputElement,
  { id: string; label: string; help: string } & React.InputHTMLAttributes<HTMLInputElement>
>(function CheckboxRow({ id, label, help, ...input }, ref) {
  return (
    <div className="flex items-start gap-3">
      <input
        ref={ref}
        id={id}
        type="checkbox"
        className="mt-0.5 size-4 shrink-0 accent-primary"
        {...input}
      />
      <div className="space-y-1">
        <Label htmlFor={id}>{label}</Label>
        <p className="text-sm text-muted-foreground">{help}</p>
      </div>
    </div>
  );
});
