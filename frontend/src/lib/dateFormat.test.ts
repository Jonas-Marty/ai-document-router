import { describe, expect, it } from "vitest";
import {
  DATE_FORMAT_PRESETS,
  formatIsoDate,
  formatTimestamp,
  parseDate,
  usableDateFormat,
  validateDateFormat,
} from "./dateFormat";

describe("validateDateFormat", () => {
  it.each([...DATE_FORMAT_PRESETS, "yyyyMMdd", "YYYY.MM.DD", "d. M. yy"])(
    "accepts %s",
    (pattern) => {
      expect(validateDateFormat(pattern)).toBeNull();
    },
  );

  it.each([
    ["", "Enter a date format"],
    ["yyyy.MM", "needs a day"],
    ["yyyy", "needs a month and a day"],
    ["yyyy.MM.dd.yy", "year appears twice"],
    ["yyyy.MMM.dd", '"MMM" is not a date part'],
    ["yyyy.MM.dd HH", '"HH" is not a date part'],
    ["yyyyMd", "Put a separator next to M"],
    ["dd.MM.yyyy 1", "not digits"],
    ["y".repeat(33), "32 characters"],
  ])("refuses %j", (pattern, message) => {
    expect(validateDateFormat(pattern)).toContain(message);
  });
});

describe("formatIsoDate", () => {
  it.each([
    ["yyyy.MM.dd", "2026.03.07"],
    ["dd.MM.yyyy", "07.03.2026"],
    ["d.M.yy", "7.3.26"],
    ["MM/dd/yyyy", "03/07/2026"],
    ["yyyyMMdd", "20260307"],
  ])("writes 2026-03-07 as %s", (pattern, shown) => {
    expect(formatIsoDate("2026-03-07", pattern)).toBe(shown);
  });

  it("falls back to the default for an unusable format rather than show nothing", () => {
    expect(usableDateFormat("nonsense")).toBe("yyyy-MM-dd");
    expect(formatIsoDate("2026-03-07", "nonsense")).toBe("2026-03-07");
  });
});

describe("formatTimestamp", () => {
  it("shows the local date and a 24-hour time", () => {
    const local = new Date(2026, 11, 3, 18, 5);
    expect(formatTimestamp(local.toISOString(), "dd.MM.yyyy")).toBe("03.12.2026 18:05");
  });
});

describe("parseDate", () => {
  it.each([
    ["2026.03.07", "yyyy.MM.dd"],
    ["2026.3.7", "yyyy.MM.dd"],
    ["7.3.2026", "d.M.yyyy"],
    ["07.03.26", "dd.MM.yy"],
    [" 03/07/2026 ", "MM/dd/yyyy"],
    ["20260307", "yyyyMMdd"],
    ["7.3.26", "dd.MM.yyyy"],
    ["07.03.26", "dd.MM.yyyy"],
    ["7.3.2026", "dd.MM.yy"],
  ])("reads %j in %s", (text, pattern) => {
    expect(parseDate(text, pattern)).toBe("2026-03-07");
  });

  it.each([
    ["2026-03-07", "yyyy.MM.dd"],
    ["2026.02.30", "yyyy.MM.dd"],
    ["2026.13.01", "yyyy.MM.dd"],
    ["03/07/2026", "dd.MM.yyyy"],
    ["2026.03", "yyyy.MM.dd"],
    ["7.3.226", "dd.MM.yyyy"],
    ["7.3.6", "dd.MM.yyyy"],
  ])("refuses %j in %s", (text, pattern) => {
    expect(parseDate(text, pattern)).toBeNull();
  });
});
