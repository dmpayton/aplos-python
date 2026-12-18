"""The helpers behind the live suite (tests/live/): the read-only guard and the shape diff."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest

from tests.live import test_fake_parity as parity
from tests.live.conftest import ReadOnlyTransport, WriteAttemptedError

if TYPE_CHECKING:
    from collections.abc import Iterator

    import respx

URL = "https://app.aplos.com/hermes/api/v1/funds"


@pytest.fixture(autouse=True)
def _forget_transports() -> Iterator[None]:
    """Keep these throwaway transports out of the live run's usage summary."""
    previous = list(ReadOnlyTransport.instances)
    yield
    ReadOnlyTransport.instances[:] = previous


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_transport_refuses_writes_before_sending(method: str, respx_mock: respx.MockRouter) -> None:
    route = respx_mock.route().respond(json={})
    transport = ReadOnlyTransport()
    with httpx.Client(transport=transport) as client, pytest.raises(WriteAttemptedError):
        client.request(method, URL)
    assert not route.called
    assert transport.exchanges == []


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_async_transport_refuses_writes(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.route().respond(json={})
    async with httpx.AsyncClient(transport=ReadOnlyTransport()) as client:
        with pytest.raises(WriteAttemptedError):
            await client.post(URL)
        assert (await client.get(URL)).json() == {}
    assert route.call_count == 1


def test_transport_records_gets(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(url__regex=r".*").respond(json={"data": {"funds": []}})
    transport = ReadOnlyTransport()
    with httpx.Client(transport=transport) as client:
        client.get("https://app.aplos.com/hermes/api/v1/auth/abc")
        client.get(URL, params={"page_size": "2"})
    auth, fetch = transport.exchanges
    assert auth.is_auth
    assert not fetch.is_auth
    assert (fetch.method, fetch.params, fetch.body) == (
        "GET",
        {"page_size": "2"},
        {"data": {"funds": []}},
    )
    assert transport.api_exchanges() == [fetch]


def test_transport_records_non_json_bodies(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(URL).respond(text="oops")
    transport = ReadOnlyTransport()
    with httpx.Client(transport=transport) as client:
        client.get(URL)
    assert transport.exchanges[0].body is None


def test_key_paths_merge_list_items() -> None:
    value = {"a": 1, "b": {"c": None}, "d": [{"e": 1}, {"f": 2}], "g": []}
    assert parity.key_paths(value) == {"a", "b", "b.c", "d", "d[]", "d[].e", "d[].f", "g"}


def test_empty_live_list_hides_nothing_but_children() -> None:
    assert parity.only_in({"lines", "lines[].id"}, {"lines"}) == set()
    assert parity.only_in({"lines", "lines[].id"}, {"id"}) == {"lines", "lines[].id"}


def test_list_item_differences_are_reported_unless_a_side_is_empty() -> None:
    live = parity.key_paths({"lines": [{"id": 1, "amount": 2}]})
    fake = parity.key_paths({"lines": [{"id": 1, "extra": 2}]})
    assert parity.only_in(live, fake) == {"lines[].amount"}
    assert parity.only_in(fake, live) == {"lines[].extra"}

    empty = parity.key_paths({"lines": []})
    assert parity.only_in(live, empty) == set()
    assert parity.only_in(empty, live) == set()  # an empty list adds nothing the other lacks


def test_compare_ignores_keys_that_are_null() -> None:
    resource = parity.Resource("funds", "funds")
    diffs: list[str] = []
    live = {"id": 1, "note": None, "lines": [{"id": 1, "memo": None}]}
    fake = {"id": 1, "lines": [{"id": 1}]}
    parity.compare(resource, "list", live, fake, diffs)
    assert diffs == []
    parity.compare(resource, "list", {"id": 1, "note": 5}, {"id": 1}, diffs)
    assert diffs == ["list: the real API has 'note'"]


def test_envelope_available_filters_must_be_a_str_map() -> None:
    resource = parity.Resource("funds", "funds")

    def body(filters: object) -> dict[str, object]:
        return {"data": {"funds": []}, "meta": {"available_filters": filters}, "links": {}}

    good = body({"f_name": "name"})
    assert parity.compare_envelope(resource, "list", good, good) == []
    assert parity.compare_envelope(resource, "list", body(["f_name"]), good) == [
        "list: meta.available_filters isn't a dict[str, str] in live"
    ]
    assert parity.compare_envelope(resource, "list", good, body({"f_name": 1})) == [
        "list: meta.available_filters isn't a dict[str, str] in the fake"
    ]


def test_compare_reports_both_directions_and_honors_the_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = parity.Resource("funds", "funds")
    diffs: list[str] = []
    parity.compare(resource, "list", {"id": 1, "x": 1}, {"id": 1, "y": 1}, diffs)
    assert diffs == [
        "list: the real API has 'x'",
        "list: the fake adds 'y'",
    ]

    monkeypatch.setitem(parity.ALLOWED, ("funds", "list", "only_live", "x"), "reason")
    diffs.clear()
    parity.compare(resource, "list", {"x": 1}, {}, diffs)
    assert diffs == []


def test_compare_envelope() -> None:
    resource = parity.Resource("funds", "funds")
    live = {
        "data": {"funds": []},
        "meta": {"resource_count": 1},
        "links": {"self": "a", "next": "b"},
    }
    fake = {"data": {"fund": {}}, "meta": {}, "links": {"self": "a"}, "extra": 1}
    assert parity.compare_envelope(resource, "list", live, fake) == [
        "list envelope: the fake adds 'extra'",
        "list meta: the real API has 'resource_count'",
        "list: data key is ['funds'] live but ['fund'] in the fake",
        "list: data holds a list live but a dict in the fake",
    ]


def test_record_of_accepts_objects_and_one_item_lists() -> None:
    assert parity.record_of({"fund": {"id": 1}}) == {"id": 1}
    assert parity.record_of({"contacts": [{"id": 1}, {"id": 2}]}, 2) == {"id": 2}
    assert parity.record_of({"contacts": [{"id": 1}]}, 9) == {"id": 1}
    assert parity.record_of({"contacts": []}) is None
