"""The safety rails behind the live write suite (tests/live_write/), tested without a network."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import httpx
import pytest

import aplos
from aplos import models
from tests.live_write.conftest import (
    MARKER_PREFIX,
    SANDBOX_FUND,
    Cleanup,
    GuardedTransport,
    Sandbox,
    WriteRefusedError,
    require_opt_in,
    require_sandbox_fund,
    sweep,
    trial_credentials,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    import respx

BASE = "https://app.aplos.com/hermes/api/v1/"


@pytest.fixture(autouse=True)
def _forget_transports() -> Iterator[None]:
    """Keep these throwaway transports out of the live write run's usage summary."""
    before = list(GuardedTransport.instances)
    yield
    GuardedTransport.instances[:] = before


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_writes_are_refused_until_armed(method: str, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.route().respond(json={})
    transport = GuardedTransport()
    with httpx.Client(transport=transport) as client:
        with pytest.raises(WriteRefusedError, match="sandbox not verified"):
            client.request(method, f"{BASE}purposes")
        assert not route.called
        client.get(f"{BASE}funds")  # reads are always fine
        assert route.called


def test_armed_transport_only_writes_to_known_resources(respx_mock: respx.MockRouter) -> None:
    respx_mock.route().respond(json={})
    transport = GuardedTransport()
    transport.armed = True
    with httpx.Client(transport=transport) as client:
        client.post(f"{BASE}purposes")
        client.request("PUT", f"{BASE}payables/1/pay")
        for resource in ("funds", "accounts", "contacts", "tags"):
            with pytest.raises(WriteRefusedError, match="not a writable resource"):
                client.post(f"{BASE}{resource}")
    assert [(e.method, e.path) for e in transport.writes_since(0)] == [
        ("POST", "/hermes/api/v1/purposes"),
        ("PUT", "/hermes/api/v1/payables/1/pay"),
    ]


@pytest.mark.parametrize("path", ["v1", "v1/", "v1/funds"])
def test_armed_transport_refuses_paths_without_a_writable_resource(
    path: str, respx_mock: respx.MockRouter
) -> None:
    respx_mock.route().respond(json={})
    transport = GuardedTransport()
    transport.armed = True
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(WriteRefusedError, match="not a writable resource"),
    ):
        client.post(f"https://app.aplos.com/hermes/api/{path}")


def test_sandbox_fund_is_required() -> None:
    funds = [models.Fund(id=1, name="General Fund"), models.Fund(id=2, name="aplos-python Sandbox")]
    with pytest.raises(pytest.exit.Exception) as exited:
        require_sandbox_fund(funds)
    assert exited.value.returncode == 1
    funds.append(models.Fund(id=3, name=SANDBOX_FUND))
    assert require_sandbox_fund(funds).id == 3


def test_credentials_come_only_from_trial_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APLOS_CLIENT_ID", "real")
    monkeypatch.setenv("APLOS_PRIVATE_KEY_PATH", "/real.key")
    with pytest.raises(pytest.skip.Exception):
        trial_credentials()
    monkeypatch.setenv("APLOS_TRIAL_CLIENT_ID", "trial")
    with pytest.raises(pytest.skip.Exception):  # the key path is still missing
        trial_credentials()
    monkeypatch.setenv("APLOS_TRIAL_PRIVATE_KEY_PATH", "/trial.key")
    assert trial_credentials() == ("trial", "/trial.key")


def test_trial_and_real_client_must_differ(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APLOS_CLIENT_ID", "same")
    monkeypatch.setenv("APLOS_TRIAL_CLIENT_ID", "same")
    monkeypatch.setenv("APLOS_TRIAL_PRIVATE_KEY_PATH", "/trial.key")
    with pytest.raises(pytest.exit.Exception) as exited:
        trial_credentials()
    assert exited.value.returncode == 1


def test_live_write_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(pytest.skip.Exception, match="APLOS_LIVE_WRITE=1"):
        require_opt_in()
    monkeypatch.setenv("APLOS_LIVE_WRITE", "0")
    with pytest.raises(pytest.skip.Exception, match="APLOS_LIVE_WRITE=1"):
        require_opt_in()
    monkeypatch.setenv("APLOS_LIVE_WRITE", "1")
    require_opt_in()


def test_trial_variables_are_hidden_from_other_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    # The root ``_clean_env`` fixture removes them, so exporting them can't change unit tests.
    import os

    for name in ("APLOS_TRIAL_CLIENT_ID", "APLOS_TRIAL_PRIVATE_KEY_PATH", "APLOS_LIVE_WRITE"):
        assert name not in os.environ


# --- Sandbox.once ----------------------------------------------------------------------------


def make_sandbox(transport: GuardedTransport) -> Sandbox:
    return Sandbox(
        client=cast("Any", None),
        transport=transport,
        fund=models.Fund(id=1, name=SANDBOX_FUND),
        run_id="r",
        accounts=[],
        contacts=[],
        funds=[],
        purposes=[],
        client_id="c",
        key_path="k",
    )


@pytest.fixture
def armed(respx_mock: respx.MockRouter) -> Iterator[tuple[Sandbox, httpx.Client, Any]]:
    route = respx_mock.post(f"{BASE}purposes")
    transport = GuardedTransport()
    transport.armed = True
    with httpx.Client(transport=transport) as client:
        yield make_sandbox(transport), client, route


def test_once_accepts_a_single_write(armed: tuple[Sandbox, httpx.Client, Any]) -> None:
    sandbox, client, route = armed
    route.respond(json={"ok": True})
    result, exchange = sandbox.once("POST", lambda: client.post(f"{BASE}purposes"))
    assert result.status_code == 200
    assert (exchange.method, exchange.status) == ("POST", 200)


def test_once_allows_retries_after_429(armed: tuple[Sandbox, httpx.Client, Any]) -> None:
    sandbox, client, route = armed
    route.side_effect = [httpx.Response(429), httpx.Response(429), httpx.Response(200, json={})]

    def call() -> httpx.Response:
        for _ in range(3):
            response = client.post(f"{BASE}purposes")
            if response.status_code != 429:
                return response
        raise AssertionError  # pragma: no cover

    _, exchange = sandbox.once("POST", call)
    assert exchange.status == 200


@pytest.mark.parametrize(
    "first",
    [httpx.ConnectError("refused"), httpx.ConnectTimeout("slow"), httpx.Response(401)],
    ids=["connect-error", "connect-timeout", "401"],
)
def test_once_allows_a_retry_after_an_unprocessed_attempt(
    armed: tuple[Sandbox, httpx.Client, Any], first: Any
) -> None:
    sandbox, client, route = armed
    route.side_effect = [first, httpx.Response(200, json={})]

    def call() -> httpx.Response:
        try:
            response = client.post(f"{BASE}purposes")
        except httpx.TransportError:
            return client.post(f"{BASE}purposes")
        return client.post(f"{BASE}purposes") if response.status_code == 401 else response

    _, exchange = sandbox.once("POST", call)
    assert exchange.status == 200


def test_once_rejects_a_retry_after_a_timeout(armed: tuple[Sandbox, httpx.Client, Any]) -> None:
    sandbox, client, route = armed
    route.side_effect = [httpx.ReadTimeout("slow"), httpx.Response(200, json={})]

    def call() -> httpx.Response:
        try:
            return client.post(f"{BASE}purposes")
        except httpx.ReadTimeout:
            return client.post(f"{BASE}purposes")

    with pytest.raises(AssertionError, match="other than 401 or 429"):
        sandbox.once("POST", call)


def test_once_rejects_a_retry_after_a_server_error(
    armed: tuple[Sandbox, httpx.Client, Any],
) -> None:
    sandbox, client, route = armed
    route.side_effect = [httpx.Response(500), httpx.Response(200, json={})]

    def call() -> httpx.Response:
        client.post(f"{BASE}purposes")
        return client.post(f"{BASE}purposes")

    with pytest.raises(AssertionError, match="other than 401 or 429"):
        sandbox.once("POST", call)


def test_once_reports_a_duplicated_write_even_if_the_call_raises(
    armed: tuple[Sandbox, httpx.Client, Any],
) -> None:
    sandbox, client, route = armed
    route.respond(json={})

    def call() -> None:
        client.post(f"{BASE}purposes")
        client.post(f"{BASE}purposes")
        raise ValueError("later failure")

    with pytest.raises(AssertionError, match="other than 401 or 429") as info:
        sandbox.once("POST", call)
    assert isinstance(info.value.__cause__, ValueError)


def test_once_rejects_the_wrong_method(armed: tuple[Sandbox, httpx.Client, Any]) -> None:
    sandbox, client, route = armed
    route.respond(json={})
    with pytest.raises(AssertionError, match="exactly one PUT"):
        sandbox.once("PUT", lambda: client.post(f"{BASE}purposes"))


def test_once_rejects_a_call_that_sent_nothing(armed: tuple[Sandbox, httpx.Client, Any]) -> None:
    sandbox, _, _ = armed
    with pytest.raises(AssertionError, match="saw none"):
        sandbox.once("POST", lambda: None)


def test_once_lets_an_exception_before_sending_propagate(
    armed: tuple[Sandbox, httpx.Client, Any],
) -> None:
    sandbox, _, _ = armed

    def call() -> None:
        raise ValueError("bad input")

    with pytest.raises(ValueError, match="bad input"):
        sandbox.once("POST", call)


def test_once_lets_the_error_of_a_single_failed_write_propagate(
    armed: tuple[Sandbox, httpx.Client, Any],
) -> None:
    sandbox, client, route = armed
    route.respond(422, json={})

    def call() -> httpx.Response:
        return client.post(f"{BASE}purposes").raise_for_status()

    with pytest.raises(httpx.HTTPStatusError):
        sandbox.once("POST", call)


# --- Cleanup and sweep ---------------------------------------------------------------------


class FakeResource:
    def __init__(
        self, log: list[tuple[str, int]], name: str, items: list[Any], failing: set[int]
    ) -> None:
        self._log, self._name, self._items, self._failing = log, name, items, failing

    def list(self) -> list[Any]:
        return list(self._items)

    def delete(self, record_id: int) -> None:
        if record_id in self._failing:
            raise aplos.AplosError(f"cannot delete {record_id}")
        self._log.append((self._name, record_id))


def fake_client(
    items: dict[str, list[Any]] | None = None, failing: dict[str, set[int]] | None = None
) -> tuple[Any, list[tuple[str, int]]]:
    log: list[tuple[str, int]] = []
    names = (
        "contributions",
        "individual_contributions",
        "payables",
        "receivables",
        "transactions",
        "purposes",
    )
    resources = {
        n: FakeResource(log, n, (items or {}).get(n, []), (failing or {}).get(n, set()))
        for n in names
    }
    return SimpleNamespace(**resources), log


def record(record_id: int, text: str = "", **fields: Any) -> Any:
    values = {"memo": None, "note": None, "name": None, "description": None, **fields}
    return SimpleNamespace(id=record_id, **{k: values[k] or text for k in values})


def test_cleanup_deletes_in_order_and_continues_after_a_failure() -> None:
    client, log = fake_client(failing={"payables": {2}})
    cleanup = Cleanup(client, "m")
    for attr, record_id in [
        ("purposes", 1),
        ("payables", 2),
        ("contributions", 3),
        ("transactions", 4),
        ("receivables", 5),
    ]:
        cleanup.track(attr, record_id)
    outcome = cleanup.run()
    assert log == [
        ("contributions", 3),
        ("receivables", 5),
        ("transactions", 4),
        ("purposes", 1),
    ]
    assert outcome.deleted == [f"{a} {i}" for a, i in log]
    assert len(outcome.failed) == 1
    assert outcome.failed[0].startswith("payables 2: ")


def test_cleanup_records_a_failure_to_list_tagged_transactions() -> None:
    client, log = fake_client()

    def boom() -> None:
        raise aplos.AplosError("list failed")

    client.transactions.list = boom
    cleanup = Cleanup(client, "m")
    cleanup.track("purposes", 1)
    outcome = cleanup.run()
    assert log == [("purposes", 1)]
    assert outcome.failed == ["tagged transactions: list failed"]


def test_cleanup_retries_after_deleting_tagged_transactions() -> None:
    client, log = fake_client(items={"transactions": [record(9, "m payment")]})
    attempts = {"payables": 0}
    real = client.payables.delete

    def delete_payable(record_id: int) -> None:
        # Aplos refuses while the payment's transaction exists.
        attempts["payables"] += 1
        if ("transactions", 9) not in log:
            raise aplos.AplosError("405")
        real(record_id)

    client.payables.delete = delete_payable
    cleanup = Cleanup(client, "m")
    cleanup.track("payables", 2)
    outcome = cleanup.run()
    assert log == [("transactions", 9), ("payables", 2)]
    assert outcome.failed == []
    assert attempts["payables"] == 2


def test_sweep_matches_only_its_marker_and_reports_successes_only() -> None:
    mine = f"{MARKER_PREFIX} abc"
    other = f"{MARKER_PREFIX} xyz"
    client, log = fake_client(
        items={
            "contributions": [record(1, mine), record(2, other)],
            "individual_contributions": [record(3, mine)],
            "payables": [record(4, mine)],
            "purposes": [record(5, "unrelated"), record(6, mine)],
        },
        failing={"purposes": {6}},
    )
    outcome = sweep(client, mine)
    assert log == [("contributions", 1), ("individual_contributions", 3), ("payables", 4)]
    assert outcome.deleted == ["contributions 1", "individual_contributions 3", "payables 4"]
    assert len(outcome.failed) == 1
    assert outcome.failed[0].startswith("purposes 6: ")


def test_sweep_deletes_tagged_transactions_after_contributions() -> None:
    # Deleting a contribution deletes its deposit transaction, so transactions aren't listed up
    # front (a stale ID would fail); the tagged-transaction pass catches any that remain.
    mine = f"{MARKER_PREFIX} abc"
    client, log = fake_client(
        items={"contributions": [record(1, mine)], "transactions": [record(7, mine)]}
    )
    outcome = sweep(client, mine)
    assert log == [("contributions", 1), ("transactions", 7)]
    assert outcome.failed == []
