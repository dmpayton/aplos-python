"""Does ``aplos.testing.FakeAplos`` answer with the same response shape as the real API?

For each resource, fetch a small list page and one record from the live API, seed a fake with
those records, make the same calls against the fake, and compare the raw JSON: the envelope,
the data key, and the key set of every record (recursively). Values may differ; keys may not.
Read-only: the live side only sends GETs, and the fake never leaves the process.

This checks the fake's reads of records seeded from live data, not the records the fake builds
itself on writes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

import httpx
import pytest

from aplos.testing import FakeAplos
from tests.live.conftest import ReadOnlyTransport, record_unknown_fields

if TYPE_CHECKING:
    from collections.abc import Callable

    import aplos

PAGE_SIZE = 3


class Resource(NamedTuple):
    attr: str  # attribute on the client
    path: str  # URL path segment
    id_field: str = "id"
    gettable: bool = True


RESOURCES = [
    Resource("accounts", "accounts", "account_number"),
    Resource("funds", "funds"),
    Resource("contacts", "contacts"),
    Resource("purposes", "purposes"),
    Resource("tags", "tags"),
    Resource("tax_tags", "taxtags", gettable=False),
    Resource("transactions", "transactions"),
    Resource("payables", "payables"),
    Resource("receivables", "receivables"),
    Resource("contributions", "contributions"),
    Resource("individual_contributions", "individual_contributions"),
]

#: Known, intentional differences. Key: (resource path, where, kind, key path); value: why.
#: ``where`` is "envelope", "list", or "get"; ``kind`` is "only_live" or "only_fake".
ALLOWED: dict[tuple[str, str, str, str], str] = {
    # Aplos includes the account group's sort order in list results but not in get, and the
    # fake builds list items from full records. A display-order number isn't worth modelling.
    ("accounts", "list", "only_live", "account_group.seq"): "list-only nested field",
}
#: Links that depend on the size of the data set, not on the shape of the API. Whether a
#: ``next`` link exists depends on how many records the account holds, and the fake is only
#: seeded with the page fetched from live, so it never has a next page.
PAGE_DEPENDENT_LINKS = {"next", "prev"}


class Capture(httpx.BaseTransport):
    """Passes requests to ``inner`` and keeps each response's raw JSON."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self.inner = inner
        self.bodies: list[Any] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        self.bodies.append(response.json())
        return response


def key_paths(value: Any, prefix: str = "") -> set[str]:
    """Every key path in a JSON value; list items are merged under ``[]``.

    A non-empty list also contributes the marker path ``<list>[]``, so that "has items" and
    "is empty" differ.
    """
    paths: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else key
            paths.add(path)
            paths |= key_paths(child, path)
    elif isinstance(value, list):
        if value:
            paths.add(f"{prefix}[]")
        for child in value:
            paths |= key_paths(child, f"{prefix}[]")
    return paths


def only_in(left: set[str], right: set[str]) -> set[str]:
    """Paths in ``left`` that ``right`` lacks, ignoring those below a list ``right`` left empty."""
    empty = {r for r in right if f"{r}[]" not in right}
    return {p for p in left - right if not any(p.startswith(f"{r}[]") for r in empty)}


def drop_nulls(value: Any) -> Any:
    """``value`` without dict keys whose value is None, recursively.

    The fake omits unset fields, so an explicit ``null`` from the real API isn't a shape change.
    """
    if isinstance(value, dict):
        return {k: drop_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [drop_nulls(v) for v in value]
    return value


def record_of(data: dict[str, Any], record_id: int | None = None, id_field: str = "id") -> Any:
    """The record in a ``get`` body's data, whether it is an object or a one-item list."""
    value = next(iter(data.values()))
    if isinstance(value, list):
        matches = [v for v in value if v.get(id_field) == record_id]
        return (matches or value)[0] if value else None
    return value


def compare(
    resource: Resource,
    where: str,
    live: Any,
    fake: Any,
    diffs: list[str],
) -> None:
    """Add a message to ``diffs`` for each key path that one side has and the other lacks."""
    live_paths = key_paths(drop_nulls(live))
    fake_paths = key_paths(drop_nulls(fake))
    for kind, paths in (
        ("only_live", only_in(live_paths, fake_paths)),
        ("only_fake", only_in(fake_paths, live_paths)),
    ):
        for path in sorted(paths):
            if (resource.path, where, kind, path) in ALLOWED:
                continue
            owner = "the real API has" if kind == "only_live" else "the fake adds"
            diffs.append(f"{where}: {owner} {path!r}")


def compare_envelope(
    resource: Resource, where: str, live: dict[str, Any], fake: dict[str, Any]
) -> list[str]:
    diffs: list[str] = []

    def keys(body: dict[str, Any], part: str | None) -> dict[str, bool]:
        section = body if part is None else body.get(part, {})
        skip = {"data"} if part is None else PAGE_DEPENDENT_LINKS
        return {k: True for k in section if k not in skip}

    for part in (None, "meta", "links"):
        name = f"{where} {'envelope' if part is None else part}"
        compare(resource, name, keys(live, part), keys(fake, part), diffs)
    live_keys, fake_keys = sorted(live["data"]), sorted(fake["data"])
    if live_keys != fake_keys:
        diffs.append(f"{where}: data key is {live_keys} live but {fake_keys} in the fake")
    live_kind = type(next(iter(live["data"].values()), None)).__name__
    fake_kind = type(next(iter(fake["data"].values()), None)).__name__
    if live_kind != fake_kind:
        diffs.append(f"{where}: data holds a {live_kind} live but a {fake_kind} in the fake")
    for side, body in (("live", live), ("the fake", fake)):
        filters = body.get("meta", {}).get("available_filters")
        if filters is not None and not (
            isinstance(filters, dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in filters.items())
        ):
            diffs.append(f"{where}: meta.available_filters isn't a dict[str, str] in {side}")
    return diffs


def records_by_id(body: dict[str, Any], id_field: str) -> dict[Any, Any]:
    value = next(iter(body["data"].values()), None)
    items = value if isinstance(value, list) else [value]
    return {i[id_field]: i for i in items if isinstance(i, dict) and id_field in i}


def first_tag_id(categories: list[Any]) -> int | None:
    ids = [t.id for c in categories for g in c.tag_groups for t in g.tags]
    return ids[0] if ids else None


def seed_key(resource: Resource, record: Any) -> Any:
    return getattr(record, resource.id_field)


def fake_call(resource: Resource, seeds: list[Any], call: Callable[[Any], object]) -> Any:
    """Seed a fake with ``seeds``, make one call, and return the raw JSON of its response."""
    fake = FakeAplos(strict_refs=False)
    for seed in seeds:
        fake.add(seed)
    capture = Capture(fake.transport)
    with (
        httpx.Client(transport=capture) as http,
        fake.client(http_client=http) as client,
    ):
        call(getattr(client, resource.attr))
    return capture.bodies[-1]


@pytest.mark.parametrize("resource", RESOURCES, ids=lambda r: r.path)
def test_fake_matches_live_shape(
    resource: Resource, live_client: aplos.Aplos, live_transport: ReadOnlyTransport
) -> None:
    api: Any = getattr(live_client, resource.attr)

    # --- Live: one small list page and one record ---------------------------------------
    start = len(live_transport.exchanges)
    listed = api.list(page_size=PAGE_SIZE).to_list(limit=PAGE_SIZE)
    record_unknown_fields(listed)
    if not listed:
        pytest.skip(f"no {resource.path} to compare")
    live_list_body = live_transport.api_exchanges(start)[-1].body

    record_id: int | None = None
    got: Any = None
    live_get_body: Any = None
    if resource.gettable:
        record_id = (
            first_tag_id(listed) if resource.attr == "tags" else seed_key(resource, listed[0])
        )
        # With tag categories but no tags there is nothing to get; the list is still compared.
        if record_id is not None:
            start = len(live_transport.exchanges)
            got = api.get(record_id)
            record_unknown_fields(got)
            live_get_body = live_transport.api_exchanges(start)[-1].body

    # --- Fake: the same records, the same calls -----------------------------------------
    # The fetched record replaces its list item as the list seed, so the fake's projection of a
    # detail record (``detail_only`` fields dropped) is compared with the live list item for the
    # same ID. Tags are skipped: their list holds categories, not the records ``get`` returns.
    list_seeds = [
        got
        if got is not None and resource.attr != "tags" and seed_key(resource, s) == record_id
        else s
        for s in listed
    ]
    fake_list_body = fake_call(
        resource, list_seeds, lambda api: api.list(page_size=PAGE_SIZE).to_list(limit=PAGE_SIZE)
    )
    fake_get_body: Any = None
    if got is not None:
        fake_get_body = fake_call(resource, [got], lambda api: api.get(record_id))

    # --- Compare --------------------------------------------------------------------------
    diffs = compare_envelope(resource, "list", live_list_body, fake_list_body)
    live_items = records_by_id(live_list_body, resource.id_field)
    fake_items = records_by_id(fake_list_body, resource.id_field)
    shared = sorted(live_items.keys() & fake_items.keys(), key=str)
    if not shared:
        diffs.append("list: no record in common to compare (fake and live ordered differently?)")
    for item_id in shared:
        item_diffs: list[str] = []
        compare(resource, "list", live_items[item_id], fake_items[item_id], item_diffs)
        diffs += [f"{d} (record {item_id})" for d in item_diffs]

    if got is not None:
        diffs += compare_envelope(resource, "get", live_get_body, fake_get_body)
        compare(
            resource,
            "get",
            record_of(live_get_body["data"], record_id, resource.id_field),
            record_of(fake_get_body["data"], record_id, resource.id_field),
            diffs,
        )

    assert not diffs, f"FakeAplos differs from the real API for {resource.path}:\n" + "\n".join(
        f"  - {d}" for d in sorted(set(diffs))
    )
