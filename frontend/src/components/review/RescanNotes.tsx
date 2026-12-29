import { Copy, ExternalLink } from "lucide-react";
import type { ReactNode } from "react";
import { useDateFormat } from "@/hooks/useDateFormat";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { similarContentUrl, useSimilarDocuments, useSimilarNames } from "@/hooks/useDocument";
import { cn } from "@/lib/utils";
import type {
  Document,
  DocumentStatus,
  SameFile,
  SimilarDocument,
  SimilarNamesQuery,
} from "@/services/api/types";

/** SPEC 7.4a: what this document may be a second copy of, each openable in its own tab. Only
 * ever a note: nothing is blocked, and nothing is said while a check runs or if it fails. */
export function RescanNotes({
  document,
  folderPath,
  name,
  sender,
}: {
  document: Document;
  folderPath: string;
  name: string;
  /** Empty when the name is hand-written: the fields no longer say what it is made of. */
  sender: string;
}) {
  const format = useDateFormat();
  const sameFile = document.same_file_as;
  const similar = useSimilarDocuments(document).data ?? [];
  // One key, so typing in the name and the folder settles into one request.
  const typed = useDebouncedValue(JSON.stringify({ folder_path: folderPath, name, sender }), 300);
  const names = useSimilarNames(document.id, JSON.parse(typed) as SimilarNamesQuery).data ?? [];

  return (
    <>
      {sameFile && (
        <Note
          title="Same file as an earlier one"
          body={
            sameFile.gone
              ? `Found on ${format.dayOf(sameFile.discovered_at)}. ${ONLY_COPY}`
              : `Found on ${format.dayOf(sameFile.discovered_at)}${SAME_FILE_STATE[sameFile.status]}`
          }
        >
          <EarlierDocument file={{ ...sameFile, filed_at: null }} />
        </Note>
      )}
      {similar.length > 0 && (
        <Note
          title={
            similar.length === 1
              ? "Looks like a re-scan"
              : `Looks like a re-scan of ${similar.length} documents`
          }
          body={
            (similar.length === 1 && similar[0]
              ? `Same text, dates and numbers as ${describe(similar[0], format.dayOf)}.`
              : "Same text, dates and numbers.") +
            (similar.every((file) => file.gone) && (!sameFile || sameFile.gone)
              ? ` ${ONLY_COPY}`
              : "")
          }
        >
          {similar.map((file) => (
            // For a single one the line above already says when it was filed.
            <EarlierDocument
              key={file.id}
              file={similar.length === 1 ? { ...file, filed_at: null } : file}
            />
          ))}
        </Note>
      )}
      {names.length > 0 && (
        <Note
          title="Might already be filed"
          body={
            names.length === 1
              ? "A file in the target folder has a similar name with the same date. Its text wasn't compared."
              : `${names.length} files in the target folder have a similar name with the same date. Their text wasn't compared.`
          }
        >
          {names.map((file) => (
            <EarlierDocument key={file.path} file={file} />
          ))}
        </Note>
      )}
    </>
  );
}

// Said outright: Trash is the usual answer to these notes, and here it would be the wrong one.
const ONLY_COPY = "It is no longer in Nextcloud, so this may be your only copy.";

const SAME_FILE_STATE: Record<DocumentStatus, string> = {
  moved: " and already filed.",
  trashed: " and moved to the trash.",
  pending: " and still in the inbox.",
  skipped: " and still in the inbox.",
  dismissed: " and set aside.",
  failed: ", but filing it failed.",
};

function describe(file: SimilarDocument, dayOf: (iso: string) => string): string {
  if (file.gone && file.status !== "moved") return "an earlier scan";
  switch (file.status) {
    case "moved":
      return file.filed_at ? `a document filed on ${dayOf(file.filed_at)}` : "a filed document";
    case "trashed":
      return "a document you moved to the trash";
    case "dismissed":
      return "a document you set aside";
    case "failed":
      return "a document whose filing failed";
    default:
      return "another scan still in your inbox";
  }
}

function Note({ title, body, children }: { title: string; body: string; children: ReactNode }) {
  return (
    <div
      role="status"
      className="space-y-2.5 rounded-md border border-amber-600/30 bg-amber-100 p-3 text-sm text-amber-900 dark:border-amber-400/30 dark:bg-amber-950 dark:text-amber-200"
    >
      <div className="flex gap-2.5">
        <Copy className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0">
          <p className="font-semibold">{title}</p>
          <p>{body}</p>
        </div>
      </div>
      {children}
    </div>
  );
}

function EarlierDocument({
  file,
}: {
  file: SimilarDocument | (SameFile & Pick<SimilarDocument, "filed_at">);
}) {
  const format = useDateFormat();
  const slash = file.path.lastIndexOf("/");
  const name = file.path.slice(slash + 1);
  const folder = file.path.slice(0, slash) || "/";
  const details = (
    <span className="min-w-0 flex-1">
      <span
        className={cn(
          "block font-mono text-[13px] font-medium break-words",
          !file.gone && "underline underline-offset-3",
        )}
      >
        {name}
      </span>
      <span className="block text-[13px] break-words text-muted-foreground">
        {file.gone
          ? `No longer in Nextcloud, last in ${folder}`
          : where(file, folder, format.dayOf)}
      </span>
    </span>
  );
  const row =
    "flex min-h-11 items-center gap-3 rounded-md border border-amber-600/30 bg-background px-3 py-2.5 text-foreground dark:border-amber-400/30";
  if (file.gone) return <div className={row}>{details}</div>;
  return (
    <a
      href={similarContentUrl(file)}
      target="_blank"
      rel="noopener noreferrer"
      title="Open in a new tab"
      aria-label={`Open ${name} in a new tab`}
      className={cn(
        row,
        "transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      )}
    >
      {details}
      <span className="flex shrink-0 items-center gap-1.5 font-medium">
        Open
        <ExternalLink className="size-4" aria-hidden="true" />
      </span>
    </a>
  );
}

function where(
  file: Pick<SimilarDocument, "status" | "discovered_at" | "filed_at">,
  folder: string,
  dayOf: (iso: string) => string,
): string {
  const found = file.discovered_at ? `, found on ${dayOf(file.discovered_at)}` : "";
  switch (file.status) {
    case "pending":
    case "skipped":
      return `In the inbox${found}`;
    case "trashed":
      return `In the trash${found}`;
    default:
      return `In ${folder}${file.filed_at ? `, filed on ${dayOf(file.filed_at)}` : ""}`;
  }
}
