"""Compare a write response from the real API with what ``FakeAplos`` returns for the same call."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from aplos.testing import FakeAplos
from tests.live.test_fake_parity import (
    Capture,
    Resource,
    compare_envelope,
    drop_nulls,
    key_paths,
    only_in,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from pydantic import BaseModel

    from tests.live_write.conftest import Sandbox

#: Known differences between the real API's write responses and the fake's. Key: (resource
#: path or "*", "only_live" or "only_fake", key path); value: why it's accepted. Each is a gap in
#: FakeAplos (or an undocumented field) found by these tests, reported rather than fixed here.
ALLOWED: dict[tuple[str, str, str], str] = {
    ("*", "only_live", "in_closed_period"): "the fake doesn't model closed periods",
    ("*", "only_live", "contact.is_accounting"): "undocumented contact flag the fake omits",
    ("*", "only_live", "contact.is_dm"): "undocumented contact flag the fake omits",
    ("*", "only_fake", "contact.name"): "Aplos's write responses omit the contact's name",
    ("purposes", "only_live", "is_unlinked"): "the fake doesn't model is_unlinked",
    ("purposes", "only_fake", "modified"): "Aplos leaves a new purpose's modified null",
    ("transactions", "only_live", "id_number"): "the fake doesn't number transactions",
    ("payables", "only_fake", "paid"): "Aplos omits paid until a payment; the fake returns 0",
    ("receivables", "only_fake", "received"): "Aplos omits received until a receipt",
    ("contributions", "only_fake", "ntd_amount"): "Aplos omits the total when nothing is NTD",
    ("contributions", "only_fake", "expense_amount"): "Aplos omits it when there's no expense",
    ("contributions", "only_live", "expense_account"): "Aplos sends {} for none; models read None",
    ("contributions", "only_fake", "lines[].contact.name"): "write responses omit the name",
    ("contributions", "only_live", "deposit_transaction"): "the fake doesn't create deposits",
    ("contributions", "only_live", "deposit_transaction.id"): "the fake doesn't create deposits",
    ("contributions", "only_live", "deposit_transaction.is_in_closed_period"): "ditto",
    ("contributions", "only_live", "deposit_transaction.is_reconciled"): "ditto",
    ("contributions", "only_live", "deposit_transaction_id"): "ditto",
    ("contributions", "only_live", "expense_contact.is_accounting"): "undocumented contact flag",
    ("contributions", "only_live", "expense_contact.is_dm"): "undocumented contact flag",
    ("contributions", "only_live", "lines[].contact.is_accounting"): "undocumented contact flag",
    ("contributions", "only_live", "lines[].contact.is_dm"): "undocumented contact flag",
    ("contributions", "only_live", "lines[].is_ntd"): "the fake doesn't return is_ntd on lines",
    ("individual_contributions", "only_live", "contribution_id"): "the fake omits it",
    ("individual_contributions", "only_live", "is_ntd"): "the fake omits it",
    ("individual_contributions", "only_fake", "created"): "Aplos omits created on create",
    ("individual_contributions", "only_fake", "modified"): "Aplos omits modified on write",
}
#: Envelope differences, as the end of the diff message; they apply to every resource.
ALLOWED_ENVELOPE: dict[str, str] = {
    "links: the real API has 'transaction'": "contributions link to their deposit transaction",
}


def fake_body(
    sandbox: Sandbox,
    attr: str,
    call: Callable[[Any], object],
    seeds: Iterable[BaseModel] = (),
) -> Any:
    """Seed a fake like the trial account, call its ``attr`` resource, return the response JSON."""
    fake = FakeAplos(strict_refs=False)
    for model in (*sandbox.accounts, *sandbox.funds, *sandbox.contacts, *sandbox.purposes, *seeds):
        fake.add(model)
    capture = Capture(fake.transport)
    with httpx.Client(transport=capture) as http, fake.client(http_client=http) as client:
        call(getattr(client, attr))
    return capture.bodies[-1]


def _record(body: dict[str, Any]) -> Any:
    value = next(iter(body["data"].values()))
    return value[0] if isinstance(value, list) else value


def shape_diffs(path: str, operation: str, live: Any, fake: Any) -> list[str]:
    """Key-shape differences between two write responses, minus the allowlisted ones."""
    diffs = [
        d
        for d in compare_envelope(Resource(path, path), operation, live, fake)
        if not any(d.endswith(allowed) for allowed in ALLOWED_ENVELOPE)
    ]
    live_paths = key_paths(drop_nulls(_record(live)))
    fake_paths = key_paths(drop_nulls(_record(fake)))
    for kind, paths in (
        ("only_live", only_in(live_paths, fake_paths)),
        ("only_fake", only_in(fake_paths, live_paths)),
    ):
        for key in sorted(paths):
            if (path, kind, key) not in ALLOWED and ("*", kind, key) not in ALLOWED:
                owner = "the real API has" if kind == "only_live" else "the fake adds"
                diffs.append(f"{operation}: {owner} {key!r}")
    return diffs


class Parity:
    """Collects shape differences over a test, so one run shows all of them."""

    def __init__(self, sandbox: Sandbox) -> None:
        self._sandbox = sandbox
        self.diffs: list[str] = []

    def compare(
        self,
        attr: str,
        operation: str,
        live_body: Any,
        call: Callable[[Any], object],
        seeds: Iterable[BaseModel] = (),
    ) -> None:
        """Compare the live response ``live_body`` with the fake's answer to the same ``call``."""
        fake = fake_body(self._sandbox, attr, call, seeds)
        self.diffs += [f"{attr}: {d}" for d in shape_diffs(attr, operation, live_body, fake)]

    def assert_clean(self) -> None:
        assert not self.diffs, "FakeAplos differs from the real API:\n" + "\n".join(
            f"  - {d}" for d in sorted(set(self.diffs))
        )
