"""Opt-in tests against the real Aplos API. Read-only: they only send GET requests.

Run with::

    APLOS_CLIENT_ID=... APLOS_PRIVATE_KEY_PATH=~/.config/aplos/aplos.key uv run pytest -m live

They are deselected by default (see ``addopts`` in pyproject.toml), so CI never runs them.
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
import pydantic
import pytest

import aplos

if TYPE_CHECKING:
    from collections.abc import Iterator

    from _pytest.terminal import TerminalReporter

#: Undocumented fields seen in responses, by model name. Reported at the end of the run.
UNKNOWN_FIELDS: defaultdict[str, set[str]] = defaultdict(set)


def record_unknown_fields(value: object) -> None:
    """Note any fields Aplos returned that a response model doesn't declare, recursively."""
    if isinstance(value, list):
        for item in value:
            record_unknown_fields(item)
    elif isinstance(value, pydantic.BaseModel):
        if value.model_extra:
            UNKNOWN_FIELDS[type(value).__name__].update(value.model_extra)
        for name in type(value).model_fields:
            record_unknown_fields(getattr(value, name))


class WriteAttemptedError(Exception):
    """A live test tried to send something other than a GET. Never allowed."""


@dataclass(frozen=True)
class Exchange:
    """One request/response pair seen by :class:`ReadOnlyTransport`."""

    method: str
    path: str
    params: dict[str, str]
    status: int
    body: Any  # the parsed JSON response, or None if it wasn't JSON

    @property
    def is_auth(self) -> bool:
        return "/auth/" in self.path


class ReadOnlyTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """Sends real requests, but refuses anything but GET and records every exchange.

    Every live client is built on one of these, so a test can't write to the books.
    """

    #: Every transport created in this run, so the summary can count auth calls.
    instances: list[ReadOnlyTransport] = []  # noqa: RUF012

    def __init__(self) -> None:
        self.exchanges: list[Exchange] = []
        self._sync = httpx.HTTPTransport()
        self._async = httpx.AsyncHTTPTransport()
        ReadOnlyTransport.instances.append(self)

    @staticmethod
    def _check(request: httpx.Request) -> None:
        if request.method != "GET":
            msg = f"Live tests are read-only; refusing {request.method} {request.url.path}"
            raise WriteAttemptedError(msg)

    def _record(self, request: httpx.Request, response: httpx.Response) -> None:
        try:
            body = json.loads(response.content)
        except ValueError:
            body = None
        self.exchanges.append(
            Exchange(
                request.method,
                request.url.path,
                dict(request.url.params.multi_items()),
                response.status_code,
                body,
            )
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._check(request)
        response = self._sync.handle_request(request)
        response.read()
        self._record(request, response)
        return response

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self._check(request)
        response = await self._async.handle_async_request(request)
        await response.aread()
        self._record(request, response)
        return response

    def close(self) -> None:
        self._sync.close()

    async def aclose(self) -> None:
        await self._async.aclose()

    def api_exchanges(self, start: int = 0) -> list[Exchange]:
        """Exchanges from index ``start`` on, without the auth calls."""
        return [e for e in self.exchanges[start:] if not e.is_auth]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/live/" in item.nodeid:
            item.add_marker(pytest.mark.live)


@pytest.fixture(autouse=True)
def _clean_env() -> None:
    """Override the unit tests' fixture: live tests need the real credentials."""


@pytest.fixture(scope="package", autouse=True)
def _read_only_guard() -> Iterator[None]:
    """Refuse any non-GET request from any httpx client, however it was built.

    Patches the real network transports only; FakeAplos uses a MockTransport and is unaffected.
    Package-scoped, so it is torn down after the last test in tests/live/: a session-scoped
    patch would outlive the live tests and break respx-mocked writes in the unit tests.
    """
    sync = httpx.HTTPTransport.handle_request
    asynchronous = httpx.AsyncHTTPTransport.handle_async_request

    def guarded_sync(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        ReadOnlyTransport._check(request)
        return sync(self, request)

    async def guarded_async(
        self: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        ReadOnlyTransport._check(request)
        return await asynchronous(self, request)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(httpx.HTTPTransport, "handle_request", guarded_sync)
        patch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guarded_async)
        yield


@pytest.fixture(scope="session")
def live_transport() -> Iterator[ReadOnlyTransport]:
    transport = ReadOnlyTransport()
    yield transport
    transport.close()


@pytest.fixture(scope="session")
def live_client(live_transport: ReadOnlyTransport) -> Iterator[aplos.Aplos]:
    if not os.environ.get("APLOS_CLIENT_ID") or not (
        os.environ.get("APLOS_PRIVATE_KEY") or os.environ.get("APLOS_PRIVATE_KEY_PATH")
    ):
        pytest.skip("Set APLOS_CLIENT_ID and APLOS_PRIVATE_KEY_PATH to run live tests.")
    # One client for the whole session, so the run makes a single auth call.
    http = httpx.Client(transport=live_transport, timeout=httpx.Timeout(30.0, connect=10.0))
    try:
        with aplos.Aplos(http_client=http) as client:
            yield client
    finally:
        http.close()


def pytest_terminal_summary(terminalreporter: TerminalReporter) -> None:
    if ReadOnlyTransport.instances:
        exchanges = [e for t in ReadOnlyTransport.instances for e in t.exchanges]
        auth = sum(e.is_auth for e in exchanges)
        terminalreporter.section("Live API usage")
        terminalreporter.write_line(
            f"{auth} auth call(s), {len(exchanges) - auth} API request(s); "
            f"methods used: {', '.join(sorted({e.method for e in exchanges}))}"
        )
    if not UNKNOWN_FIELDS:
        return
    terminalreporter.section("Undocumented fields returned by Aplos")
    for model, fields in sorted(UNKNOWN_FIELDS.items()):
        terminalreporter.write_line(f"{model}: {', '.join(sorted(fields))}")
