import { zodResolver } from "@hookform/resolvers/zod";
import { ChevronDown } from "lucide-react";
import { useEffect, useMemo } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useUpdateSettings } from "@/hooks/useSettings";
import { DATE_FORMAT_PRESETS, formatTimestampDate } from "@/lib/dateFormat";
import { ApiError } from "@/services/api/errors";
import type { Settings } from "@/services/api/types";
import { SectionCard } from "./SectionCard";
import { type DisplayFormValues, displayFormSchema } from "./settingsSchemas";

/** How dates are shown and typed everywhere in the app (SPEC 8.7), whatever the browser's
 * locale. A combo box: type any format, or pick a common one from the menu. Same dirty/save/
 * discard shape as AnalysisSection; Save stays off while the format cannot be used. */
export function DisplaySection({
  settings,
  onDirtyChange,
}: {
  settings: Settings;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const updateSettings = useUpdateSettings();
  const values = useMemo(() => toFormValues(settings), [settings]);
  const methods = useForm<DisplayFormValues>({
    resolver: zodResolver(displayFormSchema),
    mode: "onChange",
    values,
    resetOptions: { keepDirtyValues: true },
  });
  const {
    register,
    handleSubmit,
    setValue,
    watch,
    formState: { errors, isDirty },
  } = methods;
  const today = useMemo(() => new Date().toISOString(), []);
  const pattern = (watch("date_format") ?? "").trim();

  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);

  function onSubmit(form: DisplayFormValues) {
    updateSettings.mutate(
      { ...settings, date_format: form.date_format.trim() },
      {
        onSuccess: (saved) => {
          methods.reset(toFormValues(saved), { keepDirtyValues: false });
          toast.success("Date format saved");
        },
        onError: (error) => {
          toast.error(error instanceof ApiError ? error.message : "Couldn't save the settings.");
        },
      },
    );
  }

  return (
    <form onSubmit={handleSubmit(onSubmit)}>
      <SectionCard
        title="Display"
        isDirty={isDirty}
        isSaving={updateSettings.isPending}
        canSave={!errors.date_format}
        onDiscard={() => methods.reset(values, { keepDirtyValues: false })}
      >
        <div className="space-y-1.5">
          <Label htmlFor="date_format">Date format</Label>
          <div className="flex gap-1">
            <Input
              id="date_format"
              className="font-mono sm:w-56"
              autoComplete="off"
              spellCheck={false}
              aria-invalid={!!errors.date_format}
              aria-describedby="date_format-help"
              {...register("date_format")}
            />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  className="size-11 shrink-0 sm:size-8"
                  aria-label="Common date formats"
                >
                  <ChevronDown aria-hidden="true" />
                </Button>
              </DropdownMenuTrigger>
              {/* As wide as its entries, not as the icon button that opens it. */}
              <DropdownMenuContent align="end" className="w-auto">
                {DATE_FORMAT_PRESETS.map((preset) => (
                  <DropdownMenuItem
                    key={preset}
                    className="justify-between gap-6 whitespace-nowrap"
                    onSelect={() =>
                      setValue("date_format", preset, { shouldDirty: true, shouldValidate: true })
                    }
                  >
                    <span className="font-mono">{preset}</span>
                    <span className="text-muted-foreground">
                      {formatTimestampDate(today, preset)}
                    </span>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          {errors.date_format ? (
            <p className="text-sm text-destructive">{errors.date_format.message}</p>
          ) : (
            <p id="date_format-help" className="text-sm text-muted-foreground">
              Today:{" "}
              <span className="font-medium text-foreground">
                {formatTimestampDate(today, pattern)}
              </span>
              . Used for every date the app shows or asks for, instead of your browser's setting.
              Write the year as yyyy or yy, the month as MM or M, and the day as dd or d; anything
              else between them, like . - / or a space, is kept as it is.
            </p>
          )}
        </div>
      </SectionCard>
    </form>
  );
}

function toFormValues(settings: Settings): DisplayFormValues {
  return { date_format: settings.date_format };
}
