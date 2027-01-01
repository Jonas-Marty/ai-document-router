const EMAIL_MIME_TYPES = ["message/rfc822", "application/vnd.ms-outlook"];

export function isEmail(mimeType: string): boolean {
  return EMAIL_MIME_TYPES.includes(mimeType);
}

export function isEmailFilename(filename: string): boolean {
  return /\.(eml|msg)$/i.test(filename);
}

// Nothing is loaded from anywhere: a remote picture in a mail tells its sender that, when and
// from where it was opened.
const POLICY = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:";

// A mail is written for a white page, whatever the app's theme is.
const BASE_STYLE =
  "html{background:#fff;color:#111;font:14px/1.5 system-ui,sans-serif}" +
  "body{margin:12px;overflow-wrap:anywhere}img{max-width:100%;height:auto}";

/** An email's HTML as the document of a sandboxed frame.
 *
 * The frame's sandbox and the policy above are what keep the mail from running or loading
 * anything. The elements taken out here are the ones neither covers -- a meta refresh would
 * take the frame to another site -- or that only leave an empty box. */
export function emailFrameDocument(html: string): string {
  // A parsed document is inert: it runs no scripts and loads no pictures.
  const parsed = new DOMParser().parseFromString(html, "text/html");
  for (const element of parsed.querySelectorAll(
    "script, meta, base, link, iframe, frame, object, embed, form input, form button",
  )) {
    element.remove();
  }
  // Pictures the policy blocks would show as broken ones.
  for (const image of parsed.querySelectorAll("img")) {
    if (!/^data:/i.test(image.getAttribute("src") ?? "")) image.remove();
  }
  const policy = `<meta http-equiv="Content-Security-Policy" content="${POLICY}">`;
  return (
    `<!doctype html><html><head><meta charset="utf-8">${policy}` +
    `<base target="_blank"><style>${BASE_STYLE}</style>${parsed.head.innerHTML}</head>` +
    `${parsed.body.outerHTML}</html>`
  );
}

/** Whether the mail asks for pictures from the internet, which the preview leaves out. */
export function hasRemoteImages(html: string): boolean {
  return /<img[^>]+src\s*=\s*["']?\s*(https?:)?\/\//i.test(html);
}
