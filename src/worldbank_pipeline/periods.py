"""Period parsing helpers for annual, quarterly and monthly World Bank periods."""

from __future__ import annotations

import re
from dataclasses import dataclass

PERIOD_RE = re.compile(r"^(?P<year>\d{4})(?:(?P<kind>[MQ])(?P<sub>\d{1,2}))?$")

# Annual, quarterly and monthly periods are distinct frequencies. The rank keeps
# ordering deterministic within a year if mixed periods ever occur.
_KIND_RANK = {None: 0, "Q": 1, "M": 2}


@dataclass(frozen=True)
class PeriodParts:
    year: int
    kind: str | None
    sub: int | None

    def order(self) -> tuple[int, int, int]:
        return (self.year, _KIND_RANK[self.kind], self.sub or 0)


def parse_period(value: str) -> PeriodParts:
    """Parse and validate a World Bank period string.

    Supported forms: ``YYYY``, ``YYYYQ1``..``YYYYQ4`` and ``YYYYM01``..``YYYYM12``.
    """

    if not isinstance(value, str):
        raise ValueError(f"Period must be a string, got {type(value).__name__}")
    match = PERIOD_RE.match(value.strip().upper())
    if not match:
        raise ValueError(
            f"Invalid period {value!r}; expected YYYY, YYYYM## or YYYYQ# (for example 2020, 2012M01, 2013Q1)"
        )
    year = int(match.group("year"))
    kind = match.group("kind")
    sub = int(match.group("sub")) if match.group("sub") is not None else None
    if kind == "M" and (sub is None or not 1 <= sub <= 12):
        raise ValueError(f"Invalid month in period {value!r}; month must be 01..12")
    if kind == "Q" and (sub is None or not 1 <= sub <= 4):
        raise ValueError(f"Invalid quarter in period {value!r}; quarter must be 1..4")
    return PeriodParts(year=year, kind=kind, sub=sub)


def normalize_period(value: str) -> str:
    """Return an uppercase canonical representation while preserving the period."""

    parts = parse_period(value)
    if parts.kind is None:
        return f"{parts.year:04d}"
    if parts.kind == "Q":
        return f"{parts.year:04d}Q{parts.sub}"
    return f"{parts.year:04d}M{parts.sub:02d}"


def period_order_key(value: str) -> tuple[int, int, int]:
    return parse_period(value).order()


def derive_year(value: str) -> int | None:
    """Derive an integer year when the period can be parsed reliably."""

    try:
        return parse_period(value).year
    except ValueError:
        return None


def period_in_range(period: str, start: str, end: str) -> bool:
    """Return True when ``period`` falls within the inclusive [start, end] range."""

    try:
        key = period_order_key(period)
    except ValueError:
        return False
    return period_order_key(start) <= key <= period_order_key(end)


def period_numeric_key(value: str) -> int:
    """Return a sortable integer key for inclusive range comparisons."""

    year, kind_rank, sub = period_order_key(value)
    return year * 10000 + kind_rank * 100 + sub
