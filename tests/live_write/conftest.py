"""Opt-in WRITE tests against a throwaway Aplos trial account. Never point these at real books.

Aplos has no sandbox, so create a separate free-trial account, enable the API there, and add a
fund named exactly ``aplos-python sandbox``. Run with::

    APLOS_LIVE_WRITE=1 APLOS_TRIAL_CLIENT_ID=... \
        APLOS_TRIAL_PRIVATE_KEY_PATH=~/.config/aplos/trial.key uv run pytest -m live_write

They are deselected by default (see ``addopts`` in pyproject.toml), so CI never runs them, and
``-m live`` (the read-only suite against real books) never selects them. Selecting them isn't
enough, though: without ``APLOS_LIVE_WRITE=1`` they skip, so a stray ``-m "not live"`` with the
trial variables exported can't write anything.

Safety, in layers:

* Only ``APLOS_TRIAL_*`` variables are used as credentials; the real
  ``APLOS_CLIENT_ID``/``APLOS_PRIVATE_KEY*`` are never a fallback (``APLOS_CLIENT_ID`` is only
  compared), and the run aborts if both name the same client.
* Before any write, the ``sandbox`` fixture requires the account to hold a fund named
  ``aplos-python sandbox``. Without it the run exits with an error (it never skips, never writes).
* :class:`GuardedTransport` refuses every non-GET request until that check has passed, and
  afterwards only lets writes through to the resources the tests exercise.
* Every record a test creates is tagged with ``aplos-python live_write <run id>`` and deleted in
  a finalizer, even if the test fails. Records with that tag left behind by a crashed run are
  swept at the start of the next one, and this run's tagged records (e.g. created but never
  tracked) are swept again at the end. Anything that still can't be deleted is reported loudly
  and makes the run exit non-zero.
* One client (one auth call) serves the whole run; the async smoke test adds a second.
"""

from __future__ import annotations

import json
import os
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

import httpx
import pytest

import aplos
from aplos import models
from tests.live_write.parity import Parity

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from _pytest.terminal import TerminalReporter


T = TypeVar("T")

SANDBOX_FUND = "aplos-python sandbox"
#: Every record the suite creates carries this text, followed by the run ID.
MARKER_PREFIX = "aplos-python live_write"
#: The only resources a guarded run may write to.
WRITABLE = (
    "purposes",
    "transactions",
    "payables",
    "receivables",
    "contributions",
    "individual_contributions",
)

#: What the tests learned about the real API's behavior, for the terminal summary.
OBSERVATIONS: list[str] = []
#: What the start-of-run sweep deleted from earlier runs.
SWEPT: list[str] = []
#: What the end-of-run sweep deleted: this run's records that no test tracked.
UNTRACKED: list[str] = []
#: Records that could not be deleted, even by the sweeps. Any entry fails the run.
LEFTOVERS: list[str] = []
#: Deleting must go in this order: a record can block the deletion of the ones after it.
DELETE_ORDER = (
    ("contributions",),
    ("individual_contributions",),
    ("payables", "receivables"),
    ("transactions",),
    ("purposes",),
)


def observe(note: str) -> None:
    """Record an observed behavior of the real API, to show in the terminal summary."""
    if note not in OBSERVATIONS:
        OBSERVATIONS.append(note)


class WriteRefusedError(Exception):
    """A write was attempted before the sandbox check passed, or to a resource not allowed."""


#: Transport errors raised before a request is sent, after which the client may retry a write.
UNSENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


@dataclass
class Attempt:
    """A non-refused request, recorded before it is sent; ``status`` is set once it answers.

    ``unsent`` marks a connection failure before the request went out, which the client may
    safely retry.
    """

    method: str
    path: str
    status: int | None = None
    unsent: bool = False


@dataclass(frozen=True)
class Exchange:
    """One request/response pair seen by :class:`GuardedTransport`."""

    method: str
    path: str
    status: int
    request_body: Any
    body: Any  # the parsed JSON response, or None if it wasn't JSON

    @property
    def is_auth(self) -> bool:
        return "/auth/" in self.path


class GuardedTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """Sends real requests and records every exchange; refuses writes until ``armed``."""

    instances: list[GuardedTransport] = []  # noqa: RUF012

    def __init__(self) -> None:
        self.armed = False
        self.exchanges: list[Exchange] = []
        #: Every request sent, including ones that never got a response (e.g. timeouts).
        self.attempts: list[Attempt] = []
        self._sync = httpx.HTTPTransport()
        self._async = httpx.AsyncHTTPTransport()
        GuardedTransport.instances.append(self)

    def check(self, request: httpx.Request) -> None:
        if request.method == "GET":
            return
        if not self.armed:
            msg = f"Refusing {request.method} {request.url.path}: sandbox not verified yet"
            raise WriteRefusedError(msg)
        segments = request.url.path.split("/")
        after = segments.index("v1") + 1 if "v1" in segments else len(segments)
        if after >= len(segments) or segments[after] not in WRITABLE:
            msg = f"Refusing {request.method} {request.url.path}: not a writable resource"
            raise WriteRefusedError(msg)

    def _begin(self, request: httpx.Request) -> Attempt:
        attempt = Attempt(request.method, request.url.path)
        self.attempts.append(attempt)
        return attempt

    def _record(self, request: httpx.Request, response: httpx.Response, attempt: Attempt) -> None:
        attempt.status = response.status_code

        def parse(content: bytes) -> Any:
            try:
                return json.loads(content)
            except ValueError:
                return None

        self.exchanges.append(
            Exchange(
                request.method,
                request.url.path,
                response.status_code,
                parse(request.content),
                parse(response.content),
            )
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.check(request)
        attempt = self._begin(request)
        try:
            response = self._sync.handle_request(request)
        except UNSENT_ERRORS:
            attempt.unsent = True
            raise
        response.read()
        self._record(request, response, attempt)
        return response

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.check(request)
        attempt = self._begin(request)
        try:
            response = await self._async.handle_async_request(request)
        except UNSENT_ERRORS:
            attempt.unsent = True
            raise
        await response.aread()
        self._record(request, response, attempt)
        return response

    def close(self) -> None:
        self._sync.close()

    async def aclose(self) -> None:
        await self._async.aclose()

    def writes_since(self, start: int) -> list[Exchange]:
        """The non-GET exchanges from index ``start`` on."""
        return [e for e in self.exchanges[start:] if e.method != "GET"]

    def write_attempts_since(self, start: int) -> list[Attempt]:
        """The non-GET attempts from index ``start`` on, answered or not."""
        return [a for a in self.attempts[start:] if a.method != "GET"]


@dataclass
class Outcome:
    """What a cleanup or sweep deleted, and what it could not."""

    deleted: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def _rank(attr: str) -> int:
    return next((i for i, group in enumerate(DELETE_ORDER) if attr in group), len(DELETE_ORDER))


class Cleanup:
    """Deletes what a test created, whether or not the test passed.

    Aplos won't delete a paid payable or a received receivable (405) until the transaction
    its payment created is deleted. Deleting a contribution deletes its deposit transaction
    with it. So after the plain deletes, this also deletes this run's tagged transactions and
    retries whatever failed. Any :class:`aplos.AplosError` is recorded and the rest carried on.
    """

    def __init__(self, client: aplos.Aplos, marker: str) -> None:
        self._client = client
        self._marker = marker
        self._pending: list[tuple[str, int]] = []

    def track(self, attr: str, record_id: int) -> None:
        self._pending.append((attr, record_id))

    def forget(self, attr: str, record_id: int) -> None:
        """The test deleted this record itself."""
        self._pending.remove((attr, record_id))

    def _delete_tagged_transactions(self, deleted: list[str]) -> list[str]:
        """Delete this run's tagged transactions (e.g. what a payment created); return failures."""
        try:
            ids = [
                t.id
                for t in self._client.transactions.list()
                if self._marker in (t.memo or "") or self._marker in (t.note or "")
            ]
        except aplos.AplosError as exc:
            return [f"tagged transactions: {exc}"]
        failed = []
        for transaction_id in ids:
            try:
                self._client.transactions.delete(transaction_id)
            except aplos.AplosError as exc:
                failed.append(f"transactions {transaction_id}: {exc}")
            else:
                deleted.append(f"transactions {transaction_id}")
        return failed

    def _delete_all(
        self, items: list[tuple[str, int]], deleted: list[str]
    ) -> list[tuple[str, int, str]]:
        """Delete in :data:`DELETE_ORDER` (latest tracked first); return what failed."""
        failed = []
        ordered = sorted(enumerate(items), key=lambda pair: (_rank(pair[1][0]), -pair[0]))
        for _, (attr, record_id) in ordered:
            try:
                getattr(self._client, attr).delete(record_id)
            except aplos.AplosError as exc:
                failed.append((attr, record_id, str(exc)))
            else:
                deleted.append(f"{attr} {record_id}")
        return failed

    def run(self) -> Outcome:
        """Delete everything still tracked (and tagged); report what was and wasn't deleted."""
        outcome = Outcome()
        first = self._delete_all(self._pending, outcome.deleted)
        self._pending.clear()
        outcome.failed += self._delete_tagged_transactions(outcome.deleted)
        retry = [(a, i) for a, i, _ in first if f"{a} {i}" not in outcome.deleted]
        outcome.failed += [f"{a} {i}: {m}" for a, i, m in self._delete_all(retry, outcome.deleted)]
        return outcome


@dataclass
class Sandbox:
    """The verified trial account and what the tests need from it."""

    client: aplos.Aplos
    transport: GuardedTransport
    fund: models.Fund
    run_id: str
    accounts: list[models.Account]
    contacts: list[models.Contact]
    funds: list[models.Fund]
    purposes: list[models.Purpose]
    #: For the async smoke test's own client; kept out of reprs so failures don't print them.
    client_id: str = field(repr=False)
    key_path: str = field(repr=False)

    @property
    def marker(self) -> str:
        return f"{MARKER_PREFIX} {self.run_id}"

    def tag(self, text: str) -> str:
        """``text`` with the marker, for a record's memo, note, or name."""
        return f"{self.marker} {text}"

    def account(self, role: str) -> models.Account:
        """An enabled account for ``role``, chosen from the chart by category and type."""
        rules: dict[str, Callable[[models.Account], bool]] = {
            "cash": lambda a: a.category == "asset" and (a.type or "").lower() == "register",
            "receivable": lambda a: (
                a.category == "asset" and (a.type or "").lower() == "accounts receivable"
            ),
            "payable": lambda a: (
                a.category == "liability" and (a.type or "").lower() == "accounts payable"
            ),
            "income": lambda a: a.category == "income",
            "expense": lambda a: a.category == "expense",
        }
        for account in self.accounts:
            if account.is_enabled and rules[role](account):
                return account
        pytest.skip(f"the trial's chart of accounts has no enabled {role} account")

    def contact(self) -> models.Contact:
        if not self.contacts:
            pytest.skip("the trial account has no contact")
        return self.contacts[0]

    def once(self, method: str, call: Callable[[], T]) -> tuple[T, Exchange]:
        """Run ``call``, asserting it sent exactly one write, of type ``method``.

        Guards against retries duplicating a non-idempotent write: every attempt counts, even
        one that timed out without a response. More than one is fine only if each earlier
        attempt was answered with a 429 (not processed). If ``call`` raises before sending
        anything, its exception propagates as is.
        """
        attempts_start = len(self.transport.attempts)
        exchanges_start = len(self.transport.exchanges)
        try:
            result = call()
        except Exception as exc:
            attempts = self.transport.write_attempts_since(attempts_start)
            if attempts and (problem := self._problem(method, attempts)):
                raise AssertionError(problem) from exc
            raise
        attempts = self.transport.write_attempts_since(attempts_start)
        if problem := self._problem(method, attempts):
            raise AssertionError(problem)
        return result, self.transport.writes_since(exchanges_start)[-1]

    @staticmethod
    def _problem(method: str, attempts: list[Attempt]) -> str | None:
        seen = [(a.method, a.path, a.status) for a in attempts]
        if not attempts:
            return f"expected one {method}, saw none"
        if {a.method for a in attempts} != {method} or len({a.path for a in attempts}) != 1:
            return f"expected exactly one {method}, saw {seen}"
        # A write may be resent only if the earlier attempt provably wasn't processed: a 429,
        # a 401 token error, or a connection failure before sending.
        if any(not (a.unsent or a.status in (401, 429)) for a in attempts[:-1]):
            return f"{method} was retried after a response other than 401 or 429: {seen}"
        if attempts[-1].status is None:
            return f"{method} got no response: {seen}"
        return None

    def marked_transactions(self) -> list[models.Transaction]:
        """Transactions tagged with this run's marker."""
        return [
            t
            for t in self.client.transactions.list()
            if self.marker in (t.memo or "") or self.marker in (t.note or "")
        ]


def _is_marked(*texts: str | None) -> bool:
    return any(MARKER_PREFIX in (t or "") for t in texts)


def sweep(client: aplos.Aplos, marker: str) -> Outcome:
    """Delete records whose text contains ``marker``; report what was deleted and what failed."""

    def marked(*texts: str | None) -> bool:
        return any(marker in (t or "") for t in texts)

    found: list[tuple[str, int]] = []
    found += [
        ("individual_contributions", r.id)
        for r in client.individual_contributions.list()
        if marked(r.note)
    ]
    found += [
        ("contributions", r.id)
        for r in client.contributions.list()
        if marked(r.name, r.description)
    ]
    found += [("payables", r.id) for r in client.payables.list() if marked(r.note)]
    found += [("receivables", r.id) for r in client.receivables.list() if marked(r.note)]
    # Tagged transactions aren't listed up front: deleting a contribution deletes its deposit
    # transaction, so a stale ID would fail. Cleanup.run deletes whatever tagged ones remain.
    found += [("purposes", r.id) for r in client.purposes.list() if marked(r.name)]
    cleanup = Cleanup(client, marker)
    for attr, record_id in found:
        cleanup.track(attr, record_id)
    return cleanup.run()  # also deletes tagged transactions, as left by payments


def _sweep_into(client: aplos.Aplos, marker: str, deleted_into: list[str]) -> None:
    """Sweep for ``marker``; deletions go to ``deleted_into``, failures to :data:`LEFTOVERS`."""
    try:
        outcome = sweep(client, marker)
    except aplos.AplosError as exc:
        LEFTOVERS.append(f"could not scan for records tagged {marker!r}: {exc}")
        return
    deleted_into.extend(outcome.deleted)
    LEFTOVERS.extend(outcome.failed)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/live_write/" in item.nodeid:
            item.add_marker(pytest.mark.live_write)


def require_opt_in() -> None:
    """Skip unless ``APLOS_LIVE_WRITE=1``: selecting the tests by marker isn't consent to write."""
    if os.environ.get("APLOS_LIVE_WRITE") != "1":
        pytest.skip(
            "Live write tests are opt-in: set APLOS_LIVE_WRITE=1 (and APLOS_TRIAL_CLIENT_ID, "
            "APLOS_TRIAL_PRIVATE_KEY_PATH) and run `pytest -m live_write`."
        )


def trial_credentials() -> tuple[str, str]:
    """The trial client ID and key path, or skip; exit if they'd hit the real account."""
    client_id = os.environ.get("APLOS_TRIAL_CLIENT_ID")
    key_path = os.environ.get("APLOS_TRIAL_PRIVATE_KEY_PATH")
    if not client_id or not key_path:
        pytest.skip("Set APLOS_TRIAL_CLIENT_ID and APLOS_TRIAL_PRIVATE_KEY_PATH (see conftest).")
    if client_id == os.environ.get("APLOS_CLIENT_ID"):
        pytest.exit(
            "APLOS_TRIAL_CLIENT_ID equals APLOS_CLIENT_ID: refusing to write to the real books.",
            returncode=1,
        )
    return client_id, str(Path(key_path).expanduser())


def require_sandbox_fund(funds: list[models.Fund]) -> models.Fund:
    """The fund that marks the trial account, or exit the run: nothing may be written without it."""
    fund = next((f for f in funds if f.name == SANDBOX_FUND), None)
    if fund is None:
        pytest.exit(
            f"The trial account has no fund named exactly {SANDBOX_FUND!r}; "
            "refusing to write. Is this really the trial account?",
            returncode=1,
        )
    return fund


@pytest.fixture(scope="session")
def sandbox() -> Iterator[Sandbox]:
    # Session scope runs this before the function-scoped ``_clean_env`` removes the variables.
    require_opt_in()
    client_id, key_path = trial_credentials()
    transport = GuardedTransport()
    http = httpx.Client(transport=transport, timeout=httpx.Timeout(30.0, connect=10.0))
    try:
        with aplos.Aplos(
            client_id=client_id, private_key_path=key_path, http_client=http
        ) as client:
            funds = list(client.funds.list())
            fund = require_sandbox_fund(funds)
            transport.armed = True
            _sweep_into(client, MARKER_PREFIX, SWEPT)
            box = Sandbox(
                client=client,
                transport=transport,
                fund=fund,
                run_id=uuid.uuid4().hex[:8],
                accounts=list(client.accounts.list()),
                contacts=list(client.contacts.list()),
                funds=funds,
                purposes=list(client.purposes.list()),
                client_id=client_id,
                key_path=key_path,
            )
            try:
                yield box
            finally:
                # Catches records a test created but never tracked (e.g. the response failed to
                # parse after the POST succeeded).
                _sweep_into(client, box.marker, UNTRACKED)
    finally:
        http.close()
        transport.close()


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """Fail the run if records were left in the trial account (after fixtures are torn down)."""
    if LEFTOVERS and session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture
def cleanup(sandbox: Sandbox) -> Iterator[Cleanup]:
    tracker = Cleanup(sandbox.client, sandbox.marker)
    yield tracker
    failed = tracker.run().failed
    assert not failed, "Could not delete test records from the trial account:\n" + "\n".join(failed)


@pytest.fixture
def sandbox_purpose(sandbox: Sandbox, cleanup: Cleanup) -> models.Purpose:
    """A purpose linked to the sandbox fund, for contribution tests."""
    purpose = sandbox.client.purposes.create(
        models.PurposeInput(
            name=sandbox.tag("contribution purpose"),
            income_account=sandbox.account("income"),
            fund=sandbox.fund,
        )
    )
    cleanup.track("purposes", purpose.id)
    return purpose


@pytest.fixture
def parity(sandbox: Sandbox) -> Parity:
    return Parity(sandbox)


def pytest_terminal_summary(terminalreporter: TerminalReporter) -> None:
    exchanges = [e for t in GuardedTransport.instances for e in t.exchanges]
    if not exchanges:
        return
    auth = sum(e.is_auth for e in exchanges)
    methods = Counter(e.method for e in exchanges if not e.is_auth)
    terminalreporter.section("Live write API usage")
    terminalreporter.write_line(
        f"{auth} auth call(s); API requests: "
        + ", ".join(f"{m} {n}" for m, n in sorted(methods.items()))
    )
    if SWEPT:
        terminalreporter.write_line("Deleted leftovers from earlier runs: " + "; ".join(SWEPT))
    if UNTRACKED:
        terminalreporter.write_line(
            "Deleted untracked records of this run: " + "; ".join(UNTRACKED)
        )
    if LEFTOVERS:
        terminalreporter.section("RECORDS LEFT IN THE TRIAL ACCOUNT", red=True, bold=True)
        for left in LEFTOVERS:
            terminalreporter.write_line(f"NOT DELETED: {left}", red=True)
        terminalreporter.write_line(
            "Delete them by hand (they carry the text 'aplos-python live_write').", red=True
        )
    if OBSERVATIONS:
        terminalreporter.section("Observed Aplos behavior")
        for note in OBSERVATIONS:
            terminalreporter.write_line(f"- {note}")


def describe(exc: BaseException) -> str:
    """A short description of an exception for an observation: class, status, and Aplos code."""
    if isinstance(exc, aplos.APIStatusError):
        code = int(exc.code) if exc.code is not None else None
        return f"{type(exc).__name__} (HTTP {exc.status_code}, code {code}): {exc.message}"
    return f"{type(exc).__name__}: {exc}"
