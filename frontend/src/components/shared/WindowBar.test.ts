import { describe, expect, it } from "vitest";
import { windowParts } from "./WindowBar";

describe("windowParts", () => {
  it("leaves what the prompt and the output limit do not take free", () => {
    expect(windowParts(16384, 6000, 2048)).toEqual({
      prompt: 6000,
      sent: 2048,
      free: 8336,
      beyond: 0,
    });
  });

  it("sends only what the window leaves when the limit asks for more", () => {
    expect(windowParts(16384, 6000, 16000)).toEqual({
      prompt: 6000,
      sent: 10384,
      free: 0,
      beyond: 5616,
    });
  });

  it("sends nothing when the prompt alone fills the window", () => {
    expect(windowParts(4096, 5000, 2048)).toEqual({
      prompt: 5000,
      sent: 0,
      free: 0,
      beyond: 2048,
    });
  });
});
