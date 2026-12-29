import { Check, FolderOpen, Info, Lock, PenLine, RotateCcw } from "lucide-react";
import { forwardRef, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Controller, useFormContext } from "react-hook-form";
import { FolderPickerBody } from "@/components/folders/FolderPickerBody";
import { DateInput } from "@/components/shared/DateInput";
import { SuggestionInput } from "@/components/shared/SuggestionInput";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useIsDesktop } from "@/hooks/useBreakpoint";
import { useCashflowSettings } from "@/hooks/useCashflow";
import { useDateFormat } from "@/hooks/useDateFormat";
import { useCreateFolderPath, type useFolderContext, useFolderTree } from "@/hooks/useFolders";
import { useKnowledge, useKnownSenders, useUsedNameFields } from "@/hooks/useKnowledge";
import { useSettings } from "@/hooks/useSettings";
import type { HighlightField } from "@/lib/fieldMatch";
import { matchFolderSuggestions, parentForSuggestions, tidyFolderPath } from "@/lib/folderPath";
import { isSuggestedField, matchNameSuggestions, type SuggestedField } from "@/lib/nameSuggestions";
import {
  FIELD_LABELS,
  NAME_FIELDS,
  type NameFieldKey,
  REQUIRED_FIELDS,
  trimStemOnBlur,
} from "@/lib/naming";
import { relativeTime } from "@/lib/relativeTime";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api/errors";
import type { Document, DocumentStatus, SameFile } from "@/services/api/types";
import { CashflowPanel, PaymentFields } from "./CashflowPanel";
import { ConfidenceBadge, isLowConfidence } from "./ConfidenceBadge";
import { ExtractedText } from "./ExtractedText";
import { FolderPathInput } from "./FolderPathInput";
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
  /** Which filled-in fields were found in the document; null when that isn't known. */
  fieldsFound?: Partial<Record<HighlightField, boolean>> | null;
}

/** The field's colour on the page, by its label. Shown only once it was found there. */
function FoundDot({ found, field }: { found: boolean | undefined; field: HighlightField }) {
  if (!found) return null;
  return <span className="field-dot" data-field={field} aria-hidden="true" />;
}

/** Only the exception is spelled out: a value found on the page needs no note. */
function NotOnPage({ found }: { found: boolean | undefined }) {
  if (found !== false) return null;
  return <p className="text-sm text-muted-foreground">Not on page</p>;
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

/** Why a typed folder can't be used, from the folder check's error. The allowed folders are
 * named, since a path outside them is usually a mistyped first segment. */
function folderProblemOf(error: unknown, allowedRoots: string[] | undefined): string | null {
  if (!(error instanceof ApiError)) return null;
  if (error.code === "outside_allowed_roots") {
    const roots = allowedRoots?.length ? `: ${allowedRoots.join(", ")}` : "";
    return `This folder is outside the folders you allowed in Settings${roots}.`;
  }
  if (error.code === "validation_error") return error.message;
  return null;
}

/** The folders a typed path would need, each new level under the one before, and the button
 * that makes them. Approve waits for this rather than creating them itself, so a typo can't
 * quietly add a folder. */
function MissingFolders({
  folders,
  onCreated,
  onBrowse,
}: {
  folders: string[];
  onCreated: () => void;
  onBrowse: () => void;
}) {
  const createPath = useCreateFolderPath();
  const target = folders.at(-1) ?? "";
  const first = folders[0] ?? "";
  const existing = first.slice(0, first.lastIndexOf("/")) || "/";
  const count = folders.length === 1 ? "1 folder" : `${folders.length} folders`;

  return (
    <div
      role="status"
      className="space-y-2.5 rounded-lg border border-amber-600/30 bg-amber-50 p-3 text-amber-900 dark:border-amber-400/30 dark:bg-amber-950 dark:text-amber-200"
    >
      <p className="text-sm font-medium">{count} would need to be created</p>
      <ul className="space-y-0.5 font-mono text-sm">
        <li className="text-muted-foreground">{existing}</li>
        {folders.map((path, depth) => (
          <li key={path} style={{ paddingLeft: `${depth + 1}rem` }} className="break-all">
            + {path.slice(path.lastIndexOf("/") + 1)}
          </li>
        ))}
      </ul>
      {createPath.isError && (
        <p className="text-sm text-destructive">
          {createPath.error instanceof ApiError
            ? createPath.error.message
            : "Couldn't create the folders."}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          className="min-h-11 sm:min-h-9"
          disabled={createPath.isPending}
          onClick={() => createPath.mutate({ path: target }, { onSuccess: onCreated })}
        >
          {createPath.isPending ? "Creating…" : `Create ${count}`}
        </Button>
        <Button type="button" variant="outline" className="min-h-11 sm:min-h-9" onClick={onBrowse}>
          Browse instead
        </Button>
      </div>
    </div>
  );
}

/** A name field that suggests the values used before, as the target folder does (SPEC 8.3). */
const SuggestedNameInput = forwardRef<
  HTMLInputElement,
  Omit<React.ComponentProps<"input">, "id" | "value"> & { id: string; field: SuggestedField }
>(function SuggestedNameInput({ field, ...inputProps }, ref) {
  const { setValue, watch } = useFormContext<ReviewFormValues>();
  const [open, setOpen] = useState(false);
  const used = useUsedNameFields().data;
  const [value, sender] = watch([field, "sender"]);
  const suggestions = useMemo(
    () => matchNameSuggestions(field, value, sender, used ?? []),
    [field, value, sender, used],
  );
  return (
    <SuggestionInput
      {...inputProps}
      ref={ref}
      value={value}
      suggestions={suggestions}
      listLabel={`${FIELD_LABELS[field]}s used before`}
      open={open}
      onOpenChange={setOpen}
      onAccept={(accepted) =>
        setValue(field, accepted, { shouldValidate: true, shouldDirty: true })
      }
      listClassName="right-0"
      autoComplete="off"
    />
  );
});

/** One of the name's fields (SPEC 7.1a), trimmed on blur like the name itself. */
function NameFieldInput({
  field,
  found,
  children,
}: {
  field: NameFieldKey;
  found?: boolean;
  children?: ReactNode;
}) {
  const {
    register,
    setValue,
    formState: { errors },
  } = useFormContext<ReviewFormValues>();
  const registered = register(field);
  const error = errors[field];
  const id = `review-${field}`;
  const optional = !REQUIRED_FIELDS.has(field);
  const inputProps = {
    id,
    "aria-invalid": !!error,
    ...registered,
    onBlur: (e: React.FocusEvent<HTMLInputElement>) => {
      registered.onBlur(e);
      const trimmed = e.target.value.trim();
      if (trimmed !== e.target.value) {
        setValue(field, trimmed, { shouldValidate: true, shouldDirty: true });
      }
    },
  };

  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>
        <FoundDot found={found} field={field} />
        {FIELD_LABELS[field]}
        {optional && <span className="font-normal text-muted-foreground"> (optional)</span>}
      </Label>
      {isSuggestedField(field) ? (
        <SuggestedNameInput {...inputProps} field={field} />
      ) : (
        <Input {...inputProps} />
      )}
      {error ? (
        <p className="text-sm text-destructive">{error.message}</p>
      ) : (
        <NotOnPage found={found} />
      )}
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
  fieldsFound = null,
}: ReviewFormProps) {
  const {
    control,
    register,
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
  const cashflow = useCashflowSettings().data;
  const cashflowConnected = !!cashflow?.base_url && !!cashflow.token_set;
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

  // Only what the check says about the path typed now: an answer for an earlier keystroke
  // would list the wrong folders.
  const tidiedFolderPath = tidyFolderPath(folderPath);
  const context = folderContext.data?.path === tidiedFolderPath ? folderContext.data : undefined;
  const missingFolders = context && !context.exists ? context.missing_folders : [];
  const folderProblem = folderProblemOf(folderContext.error, settings?.allowed_root_folders);
  const suggestionTree = useFolderTree(parentForSuggestions(folderPath), {
    enabled: folderPath.trim() !== "" && !folderPickerOpen,
  });
  const suggestions = matchFolderSuggestions(folderPath, suggestionTree.data ?? []);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  // While the list shows, the path is still being typed: "Q would be created" is premature
  // and the box would sit under the list.
  const suggestionsShowing = suggestionsOpen && suggestions.length > 0;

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

      {document.same_file_as && <SameFileNote earlier={document.same_file_as} />}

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
        <Label htmlFor="review-document-date">
          <FoundDot found={fieldsFound?.documentDate} field="documentDate" />
          Document date
        </Label>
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
        ) : handWritten ? (
          <p className="text-sm text-muted-foreground">
            Saved with the document. While the name is hand-written, it no longer changes the name.
          </p>
        ) : (
          <NotOnPage found={fieldsFound?.documentDate} />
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
            <NameFieldInput key={key} field={key} found={fieldsFound?.[key]}>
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

      {cashflowConnected && <PaymentFields />}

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
            <div className="flex gap-2">
              <FolderPathInput
                id="review-folder"
                value={folderPath}
                suggestions={suggestions}
                open={suggestionsOpen}
                onOpenChange={setSuggestionsOpen}
                onAccept={(path) =>
                  setValue("folderPath", path, { shouldValidate: true, shouldDirty: true })
                }
                // On a phone the list also spans the browse button beside the field.
                listClassName="-right-13 sm:right-0"
                autoComplete="off"
                spellCheck={false}
                placeholder="/Documents/…"
                aria-invalid={folderProblem !== null || errors.folderPath !== undefined}
                className="min-h-11"
                {...register("folderPath", {
                  // Pasted paths arrive with back slashes or a trailing slash; show the path
                  // as it will be filed once the person moves on.
                  onBlur: (event: React.FocusEvent<HTMLInputElement>) => {
                    const tidied = tidyFolderPath(event.target.value);
                    if (tidied !== event.target.value) {
                      setValue("folderPath", tidied, { shouldValidate: true, shouldDirty: true });
                    }
                  },
                })}
              />
              <button
                ref={changeFolderRef}
                type="button"
                aria-expanded={false}
                aria-label="Browse folders"
                onClick={() => onFolderPickerOpenChange(true)}
                className="flex min-h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-lg border border-input bg-transparent px-3 text-sm font-medium transition-colors hover:bg-accent/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <FolderOpen className="size-4" aria-hidden="true" />
                <span className="hidden sm:inline">Browse</span>
              </button>
            </div>
          </>
        )}
        {folderProblem && <p className="text-sm text-destructive">{folderProblem}</p>}
        {!folderPickerOpen && !suggestionsShowing && missingFolders.length > 0 && (
          <MissingFolders
            folders={missingFolders}
            onCreated={() => folderContext.refetch()}
            onBrowse={() => onFolderPickerOpenChange(true)}
          />
        )}
        {errors.folderPath && (
          <p className="text-sm text-destructive">{errors.folderPath.message}</p>
        )}
      </div>

      {cashflowConnected && <CashflowPanel documentId={document.id} />}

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

const SAME_FILE_WHERE: Record<DocumentStatus, (path: string) => string> = {
  moved: (path) => `filed as ${path}`,
  trashed: () => "which went to the trash",
  pending: () => "which is still in the inbox",
  skipped: () => "which is still in the inbox",
  dismissed: () => "which was set aside",
  failed: () => "whose filing failed",
};

/** The same bytes were found before. Usually a scan synced twice, so the likely next step is
 * Trash; the proposal is the earlier one's, reused rather than asked for again. */
function SameFileNote({ earlier }: { earlier: SameFile }) {
  const format = useDateFormat();
  return (
    <div
      role="status"
      className="rounded-md border border-amber-600/30 bg-amber-100 px-3 py-2 text-sm text-amber-900 dark:border-amber-400/30 dark:bg-amber-950 dark:text-amber-200"
    >
      Same file as one found on {format.dayOf(earlier.discovered_at)},{" "}
      <span className="break-words">{SAME_FILE_WHERE[earlier.status](earlier.path)}</span>.
    </div>
  );
}
