import pytest

from app.services import date_format


@pytest.mark.parametrize(
    "pattern",
    ["yyyy.MM.dd", "yyyy-MM-dd", "dd.MM.yyyy", "MM/dd/yyyy", "d.M.yyyy", "yyyyMMdd", "YYYY.MM.DD"],
)
def test_accepts_usable_formats(pattern: str) -> None:
    assert date_format.validate(pattern) is None


@pytest.mark.parametrize(
    ("pattern", "message"),
    [
        ("", "Enter a date format"),
        ("yyyy.MM", "needs a day"),
        ("yyyy", "needs a month and a day"),
        ("yyyy.MM.dd.yy", "year appears twice"),
        ("yyyy.MMM.dd", '"MMM" is not a date part'),
        ("yyyyMd", "Put a separator next to M"),
        ("dd.MM.yyyy 1", "not digits"),
    ],
)
def test_refuses_unusable_formats(pattern: str, message: str) -> None:
    error = date_format.validate(pattern)
    assert error is not None
    assert message in error
