"""Finding a document that was scanned before (SPEC 6.2b).

A second scan has other bytes and often a slightly different proposed name, so neither the
hash nor the name finds it. Its text does: nearly the same words. Similar words alone are not
enough, though -- next month's payslip differs from this one in a date and a number -- so a
date or long number that each side has and the other lacks rules the match out.
"""

import re
from collections import Counter
from collections.abc import Set
from dataclasses import dataclass
from functools import lru_cache

# Share of words two texts must have in common. Low on purpose: a poor scan loses many words,
# and it is the dates and numbers that tell similar documents apart.
MIN_WORDS_SHARED = 0.6
# A text shorter than this says too little to call two documents the same.
MIN_WORDS = 10
# Digits a number needs to identify something: an amount, an invoice or an account.
MIN_NUMBER_DIGITS = 5

_WORD = re.compile(r"\w+")
_NUMBER = re.compile(r"\d[\d.,'’:\-]*")
_NOT_DIGIT = re.compile(r"\D")
_DAY_FIRST = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./]((?:19|20)?\d{2})(?!\d)")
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
_NAMED_MONTH = re.compile(
    r"(?:(?<!\d)(\d{1,2})\.?\s*)?\b("
    + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
    + r")\b\.?\s*((?:19|20)\d{2})(?!\d)"
)


@dataclass(frozen=True)
class Fingerprint:
    words: Counter[str]
    # "2026-01-18", or "2026-01" where only a month is named.
    dates: frozenset[str]
    numbers: frozenset[str]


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
    rest = cut(_NAMED_MONTH, rest, (3, 2, 1))
    numbers = (_NOT_DIGIT.sub("", found) for found in _NUMBER.findall(rest))
    return Fingerprint(
        words=Counter(_WORD.findall(folded)),
        dates=frozenset(dates),
        numbers=frozenset(n for n in numbers if len(n) >= MIN_NUMBER_DIGITS),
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
    all that tells two payslips from each other.
    """
    if min(a.words.total(), b.words.total()) < MIN_WORDS:
        return False
    return (
        not _conflict(a.dates, b.dates)
        and not _conflict(a.numbers, b.numbers, misreads=True)
        and words_shared(a, b) >= MIN_WORDS_SHARED
    )
