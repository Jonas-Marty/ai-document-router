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
