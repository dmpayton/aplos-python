from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from aplos._params import build_params, format_datetime


def test_build_params_formats_each_type_and_drops_none() -> None:
    params = build_params(
        f_text="smith",
        f_int=1000,
        f_decimal=Decimal("123.45"),
        f_float=1.5,
        f_yes=True,
        f_no=False,
        f_date=dt.date(2024, 1, 31),
        f_datetime=dt.datetime(2024, 1, 31, 13, 5, 9, 123456, tzinfo=dt.UTC),
        f_missing=None,
    )

    assert params == {
        "f_text": "smith",
        "f_int": "1000",
        "f_decimal": "123.45",
        "f_float": "1.5",
        "f_yes": "y",
        "f_no": "n",
        "f_date": "2024-01-31",
        "f_datetime": "2024-01-31T13:05:09.123+0000",
    }


def test_format_datetime_keeps_offset() -> None:
    value = dt.datetime(2014, 12, 31, 1, 23, 45, tzinfo=dt.timezone(dt.timedelta(hours=-7)))

    assert format_datetime(value) == "2014-12-31T01:23:45.000-0700"


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        format_datetime(dt.datetime(2024, 1, 1))  # noqa: DTZ001


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1E+2"), "100"),
        (Decimal("123.450"), "123.450"),
        (1e16, "10000000000000000"),
        (1e-7, "0.0000001"),
        (0.1, "0.1"),
    ],
)
def test_numbers_never_use_exponent_notation(value: Decimal | float, expected: str) -> None:
    assert build_params(f_amount=value) == {"f_amount": expected}
