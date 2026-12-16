/** The server sends a saved password or key only to the URL it was saved with (it would hand
 * it to any server otherwise), so a changed URL with the secret field left blank is refused.
 * The form checks the same thing first, to say so next to the field. */
export function secretNeededAgain(
  savedUrl: string | undefined,
  typedUrl: string,
  secretSaved: boolean,
  typedSecret: string,
): boolean {
  if (!secretSaved || typedSecret.trim()) return false;
  const normalize = (url: string) => url.trim().replace(/\/+$/, "");
  return normalize(savedUrl ?? "") !== normalize(typedUrl);
}
