"""Finding a document that was scanned before (SPEC 6.2c).

A second scan has other bytes and often a slightly different proposed name, so neither the
hash nor the name finds it. Its text does: nearly the same words. Similar words alone are not
enough, though -- next month's payslip differs from this one in a date and a number -- so a
date or long number that each side has and the other lacks rules the match out.

Files that were never documents here have no text to compare. For those in the target folder
the name has to do, which is why that is offered as "might be", not "looks like".
"""

import logging
import re
from collections import Counter
from collections.abc import Set
from dataclasses import dataclass
from functools import lru_cache

from sqlmodel import Session, col, select

from app.models import (
    AppSettings,
    Document,
    DocumentStatus,
    HistoryAction,
    HistoryEntry,
    Reading,
)
from app.schemas import SimilarDocumentRead
from app.services import settings as settings_service
from app.services.errors import AppError
from app.services.folders import viewable_type
from app.services.knowledge import normalise
from app.services.paths import assert_within_allowed_roots, normalize_path
from app.services.webdav import WebDavService

logger = logging.getLogger(__name__)

# Share of words two texts must have in common. Forms from one sender share most of theirs, so
# it is high -- unless several dates agree too, which a different document's rarely do. Then a
# poor scan, or a model that read the page in another way, may differ in more words.
MIN_WORDS_SHARED = 0.8
MIN_WORDS_SHARED_WITH_DATES = 0.6
DATES_THAT_CONFIRM = 2
# A text shorter than this says too little to call two documents the same.
MIN_WORDS = 10
# Digits a number needs to identify something: an amount, an invoice or an account.
MIN_NUMBER_DIGITS = 5
# In a name, a period or a short invoice number counts too; a single digit does not.
MIN_NAME_DIGITS = 2
# Shorter words ("AG", "der") are in too many names to mean anything.
MIN_NAME_WORD = 4

_WORD = re.compile(r"\w+")
_NUMBER = re.compile(r"\d[\d.,'’:\-]*")
_NOT_DIGIT = re.compile(r"\D")
_DAY_FIRST = re.compile(r"(?<!\d)(\d{1,2})[./-] ?(\d{1,2})[./-] ?((?:19|20)?\d{2})(?!\d)")
_YEAR_FIRST = re.compile(r"(?<!\d)((?:19|20)\d{2})[-./](\d{1,2})[-./](\d{1,2})(?!\d)")
_MONTHS = (
    ("januar", "january", "janvier", "gennaio", "jan"),
    ("februar", "february", "février", "febbraio", "feb"),
    ("märz", "march", "mars", "marzo", "mrz", "mar"),
    ("april", "avril", "aprile", "apr"),
    ("mai", "may", "maggio"),
    ("juni", "june", "juin", "giugno", "jun"),
    ("juli", "july", "juillet", "luglio", "jul"),
    ("august", "août", "agosto", "aug"),
    ("september", "septembre", "settembre", "sept", "sep"),
    ("oktober", "october", "octobre", "ottobre", "okt", "oct"),
    ("november", "novembre", "nov"),
    ("dezember", "december", "décembre", "dicembre", "dez", "dec"),
)
_MONTH_NUMBER = {name: number for number, names in enumerate(_MONTHS, 1) for name in names}
_MONTH_NAMES = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_NAMED_MONTH = re.compile(
    rf"(?:(?<!\d)(\d{{1,2}})(?:\.|st|nd|rd|th|er)?\s*)?\b({_MONTH_NAMES})\b\.?,?\s*"
    r"((?:19|20)\d{2})(?!\d)"
)
# "October 30, 2026", as English invoices print it.
_MONTH_FIRST = re.compile(
    rf"\b({_MONTH_NAMES})\b\.?\s*(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})(?!\d)"
)

# What a document calls itself. A receipt repeats its invoice's number, amounts and dates, and
# so contradicts nothing in it; only this tells the two apart.
_KINDS = {
    "receipt": ("receipt", "quittung", "reçu", "ricevuta", "kaufbeleg", "zahlungsbestätigung"),
    "invoice": ("invoice", "rechnung", "facture", "fattura"),
    "reminder": ("mahnung", "zahlungserinnerung", "reminder", "rappel"),
    "credit": ("gutschrift",),
    "offer": ("offerte", "angebot", "quote", "quotation"),
    "confirmation": ("auftragsbestätigung", "bestellbestätigung"),
    "delivery": ("lieferschein",),
}
# Words from the start in which that heading is looked for: past a letterhead and an address,
# but short of the small print, where "reminder" or "offer" says nothing about the document.
HEADING_WORDS = 80
_KIND_OF = {word: kind for kind, words in _KINDS.items() for word in words}

_NAME_DATE = re.compile(r"^((?:19|20)\d{2})[-._ ]?(\d{2})[-._ ]?(\d{2})(?!\d)")
_NAME_WORD = re.compile(r"[^\W\d_]+")


@dataclass(frozen=True)
class Fingerprint:
    words: Counter[str]
    # "2026-01-18", or "2026-01" where only a month is named.
    dates: frozenset[str]
    numbers: frozenset[str]
    # By the first such word near the top: in a receipt the title comes before "Invoice number".
    kind: str | None


@lru_cache(maxsize=4096)
def fingerprint(text: str) -> Fingerprint:
    """What a text is compared by. Cached: a stored reading never changes, and one review
    compares against every document there is."""
    folded = text.casefold()
    dates: set[str] = set()

    def take(year: str, month: int, day: str | None) -> bool:
        if not 1 <= month <= 12 or (day is not None and not 1 <= int(day) <= 31):
            return False
        full = year if len(year) == 4 else f"20{year}"
        dates.add(f"{full}-{month:02}" + (f"-{int(day):02}" if day else ""))
        return True

    def cut(pattern: re.Pattern[str], source: str, order: tuple[int, int, int]) -> str:
        """Collect the dates and take them out, so they aren't counted as numbers too."""

        def replace(match: re.Match[str]) -> str:
            year, month, day = (match[index] for index in order)
            number = _MONTH_NUMBER.get(month) or int(month)
            return " " if take(year, number, day) else match[0]

        return pattern.sub(replace, source)

    rest = cut(_YEAR_FIRST, folded, (1, 2, 3))
    rest = cut(_DAY_FIRST, rest, (3, 2, 1))
    rest = cut(_MONTH_FIRST, rest, (3, 1, 2))
    rest = cut(_NAMED_MONTH, rest, (3, 2, 1))
    numbers = (_NOT_DIGIT.sub("", found) for found in _NUMBER.findall(rest))
    words = _WORD.findall(folded)
    return Fingerprint(
        words=Counter(words),
        dates=frozenset(dates),
        numbers=frozenset(n for n in numbers if len(n) >= MIN_NUMBER_DIGITS),
        kind=next((_KIND_OF[word] for word in words[:HEADING_WORDS] if word in _KIND_OF), None),
    )


def words_shared(a: Fingerprint, b: Fingerprint) -> float:
    total = (a.words | b.words).total()
    return (a.words & b.words).total() / total if total else 0.0


def _one_digit_apart(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b, strict=True)) == 1


def _conflict(a: Set[str], b: Set[str], *, misreads: bool = False) -> bool:
    """Whether each side has a value the other lacks.

    One-sided is no conflict: a scan that lost a line lacks its numbers without having others
    in their place. With `misreads`, two values one digit apart are taken for one value.
    """
    only_a, only_b = a - b, b - a
    if misreads:
        only_a, only_b = (
            {x for x in only_a if not any(_one_digit_apart(x, y) for y in only_b)},
            {y for y in only_b if not any(_one_digit_apart(x, y) for x in only_a)},
        )
    return bool(only_a) and bool(only_b)


def same_text(a: Fingerprint, b: Fingerprint) -> bool:
    """Whether two readings are of the same document.

    Dates are compared exactly: the 25.01. and the 25.02. are one digit apart, and that is
    all that tells two payslips from each other. At least one date or long number has to agree:
    without any, two copies of a leaflet and two letters from one template look alike.
    """
    if min(a.words.total(), b.words.total()) < MIN_WORDS:
        return False
    if a.kind and b.kind and a.kind != b.kind:
        return False
    dates_shared = len(a.dates & b.dates)
    if not dates_shared and not a.numbers & b.numbers:
        return False
    confirmed = dates_shared >= DATES_THAT_CONFIRM
    return (
        not _conflict(a.dates, b.dates)
        and not _conflict(a.numbers, b.numbers, misreads=True)
        and words_shared(a, b) >= (MIN_WORDS_SHARED_WITH_DATES if confirmed else MIN_WORDS_SHARED)
    )


def _numbers_in_name(name: str) -> set[str]:
    found = (_NOT_DIGIT.sub("", number) for number in _NUMBER.findall(name))
    return {number for number in found if len(number) >= MIN_NAME_DIGITS}


def same_name(name: str, sender: str, other: str) -> bool:
    """Whether two filenames could be of one document: same date and sender, something else
    in common, and no numbers that contradict each other. Neither name has its extension."""
    date, other_date = _NAME_DATE.match(name), _NAME_DATE.match(other)
    if date is None or other_date is None or date.groups() != other_date.groups():
        return False
    key = normalise(sender)
    rest, other_rest = name[date.end() :], other[other_date.end() :]
    if not key or key not in normalise(other_rest):
        return False
    numbers, other_numbers = _numbers_in_name(rest), _numbers_in_name(other_rest)
    if _conflict(numbers, other_numbers):
        return False
    if numbers & other_numbers:
        return True
    words = [
        word
        for word in (normalise(found) for found in _NAME_WORD.findall(rest))
        if len(word) >= MIN_NAME_WORD and word not in key
    ]
    # Contained rather than equal: German writes "Kreditkarte Abrechnung" as one word too.
    return any(word in normalise(other_rest) for word in words)


def find_by_text(session: Session, document: Document) -> list[SimilarDocumentRead]:
    """The owner's other documents that read the same as this one, newest first.

    The same bytes count whatever was read: a model reads one file differently each time, and
    documents from before that was checked at ingest have no same_file_as. The document that
    same_file_as does name is left out, since the review already shows it. So is one outside
    today's folders: the app cannot open it, and it belongs to a setup the owner moved away from.
    """
    reading = session.get(Reading, document.reading_id) if document.reading_id else None
    if reading is None:
        return []
    app_settings = settings_service.get_settings(session, document.user_id)
    wanted = fingerprint(reading.text)
    hashes = _hashes(document)
    rows = session.exec(
        select(Document, Reading.text)
        .join(Reading, col(Reading.id) == col(Document.reading_id))
        .where(
            Document.user_id == document.user_id,
            Document.id != document.id,
            Document.id != (document.same_file_as_id or ""),
        )
        .order_by(col(Document.discovered_at).desc())
    ).all()
    return [
        _describe(session, other)
        for other, text in rows
        if settings_service.in_current_folders(app_settings, other.webdav_path)
        and (hashes & _hashes(other) or same_text(wanted, fingerprint(text)))
    ]


def _hashes(document: Document) -> set[str]:
    return {document.content_hash, document.original_hash or document.content_hash}


def _describe(session: Session, document: Document) -> SimilarDocumentRead:
    filed_at = None
    if document.status is DocumentStatus.moved:
        filed_at = session.exec(
            select(HistoryEntry.processed_at)
            .where(
                HistoryEntry.document_id == document.id, HistoryEntry.action == HistoryAction.moved
            )
            .order_by(col(HistoryEntry.processed_at).desc())
        ).first()
    return SimilarDocumentRead(
        id=document.id,
        path=document.webdav_path,
        status=document.status,
        discovered_at=document.discovered_at,
        filed_at=filed_at,
        gone=document.gone_since is not None,
    )


def find_by_name(
    session: Session,
    webdav: WebDavService,
    app_settings: AppSettings,
    document: Document,
    folder_path: str,
    name: str,
    sender: str,
) -> list[SimilarDocumentRead]:
    """Files in the target folder whose name could be this document's.

    Leaves out files whose text is known, since comparing that says more than the name does.
    Only ever a hint, and asked for while a path is typed: a folder that is not there, not
    allowed or not reachable has no hint to give rather than an error to show.
    """
    try:
        folder = assert_within_allowed_roots(folder_path, app_settings.allowed_root_folders)
        entries = webdav.list_dir(folder)
    except (AppError, ValueError) as exc:
        logger.debug("No name check in the target folder: %s", exc)
        return []
    candidates = [
        path
        for entry in entries
        if not entry.is_dir
        and viewable_type(entry.name) is not None
        and (path := normalize_path(entry.path)) != document.webdav_path
        and (stem := entry.name.rpartition(".")[0]) != name
        and same_name(name, sender, stem)
    ]
    if not candidates:
        return []
    compared = set(
        session.exec(
            select(Document.webdav_path).where(
                Document.user_id == document.user_id,
                col(Document.webdav_path).in_(candidates),
                col(Document.gone_since).is_(None),
                col(Document.reading_id).is_not(None),
            )
        )
    )
    return [SimilarDocumentRead(path=path) for path in candidates if path not in compared]
