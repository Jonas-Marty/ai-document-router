import { describe, expect, it } from "vitest";
import type { UsedNameFields } from "@/services/api/types";
import { matchNameSuggestions } from "./nameSuggestions";

function used(sender: string, title: string | null, count = 1): UsedNameFields {
  return { sender, account: null, title, count };
}

const values = (suggestions: { value: string }[]) => suggestions.map(({ value }) => value);

describe("matchNameSuggestions", () => {
  it("suggests nothing for an empty field", () => {
    expect(matchNameSuggestions("sender", "  ", "", [used("ZKB", null)])).toEqual([]);
  });

  it("suggests nothing once a past value is typed exactly, so Tab moves on", () => {
    const past = [used("ZKB", null), used("ZKB Frankly", null)];
    expect(matchNameSuggestions("sender", "ZKB", "ZKB", past)).toEqual([]);
    expect(values(matchNameSuggestions("sender", "ZKB ", "", past))).toEqual(["ZKB Frankly"]);
  });

  it("matches later words after values that start with it, but not the middle of a word", () => {
    const past = [
      used("A", "Quartals Rechnung", 9),
      used("A", "Rechnung"),
      used("A", "Abrechnung", 9),
    ];
    const suggestions = matchNameSuggestions("title", "rech", "", past);

    expect(values(suggestions)).toEqual(["Rechnung", "Quartals Rechnung"]);
    expect(suggestions.map(({ completion }) => completion)).toEqual(["nung", ""]);
    expect(suggestions[1]).toMatchObject({ matchStart: 9, matchEnd: 13 });
  });

  it("offers spellings that differ only in case once, as the most used one", () => {
    const past = [used("MIGROS", null, 1), used("Migros", null, 4)];
    expect(matchNameSuggestions("sender", "mi", "", past)).toEqual([
      expect.objectContaining({ value: "Migros", note: "5 files" }),
    ]);
  });

  it("gives a remembered value that was never filed no file count", () => {
    const [suggestion] = matchNameSuggestions("sender", "re", "", [used("Rega", null, 0)]);
    expect(suggestion?.note).toBeUndefined();
  });
});
