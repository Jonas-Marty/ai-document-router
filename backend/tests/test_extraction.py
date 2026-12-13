"""Extraction tests. PDFs are generated with pypdf so there are no binary fixtures."""

import io
from collections.abc import Callable

import pytest
from fpdf import FPDF
from PIL import Image
from pypdf import PdfWriter

from app.services import extraction, inbox
from app.services.extraction import NO_TEXT_LAYER_MESSAGE, extension_of, extract


def blank_pdf(pages: int = 1) -> bytes:
    """A structurally valid PDF with no text layer -- what an image-only scan looks like."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


class TestExtension:
    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            ("scan.pdf", ".pdf"),
            ("scan.PDF", ".pdf"),
            ("a.b.tiff", ".tiff"),
            ("noextension", ""),
            ("trailingdot.", ""),
            ("2026.05.13 WIR Bank Bestätigung.pdf", ".pdf"),
        ],
    )
    def test_extension_of(self, filename: str, expected: str) -> None:
        assert extension_of(filename) == expected


class TestHashAndSize:
    def test_hash_is_stable_and_size_is_the_byte_count(self) -> None:
        data = b"hello world"

        first = extract(data, "x.bin")
        second = extract(data, "x.bin")

        assert first.content_hash == second.content_hash
        assert len(first.content_hash) == 64
        assert first.file_size_bytes == 11

    def test_different_bytes_hash_differently(self) -> None:
        assert extract(b"a", "x.bin").content_hash != extract(b"b", "x.bin").content_hash


class TestMime:
    def test_prefers_the_servers_content_type(self) -> None:
        assert extract(b"x", "scan.bin", "application/pdf").mime_type == "application/pdf"

    def test_falls_back_to_the_extension(self) -> None:
        assert extract(b"x", "scan.png").mime_type == "image/png"

    def test_unknown_extension_is_octet_stream(self) -> None:
        assert extract(b"x", "scan.weird").mime_type == "application/octet-stream"


class TestPdfs:
    def test_counts_pages(self) -> None:
        assert extract(blank_pdf(pages=3), "scan.pdf").page_count == 3

    def test_a_pdf_without_a_text_layer_fails_readably(self) -> None:
        """SPEC 6.3: this must not raise -- the document stays approvable by hand."""
        result = extract(blank_pdf(), "scan.pdf")

        assert result.text_error == NO_TEXT_LAYER_MESSAGE
        assert result.has_usable_text is False
        assert result.page_count == 1

    def test_corrupt_pdf_bytes_fail_readably(self) -> None:
        result = extract(b"%PDF-1.7 this is not really a pdf", "scan.pdf", "application/pdf")

        assert result.text_error is not None
        assert result.has_usable_text is False
        assert result.page_count is None

    def test_scanner_noise_below_the_threshold_counts_as_no_text_layer(self) -> None:
        """One real sample extracted 26 characters of nothing useful. Sending that to the
        model as if it were content produces a confident, wrong answer."""
        assert extraction.MIN_MEANINGFUL_TEXT_CHARS > 26


def letter() -> bytes:
    """A sender's block on the left, the recipient's on the right, and a small table."""
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    for y, (left, right) in enumerate(
        [("Orell Fuessli AG", "Herr Max Muster"), ("8036 Zuerich", "8000 Zuerich")]
    ):
        pdf.text(20, 20 + y * 5, left)
        pdf.text(120, 20 + y * 5, right)
    pdf.text(20, 45, "Artikel")
    pdf.text(140, 45, "Preis")
    for y, (item, price) in enumerate([("Buch: Der Process", "24.90"), ("Versand", "7.00")]):
        pdf.text(20, 52 + y * 6, item)
        pdf.text(140, 52 + y * 6, price)
    return bytes(pdf.output())


class TestLayout:
    def test_plain_text_runs_the_two_blocks_together(self) -> None:
        text = extract(letter(), "letter.pdf").text

        assert "Orell Fuessli AG Herr Max Muster" in text

    def test_layout_keeps_the_blocks_apart_and_the_prices_under_their_header(self) -> None:
        lines = extract(letter(), "letter.pdf", layout=True).text.splitlines()

        first = next(line for line in lines if line.startswith("Orell"))
        assert first.split("   ")[-1].strip() == "Herr Max Muster"
        header = next(line for line in lines if line.startswith("Artikel"))
        prices = [line for line in lines if line.rstrip().endswith(("24.90", "7.00"))]
        assert {line.index(line.split()[-1]) for line in prices} == {header.index("Preis")}

    def test_squeezing_drops_the_margin_and_wide_gaps_but_not_alignment(self) -> None:
        page = "\n".join(
            [
                "      Name            Total",
                "",
                "",
                "",
                "      Buch            24.90",
                "      Versand          7.00",
            ]
        )

        assert extraction.squeeze_layout(page) == "\n".join(
            ["Name      Total", "", "Buch      24.90", "Versand    7.00"]
        )


class TestImages:
    def test_images_have_no_page_count_and_no_text(self) -> None:
        result = extract(b"\x89PNG\r\n\x1a\n" + b"0" * 100, "scan.png")

        assert result.page_count is None
        assert result.text_error == NO_TEXT_LAYER_MESSAGE

    def test_pypdf_is_never_handed_a_non_pdf(self) -> None:
        # A 6 MB PNG reaching PdfReader would be a slow, noisy failure.
        result = extract(b"not a pdf at all", "photo.png")

        assert result.mime_type == "image/png"
        assert result.text_error == NO_TEXT_LAYER_MESSAGE


def _png_size(page: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(page)) as image:
        return image.size


class TestRenderPages:
    """PDFium answered "Data format error" for files the preview shows fine: photos, which
    it can't read at all, and damaged PDFs that pdf.js repairs and PDFium doesn't."""

    def test_renders_a_clean_pdf(self) -> None:
        pages = extraction.render_pages(blank_pdf(3))

        assert len(pages) == extraction.MAX_RENDERED_PAGES
        assert pages[0].startswith(b"\x89PNG")

    def test_reads_a_jpeg_photo(self) -> None:
        buffer = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(buffer, format="JPEG")

        pages = extraction.render_pages(buffer.getvalue())

        assert len(pages) == 1
        assert _png_size(pages[0]) == (400, 300)

    def test_brings_a_large_photo_down_to_a_page(self) -> None:
        buffer = io.BytesIO()
        Image.new("RGB", (4000, 3000), "white").save(buffer, format="JPEG")

        (page,) = extraction.render_pages(buffer.getvalue())

        assert max(_png_size(page)) == extraction.MAX_IMAGE_SIDE

    def test_turns_a_sideways_photo_upright(self) -> None:
        exif = Image.Exif()
        exif[0x0112] = 6  # Orientation: rotate 90 CW to view
        buffer = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(buffer, format="JPEG", exif=exif)

        (page,) = extraction.render_pages(buffer.getvalue())

        assert _png_size(page) == (300, 400)

    def test_lays_a_transparent_image_over_white(self) -> None:
        image = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
        image.paste((0, 0, 0, 255), (10, 10, 20, 20))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")

        (page,) = extraction.render_pages(buffer.getvalue())

        with Image.open(io.BytesIO(page)) as rendered:
            assert rendered.getpixel((0, 0)) == (255, 255, 255)
            assert rendered.getpixel((15, 15)) == (0, 0, 0)

    def test_reads_the_pages_of_a_multipage_tiff(self) -> None:
        frames = [Image.new("RGB", (100, 140), "white") for _ in range(3)]
        buffer = io.BytesIO()
        frames[0].save(buffer, format="TIFF", save_all=True, append_images=frames[1:])

        pages = extraction.render_pages(buffer.getvalue())

        assert len(pages) == extraction.MAX_RENDERED_PAGES

    @pytest.mark.parametrize(
        "damage",
        [
            pytest.param(lambda pdf: b"\0" * 2048 + pdf, id="junk-before-header"),
            pytest.param(lambda pdf: pdf[pdf.index(b"\n") + 1 :], id="no-header"),
        ],
    )
    def test_repairs_a_pdf_pdfium_refuses(self, damage: Callable[[bytes], bytes]) -> None:
        pages = extraction.render_pages(damage(blank_pdf(1)))

        assert len(pages) == 1

    def test_a_file_that_is_neither_still_fails_readably(self) -> None:
        with pytest.raises(extraction.RenderUnavailable, match="couldn't be rendered"):
            extraction.render_pages(b"not a document at all")

    def test_a_damaged_image_says_image_not_pdf(self) -> None:
        buffer = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(buffer, format="PNG")

        with pytest.raises(extraction.RenderUnavailable, match="image couldn't be read"):
            extraction.render_pages(buffer.getvalue()[:200])

    def test_an_oversized_image_fails_readably(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
        buffer = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(buffer, format="PNG")

        with pytest.raises(extraction.RenderUnavailable, match="image couldn't be read"):
            extraction.render_pages(buffer.getvalue())


def test_a_thumbnail_is_drawn_from_a_pdf_pdfium_refuses() -> None:
    image = inbox._first_page(b"\0" * 2048 + blank_pdf(2), is_image=False)

    assert image is not None
