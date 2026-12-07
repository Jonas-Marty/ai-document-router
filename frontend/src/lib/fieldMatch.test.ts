import { describe, expect, it } from "vitest";
import {
  dateCandidates,
  type FieldMatch,
  fieldCandidates,
  findFieldMatches,
  type HighlightField,
  markItemHtml,
  type PageTextItem,
} from "./fieldMatch";

function line(...parts: string[]): PageTextItem[] {
  return parts.map((str, i) => ({ str, hasEOL: i === parts.length - 1 }));
}

const EMPTY: Record<HighlightField, string> = {
  documentDate: "",
  sender: "",
  account: "",
  title: "",
  period: "",
  number: "",
};

function find(pages: PageTextItem[][], values: Partial<Record<HighlightField, string>>) {
  return findFieldMatches(
    pages,
    fieldCandidates({ ...EMPTY, ...values }, [
      { short_name: "ZKB", aliases: ["Zürcher Kantonalbank"] },
    ]),
  );
}

function texts(pages: PageTextItem[][], matches: FieldMatch[]): string[] {
  return matches.map((m) =>
    m.ranges.map((r) => pages[m.page]?.[r.item]?.str.slice(r.start, r.end)).join("|"),
  );
}

describe("findFieldMatches", () => {
  it("finds a value printed with other spacing and punctuation", () => {
    const pages = [[...line("Periode:", "01.09.2026 – 30.09.2026"), ...line("Nr. 2026/09")]];
    const matches = find(pages, { period: "01.09.2026 - 30.09.2026", number: "2026-09" });
    expect(texts(pages, matches)).toEqual(["01.09.2026 – 30.09.2026", "2026/09"]);
  });

  it("follows a value broken across two lines", () => {
    const pages = [[...line("dass Ihr Konto 1100-"), ...line("1234.567 ab dem 1. Januar")]];
    const matches = find(pages, { account: "1100-1234.567" });
    expect(matches).toHaveLength(1);
    expect(matches[0]?.ranges).toEqual([
      { item: 0, start: 15, end: 20 },
      { item: 1, start: 0, end: 8 },
    ]);
  });

  it("tolerates OCR punctuation noise", () => {
    const pages = [line("Zürich, 7..Dezember'2026"), line("01:09.2026 - 30.09.2026")];
    const matches = find(pages, { documentDate: "2026-12-07", period: "01.09.2026 - 30.09.2026" });
    expect(matches.map((m) => [m.field, m.page])).toEqual([
      ["documentDate", 0],
      ["period", 1],
    ]);
  });

  it("finds the sender by its known aliases as well as its short name", () => {
    const pages = [[...line("Zürcher", "Kantonalbank"), ...line("ZKB · zkb.ch")]];
    const matches = find(pages, { sender: "ZKB" });
    expect(texts(pages, matches)).toEqual(["ZKB", "zkb", "Zürcher|Kantonalbank"]);
  });

  it("matches only whole words", () => {
    const pages = [line("Rechnungsnummer 12026-091")];
    expect(find(pages, { title: "Rechnung", number: "2026-09" })).toEqual([]);
  });

  it("ignores empty fields and values too short to mean anything", () => {
    const pages = [line("A 1 Rechnung")];
    expect(find(pages, { number: "1", account: " " })).toEqual([]);
  });

  it("reports a date once even when two spellings land on it", () => {
    const pages = [line("am 07.12.2026")];
    expect(find(pages, { documentDate: "2026-12-07" })).toHaveLength(1);
  });
});

describe("dateCandidates", () => {
  it("spells the date the ways Swiss post prints it", () => {
    expect(dateCandidates("2026-03-05")).toEqual(
      expect.arrayContaining(["05.03.2026", "5.3.2026", "5. März 2026", "5 mars 2026"]),
    );
  });

  it("returns nothing for a date being typed", () => {
    expect(dateCandidates("2026-03")).toEqual([]);
  });
});

describe("markItemHtml", () => {
  it("wraps matched runs and escapes the rest", () => {
    expect(markItemHtml("<a> 1100-", [{ start: 4, end: 9, field: "account" }])).toBe(
      '&#60;a&#62; <mark data-fields="account">1100-</mark>',
    );
  });

  it("leaves a run without letters or digits unmarked", () => {
    expect(markItemHtml(" – ", [{ start: 0, end: 3, field: "period" }])).toBe(" – ");
  });

  it("names every field on text that two fields share", () => {
    expect(
      markItemHtml("ZKB Konto", [
        { start: 0, end: 9, field: "title" },
        { start: 0, end: 3, field: "sender" },
      ]),
    ).toBe('<mark data-fields="title sender">ZKB</mark><mark data-fields="title"> Konto</mark>');
  });
});
