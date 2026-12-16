import { describe, expect, it } from "vitest";
import { secretNeededAgain } from "./savedSecret";

describe("secretNeededAgain", () => {
  it("lets the saved secret go to the saved URL, whatever its trailing slash", () => {
    expect(secretNeededAgain("https://a.example.com", "https://a.example.com/ ", true, "")).toBe(
      false,
    );
  });

  it("asks again for a different URL", () => {
    expect(secretNeededAgain("https://a.example.com", "https://b.example.com", true, "")).toBe(
      true,
    );
  });

  it("is satisfied by a typed secret, or by none being saved", () => {
    expect(secretNeededAgain("https://a.example.com", "https://b.example.com", true, "k")).toBe(
      false,
    );
    expect(secretNeededAgain("https://a.example.com", "https://b.example.com", false, "")).toBe(
      false,
    );
  });
});
