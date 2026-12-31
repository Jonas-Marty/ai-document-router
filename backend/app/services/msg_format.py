"""Read Outlook's .msg container: an OLE compound file with one stream per MAPI property.

Reading only, and only what a mail needs. Written here rather than taken from a library: the
one that reads .msg whole is GPL and brings six packages. Every chain and tree walk is bounded,
because these files come from outside: a sector chain that loops must end in an error.
"""

import codecs
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_FREE = 0xFFFFFFFA  # this and above are markers, not sector numbers
_NO_ENTRY = 0xFFFFFFFF
_STORAGE, _STREAM, _ROOT = 1, 2, 5

# MAPI property ids and types, [MS-OXPROPS].
_SUBJECT = 0x0037
_CLIENT_SUBMIT_TIME = 0x0039
_TRANSPORT_HEADERS = 0x007D
_SENDER_NAME = 0x0C1A
_SENDER_EMAIL = 0x0C1F
_SENDER_SMTP = 0x5D01
_DISPLAY_CC = 0x0E03
_DISPLAY_TO = 0x0E04
_DELIVERY_TIME = 0x0E06
_BODY = 0x1000
_BODY_HTML = 0x1013
_DISPLAY_NAME = 0x3001
_ATTACH_DATA = 0x3701
_ATTACH_SHORT_NAME = 0x3704
_ATTACH_LONG_NAME = 0x3707
_ATTACH_MIME = 0x370E
_ATTACH_CONTENT_ID = 0x3712
_INTERNET_CODEPAGE = 0x3FDE
_MESSAGE_CODEPAGE = 0x3FFD

_TYPE_INT = 0x0003
_TYPE_STRING8 = 0x001E
_TYPE_UNICODE = 0x001F
_TYPE_TIME = 0x0040
_TYPE_BINARY = 0x0102

_PROPERTIES = "__properties_version1.0"
_TOP_LEVEL_HEADER = 32
_CODECS = {20127: "ascii", 50220: "iso-2022-jp", 51949: "euc-kr", 65001: "utf-8"}


class MsgUnreadable(Exception):
    """Not a compound file, or a damaged one."""


@dataclass
class MsgAttachment:
    name: str
    mime_type: str | None
    content_id: str | None
    data: bytes


@dataclass
class MsgContents:
    subject: str
    sender_name: str
    sender_address: str
    to: str
    cc: str
    transport_headers: str
    sent_at: datetime | None
    text: str
    html: str
    attachments: list[MsgAttachment]


@dataclass
class _Entry:
    kind: int
    start: int
    size: int
    children: dict[str, "_Entry"] = field(default_factory=dict)


def parse(data: bytes) -> MsgContents:
    """Raises MsgUnreadable."""
    try:
        return _message(_CompoundFile(data))
    except (struct.error, IndexError, OverflowError) as exc:
        raise MsgUnreadable("it is damaged or cut off") from exc


class _CompoundFile:
    def __init__(self, data: bytes) -> None:
        if not data.startswith(SIGNATURE):
            raise MsgUnreadable("it is not an Outlook message")
        self._data = data
        major, _, sector_shift, mini_shift = struct.unpack_from("<4H", data, 26)
        if sector_shift not in (9, 12) or mini_shift != 6:
            raise MsgUnreadable("its sector size is not one Outlook writes")
        self._shift = sector_shift
        self._sector_size = 1 << sector_shift
        directory_start = struct.unpack_from("<I", data, 48)[0]
        self._mini_cutoff, mini_fat_start = struct.unpack_from("<2I", data, 56)
        self._fat = self._read_fat()
        self._mini_fat = self._numbers(self._chain(mini_fat_start))
        self.root = self._read_directory(self._chain(directory_start), version=major)
        self._mini_stream = self._chain(self.root.start)

    def read(self, entry: _Entry) -> bytes:
        if entry.size >= self._mini_cutoff:
            return self._chain(entry.start)[: entry.size]
        parts = []
        for sector in _follow(entry.start, self._mini_fat):
            parts.append(self._mini_stream[sector * 64 : (sector + 1) * 64])
        return b"".join(parts)[: entry.size]

    def _sector(self, number: int) -> bytes:
        start = (number + 1) << self._shift
        return self._data[start : start + self._sector_size]

    def _chain(self, start: int) -> bytes:
        return b"".join(self._sector(number) for number in _follow(start, self._fat))

    @staticmethod
    def _numbers(data: bytes) -> tuple[int, ...]:
        count = len(data) // 4
        return struct.unpack_from(f"<{count}I", data)

    def _read_fat(self) -> tuple[int, ...]:
        sectors = list(struct.unpack_from("<109I", self._data, 76))
        following = struct.unpack_from("<I", self._data, 68)[0]
        seen: set[int] = set()
        while following < _FREE:
            if following in seen:
                raise MsgUnreadable("its sector table loops")
            seen.add(following)
            *more, following = self._numbers(self._sector(following))
            sectors += more
        used = [number for number in sectors if number < _FREE]
        if len(used) != len(set(used)):
            raise MsgUnreadable("its sector table repeats itself")
        return self._numbers(b"".join(self._sector(number) for number in used))

    def _read_directory(self, data: bytes, version: int) -> _Entry:
        raw: list[tuple[str, int, int, int, _Entry]] = []
        for offset in range(0, len(data) - 127, 128):
            name_length, kind = struct.unpack_from("<HB", data, offset + 64)
            left, right, child = struct.unpack_from("<3I", data, offset + 68)
            start, size = struct.unpack_from("<IQ", data, offset + 116)
            if version == 3:
                # The upper half is undefined in version 3 files, and not always zero.
                size &= 0xFFFFFFFF
            raw_name = data[offset : offset + max(min(name_length, 64) - 2, 0)]
            name = raw_name.decode("utf-16-le", "replace")
            raw.append((name, left, right, child, _Entry(kind, start, size)))
        if not raw or raw[0][4].kind != _ROOT:
            raise MsgUnreadable("it has no root folder")

        root = raw[0][4]
        seen = {0}
        pending = [(raw[0][3], root)]
        while pending:
            index, parent = pending.pop()
            if index == _NO_ENTRY:
                continue
            if index in seen or index >= len(raw):
                raise MsgUnreadable("its folder tree is damaged")
            seen.add(index)
            name, left, right, child, entry = raw[index]
            parent.children[name.lower()] = entry
            pending += [(left, parent), (right, parent)]
            if entry.kind == _STORAGE:
                pending.append((child, entry))
        return root


def _follow(start: int, table: tuple[int, ...]) -> Iterator[int]:
    """The sector numbers of one chain."""
    number = start
    for _ in range(len(table) + 1):
        if number >= _FREE:
            return
        if number >= len(table):
            raise MsgUnreadable("it is cut off")
        yield number
        number = table[number]
    raise MsgUnreadable("a sector chain loops")


class _Properties:
    """One storage's MAPI properties: the message's own, or one attachment's."""

    def __init__(
        self, file: _CompoundFile, storage: _Entry, header: int, codepage: int | None = None
    ) -> None:
        self._file = file
        self._storage = storage
        self._fixed: dict[tuple[int, int], bytes] = {}
        stream = storage.children.get(_PROPERTIES)
        table = file.read(stream) if stream is not None else b""
        for offset in range(header, len(table) - 15, 16):
            kind, number = struct.unpack_from("<2H", table, offset)
            self._fixed[number, kind] = table[offset + 8 : offset + 16]
        self.codepage = (
            codepage or self.integer(_MESSAGE_CODEPAGE) or self.integer(_INTERNET_CODEPAGE) or 1252
        )

    def integer(self, number: int) -> int | None:
        raw = self._fixed.get((number, _TYPE_INT))
        return int.from_bytes(raw[:4], "little") if raw else None

    def time(self, number: int) -> datetime | None:
        raw = self._fixed.get((number, _TYPE_TIME))
        ticks = int.from_bytes(raw, "little") if raw else 0
        if not ticks:
            return None
        try:
            return datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10)
        except OverflowError:
            return None

    def binary(self, number: int, kind: int = _TYPE_BINARY) -> bytes | None:
        entry = self._storage.children.get(f"__substg1.0_{number:04x}{kind:04x}")
        if entry is None or entry.kind != _STREAM:
            return None
        return self._file.read(entry)

    def string(self, number: int) -> str:
        unicode = self.binary(number, _TYPE_UNICODE)
        if unicode is not None:
            return unicode.decode("utf-16-le", "replace").rstrip("\0")
        narrow = self.binary(number, _TYPE_STRING8)
        return _decode(narrow, self.codepage).rstrip("\0") if narrow is not None else ""


def _decode(data: bytes, codepage: int) -> str:
    """By the codepage the message names, unless the bytes are plainly UTF-8: Outlook does not
    always update the number when it stores a UTF-8 body."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    name = _CODECS.get(codepage)
    if name is None:
        name = f"iso8859-{codepage - 28590}" if 28591 <= codepage <= 28605 else f"cp{codepage}"
    try:
        codecs.lookup(name)
    except LookupError:
        name = "cp1252"
    return data.decode(name, "replace")


def _message(file: _CompoundFile) -> MsgContents:
    message = _Properties(file, file.root, _TOP_LEVEL_HEADER)
    html = message.string(_BODY_HTML)
    if not html:
        raw = message.binary(_BODY_HTML)
        if raw:
            html = _decode(raw, message.integer(_INTERNET_CODEPAGE) or message.codepage)
    return MsgContents(
        subject=message.string(_SUBJECT),
        sender_name=message.string(_SENDER_NAME),
        sender_address=message.string(_SENDER_SMTP) or message.string(_SENDER_EMAIL),
        to=message.string(_DISPLAY_TO),
        cc=message.string(_DISPLAY_CC),
        transport_headers=message.string(_TRANSPORT_HEADERS),
        sent_at=message.time(_CLIENT_SUBMIT_TIME) or message.time(_DELIVERY_TIME),
        text=message.string(_BODY),
        html=html,
        attachments=[
            _attachment(_Properties(file, storage, 8, message.codepage))
            for name, storage in sorted(file.root.children.items())
            if name.startswith("__attach_version1.0_") and storage.kind == _STORAGE
        ],
    )


def _attachment(properties: _Properties) -> MsgAttachment:
    return MsgAttachment(
        name=properties.string(_ATTACH_LONG_NAME)
        or properties.string(_ATTACH_SHORT_NAME)
        or properties.string(_DISPLAY_NAME),
        mime_type=properties.string(_ATTACH_MIME) or None,
        content_id=properties.string(_ATTACH_CONTENT_ID) or None,
        # Nothing for a message attached to this one: that is a folder of its own.
        data=properties.binary(_ATTACH_DATA) or b"",
    )
