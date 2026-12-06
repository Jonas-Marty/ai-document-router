/** A folder path as typed or pasted, in the form the backend expects: forward slashes, one
 * leading slash, no doubled or trailing ones. Pasted Windows paths and a habitual trailing
 * slash are the common cases; the backend still validates everything (CLAUDE.md rule 6). */
export function tidyFolderPath(value: string): string {
  const trimmed = value.trim();
  if (trimmed === "") return "";
  const segments = trimmed
    .replaceAll("\\", "/")
    .split("/")
    .filter((segment) => segment !== "" && segment !== ".");
  return `/${segments.join("/")}`;
}

/** The folder whose subfolders to suggest while a path is typed: everything up to the last
 * slash. "/Documents/Fin" suggests from "/Documents"; "/Documents/" from "/Documents". */
export function parentForSuggestions(value: string): string {
  const typed = value.trim().replaceAll("\\", "/");
  const slash = typed.lastIndexOf("/");
  if (slash <= 0) return "/";
  return tidyFolderPath(typed.slice(0, slash));
}

export interface FolderSuggestion {
  path: string;
  hasChildren: boolean;
  fileCount: number;
  /** How much of `path` the person has already typed, shown emphasised in the list. */
  typedLength: number;
}

/** The folders under `parentForSuggestions(value)` whose path starts with what was typed,
 * ignoring case, so "/finanzen/q" still finds "/Finanzen/Quittungen". The folder typed in
 * full is left out: suggesting what is already there adds nothing. */
export function matchFolderSuggestions(
  value: string,
  nodes: readonly { path: string; has_children: boolean; file_count: number }[],
): FolderSuggestion[] {
  const typed = value.trim().replaceAll("\\", "/");
  if (typed === "") return [];
  const prefix = (typed.startsWith("/") ? typed : `/${typed}`).toLowerCase();
  const exact = tidyFolderPath(typed).toLowerCase();
  return nodes
    .filter((node) => {
      const path = node.path.toLowerCase();
      return path.startsWith(prefix) && path !== exact;
    })
    .map((node) => ({
      path: node.path,
      hasChildren: node.has_children,
      fileCount: node.file_count,
      typedLength: prefix.length,
    }));
}
