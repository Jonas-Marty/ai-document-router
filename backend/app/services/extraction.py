"""Pull text and metadata out of a downloaded document.

Measured against 52 real scanner outputs from the target Nextcloud: 49 carry a usable text
layer, 3 do not. So the no-text-layer path is a genuine minority case rather than the norm,
but it is common enough that it must fail readably instead of raising.
"""

import hashlib
import io
import logging
import mimetypes
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from app.services import emails

logger = logging.getLogger(__name__)

# SPEC 6.3: by default the model sees the first 6000 characters; a configuration can send
# up to READ_TEXT_CHARS, so the text layer is read that far.
MAX_TEXT_CHARS = 6000
READ_TEXT_CHARS = 30_000

# Below this, a "text layer" is scanner noise -- a stray glyph or a page number -- and not
# enough to identify a document. One real sample in the survey extracted 26 characters of
# nothing useful, which would otherwise have been sent to the model as if it were content.
MIN_MEANINGFUL_TEXT_CHARS = 50

PDF_MIME = "application/pdf"
# Deliberately says nothing about OCR: this module only knows what pypdf could read.
# Whether anything is going to be done about it is the poller's business, and it
# substitutes the OCR failure's own reason when there is one.
NO_TEXT_LAYER_MESSAGE = "No text layer found in this document."

# PDFium is not thread-safe: two threads inside it at once corrupt its heap and kill the
# process. Thumbnails render on FastAPI's thread pool while the poller renders pages, so
# every use of it -- opening, rendering, closing -- holds this one lock.
PDFIUM_LOCK = threading.Lock()


@dataclass(frozen=True)
class ExtractedDocument:
    """What we learned from a document's bytes."""

    content_hash: str
    file_size_bytes: int
    mime_type: str
    page_count: int | None
    text: str
    text_error: str | None

    @property
    def has_usable_text(self) -> bool:
        return self.text_error is None and len(self.text) >= MIN_MEANINGFUL_TEXT_CHARS


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def guess_mime_type(filename: str, server_content_type: str | None = None) -> str:
    """Prefer what the server told us; fall back to the extension.

    Except for an email: servers differ on what to call one, and the app has to recognise it."""
    email_type = emails.EMAIL_TYPES.get(extension_of(filename))
    if email_type is not None:
        return email_type
    if server_content_type:
        return server_content_type
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def extension_of(filename: str) -> str:
    """The extension including the dot, lowercased. '' when there isn't one.

    SPEC 4.2 carries this on every Document; it is never editable, so it is derived from the
    original filename rather than stored.
    """
    _, dot, suffix = filename.rpartition(".")
    if not dot or not suffix:
        return ""
    return f".{suffix.lower()}"


# What a vision model or Tesseract is shown. Two pages because the useful signal on a
# scanned document -- letterhead, date, subject line, amount -- is almost always on the
# first, and the second is cheap insurance against a cover sheet.
MAX_RENDERED_PAGES = 2
# 150 DPI is the point where Tesseract stops improving on printed text. Higher costs a
# vision model real tokens for no gain.
RENDER_DPI = 150


class RenderUnavailable(Exception):
    """The document could not be turned into page images."""


# A photo of a letter is often 4000 px across. The long side of an A4 page at RENDER_DPI is
# all either reader gets from a PDF, so a photo is brought down to the same.
MAX_IMAGE_SIDE = round(297 / 25.4 * RENDER_DPI)


@contextmanager
def open_pdf(data: bytes, max_pages: int) -> Iterator[pdfium.PdfDocument]:
    """Hold PDFIUM_LOCK with the PDF open in PDFium, repairing it through pypdf first when
    PDFium refuses it as is. Raises RenderUnavailable.

    PDFium wants `%PDF` within the first kilobyte and a usable cross-reference table. Real
    scanner output sometimes has neither -- bytes before the header, a stale `startxref` --
    and pdf.js in the preview reads such files without complaint, so the person sees a fine
    document that "couldn't be rendered". pypdf reconstructs them, and its rewrite is a
    clean file PDFium opens. The rewrite is pypdf's work, so it runs outside the lock and
    keeps only the pages the caller will look at: a slow repair must not stall every
    thumbnail and page render behind it."""
    with PDFIUM_LOCK:
        pdf = _try_open(data)
        if pdf is not None:
            try:
                yield pdf
            finally:
                pdf.close()
            return

    try:
        repaired = _rewrite(data, max_pages)
    except Exception as exc:  # noqa: BLE001 - pypdf raises broadly on a damaged file
        logger.info("PDF repair failed after PDFium refused the file: %s", exc)
        raise RenderUnavailable(_unreadable(data)) from exc

    with PDFIUM_LOCK:
        pdf = _try_open(repaired)
        if pdf is None:
            raise RenderUnavailable(_unreadable(data))
        try:
            yield pdf
        finally:
            pdf.close()


def _try_open(data: bytes) -> pdfium.PdfDocument | None:
    try:
        return pdfium.PdfDocument(data)
    except Exception:  # noqa: BLE001 - pdfium raises assorted types on a bad file
        return None


def _unreadable(data: bytes) -> str:
    # Without a header anywhere this was never a PDF -- an SVG or HEIC photo that PIL
    # can't decode, say -- and calling it a broken PDF would send the person looking for one.
    if b"%PDF" in data:
        return "This PDF couldn't be rendered, even after trying to repair it."
    return "This file couldn't be rendered: it is neither a PDF nor an image the app can read."


def _rewrite(data: bytes, max_pages: int) -> bytes:
    reader = PdfReader(io.BytesIO(data), strict=False)
    writer = PdfWriter()
    for page in reader.pages[:max_pages]:
        writer.add_page(page)
    if not writer.pages:
        raise ValueError("pypdf found no pages")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def render_pages(
    data: bytes, max_pages: int = MAX_RENDERED_PAGES, dpi: int = RENDER_DPI
) -> list[bytes]:
    """Render the first pages of a PDF, or the frames of an image, to PNG bytes.

    Shared by both routes that need pixels -- the vision model and Tesseract -- so a
    document is rasterised once and read twice, and the two are compared on identical input
    rather than on whatever each library happened to decode. Images are inbox documents too
    (a photographed letter), so they arrive here as well and go through PIL, not PDFium.
    """
    images = _image_frames(data, max_pages)
    if images is None:
        with open_pdf(data, max_pages) as pdf:
            images = [
                # to_pil() may share PDFium's bitmap memory, which is freed with the
                # bitmap; a copy is the image's own.
                pdf[index].render(scale=dpi / 72).to_pil().copy()
                for index in range(min(len(pdf), max_pages))
            ]

    # PNG encoding is PIL's work, not PDFium's, so it runs outside the lock.
    pages = []
    for image in images:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        pages.append(buffer.getvalue())
    return pages


def _image_frames(data: bytes, max_pages: int) -> list[Image.Image] | None:
    """The first frames of an image upright and at most MAX_IMAGE_SIDE, or None for a
    file that is not an image. A multi-page TIFF is a scan with pages, like a PDF.

    Raises RenderUnavailable for an image that can't be decoded: past here is PDFium, which
    would only call it a broken PDF."""
    if data[:1024].find(b"%PDF") != -1:
        return None
    try:
        opened = Image.open(io.BytesIO(data))
    except UnidentifiedImageError:
        return None
    except (Image.DecompressionBombError, OSError, ValueError) as exc:
        raise RenderUnavailable(f"This image couldn't be read: {exc}") from exc
    frames: list[Image.Image] = []
    with opened:
        try:
            for index in range(min(getattr(opened, "n_frames", 1), max_pages)):
                opened.seek(index)
                # Phones store a photo sideways and say so in EXIF; the model reads pixels.
                frame = _on_white(ImageOps.exif_transpose(opened))
                frame.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
                frames.append(frame)
        except (Image.DecompressionBombError, OSError, ValueError, EOFError) as exc:
            # A damaged later page still leaves the earlier ones worth reading.
            if not frames:
                raise RenderUnavailable(f"This image couldn't be read: {exc}") from exc
            logger.info("Stopped reading image frames at %d: %s", len(frames), exc)
    return frames


def _on_white(image: Image.Image) -> Image.Image:
    """RGB with any transparency laid over white, as PDFium renders a page. A plain RGB
    conversion turns transparent pixels black, which hides black text from both readers."""
    if image.mode in ("RGBA", "LA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def extract(
    data: bytes, filename: str, server_content_type: str | None = None, *, layout: bool = False
) -> ExtractedDocument:
    """Extract text and metadata. Never raises for a malformed or text-free document.

    `layout` keeps each page as it looks: a letterhead's right-hand block stays to the
    right, table cells stay under their headers. Plain text runs every line together."""
    mime_type = guess_mime_type(filename, server_content_type)
    content_hash = sha256(data)
    size = len(data)

    def build(page_count: int | None, text: str, text_error: str | None) -> ExtractedDocument:
        return ExtractedDocument(
            content_hash=content_hash,
            file_size_bytes=size,
            mime_type=mime_type,
            page_count=page_count,
            text=text,
            text_error=text_error,
        )

    if emails.is_email(mime_type):
        try:
            return build(page_count=None, text=_email_text(data), text_error=None)
        except emails.EmailUnreadable as exc:
            return build(page_count=None, text="", text_error=str(exc))

    if mime_type != PDF_MIME:
        # Images have no pages and no text layer. SPEC 4.1: page_count is null for images.
        return build(page_count=None, text="", text_error=NO_TEXT_LAYER_MESSAGE)

    try:
        reader = PdfReader(io.BytesIO(data))
        page_count = len(reader.pages)
    except (PdfReadError, ValueError, OSError) as exc:
        logger.warning("Could not read PDF %r: %s", filename, exc)
        return build(page_count=None, text="", text_error=f"This PDF couldn't be read: {exc}")

    text = _extract_text(reader, filename, layout=layout)
    if len(text) < MIN_MEANINGFUL_TEXT_CHARS:
        return build(page_count=page_count, text=text, text_error=NO_TEXT_LAYER_MESSAGE)

    return build(page_count=page_count, text=text[:READ_TEXT_CHARS], text_error=None)


def _email_text(data: bytes) -> str:
    """The headers, the body, then the text of attached PDFs: "Please find our invoice
    attached" names nothing by itself. Raises EmailUnreadable."""
    email = emails.parse(data)
    parts = [emails.header_text(email), emails.body_text(email)]
    total = sum(len(part) for part in parts)
    for item in email.attachments:
        if total >= READ_TEXT_CHARS:
            break
        if item.mime_type != PDF_MIME and extension_of(item.name) != ".pdf":
            continue
        try:
            text = _extract_text(PdfReader(io.BytesIO(item.data)), item.name)
        except Exception as exc:  # noqa: BLE001 - pypdf raises broadly on a damaged file
            logger.info("Could not read the attached PDF %r: %s", item.name, exc)
            continue
        if len(text) >= MIN_MEANINGFUL_TEXT_CHARS:
            parts.append(f"Attachment {item.name}:\n{text}")
            total += len(text)
    return "\n\n".join(part for part in parts if part)[:READ_TEXT_CHARS]


def _extract_text(reader: PdfReader, filename: str, *, layout: bool = False) -> str:
    """Concatenate page text, stopping once we have enough for the prompt.

    A single unreadable page does not sink the document: scanners produce mixed files, and
    partial text is still enough for the model to name the thing.
    """
    parts: list[str] = []
    total = 0
    for index, page in enumerate(reader.pages):
        try:
            page_text = (
                squeeze_layout(page.extract_text(extraction_mode="layout") or "")
                if layout
                else page.extract_text() or ""
            )
        except Exception as exc:  # noqa: BLE001 - pypdf raises broadly on damaged pages
            logger.debug("Page %d of %r failed to extract: %s", index, filename, exc)
            continue
        parts.append(page_text)
        total += len(page_text)
        if total >= READ_TEXT_CHARS:
            break
    return "\n".join(parts).strip()


# Gaps wider than this are cut down to it: still plainly a gap between columns.
LAYOUT_GAP = 3


def squeeze_layout(page: str) -> str:
    """Narrow a layout page without moving anything out of line.

    pypdf pads to the page's width, which about trebles the characters and so cuts the
    text a configuration's `max_text_chars` can take to a third. Only columns that are blank
    on every line are dropped, and only beyond LAYOUT_GAP in a row, so whatever lined up on
    the page still lines up; the left margin goes entirely, as do runs of blank lines.
    """
    lines = [line.rstrip() for line in page.splitlines()]
    width = max((len(line) for line in lines), default=0)
    padded = [line.ljust(width) for line in lines]
    keep: list[bool] = []
    run = 0
    started = False
    for column in range(width):
        blank = all(line[column] == " " for line in padded)
        run = run + 1 if blank else 0
        started = started or not blank
        keep.append(not blank or (started and run <= LAYOUT_GAP))
    squeezed = [
        "".join(c for c, k in zip(line, keep, strict=True) if k).rstrip() for line in padded
    ]
    text = "\n".join(squeezed)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip("\n")
