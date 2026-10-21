from __future__ import annotations

import datetime as dt
from email.utils import format_datetime

import httpx
import pytest

from aplos._base_client import (
    MAX_RETRY_AFTER,
    MAX_RETRY_DELAY,
    NOT_GIVEN,
    is_idempotent,
    parse_retry_after,
    retry_delay,
    should_retry_error,
    should_retry_status,
)


@pytest.mark.parametrize(
    ("method", "expected"), [("GET", True), ("PUT", True), ("DELETE", True), ("POST", False)]
)
def test_is_idempotent(method: str, *, expected: bool) -> None:
    assert is_idempotent(method) is expected


@pytest.mark.parametrize(
    ("status", "idempotent", "expected"),
    [
        (503, True, True),
        (500, True, True),
        (504, True, True),
        (503, False, False),
        (429, False, True),
        (400, True, False),
        (404, True, False),
        (501, True, False),
    ],
)
def test_should_retry_status(status: int, *, idempotent: bool, expected: bool) -> None:
    assert should_retry_status(status, idempotent=idempotent) is expected


@pytest.mark.parametrize(
    ("error", "idempotent", "expected"),
    [
        (httpx.ConnectError("x"), False, True),
        (httpx.ConnectTimeout("x"), False, True),
        (httpx.PoolTimeout("x"), False, True),
        (httpx.ReadTimeout("x"), False, False),
        (httpx.RemoteProtocolError("x"), False, False),
        (httpx.ReadTimeout("x"), True, True),
        (httpx.RemoteProtocolError("x"), True, True),
    ],
)
def test_should_retry_error(
    error: httpx.TransportError, *, idempotent: bool, expected: bool
) -> None:
    assert should_retry_error(error, idempotent=idempotent) is expected


def test_retry_delay_backs_off_exponentially_with_jitter_and_a_cap() -> None:
    for attempt, base in [(0, 0.5), (1, 1.0), (2, 2.0), (10, MAX_RETRY_DELAY)]:
        delay = retry_delay(attempt)
        assert base * 0.75 <= delay <= base


def test_retry_delay_honors_retry_after_up_to_a_cap() -> None:
    assert retry_delay(0, httpx.Response(429, headers={"Retry-After": "7"})) == 7
    assert retry_delay(0, httpx.Response(429, headers={"Retry-After": "9999"})) == MAX_RETRY_AFTER
    assert retry_delay(0, httpx.Response(503)) <= 0.5


def test_parse_retry_after() -> None:
    soon = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=30)

    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("1.5") == 1.5
    assert parse_retry_after("-3") == 0
    assert parse_retry_after("not a date") is None
    in_seconds = parse_retry_after(format_datetime(soon, usegmt=True))
    assert in_seconds is not None
    assert 25 < in_seconds <= 30
    assert parse_retry_after("Thu, 01 Jan 2015 00:00:00 GMT") == 0


def test_not_given_repr() -> None:
    assert repr(NOT_GIVEN) == "NOT_GIVEN"
