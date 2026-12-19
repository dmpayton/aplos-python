"""Write tests against the Aplos trial account (see ``conftest.py``): what the real API does.

Where a test records "observed behavior", the assertion pins what Aplos actually answered when
the test was written (Dec 2026), not something its docs promise. If Aplos changes, the test
fails and the note should be revisited.
"""

from __future__ import annotations

import datetime as dt
from functools import partial
from typing import TYPE_CHECKING, Any

import anyio
import httpx
import pydantic
import pytest

import aplos
from aplos import models
from tests.live_write.conftest import describe, observe

if TYPE_CHECKING:
    from tests.live_write.conftest import Cleanup, Sandbox
    from tests.live_write.parity import Parity

pytestmark = pytest.mark.live_write

TODAY = dt.datetime.now().astimezone().date()


def line(sandbox: Sandbox, role: str, amount: int, note: str | None = None) -> models.LineInput:
    return models.LineInput(
        amount=amount, account=sandbox.account(role), fund=sandbox.fund, note=note
    )


def transaction_input(sandbox: Sandbox, amount: int, memo: str) -> models.TransactionInput:
    """Cash in, income out: debits positive, credits negative, balanced in the sandbox fund."""
    return models.TransactionInput(
        date=TODAY,
        memo=sandbox.tag(memo),
        note=sandbox.tag(memo),
        lines=[line(sandbox, "cash", amount), line(sandbox, "income", -amount)],
    )


def payable_input(sandbox: Sandbox, amount: int, note: str) -> models.PayableInput:
    return models.PayableInput(
        bill_date=TODAY,
        due_date=TODAY + dt.timedelta(days=30),
        reference_num="live_write",
        note=sandbox.tag(note),
        liability_account=sandbox.account("payable"),
        contact=models.ContactInput(id=sandbox.contact().id),
        lines=[line(sandbox, "expense", amount, sandbox.tag(note))],
    )


def receivable_input(sandbox: Sandbox, amount: int, note: str) -> models.ReceivableInput:
    return models.ReceivableInput(
        bill_date=TODAY,
        due_date=TODAY + dt.timedelta(days=30),
        reference_num="live_write",
        note=sandbox.tag(note),
        asset_account=sandbox.account("receivable"),
        contact=models.ContactInput(id=sandbox.contact().id),
        lines=[line(sandbox, "income", amount, sandbox.tag(note))],
    )


def assert_not_available(exc: aplos.APIStatusError) -> None:
    """Observed: Aplos answers an action it won't take in a record's state with 405, code 3001."""
    assert exc.status_code == 405
    assert exc.code == aplos.ErrorCode.NOT_AVAILABLE


def delete_paid(sandbox: Sandbox, noun: str, api: Any, record_id: int) -> None:
    """Delete a paid payable or received receivable, recording what Aplos requires."""
    with pytest.raises(aplos.APIStatusError) as refused:
        sandbox.once("DELETE", lambda: api.delete(record_id))
    assert_not_available(refused.value)
    observe(
        f"delete a {'paid' if noun == 'payable' else 'received'} {noun}: {describe(refused.value)}"
    )

    # The payment's transaction (tagged through the record's note) has to be deleted first.
    payments = sandbox.marked_transactions()
    assert payments, f"no transaction tagged by the {noun}'s payment"
    for payment in payments:
        sandbox.once("DELETE", partial(sandbox.client.transactions.delete, payment.id))
    sandbox.once("DELETE", lambda: api.delete(record_id))
    observe(f"delete a {noun} after deleting its payment transaction: allowed")


def test_purpose_lifecycle(sandbox: Sandbox, cleanup: Cleanup, parity: Parity) -> None:
    api = sandbox.client.purposes
    data = models.PurposeInput(
        name=sandbox.tag("purpose"),
        description=sandbox.tag("created"),
        income_account=sandbox.account("income"),
        fund=sandbox.fund,
    )
    created, exchange = sandbox.once("POST", lambda: api.create(data))
    cleanup.track("purposes", created.id)
    assert created.fund is not None
    assert created.fund.id == sandbox.fund.id
    parity.compare("purposes", "create", exchange.body, lambda a: a.create(data))

    assert api.get(created.id).name == data.name

    changed = data.model_copy(update={"description": sandbox.tag("updated")})
    updated, exchange = sandbox.once("PUT", lambda: api.update(created.id, changed))
    assert updated.description == changed.description
    parity.compare(
        "purposes",
        "update",
        exchange.body,
        lambda a: a.update(created.id, changed),
        seeds=[created],
    )

    sandbox.once("DELETE", lambda: api.delete(created.id))
    cleanup.forget("purposes", created.id)
    with pytest.raises(aplos.NotFoundError):
        api.get(created.id)
    observe("get purpose after delete: empty 200, so NotFoundError (as for a missing purpose)")
    parity.assert_clean()


def test_transaction_lifecycle(sandbox: Sandbox, cleanup: Cleanup, parity: Parity) -> None:
    api = sandbox.client.transactions
    data = transaction_input(sandbox, 50, "transaction")
    created, exchange = sandbox.once("POST", lambda: api.create(data))
    cleanup.track("transactions", created.id)
    parity.compare("transactions", "create", exchange.body, lambda a: a.create(data))

    got = api.get(created.id)
    assert got.lines is not None
    assert sorted(line.amount for line in got.lines) == [-50, 50]

    changed = transaction_input(sandbox, 75, "transaction updated")
    updated, exchange = sandbox.once("PUT", lambda: api.update(created.id, changed))
    assert sorted(line.amount for line in updated.lines or []) == [-75, 75]
    parity.compare(
        "transactions",
        "update",
        exchange.body,
        lambda a: a.update(created.id, changed),
        seeds=[created],
    )

    sandbox.once("DELETE", lambda: api.delete(created.id))
    cleanup.forget("transactions", created.id)
    with pytest.raises(aplos.InternalServerError) as missing:
        api.get(created.id)
    observe(f"get transaction after delete: {describe(missing.value)}")
    parity.assert_clean()


def test_unbalanced_transaction_is_rejected_before_sending(sandbox: Sandbox) -> None:
    before = len(sandbox.transport.exchanges)
    bad = {
        "date": TODAY.isoformat(),
        "memo": sandbox.tag("unbalanced"),
        "lines": [
            {
                "amount": 10,
                "account": sandbox.account("cash").account_number,
                "fund": sandbox.fund.id,
            },
            {
                "amount": -9,
                "account": sandbox.account("income").account_number,
                "fund": sandbox.fund.id,
            },
        ],
    }
    with pytest.raises(pydantic.ValidationError, match=models.UNBALANCED_MESSAGE):
        sandbox.client.transactions.create(bad)
    assert len(sandbox.transport.exchanges) == before, "a request was sent"


def test_transaction_with_unknown_account(sandbox: Sandbox, cleanup: Cleanup) -> None:
    unknown = max(a.account_number for a in sandbox.accounts) + 12345
    data = models.TransactionInput(
        date=TODAY,
        memo=sandbox.tag("unknown account"),
        lines=[
            models.LineInput(amount=5, account=unknown, fund=sandbox.fund),
            line(sandbox, "income", -5),
        ],
    )
    rejected: aplos.APIStatusError | None = None
    try:
        created, _ = sandbox.once("POST", lambda: sandbox.client.transactions.create(data))
    except aplos.APIStatusError as exc:
        rejected = exc
    else:
        cleanup.track("transactions", created.id)
    assert rejected is not None, "Aplos accepted a line with a nonexistent account number"
    observe(
        f"transaction with a nonexistent account number: {describe(rejected)}; body {rejected.body}"
    )
    # Observed behavior: the code is nested under errors.<field>[] (4001, field is required).
    assert isinstance(rejected, aplos.UnprocessableEntityError)
    assert rejected.code == 4001


def test_payable_lifecycle(sandbox: Sandbox, cleanup: Cleanup, parity: Parity) -> None:
    api = sandbox.client.payables
    data = payable_input(sandbox, 40, "payable")
    created, exchange = sandbox.once("POST", lambda: api.create(data))
    cleanup.track("payables", created.id)
    parity.compare("payables", "create", exchange.body, lambda a: a.create(data))

    changed = payable_input(sandbox, 45, "payable updated")
    updated, exchange = sandbox.once("PUT", lambda: api.update(created.id, changed))
    assert updated.amount == 45
    parity.compare(
        "payables",
        "update",
        exchange.body,
        lambda a: a.update(created.id, changed),
        seeds=[created],
    )

    cash = sandbox.account("cash")
    paid, exchange = sandbox.once(
        "PUT", lambda: api.pay(created.id, paid_date=TODAY, cash_account=cash)
    )
    assert paid.paid == 45
    parity.compare(
        "payables",
        "pay",
        exchange.body,
        lambda a: a.pay(created.id, paid_date=TODAY, cash_account=cash),
        seeds=[updated],
    )
    got = api.get(created.id)
    assert got.paid == 45
    assert got.lines

    # Observed behavior: paying a payable that is already paid.
    with pytest.raises(aplos.APIStatusError) as twice:
        sandbox.once("PUT", lambda: api.pay(created.id, paid_date=TODAY, cash_account=cash))
    assert_not_available(twice.value)
    observe(f"pay a payable twice: {describe(twice.value)}")

    # Observed behavior: a paid payable can't be deleted until its payment transaction is.
    delete_paid(sandbox, "payable", api, created.id)
    cleanup.forget("payables", created.id)

    # A second, unpaid one for the plain create/get/delete path.
    plain, _ = sandbox.once("POST", lambda: api.create(payable_input(sandbox, 10, "plain payable")))
    cleanup.track("payables", plain.id)
    assert api.get(plain.id).paid in (None, 0)
    sandbox.once("DELETE", lambda: api.delete(plain.id))
    cleanup.forget("payables", plain.id)
    parity.assert_clean()


def test_receivable_lifecycle(sandbox: Sandbox, cleanup: Cleanup, parity: Parity) -> None:
    api = sandbox.client.receivables
    data = receivable_input(sandbox, 60, "receivable")
    created, exchange = sandbox.once("POST", lambda: api.create(data))
    cleanup.track("receivables", created.id)
    parity.compare("receivables", "create", exchange.body, lambda a: a.create(data))

    changed = receivable_input(sandbox, 65, "receivable updated")
    updated, exchange = sandbox.once("PUT", lambda: api.update(created.id, changed))
    assert updated.amount == 65
    parity.compare(
        "receivables",
        "update",
        exchange.body,
        lambda a: a.update(created.id, changed),
        seeds=[created],
    )

    cash = sandbox.account("cash")
    received, exchange = sandbox.once(
        "PUT", lambda: api.receive(created.id, received_date=TODAY, cash_account=cash)
    )
    assert received.received == 65
    parity.compare(
        "receivables",
        "receive",
        exchange.body,
        lambda a: a.receive(created.id, received_date=TODAY, cash_account=cash),
        seeds=[updated],
    )
    got = api.get(created.id)
    assert got.received == 65
    assert got.lines

    # Observed behavior: receiving a receivable that is already received.
    with pytest.raises(aplos.APIStatusError) as twice:
        sandbox.once("PUT", lambda: api.receive(created.id, received_date=TODAY, cash_account=cash))
    assert_not_available(twice.value)
    observe(f"receive a receivable twice: {describe(twice.value)}")

    # Observed behavior: a received receivable can't be deleted until its transaction is.
    delete_paid(sandbox, "receivable", api, created.id)
    cleanup.forget("receivables", created.id)

    plain, _ = sandbox.once(
        "POST", lambda: api.create(receivable_input(sandbox, 10, "plain receivable"))
    )
    cleanup.track("receivables", plain.id)
    assert api.get(plain.id).received in (None, 0)
    sandbox.once("DELETE", lambda: api.delete(plain.id))
    cleanup.forget("receivables", plain.id)
    parity.assert_clean()


@pytest.mark.parametrize("with_expense", [False, True], ids=["plain", "with-expense"])
def test_contribution_lifecycle(
    sandbox: Sandbox,
    cleanup: Cleanup,
    sandbox_purpose: models.Purpose,
    parity: Parity,
    *,
    with_expense: bool,
) -> None:
    api = sandbox.client.contributions

    def contribution(amount: int, name: str) -> models.ContributionInput:
        extra: dict[str, Any] = {}
        if with_expense:
            extra = {
                "expense_account": sandbox.account("expense"),
                "expense_contact": models.ContactInput(id=sandbox.contact().id),
            }
        return models.ContributionInput(
            date=TODAY,
            name=sandbox.tag(name),
            description=sandbox.tag(name),
            deposit_account=sandbox.account("cash"),
            lines=[
                models.ContributionLineInput(
                    contact=models.ContactInput(id=sandbox.contact().id),
                    purpose=sandbox_purpose,
                    amount=amount,
                    note=sandbox.tag(name),
                    expense_amount=2 if with_expense else None,
                )
            ],
            **extra,
        )

    data = contribution(25, "contribution")
    try:
        created, exchange = sandbox.once("POST", lambda: api.create(data))
    except aplos.APIStatusError as exc:
        observe(f"create contribution: {describe(exc)}")
        pytest.skip(f"the trial account rejects contributions: {describe(exc)}")
    cleanup.track("contributions", created.id)
    parity.compare(
        "contributions",
        "create",
        exchange.body,
        lambda a: a.create(data),
        seeds=[sandbox_purpose],
    )

    changed = contribution(30, "contribution updated")
    updated, exchange = sandbox.once("PUT", lambda: api.update(created.id, changed))
    assert updated.amount == 30
    parity.compare(
        "contributions",
        "update",
        exchange.body,
        lambda a: a.update(created.id, changed),
        seeds=[sandbox_purpose, created],
    )

    deposit_id = created.deposit_transaction_id
    assert deposit_id is not None, "Aplos returned no deposit transaction for the contribution"
    sandbox.once("DELETE", lambda: api.delete(created.id))
    cleanup.forget("contributions", created.id)
    # A missing transaction is a 500 with code 5000 (see CLAUDE.md), so this proves it's gone.
    with pytest.raises(aplos.InternalServerError):
        sandbox.client.transactions.get(deposit_id)
    observe("delete a contribution: its deposit transaction is deleted with it")
    parity.assert_clean()


def test_individual_contribution_lifecycle(
    sandbox: Sandbox, cleanup: Cleanup, sandbox_purpose: models.Purpose, parity: Parity
) -> None:
    api = sandbox.client.individual_contributions

    def contribution(amount: int, note: str) -> models.IndividualContributionInput:
        return models.IndividualContributionInput(
            contact=models.ContactInput(id=sandbox.contact().id),
            date=TODAY,
            purpose=sandbox_purpose,
            amount=amount,
            note=sandbox.tag(note),
        )

    data = contribution(15, "individual")
    try:
        created, exchange = sandbox.once("POST", lambda: api.create(data))
    except aplos.APIStatusError as exc:
        observe(f"create individual contribution: {describe(exc)}")
        pytest.skip(f"the trial account rejects individual contributions: {describe(exc)}")
    cleanup.track("individual_contributions", created.id)
    parity.compare(
        "individual_contributions",
        "create",
        exchange.body,
        lambda a: a.create(data),
        seeds=[sandbox_purpose],
    )

    changed = contribution(20, "individual updated")
    updated, exchange = sandbox.once("PUT", lambda: api.update(created.id, changed))
    assert updated.amount == 20
    parity.compare(
        "individual_contributions",
        "update",
        exchange.body,
        lambda a: a.update(created.id, changed),
        seeds=[sandbox_purpose, created],
    )

    sandbox.once("DELETE", lambda: api.delete(created.id))
    cleanup.forget("individual_contributions", created.id)
    parity.assert_clean()


def test_async_client_creates_and_deletes_purpose(sandbox: Sandbox, cleanup: Cleanup) -> None:
    """The one extra client of the run, and so one extra auth call."""
    data = models.PurposeInput(
        name=sandbox.tag("async purpose"),
        income_account=sandbox.account("income"),
        fund=sandbox.fund,
    )
    start = len(sandbox.transport.exchanges)

    async def main() -> None:
        async with (
            httpx.AsyncClient(
                transport=sandbox.transport, timeout=httpx.Timeout(30.0, connect=10.0)
            ) as http,
            aplos.AsyncAplos(
                client_id=sandbox.client_id, private_key_path=sandbox.key_path, http_client=http
            ) as client,
        ):
            purpose = await client.purposes.create(data)
            cleanup.track("purposes", purpose.id)
            assert purpose.name == data.name
            await client.purposes.delete(purpose.id)
            cleanup.forget("purposes", purpose.id)

    anyio.run(main)
    assert [w.method for w in sandbox.transport.writes_since(start)] == ["POST", "DELETE"]
