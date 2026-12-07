import type { NameFieldKey } from "@/lib/naming";

/** The review form's fields that can be pointed out on the page. */
export type HighlightField = "documentDate" | NameFieldKey;

export const HIGHLIGHT_FIELDS: readonly HighlightField[] = [
  "documentDate",
  "sender",
  "account",
  "title",
  "period",
  "number",
];

/** What pdf.js gives for one text item, trimmed to what matching reads. */
export interface PageTextItem {
  str: string;
  hasEOL: boolean;
}

/** A run of characters inside one text item, [start, end). */
export interface ItemRange {
  item: number;
  start: number;
  end: number;
}

/** One place a field's value was found. A value broken across lines covers several items. */
export interface FieldMatch {
  field: HighlightField;
  /** 0-based. */
  page: number;
  ranges: ItemRange[];
}

/** A value shorter than this, once folded, matches too much by chance to point at anything. */
const MIN_KEY_LENGTH = 2;

const UMLAUTS: Record<string, string> = { ü: "ue", ö: "oe", ä: "ae", ß: "ss" };

const MONTHS: Record<string, readonly string[]> = {
  de: [
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
  ],
  en: [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
  ],
  fr: [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
  ],
  it: [
    "gennaio",
    "febbraio",
    "marzo",
    "aprile",
    "maggio",
    "giugno",
    "luglio",
    "agosto",
    "settembre",
    "ottobre",
    "novembre",
    "dicembre",
  ],
};

function isWordChar(char: string | undefined): boolean {
  return char !== undefined && /[\p{L}\p{N}]/u.test(char);
}

/** Letters and digits only, case folded, umlauts spelled out -- so "1100-⏎1234.567",
 * "1100 1234 567" and an OCR'd "1100-1234,567" all read the same. `at[i]` is the index in
 * `text` that key character i came from, to map a match back onto the page. */
export function fold(text: string): { key: string; at: number[] } {
  let key = "";
  const at: number[] = [];
  for (let i = 0; i < text.length; i++) {
    const char = text.charAt(i).normalize("NFKC").toLowerCase();
    const spelled = UMLAUTS[char] ?? char;
    for (const c of spelled) {
      if (isWordChar(c)) {
        key += c;
        at.push(i);
      }
    }
  }
  return { key, at };
}

/** How a YYYY-MM-DD date is commonly printed. The model normalises the date, so the
 * printed form has to be guessed back. */
export function dateCandidates(iso: string): string[] {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!parts) return [];
  const [, year = "", mm = "", dd = ""] = parts;
  const m = Number(mm);
  const d = Number(dd);
  const yy = year.slice(2);
  const candidates = [
    `${dd}.${mm}.${year}`,
    `${d}.${m}.${year}`,
    `${dd}.${mm}.${yy}`,
    `${dd}/${mm}/${year}`,
    iso,
  ];
  for (const months of Object.values(MONTHS)) {
    const month = months[m - 1];
    candidates.push(`${d}. ${month} ${year}`, `${d} ${month} ${year}`, `${month} ${d}, ${year}`);
  }
  return candidates;
}

export interface SenderAliases {
  short_name: string;
  aliases: string[];
}

/** What to look for on the page for each field. The sender is a short name ("ZKB"); its
 * known aliases are how it is printed ("Zürcher Kantonalbank"). */
export function fieldCandidates(
  values: Record<HighlightField, string>,
  knownSenders: readonly SenderAliases[] = [],
): Map<HighlightField, string[]> {
  const out = new Map<HighlightField, string[]>();
  for (const field of HIGHLIGHT_FIELDS) {
    const value = values[field].trim();
    if (!value) continue;
    if (field === "documentDate") {
      out.set(field, dateCandidates(value));
    } else if (field === "sender") {
      const folded = fold(value).key;
      const known = knownSenders.find((s) => fold(s.short_name).key === folded);
      out.set(field, [value, ...(known?.aliases ?? [])]);
    } else {
      out.set(field, [value]);
    }
  }
  return out;
}

/** The page's items joined as the text layer shows them, with each character's item and
 * offset. A line end is a newline that belongs to no item. */
function joinPage(items: readonly PageTextItem[]) {
  let text = "";
  const where: ([number, number] | null)[] = [];
  items.forEach((item, index) => {
    for (let offset = 0; offset < item.str.length; offset++) {
      text += item.str.charAt(offset);
      where.push([index, offset]);
    }
    if (item.hasEOL) {
      text += "\n";
      where.push(null);
    }
  });
  return { text, where };
}

/** Every place each field's value appears, on word boundaries, page by page. */
export function findFieldMatches(
  pages: readonly (readonly PageTextItem[])[],
  candidates: Map<HighlightField, string[]>,
): FieldMatch[] {
  const matches: FieldMatch[] = [];
  pages.forEach((items, page) => {
    const { text, where } = joinPage(items);
    const { key, at } = fold(text);
    for (const [field, values] of candidates) {
      const seen = new Set<number>();
      for (const value of values) {
        const needle = fold(value).key;
        if (needle.length < MIN_KEY_LENGTH) continue;
        for (let i = key.indexOf(needle); i !== -1; i = key.indexOf(needle, i + 1)) {
          const start = at[i] ?? 0;
          const end = (at[i + needle.length - 1] ?? 0) + 1;
          // "ZKB" in "ZKBank" or "09" inside "2026-09-30" is not the field.
          if (isWordChar(text[start - 1]) || isWordChar(text[end])) continue;
          // Two candidates (a date in two spellings) can land on the same text.
          if (seen.has(start)) continue;
          seen.add(start);
          matches.push({ field, page, ranges: rangesBetween(where, start, end) });
        }
      }
    }
  });
  return matches;
}

function rangesBetween(
  where: readonly ([number, number] | null)[],
  start: number,
  end: number,
): ItemRange[] {
  const ranges: ItemRange[] = [];
  for (let c = start; c < end; c++) {
    const at = where[c];
    if (!at) continue;
    const [item, offset] = at;
    const last = ranges.at(-1);
    if (last && last.item === item && last.end === offset) last.end = offset + 1;
    else ranges.push({ item, start: offset, end: offset + 1 });
  }
  return ranges;
}

/** Per page, per item, which fields cover each run of characters. */
export type PageMarks = Map<
  number,
  Map<number, { start: number; end: number; field: HighlightField }[]>
>;

export function marksByPage(matches: readonly FieldMatch[]): PageMarks {
  const pages: PageMarks = new Map();
  for (const match of matches) {
    let items = pages.get(match.page);
    if (!items) {
      items = new Map();
      pages.set(match.page, items);
    }
    for (const range of match.ranges) {
      const list = items.get(range.item) ?? [];
      list.push({ start: range.start, end: range.end, field: match.field });
      items.set(range.item, list);
    }
  }
  return pages;
}

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

/** One text item as HTML for react-pdf's customTextRenderer: the text with each matched run
 * wrapped in a <mark> naming its fields. Where fields overlap the run names all of them, so
 * whichever is focused can light it up with CSS alone, without rendering the layer again. */
export function markItemHtml(
  str: string,
  marks: readonly { start: number; end: number; field: HighlightField }[] | undefined,
): string {
  if (!marks?.length) return escapeHtml(str);
  const fieldsAt: Set<HighlightField>[] = Array.from({ length: str.length }, () => new Set());
  for (const mark of marks) {
    for (let i = mark.start; i < Math.min(mark.end, str.length); i++) fieldsAt[i]?.add(mark.field);
  }
  let html = "";
  let i = 0;
  while (i < str.length) {
    const fields = fieldsAt[i] ?? new Set<HighlightField>();
    const signature = [...fields].join(" ");
    let j = i + 1;
    while (j < str.length && [...(fieldsAt[j] ?? [])].join(" ") === signature) j++;
    const run = str.slice(i, j);
    const text = escapeHtml(run);
    // A run of only spaces or a dash between two OCR'd words would glow as a box of its own.
    const marked = signature && [...run].some((c) => isWordChar(c));
    html += marked ? `<mark data-fields="${signature}">${text}</mark>` : text;
    i = j;
  }
  return html;
}
