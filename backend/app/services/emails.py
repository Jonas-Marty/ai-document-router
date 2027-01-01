"""Emails saved as files (.eml, .msg): their text for the model, their body for the preview.

An email has no pages, so none of the page readers apply to it. It has something better, its
own text, and every configuration reads that (SPEC 6.3a).
"""

import base64
import logging
import mimetypes
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from email import message_from_bytes, message_from_string, policy
from email.message import MIMEPart
from html.parser import HTMLParser
from urllib.parse import unquote

from app.services import msg_format

logger = logging.getLogger(__name__)

EML_MIME = "message/rfc822"
MSG_MIME = "application/vnd.ms-outlook"
EMAIL_TYPES = {".eml": EML_MIME, ".msg": MSG_MIME}

# Pictures inside the body travel in the preview's JSON. A signature logo is a few KB; past
# this in total, the rest stay out rather than making the review screen wait.
MAX_INLINE_IMAGE_BYTES = 8_000_000
# Far beyond any mail's words; a bound so a huge generated body stays quick to read.
MAX_HTML_CHARS = 2_000_000


class EmailUnreadable(Exception):
    """The file is not an email the app can read."""


@dataclass(frozen=True)
class Attachment:
    name: str
    mime_type: str
    data: bytes
    content_id: str | None = None


@dataclass(frozen=True)
class Email:
    subject: str
    sender: str
    to: str
    cc: str
    sent_at: datetime | None
    text: str
    # As it was sent: untrusted, and only ever shown in a sandboxed frame.
    html: str
    attachments: list[Attachment]


def is_email(mime_type: str) -> bool:
    return mime_type in (EML_MIME, MSG_MIME)


def parse(data: bytes) -> Email:
    """Raises EmailUnreadable. The bytes decide which format it is, not the name."""
    try:
        if data.startswith(msg_format.SIGNATURE):
            return _from_msg(msg_format.parse(data))
        return _from_eml(data)
    except msg_format.MsgUnreadable as exc:
        raise EmailUnreadable(f"This email couldn't be read: {exc}.") from exc
    except EmailUnreadable:
        raise
    except Exception as exc:  # noqa: BLE001 - the email package raises broadly on bad input
        logger.warning("Could not read an email: %s", exc)
        raise EmailUnreadable("This email couldn't be read: it is damaged.") from exc


# --- .msg --------------------------------------------------------------------------------


def _from_msg(contents: msg_format.MsgContents) -> Email:
    # Only a received mail has these, and they say more than Outlook's own fields: the
    # sender's local date, and recipients with their addresses.
    headers = message_from_string(contents.transport_headers.lstrip(), policy=policy.default)
    address = contents.sender_address
    # An Exchange directory path ("/O=EXCHANGELABS/...") instead of an address says nothing.
    usable = "@" in address and not address.startswith("/") and address != contents.sender_name
    known = address if usable else ""
    sender = f"{contents.sender_name} <{known}>" if known else contents.sender_name
    return Email(
        subject=contents.subject or _header(headers, "Subject"),
        sender=sender.strip() or _header(headers, "From"),
        to=_header(headers, "To") or contents.to,
        cc=_header(headers, "Cc") or contents.cc,
        sent_at=_sent_at(headers) or contents.sent_at,
        text=contents.text,
        html=contents.html,
        attachments=[
            Attachment(
                name=attachment.name or "Attachment",
                mime_type=_type_of(attachment),
                data=attachment.data,
                content_id=attachment.content_id,
            )
            for attachment in contents.attachments
        ],
    )


def _type_of(attachment: msg_format.MsgAttachment) -> str:
    # Outlook often leaves the type out.
    guessed = attachment.mime_type or mimetypes.guess_type(attachment.name)[0]
    return (guessed or "application/octet-stream").lower()


# --- .eml --------------------------------------------------------------------------------


def _from_eml(data: bytes) -> Email:
    message = message_from_bytes(data, policy=policy.default)
    if not any(message[name] for name in ("From", "To", "Subject", "Date", "Received")):
        raise EmailUnreadable("This file has no email headers, so it isn't an email.")
    texts: list[str] = []
    pages: list[str] = []
    attachments: list[Attachment] = []
    for part in _leaves(message):
        kind = part.get_content_type()
        name = part.get_filename()
        if kind == EML_MIME:
            attached = part.get_payload()
            inner = attached[0] if isinstance(attached, list) and attached else None
            subject = _header(inner, "Subject") if isinstance(inner, MIMEPart) else ""
            attachments.append(
                Attachment(
                    name=name or f"{subject or 'Email'}.eml",
                    mime_type=kind,
                    data=inner.as_bytes() if isinstance(inner, MIMEPart) else b"",
                )
            )
        elif kind in ("text/plain", "text/html") and not name and not part.is_attachment():
            (texts if kind == "text/plain" else pages).append(_part_text(part))
        else:
            payload = part.get_payload(decode=True)
            content_id = str(part["Content-ID"] or "").strip().strip("<>")
            attachments.append(
                Attachment(
                    name=name or "Attachment",
                    mime_type=kind,
                    data=payload if isinstance(payload, bytes) else b"",
                    content_id=content_id or None,
                )
            )
    return Email(
        subject=_header(message, "Subject"),
        sender=_header(message, "From"),
        to=_header(message, "To"),
        cc=_header(message, "Cc"),
        sent_at=_sent_at(message),
        text="\n\n".join(texts),
        html="\n".join(pages),
        attachments=attachments,
    )


def _leaves(message: MIMEPart) -> Iterator[MIMEPart]:
    """Every part that isn't a container. An attached email is one part: its own text and
    attachments are not this email's."""
    pending = [message]
    while pending:
        part = pending.pop()
        if part.get_content_maintype() == "multipart" and part.is_multipart():
            pending += reversed(list(part.iter_parts()))
        else:
            yield part


def _part_text(part: MIMEPart) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset)
    except (LookupError, UnicodeDecodeError):
        pass
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload.decode("cp1252", "replace")


def _header(message: MIMEPart, name: str) -> str:
    # The email package parses a header when it is read, and has raised on malformed ones;
    # one bad address line is no reason to lose the email.
    try:
        return " ".join(str(message[name] or "").split())
    except Exception as exc:  # noqa: BLE001 - see above
        logger.debug("Skipping a malformed %s header: %s", name, exc)
        return ""


def _sent_at(message: MIMEPart) -> datetime | None:
    try:
        value = getattr(message["Date"], "datetime", None)
    except Exception:  # noqa: BLE001 - as in _header
        return None
    return value if isinstance(value, datetime) else None


# --- text --------------------------------------------------------------------------------


def body_text(email: Email) -> str:
    """The words of the body. The plain part when it says as much as the HTML one: some
    senders fill it with only "View this email in your browser"."""
    plain = _tidy(email.text)
    from_html = _tidy(html_to_text(email.html)) if email.html else ""
    return from_html if len(from_html) > 2 * len(plain) else plain


def header_text(email: Email) -> str:
    """The lines above the body, worded as a printed email has them."""
    lines = [
        ("Subject", email.subject),
        ("From", email.sender),
        ("To", email.to),
        ("Cc", email.cc),
        ("Date", email.sent_at.strftime("%Y-%m-%d %H:%M") if email.sent_at else ""),
        ("Attachments", ", ".join(item.name for item in listed_attachments(email))),
    ]
    return "\n".join(["Email", *(f"{label}: {value}" for label, value in lines if value)])


# Tracking links run to hundreds of characters each and would crowd the words out of the prompt.
_LONG_URL = re.compile(r"<?https?://[^\s<>]{80,}>?")
# Outlook's plain text says "[cid:image001.png@01D0A524]" where the body has a picture.
_PICTURE_MARK = re.compile(r"\[cid:[^\]\s]+\]", re.IGNORECASE)
# Invisible padding that newsletters put after their preview line.
_INVISIBLE = re.compile("[\u00ad\u034f\u200b-\u200f\u2060\ufeff]")


def _tidy(text: str) -> str:
    text = _PICTURE_MARK.sub("", _LONG_URL.sub("", text))
    text = _INVISIBLE.sub("", text).replace("\u00a0", " ")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


_BLOCKS = frozenset(
    "address article blockquote br dd div dl dt footer h1 h2 h3 h4 h5 h6 header hr li ol p pre "
    "section table tr ul".split()
)
_HIDDEN = frozenset({"script", "style", "title"})


class _TextOf(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HIDDEN:
            self._hidden = tag
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == self._hidden:
            self._hidden = None
        elif tag in _BLOCKS and tag not in ("br", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._hidden is None:
            # A line break in the source is only a space on the page.
            self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    parser = _TextOf()
    parser.feed(html[:MAX_HTML_CHARS])
    parser.close()
    return "".join(parser.parts)


# --- preview -----------------------------------------------------------------------------

_CID = re.compile(r"cid:([^\"'\s)>\]]+)", re.IGNORECASE)


def _cid_of(reference: str) -> str:
    return unquote(reference).lower()


def listed_attachments(email: Email) -> list[Attachment]:
    """The attachments a mail program would list: not the pictures its body already shows."""
    shown = {_cid_of(reference) for reference in _CID.findall(email.html + email.text)}
    return [
        item
        for item in email.attachments
        if item.content_id is None or item.content_id.lower() not in shown
    ]


def html_with_images(email: Email) -> str:
    """The body with its own pictures written into it, so the preview's frame can show them
    without being allowed to load anything."""
    images = {
        item.content_id.lower(): item
        for item in email.attachments
        # The type comes from the mail and goes into the markup, so nothing but a type.
        if item.content_id and re.fullmatch(r"image/[\w.+-]+", item.mime_type)
    }
    used = 0

    def embed(match: re.Match[str]) -> str:
        nonlocal used
        image = images.get(_cid_of(match[1]))
        if image is None or used + len(image.data) > MAX_INLINE_IMAGE_BYTES:
            return match[0]
        used += len(image.data)
        return f"data:{image.mime_type};base64,{base64.b64encode(image.data).decode()}"

    return _CID.sub(embed, email.html)
