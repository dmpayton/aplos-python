"""Read-only checks against the real Aplos API: every list and get endpoint."""

from __future__ import annotations

from itertools import islice
from typing import TYPE_CHECKING, Any, TypeVar

import anyio
import httpx
import pytest

import aplos
from tests.live.conftest import ReadOnlyTransport, record_unknown_fields

if TYPE_CHECKING:
    from collections.abc import Iterable

T = TypeVar("T")


def sample(items: Iterable[T], n: int = 3) -> list[T]:
    """Take a few items, so a large account doesn't mean paging through everything."""
    result = list(islice(items, n))
    record_unknown_fields(result)
    return result


def fetched(item: T) -> T:
    record_unknown_fields(item)
    return item


def test_accounts(live_client: aplos.Aplos) -> None:
    accounts = sample(live_client.accounts.list())
    assert accounts, "expected at least one account in the chart of accounts"

    account = fetched(live_client.accounts.get(accounts[0].account_number))
    assert account.account_number == accounts[0].account_number


def test_funds(live_client: aplos.Aplos) -> None:
    funds = sample(live_client.funds.list())
    assert funds, "expected at least one fund"

    assert fetched(live_client.funds.get(funds[0].id)).id == funds[0].id


def test_contacts(live_client: aplos.Aplos) -> None:
    contacts = sample(live_client.contacts.list())
    if not contacts:
        pytest.skip("no contacts")

    # The docs show "get" wrapping a single contact in a list; this checks the real shape.
    assert fetched(live_client.contacts.get(contacts[0].id)).id == contacts[0].id


def test_purposes(live_client: aplos.Aplos) -> None:
    purposes = sample(live_client.purposes.list())
    if not purposes:
        pytest.skip("no purposes")

    assert fetched(live_client.purposes.get(purposes[0].id)).id == purposes[0].id


def test_tags(live_client: aplos.Aplos) -> None:
    categories = sample(live_client.tags.list())
    tag_ids = [tag.id for c in categories for g in c.tag_groups for tag in g.tags]
    if not tag_ids:
        pytest.skip("no tags")

    category = fetched(live_client.tags.get(tag_ids[0]))
    assert tag_ids[0] in [tag.id for g in category.tag_groups for tag in g.tags]


def test_tax_tags(live_client: aplos.Aplos) -> None:
    sample(live_client.tax_tags.list())


@pytest.mark.parametrize(
    "resource",
    ["transactions", "payables", "receivables", "contributions", "individual_contributions"],
)
def test_records(live_client: aplos.Aplos, resource: str) -> None:
    endpoint: Any = getattr(live_client, resource)
    records = sample(endpoint.list())
    if not records:
        pytest.skip(f"no {resource}")

    assert fetched(endpoint.get(records[0].id)).id == records[0].id


def test_pagination_crosses_pages(live_client: aplos.Aplos) -> None:
    accounts = sample(live_client.accounts.list(page_size=2), n=5)
    if len(accounts) <= 2:
        pytest.skip("not enough accounts to need a second page")

    numbers = [a.account_number for a in accounts]
    assert len(set(numbers)) == len(numbers), "pages overlapped"


def test_filters_are_applied(live_client: aplos.Aplos) -> None:
    for account in sample(live_client.accounts.list(enabled=True, category="asset")):
        assert account.is_enabled is True
        assert account.category == "asset"


def test_not_found(live_client: aplos.Aplos) -> None:
    # Aplos answers with an empty 200 for some resources. (Contacts and transactions answer
    # with a 500 instead, which can't be told apart from a real failure, so aren't tested.)
    with pytest.raises(aplos.NotFoundError):
        live_client.funds.get(999_999_999)


def test_async_client(live_client: aplos.Aplos) -> None:
    # The one extra client of the run (and so one extra auth call); it's read-only too.
    async def main() -> list[aplos.models.Fund]:
        async with (
            httpx.AsyncClient(
                transport=ReadOnlyTransport(), timeout=httpx.Timeout(30.0, connect=10.0)
            ) as http,
            aplos.AsyncAplos(http_client=http) as client,
        ):
            return [fund async for fund in client.funds.list(page_size=1)][:1]

    assert anyio.run(main)
