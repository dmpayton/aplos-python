"""Conversion of Python filter values into Aplos query parameters."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

FilterValue = str | int | float | Decimal | bool | dt.date | dt.datetime | None


def format_datetime(value: dt.datetime) -> str:
    """Format a timezone-aware datetime as Aplos expects: ``yyyy-MM-ddTHH:mm:ss.SSSZ``."""
    if value.utcoffset() is None:
        msg = f"Datetime filters must be timezone-aware, got naive {value!r}."
        raise ValueError(msg)
    return f"{value:%Y-%m-%dT%H:%M:%S}.{value.microsecond // 1000:03d}{value:%z}"


def format_value(value: str | int | float | Decimal | bool | dt.date | dt.datetime) -> str:  # noqa: FBT001
    # Order matters: bool is an int, and datetime is a date.
    if isinstance(value, bool):
        return "y" if value else "n"
    if isinstance(value, dt.datetime):
        return format_datetime(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float):
        value = Decimal(repr(value))
    if isinstance(value, Decimal):
        return format(value, "f")  # never exponent notation, e.g. "100" rather than "1E+2"
    return str(value)


def build_params(**filters: FilterValue) -> dict[str, str]:
    """Build query parameters, dropping filters that weren't given (``None``)."""
    return {name: format_value(value) for name, value in filters.items() if value is not None}
