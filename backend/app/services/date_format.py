"""The owner's date format (SPEC 8.7), checked here because the frontend's check is only
feedback (CLAUDE.md rule 6). Mirrors frontend/src/lib/dateFormat.ts: the same patterns must
be accepted and refused on both sides."""

import re

MAX_LENGTH = 32
_TOKENS = {"yyyy": "year", "yy": "year", "mm": "month", "m": "month", "dd": "day", "d": "day"}
# One or two digits: without a separator beside it, where it ends cannot be told.
_VARIABLE = {"m", "d"}


def validate(pattern: str) -> str | None:
    """Why `pattern` cannot be used, or None. Letters are matched ignoring case, since without
    times there is no minute for "mm" to be confused with."""
    if not pattern:
        return "Enter a date format, for example yyyy.MM.dd."
    if len(pattern) > MAX_LENGTH:
        return f"Keep the date format to {MAX_LENGTH} characters or fewer."
    if re.search(r"\d", pattern):
        return "Use letters for the parts of the date, not digits."
    # Runs of one letter, so "yyyyMMdd" is three parts; case-insensitive, so "Yy" is one run.
    parts = [m.group(0) for m in re.finditer(r"([a-z])\1*|[^a-z]+", pattern, re.IGNORECASE)]
    seen: dict[str, str] = {}
    previous_was_token = False
    previous_variable = False
    for part in parts:
        if not part[0].isalpha():
            previous_was_token = False
            previous_variable = False
            continue
        key = part.lower()
        kind = _TOKENS.get(key)
        if kind is None:
            return f'"{part}" is not a date part. Use yyyy or yy, MM or M, and dd or d.'
        if kind in seen:
            return f"The {kind} appears twice ({seen[kind]} and {part})."
        variable = key in _VARIABLE
        if previous_was_token and (variable or previous_variable):
            return f"Put a separator next to {part}: a one-digit day or month needs one."
        seen[kind] = part
        previous_was_token = True
        previous_variable = variable
    missing = [kind for kind in ("year", "month", "day") if kind not in seen]
    if missing:
        return f"The date format needs a {' and a '.join(missing)}."
    return None
