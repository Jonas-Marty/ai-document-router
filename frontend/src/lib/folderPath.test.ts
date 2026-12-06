import { describe, expect, it } from "vitest";
import { matchFolderSuggestions, parentForSuggestions, tidyFolderPath } from "./folderPath";

describe("tidyFolderPath", () => {
  it.each([
    ["/Documents/Finance", "/Documents/Finance"],
    ["/Documents/Finance/", "/Documents/Finance"],
    ["  /Documents//Finance  ", "/Documents/Finance"],
    ["\\Documents\\Finance", "/Documents/Finance"],
    ["Documents/Finance", "/Documents/Finance"],
    ["/", "/"],
    ["/Documents/./Finance", "/Documents/Finance"],
    ["", ""],
  ])("tidies %j to %j", (typed, tidied) => {
    expect(tidyFolderPath(typed)).toBe(tidied);
  });
});

describe("parentForSuggestions", () => {
  it.each([
    ["/Documents/Fin", "/Documents"],
    ["/Documents/", "/Documents"],
    ["/Doc", "/"],
    ["", "/"],
  ])("suggests from the parent of %j", (typed, parent) => {
    expect(parentForSuggestions(typed)).toBe(parent);
  });
});

describe("matchFolderSuggestions", () => {
  const nodes = [
    { path: "/Finanzen/Quittungen", has_children: false, file_count: 2 },
    { path: "/Finanzen/Quellensteuer", has_children: true, file_count: 0 },
    { path: "/Finanzen/Rechnungen", has_children: false, file_count: 14 },
  ];

  it("keeps the folders that start with what was typed, ignoring case", () => {
    expect(matchFolderSuggestions("/finanzen/Q", nodes).map((s) => s.path)).toEqual([
      "/Finanzen/Quittungen",
      "/Finanzen/Quellensteuer",
    ]);
  });

  it("marks how much of each path was typed", () => {
    expect(matchFolderSuggestions("/Finanzen/Qu", nodes)[0]?.typedLength).toBe(12);
  });

  it("matches a path typed without its leading slash", () => {
    expect(matchFolderSuggestions("Finanzen/R", nodes)).toEqual([
      { path: "/Finanzen/Rechnungen", hasChildren: false, fileCount: 14, typedLength: 11 },
    ]);
  });

  it("leaves out the folder already typed in full", () => {
    expect(matchFolderSuggestions("/Finanzen/Rechnungen", nodes)).toEqual([]);
  });

  it("suggests nothing for an empty field", () => {
    expect(matchFolderSuggestions("  ", nodes)).toEqual([]);
  });
});
