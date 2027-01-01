import { describe, expect, it } from "vitest";
import { emailFrameDocument, hasRemoteImages, isEmail, isEmailFilename } from "./email";

describe("isEmail", () => {
  it("knows both formats, by type and by name", () => {
    expect(["message/rfc822", "application/vnd.ms-outlook"].every(isEmail)).toBe(true);
    expect(isEmail("application/pdf")).toBe(false);
    expect(["a.eml", "b.MSG"].every(isEmailFilename)).toBe(true);
    expect(isEmailFilename("msg.pdf")).toBe(false);
  });
});

describe("emailFrameDocument", () => {
  it("puts a policy that loads nothing ahead of the mail's own markup", () => {
    const frame = emailFrameDocument("<style>p{color:red}</style><p>Hello</p>");
    expect(frame).toContain("default-src 'none'");
    expect(frame.indexOf("Content-Security-Policy")).toBeLessThan(frame.indexOf("color:red"));
    expect(frame).toContain("<p>Hello</p>");
  });

  it("takes out what could leave the frame", () => {
    const frame = emailFrameDocument(
      '<meta http-equiv="refresh" content="0;url=https://evil.example">' +
        '<base href="https://evil.example/"><script>x()</script>' +
        '<iframe src="https://evil.example"></iframe><p>Hello</p>',
    );
    expect(frame).not.toContain("evil.example");
    expect(frame).not.toContain("<script");
    expect(frame).toContain("Hello");
  });

  it("keeps the mail's own pictures and drops remote ones", () => {
    const frame = emailFrameDocument(
      '<img src="data:image/png;base64,AAAA"><img src="https://t.example/open.gif">',
    );
    expect(frame).toContain("data:image/png;base64,AAAA");
    expect(frame).not.toContain("t.example");
  });
});

describe("hasRemoteImages", () => {
  it("tells remote pictures from the mail's own", () => {
    expect(hasRemoteImages('<img width="1" src="https://t.example/a.gif">')).toBe(true);
    expect(hasRemoteImages('<img src="data:image/png;base64,AAAA">')).toBe(false);
  });
});
