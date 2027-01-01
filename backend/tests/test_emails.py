"""Emails as documents: reading .eml and .msg, and what the model and the preview get."""

import struct
from collections.abc import Iterator
from datetime import UTC, datetime
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app import db
from app.deps import get_webdav
from app.main import app
from app.services import emails, extraction, msg_format
from tests.test_documents_api import FakeWebDav, make_document
from tests.test_extraction import letter

PNG = b"\x89PNG tiny"
# Made once: each PDF carries the moment it was written.
LETTER = letter()


def eml(
    text: str | None = "Guten Tag, anbei die Rechnung.",
    html: str | None = None,
    subject: str = "Ihre Rechnung für Dezember",
    pdf: bytes | None = None,
) -> bytes:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "Swisscom <rechnung@swisscom.example>"
    message["To"] = "jo@example.org"
    message["Date"] = "Thu, 03 Dec 2026 00:30:00 +0100"
    if text is not None:
        message.set_content(text)
    if html is not None:
        if text is None:
            message.set_content(html, subtype="html")
        else:
            message.add_alternative(html, subtype="html")
    if pdf is not None:
        message.add_attachment(pdf, maintype="application", subtype="pdf", filename="R-1.pdf")
    return message.as_bytes()


# --- a .msg to read ----------------------------------------------------------------------

Tree = dict[str, "bytes | Tree"]


def compound_file(tree: Tree) -> bytes:
    """A minimal version 3 compound file: streams under 4096 bytes in the mini stream, the
    rest in sectors of their own, siblings chained to the right instead of balanced."""
    entries: list[list[object]] = [["Root Entry", 5, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0, 0]]
    mini, mini_fat, big = b"", [], []

    def add(children: Tree, parent: int) -> None:
        nonlocal mini
        previous = None
        for name, content in children.items():
            index = len(entries)
            entry: list[object] = [name, 2, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0, 0]
            entries.append(entry)
            if previous is None:
                entries[parent][4] = index
            else:
                entries[previous][3] = index
            previous = index
            if isinstance(content, dict):
                entry[1] = 1
                add(content, index)
            elif len(content) >= 4096:
                big.append((entry, content))
                entry[6] = len(content)
            else:
                first = len(mini_fat)
                blocks = -(-len(content) // 64)
                mini_fat.extend(range(first + 1, first + blocks))
                if blocks:
                    mini_fat.append(0xFFFFFFFE)
                mini += content.ljust(blocks * 64, b"\0")
                entry[5], entry[6] = (first if blocks else 0xFFFFFFFE), len(content)

    add(tree, 0)
    fat: list[int] = [0xFFFFFFFD]  # sector 0 is the FAT itself
    body = b""

    def place(data: bytes) -> int:
        nonlocal body
        first = len(fat)
        count = -(-len(data) // 512)
        if not count:
            return 0xFFFFFFFE
        fat.extend(range(first + 1, first + count))
        fat.append(0xFFFFFFFE)
        body += data.ljust(count * 512, b"\0")
        return first

    for entry, content in big:
        entry[5] = place(content)
    entries[0][5], entries[0][6] = place(mini), len(mini)
    mini_fat_start = place(b"".join(struct.pack("<I", n) for n in mini_fat).ljust(512, b"\xff"))
    directory = b""
    for name, kind, left, right, child, start, size in entries:
        raw = str(name).encode("utf-16-le") + b"\0\0"
        directory += raw.ljust(64, b"\0") + struct.pack("<HBB", len(raw), kind, 1)
        directory += struct.pack("<3I", left, right, child) + bytes(36)
        directory += struct.pack("<IQ", start, size)
    directory_start = place(directory)
    assert len(fat) <= 128
    header = msg_format.SIGNATURE + bytes(16) + struct.pack("<5H", 62, 3, 0xFFFE, 9, 6) + bytes(6)
    header += struct.pack("<8I", 0, 1, directory_start, 0, 4096, mini_fat_start, 1, 0xFFFFFFFE)
    header += struct.pack("<2I", 0, 0) + b"\xff" * (108 * 4)
    table = b"".join(struct.pack("<I", n) for n in fat).ljust(512, b"\xff")
    return header + table + body


def wide(number: int, value: str) -> Tree:
    return {f"__substg1.0_{number:04X}001F": value.encode("utf-16-le")}


def msg(**extra: "bytes | Tree") -> bytes:
    sent = datetime(2026, 12, 3, 9, 15, tzinfo=UTC)
    ticks = int((sent - datetime(1601, 1, 1, tzinfo=UTC)).total_seconds()) * 10_000_000
    properties = bytes(32) + struct.pack("<2HIQ", 0x40, 0x39, 0, ticks)
    tree: Tree = {
        "__properties_version1.0": properties,
        **wide(0x0037, "Prämienrechnung 2027"),
        **wide(0x0C1A, "Helsana"),
        **wide(0x5D01, "service@helsana.example"),
        **wide(0x0E04, "Jo Muster"),
        **wide(0x1000, "Guten Tag\r\nHier ist Ihre Prämienrechnung.\r\n"),
        "__attach_version1.0_#00000000": {
            "__properties_version1.0": bytes(8),
            **wide(0x3707, "Police.pdf"),
            "__substg1.0_37010102": LETTER,
        },
        **extra,
    }
    return compound_file(tree)


class TestEml:
    def test_reads_headers_and_text(self) -> None:
        email = emails.parse(eml())
        assert email.subject == "Ihre Rechnung für Dezember"
        assert email.sender == "Swisscom <rechnung@swisscom.example>"
        assert email.text.strip() == "Guten Tag, anbei die Rechnung."
        assert email.sent_at is not None
        assert email.sent_at.astimezone(UTC) == datetime(2026, 12, 2, 23, 30, tzinfo=UTC)

    def test_the_date_is_the_senders_day(self) -> None:
        assert "Date: 2026-12-03 00:30" in emails.header_text(emails.parse(eml()))

    def test_wrong_charset_is_still_read(self) -> None:
        raw = b"From: a@b.ch\nContent-Type: text/plain; charset=nonsense\n\nGr\xfcezi"
        assert emails.parse(raw).text == "Grüezi"

    def test_a_malformed_date_and_address_are_left_out(self) -> None:
        email = emails.parse(b"From: <<@\nTo: \nDate: yesterday\nSubject: Hi\n\nText")
        assert (email.sent_at, email.subject, email.text) == (None, "Hi", "Text")

    def test_an_attached_email_is_one_attachment(self) -> None:
        outer, inner = EmailMessage(), EmailMessage()
        inner["Subject"] = "Original"
        inner.set_content("inner words")
        outer["Subject"] = "Fwd"
        outer.set_content("outer words")
        outer.add_attachment(inner)
        email = emails.parse(outer.as_bytes())
        assert "inner" not in email.text
        assert [item.name for item in email.attachments] == ["Original.eml"]

    @pytest.mark.parametrize("data", [b"", b"just some words", b"\x00\x01\x02" * 50])
    def test_not_an_email(self, data: bytes) -> None:
        with pytest.raises(emails.EmailUnreadable):
            emails.parse(data)


class TestMsg:
    def test_reads_an_outlook_message(self) -> None:
        email = emails.parse(msg())
        assert email.subject == "Prämienrechnung 2027"
        assert email.sender == "Helsana <service@helsana.example>"
        assert email.to == "Jo Muster"
        assert email.sent_at == datetime(2026, 12, 3, 9, 15, tzinfo=UTC)
        assert "Hier ist Ihre Prämienrechnung." in email.text
        assert [(a.name, a.mime_type) for a in email.attachments] == [
            ("Police.pdf", "application/pdf")
        ]
        assert email.attachments[0].data == LETTER

    def test_a_stream_too_big_for_the_mini_stream(self) -> None:
        text = "Viele Worte. " * 1000
        assert emails.parse(msg(**wide(0x1000, text))).text == text

    def test_html_in_the_messages_codepage(self) -> None:
        html = "<p>Grüezi</p>".encode("cp1252")
        assert emails.parse(msg(**{"__substg1.0_10130102": html})).html == "<p>Grüezi</p>"

    def test_an_exchange_path_is_not_shown_as_an_address(self) -> None:
        tree = {"__substg1.0_5D01001F": "/O=EXCHANGE/CN=X@Y".encode("utf-16-le")}
        assert emails.parse(msg(**tree)).sender == "Helsana"

    def test_every_truncation_is_an_error_or_a_message_never_a_crash(self) -> None:
        whole = msg()
        for size in range(8, len(whole), 97):
            try:
                emails.parse(whole[:size])
            except emails.EmailUnreadable:
                pass

    def test_a_looping_sector_chain_ends(self) -> None:
        data = bytearray(msg())
        directory = struct.unpack_from("<I", data, 48)[0]
        struct.pack_into("<I", data, 512 + directory * 4, directory)
        with pytest.raises(emails.EmailUnreadable):
            emails.parse(bytes(data))


class TestText:
    def test_the_model_gets_headers_body_and_attached_pdf(self) -> None:
        result = extraction.extract(eml(pdf=LETTER), "mail.eml", "application/octet-stream")
        assert result.mime_type == "message/rfc822"
        assert result.text_error is None and result.page_count is None
        assert result.text.startswith("Email\nSubject: Ihre Rechnung für Dezember\nFrom: Swisscom")
        assert "Attachments: R-1.pdf" in result.text
        assert result.text.index("anbei die Rechnung") < result.text.index("Attachment R-1.pdf:")

    def test_a_broken_attached_pdf_does_not_lose_the_email(self) -> None:
        result = extraction.extract(eml(pdf=b"not a pdf"), "mail.eml")
        assert result.text_error is None and "anbei die Rechnung" in result.text

    def test_an_unreadable_file_says_so(self) -> None:
        result = extraction.extract(b"words", "mail.msg")
        assert result.mime_type == "application/vnd.ms-outlook"
        assert result.text_error is not None and "email" in result.text_error

    def test_html_only(self) -> None:
        html = (
            "<html><head><title>T</title><style>p{color:red}</style></head><body><p>Total</p>"
            "<table><tr><td>Betrag</td><td>CHF&nbsp;79.90</td></tr></table></body></html>"
        )
        assert emails.body_text(emails.parse(eml(None, html))) == "Total\n\nBetrag CHF 79.90"

    def test_a_stub_plain_part_gives_way_to_the_html(self) -> None:
        email = emails.parse(eml("Open in browser", "<p>" + "Ihre Bestellung " * 10 + "</p>"))
        assert emails.body_text(email).startswith("Ihre Bestellung")

    def test_tracking_links_are_dropped(self) -> None:
        email = emails.parse(eml("Pay <https://t.example/" + "x" * 200 + "> now"))
        assert emails.body_text(email) == "Pay now"


def with_logo() -> bytes:
    message = EmailMessage()
    message["Subject"] = "Logo"
    message.set_content("plain")
    message.add_alternative('<img src="cid:logo@x"><img src="cid:gone">', subtype="html")
    message.get_payload()[1].add_related(PNG, "image", "png", cid="<logo@x>")  # type: ignore[union-attr,index]
    return message.as_bytes()


class TestPreview:
    def test_the_mails_own_pictures_are_written_into_it(self) -> None:
        email = emails.parse(with_logo())
        assert '<img src="data:image/png;base64,iVBORyB0aW55"><img src="cid:gone">' in (
            emails.html_with_images(email)
        )
        assert emails.listed_attachments(email) == []

    def test_pictures_past_the_limit_stay_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(emails, "MAX_INLINE_IMAGE_BYTES", 3)
        assert "data:" not in emails.html_with_images(emails.parse(with_logo()))


@pytest.fixture(autouse=True)
def no_webdav_left_behind() -> Iterator[None]:
    yield
    app.dependency_overrides.pop(get_webdav, None)


def store(name: str, mime_type: str) -> str:
    with Session(db.engine) as session:
        document = make_document(name)
        document.mime_type = mime_type
        session.add(document)
        session.commit()
        return document.id


class TestEndpoint:
    def test_serves_the_parsed_email(self, client: TestClient) -> None:
        app.dependency_overrides[get_webdav] = lambda: FakeWebDav(eml(pdf=LETTER))
        document_id = store("mail.eml", "message/rfc822")
        body = client.get(f"/api/v1/documents/{document_id}/email").json()
        assert body["subject"] == "Ihre Rechnung für Dezember"
        assert body["sent_at"] == "2026-12-02T23:30:00Z"
        assert body["html"] is None
        assert body["attachments"] == [{"name": "R-1.pdf", "size_bytes": len(LETTER)}]

    def test_an_unreadable_email_is_422(self, client: TestClient) -> None:
        app.dependency_overrides[get_webdav] = lambda: FakeWebDav(b"no headers")
        document_id = store("mail.eml", "message/rfc822")
        assert client.get(f"/api/v1/documents/{document_id}/email").status_code == 422

    def test_a_pdf_has_no_email(self, client: TestClient) -> None:
        app.dependency_overrides[get_webdav] = lambda: FakeWebDav()
        document_id = store("a.pdf", "application/pdf")
        assert client.get(f"/api/v1/documents/{document_id}/email").status_code == 404

    def test_the_file_itself_is_a_download(self, client: TestClient) -> None:
        app.dependency_overrides[get_webdav] = lambda: FakeWebDav(eml())
        document_id = store("mail.eml", "message/rfc822")
        response = client.get(f"/api/v1/documents/{document_id}/content")
        assert response.headers["content-disposition"].startswith("attachment;")
