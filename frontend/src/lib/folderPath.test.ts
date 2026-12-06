import { describe, expect, it } from "vitest";
import { parentForSuggestions, tidyFolderPath } from "./folderPath";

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
