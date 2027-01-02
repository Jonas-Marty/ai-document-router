"""Names in the target folder to compare a new one's spelling with (SPEC 8.3 item 6)."""

import unicodedata

import pytest

from app.services import similar_names
from app.services.webdav import WebDavEntry


def found(filename: str, *others: str) -> list[tuple[str, int]]:
    entries = [WebDavEntry(path=f"/D/{name}", name=name, is_dir=False) for name in others]
    return [(s.newest.name, s.alike_count) for s in similar_names.find(filename, entries)]


@pytest.mark.parametrize(
    "other",
    [
        "2025.12.01 Sunrize - Rechnung.pdf",
        "2025.12.01 sunrise Rechnungen.pdf",
        "2025.12.01 Sunrise AG - Rechnung Dezember.pdf",
        "Sun rise - Rechnung.PNG",
        "2024.02.01 Sunrize - Vertrag Internet und Telefon.pdf",
    ],
)
def test_finds_another_spelling(other: str) -> None:
    assert found("2026.01.01 Sunrise - Rechnung.pdf", other) == [(other, 1)]


@pytest.mark.parametrize(
    "other", ["2026.01.01 Migros - Quittung.pdf", "2026.01.01.pdf", "scan0001.pdf"]
)
def test_leaves_out_unrelated_names_however_alike_their_dates(other: str) -> None:
    assert found("2026.01.01 Sunrise - Rechnung.pdf", other) == []


def test_one_row_per_spelling_with_the_newest_file() -> None:
    assert found(
        "2026.04.01 Sunrise Rechnung.pdf",
        "2026.03.01 Sunrise Rechnung.pdf",
        "2026.02.01 Sunrise AG Rechnung.pdf",
        "2026.01.01 Sunrise Rechnung.pdf",
    ) == [("2026.03.01 Sunrise Rechnung.pdf", 2), ("2026.02.01 Sunrise AG Rechnung.pdf", 1)]


def test_accents_match_however_they_are_encoded() -> None:
    other = unicodedata.normalize("NFD", "2025 Zürich Steuern.pdf")
    assert found("2026 Zürich Steuern.pdf", other) == [(other, 1)]


def test_leaves_out_the_same_name_and_answers_an_empty_one() -> None:
    assert found("a name.pdf", "a name.pdf") == []
    assert found(".pdf", "a name.pdf") == []


def test_compares_only_the_newest_files_of_a_huge_folder() -> None:
    others = [f"Other {n}.pdf" for n in range(similar_names.MAX_COMPARED - 1)]
    near, beyond = "2025 Sunrise.pdf", "2024 Sunrize.pdf"
    assert found("2026 Sunrise.pdf", *others, near, beyond) == [(near, 1)]
