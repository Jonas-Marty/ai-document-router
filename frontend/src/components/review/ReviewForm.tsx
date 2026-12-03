import { Check, Info, Lock, PenLine, RotateCcw } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Controller, useFormContext } from "react-hook-form";
import { FolderPickerBody } from "@/components/folders/FolderPickerBody";
import { DateInput } from "@/components/shared/DateInput";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useIsDesktop } from "@/hooks/useBreakpoint";
import { useDateFormat } from "@/hooks/useDateFormat";
import type { useFolderContext } from "@/hooks/useFolders";
import { useKnowledge, useKnownSenders } from "@/hooks/useKnowledge";
import { useSettings } from "@/hooks/useSettings";
import {
  FIELD_LABELS,
  NAME_FIELDS,
  type NameFieldKey,
  REQUIRED_FIELDS,
  trimStemOnBlur,
} from "@/lib/naming";
import { relativeTime } from "@/lib/relativeTime";
import { cn } from "@/lib/utils";
import type { Document } from "@/services/api/types";
import { ConfidenceBadge, isLowConfidence } from "./ConfidenceBadge";
import { ExtractedText } from "./ExtractedText";
import { effectiveName, type ReviewFormValues, rememberPrompts } from "./reviewFormSchema";
import { SiblingList } from "./SiblingList";

export interface ReviewFormProps {
  document: Document;
  folderContext: ReturnType<typeof useFolderContext>;
  /** The folder picker opens in the page, under Target folder (SPEC 8.5). Owned by the
   * page, which also opens it from the keyboard shortcut. */
  folderPickerOpen: boolean;
  onFolderPickerOpenChange: (open: boolean) => void;
  /** SPEC 8.3 item 5, placed between the folder and the siblings. */
  producedBy?: React.ReactNode;
}

function compileFilenamePattern(pattern: string | null): RegExp | null {
  if (!pattern) return null;
  try {
    return new RegExp(pattern);
  } catch {
    // A pattern that doesn't compile as a JS RegExp (e.g. a Python-only construct) can't be
    // checked client-side. SPEC 7.1 makes this warning-only anyway, so failing open (no
    // warning shown) is safe -- the backend never re-validates against filename_pattern, it's
    // purely a frontend hint.
    return null;
  }
}

/** One of the name's fields (SPEC 7.1a), trimmed on blur like the name itself. */
function NameFieldInput({ field, children }: { field: NameFieldKey; children?: ReactNode }) {
  const {
    register,
    setValue,
    formState: { errors },
  } = useFormContext<ReviewFormValues>();
  const registered = register(field);
  const error = errors[field];
  const id = `review-${field}`;
  const optional = !REQUIRED_FIELDS.has(field);

  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>
        {FIELD_LABELS[field]}
        {optional && <span className="font-normal text-muted-foreground"> (optional)</span>}
      </Label>
      <Input
        id={id}
        aria-invalid={!!error}
        {...registered}
        onBlur={(e) => {
          registered.onBlur(e);
          const trimmed = e.target.value.trim();
          if (trimmed !== e.target.value) {
            setValue(field, trimmed, { shouldValidate: true, shouldDirty: true });
          }
        }}
      />
      {error && <p className="text-sm text-destructive">{error.message}</p>}
      {children}
    </div>
  );
}

/** What a "Remember …" box does, behind an ⓘ: a tooltip on hover or focus on desktop, a
 * note that a tap opens under the box on a phone, where nothing hovers. */
function HelpTip({ label, children }: { label: string; children: string }) {
  const isDesktop = useIsDesktop();
  const [open, setOpen] = useState(false);
  const button = (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={label}
      aria-expanded={isDesktop ? undefined : open}
      className="size-11 shrink-0 text-muted-foreground sm:size-7"
      onClick={isDesktop ? undefined : () => setOpen((value) => !value)}
    >
      <Info aria-hidden="true" />
    </Button>
  );
  if (isDesktop) {
    return (
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>{button}</TooltipTrigger>
          <TooltipContent className="max-w-xs text-sm leading-snug">{children}</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
  }
  return (
    <>
      {button}
      {open && (
        <p role="note" className="basis-full rounded-md border border-border bg-muted p-3 text-sm">
          {children}
        </p>
      )}
    </>
  );
}

/** SPEC 8.3 4a. Unticked to start: nothing is learned that the owner did not ask for. */
function RememberCheckbox({
  field,
  children,
  help,
}: {
  field: "rememberSender" | "rememberAccount";
  children: ReactNode;
  help: { label: string; text: string };
}) {
  const { register } = useFormContext<ReviewFormValues>();
  return (
    <div className="flex flex-wrap items-center gap-x-1">
      <label className="flex min-h-11 min-w-0 items-center gap-2 text-sm break-all sm:min-h-7">
        <input type="checkbox" className="size-4 shrink-0 accent-primary" {...register(field)} />
        <span>{children}</span>
      </label>
      <HelpTip label={help.label}>{help.text}</HelpTip>
    </div>
  );
}

/** SPEC 8.3's field order 1-6 (item 5 comes in as `producedBy`) (order 7, the actions, lives in the sticky/inline action bar
 * that shares this form's react-hook-form instance via FormProvider -- see ReviewPage). */
export function ReviewForm({
  document,
  folderContext,
  folderPickerOpen,
  onFolderPickerOpenChange,
  producedBy,
}: ReviewFormProps) {
  const {
    control,
    watch,
    setValue,
    formState: { errors },
  } = useFormContext<ReviewFormValues>();
  const isDesktop = useIsDesktop();
  const format = useDateFormat();
  const changeFolderRef = useRef<HTMLButtonElement>(null);
  const pickerRef = useRef<HTMLElement>(null);
  const wasPickerOpen = useRef(folderPickerOpen);
  // Opened from the keyboard shortcut it may be below the fold; closed, focus goes back to
  // the button that opens it rather than to the page.
  useEffect(() => {
    if (folderPickerOpen) pickerRef.current?.scrollIntoView({ block: "nearest" });
    else if (wasPickerOpen.current) changeFolderRef.current?.focus();
    wasPickerOpen.current = folderPickerOpen;
  }, [folderPickerOpen]);
  const { data: settings } = useSettings();
  const template = useKnowledge().data?.name_template;
  const knownSenders = useKnownSenders().data;
  const values = watch();
  const folderPath = values.folderPath;
  const handWritten = values.handWritten;
  const name = effectiveName(values, template);
  // The fields in the order the name puts them; one the template leaves out is not asked for.
  const fieldOrder = template
    ? template.filter((key): key is NameFieldKey => key !== "date")
    : NAME_FIELDS;
  const asks = rememberPrompts(values, knownSenders);
  const sender = values.sender.trim();
  const account = values.account.trim();
  const suggested = folderPath !== "" && folderPath === document.proposal?.target_folder_path;

  const patternRe = useMemo(
    () => compileFilenamePattern(settings?.filename_pattern ?? null),
    [settings?.filename_pattern],
  );
  const patternMismatch = patternRe !== null && name.length > 0 && !patternRe.test(name);
  const collision = folderContext.data?.filename_collision ?? false;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        {document.proposal ? (
          <ConfidenceBadge score={document.proposal.confidence_score} />
        ) : document.proposal_error ? (
          <p className="text-sm text-destructive">{document.proposal_error}</p>
        ) : (
          <span />
        )}
        {/* Named, because beside an analysis error a bare "3 months ago" reads as the error's
            age rather than the scan's. */}
        <span className="shrink-0 text-xs text-muted-foreground">
          Scanned{" "}
          <time dateTime={document.scanned_at} title={format.dateTime(document.scanned_at)}>
            {relativeTime(document.scanned_at)}
          </time>
        </span>
      </div>

      {document.proposal && isLowConfidence(document.proposal.confidence_score) && (
        <div
          role="alert"
          className="rounded-md border border-amber-600/30 bg-amber-100 px-3 py-2 text-sm text-amber-900 dark:border-amber-400/30 dark:bg-amber-950 dark:text-amber-200"
        >
          Low confidence — check the folder and date.
        </div>
      )}

      {settings?.store_ocr_text && document.ocr_status === "ready" && (
        <p className="text-sm text-muted-foreground">
          This scan had no text layer, so a searchable copy is filed in its place. The pages are
          unchanged — only invisible text is added.
        </p>
      )}
      {document.ocr_status === "failed" && document.ocr_error && (
        <p className="text-sm text-amber-600 dark:text-amber-400">
          Couldn't make this scan searchable: {document.ocr_error} It will be filed as it is.
        </p>
      )}

      <NamePanel
        name={name}
        extension={document.extension}
        collision={collision}
        patternMismatch={patternMismatch}
        patternChecked={patternRe !== null}
        hint={settings?.filename_pattern_hint ?? null}
      />

      <div className="space-y-1.5">
        <Label htmlFor="review-document-date">Document date</Label>
        <Controller
          control={control}
          name="documentDate"
          render={({ field }) => (
            <DateInput
              id="review-document-date"
              ref={field.ref}
              value={field.value}
              onChange={field.onChange}
              onBlur={field.onBlur}
              aria-invalid={!!errors.documentDate}
            />
          )}
        />
        {errors.documentDate ? (
          <p className="text-sm text-destructive">{errors.documentDate.message}</p>
        ) : (
          handWritten && (
            <p className="text-sm text-muted-foreground">
              Saved with the document. While the name is hand-written, it no longer changes the
              name.
            </p>
          )
        )}
      </div>

      {/* Disabled rather than hidden: what the name was built from stays in view, and Rebuild
          brings it back as it was. */}
      <fieldset
        disabled={handWritten}
        className={cn(
          "min-w-0",
          handWritten && "rounded-md border border-dashed border-border px-3 pt-1 pb-3",
        )}
      >
        {handWritten && (
          <legend className="flex items-center gap-1.5 px-1 text-sm text-muted-foreground">
            <Lock className="size-3.5" aria-hidden="true" />
            Not used while the name is hand-written
          </legend>
        )}
        <div className="grid gap-3 sm:grid-cols-2">
          {fieldOrder.map((key) => (
            <NameFieldInput key={key} field={key}>
              {key === "sender" && asks.sender && (
                <RememberCheckbox
                  field="rememberSender"
                  help={{
                    label: "What remembering a sender does",
                    text: `Adds “${sender}” to your known senders. When a later document mentions ${sender}, the AI is told to write the sender exactly as “${sender}”, so the same company always gets the same name. Rename or remove it any time under Archive knowledge.`,
                  }}
                >
                  Remember “{sender}” as a sender
                </RememberCheckbox>
              )}
              {key === "account" && asks.account && (
                <RememberCheckbox
                  field="rememberAccount"
                  help={{
                    label: "What remembering an account does",
                    text: `Remembers ${account} as an account with ${sender}. When a later document shows the same account number, the AI is told to copy it exactly as written here. Remove it any time under Archive knowledge.`,
                  }}
                >
                  Remember {account} for {sender}
                </RememberCheckbox>
              )}
            </NameFieldInput>
          ))}
        </div>
      </fieldset>

      <div className="space-y-1.5">
        {folderPickerOpen ? (
          <section
            ref={pickerRef}
            aria-labelledby="review-folder-label"
            className="flex h-[32rem] flex-col overflow-hidden rounded-lg border border-border"
          >
            <div className="space-y-0.5 border-b border-border p-3">
              <p id="review-folder-label" className="text-sm font-medium">
                Target folder
              </p>
              <p className="font-mono text-sm break-all">
                {folderPath || "Choose a folder"}
                {suggested && (
                  <span className="ml-2 font-sans text-xs text-muted-foreground">Suggested</span>
                )}
              </p>
            </div>
            <FolderPickerBody
              inline
              value={folderPath}
              enableKeyboardNav={isDesktop}
              onSelect={(path) =>
                setValue("folderPath", path, { shouldValidate: true, shouldDirty: true })
              }
              onCancel={() => onFolderPickerOpenChange(false)}
            />
          </section>
        ) : (
          <>
            <Label htmlFor="review-folder">Target folder</Label>
            <button
              ref={changeFolderRef}
              id="review-folder"
              type="button"
              aria-expanded={false}
              onClick={() => onFolderPickerOpenChange(true)}
              className="flex w-full min-h-11 items-center justify-between gap-2 rounded-lg border border-input bg-transparent px-2.5 py-1.5 text-left font-mono text-sm transition-colors hover:bg-accent/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="min-w-0 truncate">{folderPath || "Choose a folder"}</span>
              <span className="shrink-0 font-sans text-xs text-muted-foreground">Change</span>
            </button>
          </>
        )}
        {errors.folderPath && (
          <p className="text-sm text-destructive">{errors.folderPath.message}</p>
        )}
      </div>

      {producedBy}
      <ExtractedText document={document} />

      <div className="space-y-1.5">
        <Label>Files already in this folder</Label>
        <SiblingList query={folderContext} />
      </div>
    </div>
  );
}

/** The name the file gets, first and largest (SPEC 8.3 item 2). Built from the fields until
 * it is typed in; typing makes it hand-written, and Rebuild gives it back to the fields. */
function NamePanel({
  name,
  extension,
  collision,
  patternMismatch,
  patternChecked,
  hint,
}: {
  name: string;
  extension: string;
  collision: boolean;
  patternMismatch: boolean;
  patternChecked: boolean;
  hint: string | null;
}) {
  const {
    register,
    setValue,
    watch,
    formState: { errors },
  } = useFormContext<ReviewFormValues>();
  const handWritten = watch("handWritten");
  const registered = register("name");
  const options = { shouldValidate: true, shouldDirty: true };

  return (
    <section
      className={cn(
        "space-y-2 rounded-lg border bg-card p-3 sm:p-4",
        handWritten ? "border-amber-600/60 dark:border-amber-500/60" : "border-border",
      )}
    >
      <div className="flex items-baseline justify-between gap-2">
        <Label htmlFor="review-name" className="text-xs font-semibold tracking-wide uppercase">
          File name
        </Label>
        {handWritten ? (
          <span className="flex items-center gap-1 text-xs font-medium text-amber-700 dark:text-amber-400">
            <PenLine className="size-3.5" aria-hidden="true" />
            Written by hand
          </span>
        ) : (
          <span className="text-xs text-muted-foreground">Built from the fields below</span>
        )}
      </div>
      <div className="flex flex-col overflow-hidden rounded-md border border-input bg-background focus-within:ring-2 focus-within:ring-ring sm:flex-row sm:items-stretch">
        <textarea
          id="review-name"
          rows={1}
          // Grows to fit, so a long name wraps on a phone instead of scrolling out of view.
          className="field-sizing-content min-h-11 min-w-0 flex-1 resize-none bg-transparent px-3 py-2 font-mono text-base font-medium outline-none sm:text-lg"
          aria-invalid={!!errors.name || collision}
          spellCheck={false}
          name={registered.name}
          ref={registered.ref}
          value={name}
          onChange={(e) => {
            // A name is one line: a pasted line break becomes a space.
            setValue("name", e.target.value.replace(/[\r\n]+/g, " "), options);
            if (!handWritten) setValue("handWritten", true, options);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.preventDefault();
          }}
          onBlur={(e) => {
            registered.onBlur(e);
            if (!handWritten) return;
            const trimmed = trimStemOnBlur(e.target.value);
            if (trimmed !== e.target.value) setValue("name", trimmed, options);
          }}
        />
        <span className="self-end px-3 pb-2 font-mono text-sm text-muted-foreground sm:flex sm:items-center sm:self-auto sm:border-l sm:border-border sm:bg-muted sm:pb-0">
          {extension}
        </span>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 text-sm">
          {errors.name ? (
            <p className="text-destructive">{errors.name.message}</p>
          ) : collision ? (
            <p className="text-destructive">
              A file named "{name}
              {extension}" already exists in this folder. Choose a different name.
            </p>
          ) : patternMismatch ? (
            // The hint is often the full naming guide the model is also given; a paragraph of
            // amber under the field buries the form, so it stays one click away.
            <details className="text-amber-600 dark:text-amber-400">
              <summary className="cursor-pointer">
                This name doesn't match your naming pattern.
                {hint && " Show the pattern"}
              </summary>
              {hint && <p className="mt-1 whitespace-pre-wrap">{hint}</p>}
            </details>
          ) : patternChecked && name ? (
            <p className="flex items-center gap-1.5 text-green-700 dark:text-green-400">
              <Check className="size-4" aria-hidden="true" />
              Matches your naming pattern
            </p>
          ) : null}
        </div>
        {handWritten ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-11 w-full sm:h-8 sm:w-auto"
            onClick={() => setValue("handWritten", false, options)}
          >
            <RotateCcw aria-hidden="true" />
            Rebuild from the fields
          </Button>
        ) : (
          <p className="text-sm text-muted-foreground">Type in it to write the name yourself.</p>
        )}
      </div>
    </section>
  );
}
