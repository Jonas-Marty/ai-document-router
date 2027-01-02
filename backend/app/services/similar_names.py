"""Files in the target folder whose name reads like the one being written (SPEC 8.3 item 6).

For comparing spelling, so near misses are the point: "Sunrize Rechnung" has to find
"Sunrise Rechnung". Dates and numbers differ between files of one series and are ignored.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import islice

from app.services.extraction import extension_of
from app.services.webdav import WebDavEntry

MAX_SIMILAR = 5
# The newest files compared: this runs whenever the name changes, so the work needs a bound.
MAX_COMPARED = 2000
# Half the letters in common. A name starting with the same word, mostly the sender, counts
# whatever follows: another kind of document still shows how the sender is spelled.
MIN_SCORE = 0.5
# "Rechnung" and "Rechnungen" are one word here, "Januar" and "Februar" are not.
MIN_WORD_RATIO = 0.75
# For one word written as two ("Swiss card"), which no word-by-word comparison finds.
MIN_JOINED_RATIO = 0.85


@dataclass(frozen=True)
class SimilarName:
    newest: WebDavEntry
    # Files named the same apart from dates and numbers, this one included.
    alike_count: int


def find(filename: str, newest_first: Iterable[WebDavEntry]) -> list[SimilarName]:
    """The closest names, one per spelling, so a long series can't hide the odd one out."""
    wanted = _words(filename)
    if not wanted:
        return []

    spellings: dict[str, list[WebDavEntry]] = {}
    for entry in islice(newest_first, MAX_COMPARED):
        # The same name is a collision, which the form already reports.
        if entry.name != filename:
            spellings.setdefault(_spelling(entry.name), []).append(entry)

    known_ratios: dict[tuple[str, str], float] = {}
    scored = [
        (_score(wanted, _words(entries[0].name), known_ratios), entries)
        for entries in spellings.values()
    ]
    close = [
        (score, entries)
        for score, entries in scored
        if score >= MIN_SCORE or _same_start(wanted, _words(entries[0].name))
    ]
    # Stable, so equally close spellings stay newest first.
    close.sort(key=lambda item: item[0], reverse=True)
    return [SimilarName(entries[0], len(entries)) for _, entries in close[:MAX_SIMILAR]]


def _stem(filename: str) -> str:
    return filename[: len(filename) - len(extension_of(filename))]


def _spelling(filename: str) -> str:
    """The name with its numbers blanked; case, accents and punctuation still count."""
    return re.sub(r"\d+", "#", unicodedata.normalize("NFC", _stem(filename)))


def _words(filename: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", _stem(filename).casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return [word for word in re.findall(r"[^\W\d_]+", plain) if len(word) > 1]


def _same_start(wanted: list[str], other: list[str]) -> bool:
    return bool(other) and _ratio(wanted[0], other[0], MIN_WORD_RATIO) > 0


def _score(
    wanted: list[str], other: list[str], known_ratios: dict[tuple[str, str], float]
) -> float:
    """The share of both names' letters that sit in words the other name has too."""
    if not other:
        return 0.0

    def ratio(a: str, b: str) -> float:
        if (a, b) not in known_ratios:
            known_ratios[a, b] = _ratio(a, b, MIN_WORD_RATIO)
        return known_ratios[a, b]

    def shared(words: list[str], others: list[str], *, swap: bool) -> float:
        total = 0.0
        for word in words:
            best = max(ratio(o, word) if swap else ratio(word, o) for o in others)
            if best >= MIN_WORD_RATIO:
                total += len(word) * best
        return total

    letters = sum(map(len, wanted)) + sum(map(len, other))
    score = (shared(wanted, other, swap=False) + shared(other, wanted, swap=True)) / letters
    return max(score, _ratio("".join(wanted), "".join(other), MIN_JOINED_RATIO))


def _ratio(a: str, b: str, minimum: float) -> float:
    """How alike two strings are, or 0 below `minimum`."""
    if a == b:
        return 1.0
    # Lengths alone rule out many pairs, before the matcher's costly setup.
    if 2 * min(len(a), len(b)) < minimum * (len(a) + len(b)):
        return 0.0
    matcher = SequenceMatcher(None, a, b)
    if matcher.quick_ratio() < minimum:
        return 0.0
    ratio = matcher.ratio()
    return ratio if ratio >= minimum else 0.0
