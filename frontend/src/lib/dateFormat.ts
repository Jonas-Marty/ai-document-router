/** The owner's date format (SPEC 8.7): how every date in the app is shown and typed, in
 * place of the browser's locale. Mirrors backend services/date_format.py, which is what
 * actually refuses a bad format; this is the feedback side (CLAUDE.md rule 6). */

export const DEFAULT_DATE_FORMAT = "yyyy-MM-dd";
export const MAX_DATE_FORMAT_LENGTH = 32;

export const DATE_FORMAT_PRESETS = [
  "yyyy.MM.dd",
  "yyyy-MM-dd",
  "dd.MM.yyyy",
  "d.M.yyyy",
  "dd/MM/yyyy",
  "MM/dd/yyyy",
] as const;

type Kind = "year" | "month" | "day";
type Part = { kind: Kind; token: string } | { kind: "literal"; text: string };

const TOKENS: Record<string, Kind> = {
  yyyy: "year",
  yy: "year",
  mm: "month",
  m: "month",
  dd: "day",
  d: "day",
};

// Runs of one letter, so "yyyyMMdd" is three parts; matched ignoring case, since without
// times there is no minute for "mm" to be confused with.
const PART_RE = /([a-z])\1*|[^a-z]+/gi;

function split(pattern: string): string[] {
  return pattern.match(PART_RE) ?? [];
}

function isLetter(char: string): boolean {
  return /[a-z]/i.test(char);
}

/** Why `pattern` cannot be used, or null. */
export function validateDateFormat(pattern: string): string | null {
  if (!pattern) return "Enter a date format, for example yyyy.MM.dd.";
  if (pattern.length > MAX_DATE_FORMAT_LENGTH) {
    return `Keep the date format to ${MAX_DATE_FORMAT_LENGTH} characters or fewer.`;
  }
  if (/\d/.test(pattern)) return "Use letters for the parts of the date, not digits.";
  const seen = new Map<Kind, string>();
  let previousWasToken = false;
  let previousVariable = false;
  for (const part of split(pattern)) {
    if (!isLetter(part.charAt(0))) {
      previousWasToken = false;
      previousVariable = false;
      continue;
    }
    const key = part.toLowerCase();
    const kind = TOKENS[key];
    if (kind === undefined) {
      return `"${part}" is not a date part. Use yyyy or yy, MM or M, and dd or d.`;
    }
    const earlier = seen.get(kind);
    if (earlier !== undefined) return `The ${kind} appears twice (${earlier} and ${part}).`;
    // One or two digits: without a separator beside it, where it ends cannot be told.
    const variable = key.length === 1;
    if (previousWasToken && (variable || previousVariable)) {
      return `Put a separator next to ${part}: a one-digit day or month needs one.`;
    }
    seen.set(kind, part);
    previousWasToken = true;
    previousVariable = variable;
  }
  const missing = (["year", "month", "day"] as const).filter((kind) => !seen.has(kind));
  if (missing.length > 0) return `The date format needs a ${missing.join(" and a ")}.`;
  return null;
}

/** The format to use: the saved one, or the default while settings load or if the saved one
 * is somehow unusable -- a date must always render. */
export function usableDateFormat(pattern: string | null | undefined): string {
  return pattern && validateDateFormat(pattern) === null ? pattern : DEFAULT_DATE_FORMAT;
}

function parts(pattern: string): Part[] {
  return split(pattern).map((text) => {
    const kind = isLetter(text.charAt(0)) ? TOKENS[text.toLowerCase()] : undefined;
    return kind ? { kind, token: text.toLowerCase() } : { kind: "literal", text };
  });
}

const pad = (value: number, width: number) => String(value).padStart(width, "0");

function render(year: number, month: number, day: number, pattern: string): string {
  return parts(usableDateFormat(pattern))
    .map((part) => {
      switch (part.kind) {
        case "literal":
          return part.text;
        case "year":
          return part.token === "yy" ? pad(year % 100, 2) : pad(year, 4);
        case "month":
          return part.token === "m" ? String(month) : pad(month, 2);
        case "day":
          return part.token === "d" ? String(day) : pad(day, 2);
      }
      return "";
    })
    .join("");
}

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** A calendar date as "YYYY-MM-DD" (how the API sends one) in the owner's format. Anything
 * that is not such a date is returned as it is. */
export function formatIsoDate(iso: string, pattern: string): string {
  const match = ISO_DATE_RE.exec(iso);
  if (!match) return iso;
  return render(Number(match[1]), Number(match[2]), Number(match[3]), pattern);
}

/** A moment (an ISO timestamp from the API) as the local date in the owner's format. */
export function formatTimestampDate(iso: string, pattern: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return render(date.getFullYear(), date.getMonth() + 1, date.getDate(), pattern);
}

/** The local date and a 24-hour time: "2026.12.03 07:15". */
export function formatTimestamp(iso: string, pattern: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const time = `${pad(date.getHours(), 2)}:${pad(date.getMinutes(), 2)}`;
  return `${formatTimestampDate(iso, pattern)} ${time}`;
}

const escapeRe = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** What was typed, read in the owner's format, as "YYYY-MM-DD"; null when it is not a real
 * date in that format. A day or month may be typed with or without its leading zero, and the
 * year with two digits or four whatever the format says, so "5.3.26" is quick to type in
 * dd.MM.yyyy. */
export function parseDate(text: string, pattern: string): string | null {
  const order: Kind[] = [];
  let source = "^";
  for (const part of parts(usableDateFormat(pattern))) {
    if (part.kind === "literal") {
      source += escapeRe(part.text);
      continue;
    }
    order.push(part.kind);
    // Four digits tried first, so a year next to another part ("yyyyMMdd") reads as before.
    source += part.kind === "year" ? "(\\d{4}|\\d{2})" : "(\\d{1,2})";
  }
  const match = new RegExp(`${source}$`).exec(text.trim());
  if (!match) return null;
  const value = { year: 0, month: 0, day: 0 };
  order.forEach((kind, i) => {
    value[kind] = Number(match[i + 1]);
  });
  // Two digits mean this century: documents are filed from scans, not from 1926.
  if (value.year < 100) value.year += 2000;
  const { year, month, day } = value;
  const date = new Date(Date.UTC(year, month - 1, day));
  if (
    date.getUTCFullYear() !== year ||
    date.getUTCMonth() !== month - 1 ||
    date.getUTCDate() !== day
  ) {
    return null;
  }
  return `${pad(year, 4)}-${pad(month, 2)}-${pad(day, 2)}`;
}

/** Whether `value` is a real calendar date written "YYYY-MM-DD", the way the API sends one. */
export function isIsoDate(value: string): boolean {
  return ISO_DATE_RE.test(value) && parseDate(value, "yyyy-MM-dd") === value;
}
