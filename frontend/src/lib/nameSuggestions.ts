import type { Suggestion } from "@/components/shared/SuggestionInput";
import type { UsedNameFields } from "@/services/api/types";

/** The name fields whose past values are worth offering; a period or number rarely recurs. */
export const SUGGESTED_FIELDS = ["sender", "account", "title"] as const;
export type SuggestedField = (typeof SUGGESTED_FIELDS)[number];

const MAX_SUGGESTIONS = 20;

export function isSuggestedField(field: string): field is SuggestedField {
  return (SUGGESTED_FIELDS as readonly string[]).includes(field);
}

export function fileCountLabel(count: number): string {
  return count === 1 ? "1 file" : `${count} files`;
}

/** Where `typed` starts in `value`: at its beginning or at a later word's, else -1. */
function matchAt(value: string, typed: string): number {
  const text = value.toLowerCase();
  let index = text.indexOf(typed);
  while (index > 0 && /[\p{L}\p{N}]/u.test(text.charAt(index - 1))) {
    index = text.indexOf(typed, index + 1);
  }
  return index;
}

/** Past values of `field` that match what was typed, ignoring case (SPEC 8.3 item 4). Those
 * that start with it come first, then those used with the sender in the form, then the most
 * used. Spellings that differ only in case are one value, shown as it was used most. */
export function matchNameSuggestions(
  field: SuggestedField,
  typedValue: string,
  sender: string,
  used: readonly UsedNameFields[],
): Suggestion[] {
  const typed = typedValue.trimStart();
  if (typed === "") return [];
  const wantedSender = field === "sender" ? "" : sender.trim().toLowerCase();

  const values = new Map<
    string,
    { count: number; withSender: boolean; spellings: Map<string, number> }
  >();
  for (const entry of used) {
    const value = entry[field];
    if (!value) continue;
    // Already typed exactly as it was used: a list now would only catch the next Tab.
    if (value === typed) return [];
    const key = value.toLowerCase();
    const known = values.get(key) ?? { count: 0, withSender: false, spellings: new Map() };
    known.count += entry.count;
    known.withSender ||= wantedSender !== "" && entry.sender.toLowerCase() === wantedSender;
    known.spellings.set(value, (known.spellings.get(value) ?? 0) + entry.count);
    values.set(key, known);
  }

  return [...values.values()]
    .map(({ count, withSender, spellings }) => {
      const [value] = [...spellings].reduce((best, next) => (next[1] > best[1] ? next : best));
      return { value, count, withSender, at: matchAt(value, typed.toLowerCase()) };
    })
    .filter(({ at }) => at >= 0)
    .sort(
      (a, b) =>
        Number(a.at > 0) - Number(b.at > 0) ||
        Number(b.withSender) - Number(a.withSender) ||
        b.count - a.count ||
        a.value.localeCompare(b.value),
    )
    .slice(0, MAX_SUGGESTIONS)
    .map(({ value, count, at }) => ({
      value,
      matchStart: at,
      matchEnd: at + typed.length,
      completion: at === 0 && typed === typedValue ? value.slice(typed.length) : "",
      note: count > 0 ? fileCountLabel(count) : undefined,
    }));
}
