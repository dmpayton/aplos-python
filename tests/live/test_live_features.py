"""Read-only live checks of the newer read features: ``find``, list/get, paging, and the CLI."""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

import pytest

import aplos
from aplos import _cli
from tests.live.conftest import ReadOnlyTransport, record_unknown_fields

if TYPE_CHECKING:
    from collections.abc import Callable


def random_name() -> str:
    return f"no-such-record-{uuid.uuid4().hex}"


def test_funds_find(live_client: aplos.Aplos) -> None:
    funds = live_client.funds.list(page_size=5).to_list(limit=5)
    # find() needs a unique name; skip names that another fund also matches exactly.
    names = [f.name.casefold() for f in funds if f.name]
    unique = [f for f in funds if f.name and names.count(f.name.casefold()) == 1]
    if not unique:
        pytest.skip("no fund with a unique name")

    assert live_client.funds.find(unique[0].name or "").id == unique[0].id
    with pytest.raises(aplos.NoMatchError):
        live_client.funds.find(random_name())


def test_accounts_find(live_client: aplos.Aplos) -> None:
    accounts = live_client.accounts.list(enabled=True, page_size=5).to_list(limit=5)
    names = [a.name.casefold() for a in accounts if a.name]
    unique = [a for a in accounts if a.name and names.count(a.name.casefold()) == 1]
    if not unique:
        pytest.skip("no enabled account with a unique name")

    found = live_client.accounts.find(unique[0].name or "", enabled=True)
    assert found.account_number == unique[0].account_number
    assert found.is_enabled is True
    with pytest.raises(aplos.NoMatchError):
        live_client.accounts.find(random_name(), enabled=True)


def test_transaction_lines_only_in_detail(live_client: aplos.Aplos) -> None:
    first = live_client.transactions.list(page_size=2).first()
    if first is None:
        pytest.skip("no transactions")
    record_unknown_fields(first)
    assert first.lines is None

    detail = live_client.transactions.get(first.id)
    record_unknown_fields(detail)
    assert detail.id == first.id
    assert isinstance(detail.lines, list)


def test_to_list_crosses_page_boundary(
    live_client: aplos.Aplos, live_transport: ReadOnlyTransport
) -> None:
    start = len(live_transport.exchanges)
    contacts = live_client.contacts.list(page_size=2).to_list(limit=3)
    requests = live_transport.api_exchanges(start)
    if len(contacts) < 3:
        pytest.skip("fewer than 3 contacts")

    assert len(contacts) == 3
    assert len({c.id for c in contacts}) == 3, "pages overlapped"
    # Two records a page, three wanted: exactly two GETs, and not a third.
    assert [(e.method, e.path.rsplit("/", 1)[-1]) for e in requests] == [("GET", "contacts")] * 2
    assert [e.params.get("page_num") for e in requests] == ["1", "2"]


class _Borrowed:
    """Lends the shared client to the CLI, which closes whatever client it builds."""

    def __init__(self, client: aplos.Aplos) -> None:
        self._client = client

    def __enter__(self) -> aplos.Aplos:
        return self._client

    def __exit__(self, *exc: object) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


@pytest.fixture
def cli(
    monkeypatch: pytest.MonkeyPatch,
    live_client: aplos.Aplos,
    live_transport: ReadOnlyTransport,
    capsys: pytest.CaptureFixture[str],
) -> Callable[..., tuple[int, str, str]]:
    # The CLI reads credentials from the environment and builds its own client, which would
    # mean another auth call per invocation. Hand it the session client instead.
    monkeypatch.setattr(_cli, "Aplos", lambda: _Borrowed(live_client))
    # Make sure the session client already holds a token, so the no-auth check below holds
    # even when this is the first live test to run.
    live_client.funds.list(page_size=1).first()

    def run(*argv: str) -> tuple[int, str, str]:
        before = len(live_transport.exchanges)
        code = _cli.main(list(argv))
        out, err = capsys.readouterr()
        added = live_transport.exchanges[before:]
        assert any(not e.is_auth for e in added), "the CLI call made no API request"
        assert not any(e.is_auth for e in added), "the CLI call requested a token"
        return code, out, err

    return run


def test_cli_funds_list_and_get(
    cli: Callable[..., tuple[int, str, str]], live_client: aplos.Aplos
) -> None:
    code, out, err = cli("funds", "list", "--limit", "2")
    assert (code, err) == (0, "")
    records = [json.loads(line) for line in out.splitlines()]
    assert 1 <= len(records) <= 2
    expected = [f.id for f in live_client.funds.list(page_size=2).to_list(limit=2)]
    assert [r["id"] for r in records] == expected

    code, out, err = cli("funds", "get", str(records[0]["id"]))
    assert (code, err) == (0, "")
    assert json.loads(out)["id"] == records[0]["id"]
