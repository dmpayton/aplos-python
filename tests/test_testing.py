"""``aplos.testing.FakeAplos``, exercised through the real sync and async clients."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import anyio
import httpx
import pytest

import aplos
from aplos import models
from aplos.testing import SUPPORTED_FILTERS, FakeAplos
from tests.conftest import Api

if TYPE_CHECKING:
    from collections.abc import Callable

UTC = dt.UTC


def line(
    line_id: int, amount: int, account: int = 5000, fund: int = 1, note: str | None = None
) -> models.Line:
    return models.Line(
        id=line_id,
        amount=Decimal(amount),
        account=models.AccountSummary(account_number=account),
        fund=models.FundSummary(id=fund),
        note=note,
    )


def make_fake() -> FakeAplos:
    fake = FakeAplos()
    fake.add(
        models.Account(account_number=1000, name="Checking", category="asset", is_enabled=True)
    )
    fake.add(
        models.Account(
            account_number=5000, name="Operating Expense", category="expense", is_enabled=True
        )
    )
    fake.add(
        models.Account(account_number=4000, name="Donations", category="income", is_enabled=False)
    )
    fake.add(models.Fund(id=1, name="General Fund", balance_account_number=3000))
    fake.add(models.Fund(id=2, name="Building Fund", balance_account_number=3001))
    fake.add(
        models.Contact(
            id=1,
            companyname="Aplos",
            type="company",
            email="info@aplos.com",
            modified=dt.datetime(2024, 1, 1, tzinfo=UTC),
        )
    )
    fake.add(
        models.Contact(
            id=2,
            firstname="Jane",
            lastname="Smith",
            type="individual",
            email="jane@example.org",
            emails=[models.ContactEmail(address="jane.alt@example.net")],
            phones=[models.ContactPhone(telnum="555-0100")],
            modified=dt.datetime(2025, 6, 1),  # noqa: DTZ001 - naive on purpose: treated as UTC
        )
    )
    fake.add(models.Purpose(id=1, name="Tithes", is_enabled=True))
    fake.add(models.Purpose(id=2, name="Capital", is_enabled=False))
    return fake


@pytest.fixture
def fake() -> FakeAplos:
    return make_fake()


@pytest.fixture(params=["sync", "async"])
def api(request: pytest.FixtureRequest, fake: FakeAplos) -> Api:
    return Api(request.param, fake.client(), fake.async_client())


def ids(items: list[Any]) -> list[int]:
    return [getattr(i, "id", None) or i.account_number for i in items]


def raw(fake: FakeAplos, method: str, path: str, **kwargs: Any) -> httpx.Response:
    """Send a request straight to the fake with a valid token, bypassing the client."""
    token = fake.client()._access_token()
    headers = {"Authorization": f"Bearer: {token}", **kwargs.pop("headers", {})}
    with httpx.Client(transport=fake.transport) as http:
        return http.request(
            method, f"https://app.aplos.com/hermes/api/v1/{path}", headers=headers, **kwargs
        )


def error_message(response: httpx.Response) -> str:
    message: str = response.json()["exception"]["message"]
    return message


# --- Reads, filters, pagination -------------------------------------------------------------


def test_accounts(api: Api) -> None:
    assert ids(api(lambda c: c.accounts.list())) == [1000, 5000, 4000]
    assert api(lambda c: c.accounts.get(5000)).name == "Operating Expense"
    assert ids(api(lambda c: c.accounts.list(category="income"))) == [4000]
    assert ids(api(lambda c: c.accounts.list(enabled=True))) == [1000, 5000]
    assert ids(api(lambda c: c.accounts.list(enabled=False))) == [4000]
    assert ids(api(lambda c: c.accounts.list(name="EXPENSE"))) == [5000]


def test_contacts(api: Api) -> None:
    listed = api(lambda c: c.contacts.list())
    assert ids(listed) == [1, 2]
    assert listed[1].emails is None  # detail-only fields are not in lists
    detail = api(lambda c: c.contacts.get(2))
    assert detail.emails[0].address == "jane.alt@example.net"
    assert detail.phones[0].telnum == "555-0100"
    assert ids(api(lambda c: c.contacts.list(email="ALT@example"))) == [2]
    assert ids(api(lambda c: c.contacts.list(email="aplos.com"))) == [1]
    assert ids(api(lambda c: c.contacts.list(name="jane sm"))) == [2]
    assert ids(api(lambda c: c.contacts.list(name="aplos"))) == [1]
    assert ids(api(lambda c: c.contacts.list(contact_type="company"))) == [1]
    since = dt.datetime(2025, 1, 1, tzinfo=UTC)
    assert ids(api(lambda c: c.contacts.list(updated_since=since))) == [2]


def test_funds(api: Api) -> None:
    assert ids(api(lambda c: c.funds.list())) == [1, 2]
    assert api(lambda c: c.funds.get(2)).name == "Building Fund"
    assert ids(api(lambda c: c.funds.list(balance_account_number=3001))) == [2]
    assert ids(api(lambda c: c.funds.list(name="general"))) == [1]


def test_tags_and_tax_tags(fake: FakeAplos, api: Api) -> None:
    fake.add(
        models.TagCategory(
            id=1,
            name="Programs",
            tag_groups=[
                models.TagGroup(
                    id=10,
                    name="Youth",
                    tags=[models.Tag(id=100, name="Camp"), models.Tag(id=101, name="Choir")],
                ),
                models.TagGroup(id=11, name="Adult", tags=[models.Tag(id=102, name="Study")]),
            ],
        )
    )
    fake.add(models.TagCategory(id=2, name="Empty"))
    fake.add(
        models.TaxTagCategory(
            id=5,
            name="990 Revenue",
            tax_tags=[models.TaxTag(id=50, name="Gifts"), models.TaxTag(id=51, name="Grants")],
        )
    )
    assert ids(api(lambda c: c.tags.list())) == [1, 2]
    pruned = api(lambda c: c.tags.list(name="CHO"))
    assert ids(pruned) == [1]
    assert [g.name for g in pruned[0].tag_groups] == ["Youth"]
    assert [t.name for t in pruned[0].tag_groups[0].tags] == ["Choir"]
    assert api(lambda c: c.tags.list(name="zzz")) == []
    with pytest.raises(aplos.NotFoundError):
        api(lambda c: c.tags.get(9999))
    one = api(lambda c: c.tags.get(102))
    assert [g.id for g in one.tag_groups] == [11]
    assert [t.id for t in one.tag_groups[0].tags] == [102]

    assert ids(api(lambda c: c.tax_tags.list())) == [5]
    assert [t.name for t in api(lambda c: c.tax_tags.list(name="grant"))[0].tax_tags] == ["Grants"]
    assert api(lambda c: c.tax_tags.list(name="zzz")) == []
    # There is no ``GET taxtags/{id}`` in the real API either.
    response = raw(fake, "GET", "taxtags/5")
    assert response.status_code == 405


def test_pagination(fake: FakeAplos, api: Api) -> None:
    for fund_id in range(3, 8):
        fake.add(models.Fund(id=fund_id, name=f"Fund {fund_id}"))
    assert ids(api(lambda c: c.funds.list(page_size=3))) == list(range(1, 8))
    pages = [r.url.params for r in fake.api_requests]
    assert [p["page_num"] for p in pages] == ["1", "2", "3"]
    assert {p["page_size"] for p in pages} == {"3"}


def test_default_page_size_is_50(fake: FakeAplos, api: Api) -> None:
    for fund_id in range(3, 123):
        fake.add(models.Fund(id=fund_id))
    assert len(api(lambda c: c.funds.list())) == 122
    assert [r.url.params["page_num"] for r in fake.api_requests] == ["1", "2", "3"]


def test_page_envelope(fake: FakeAplos) -> None:
    body = raw(fake, "GET", "funds", params={"page_size": 1, "page_num": 2}).json()
    assert body["meta"]["resource_count"] == 1
    assert set(body["meta"]) == {"resource_count", "available_filters"}
    assert body["links"] == {
        "self": "/api/v1/funds?page_size=1&page_num=2",
    }
    first = raw(fake, "GET", "funds", params={"page_size": 1}).json()
    assert first["links"]["next"] == "/api/v1/funds?page_size=1&page_num=2"
    assert [f["id"] for f in first["data"]["funds"]] == [1]


# --- Unsupported and invalid parameters ---------------------------------------------------


@pytest.mark.parametrize(
    ("call", "name"),
    [
        (lambda c: c.transactions.list(reconciled=True), "f_reconciled"),
        (lambda c: c.transactions.list(tag_name="x"), "f_tagname"),
        (lambda c: c.transactions.list(tax_tag_name="x"), "f_taxtagname"),
    ],
)
def test_unsupported_filter_fails_loudly(api: Api, call: Callable[[Any], Any], name: str) -> None:
    with pytest.raises(aplos.APIStatusError) as excinfo:
        api(call)
    assert excinfo.value.status_code == 400
    assert f"aplos.testing does not support filter {name}" in excinfo.value.message


def test_unknown_query_parameter_fails_loudly(fake: FakeAplos) -> None:
    response = raw(fake, "GET", "funds", params={"bogus": "1"})
    assert response.status_code == 400
    assert "does not support query parameter bogus" in error_message(response)


@pytest.mark.parametrize(
    "params",
    [
        {"f_amount": "abc"},
        {"f_rangestart": "yesterday"},
        {"f_lastupdated": "never"},
    ],
)
def test_invalid_filter_values_are_rejected(fake: FakeAplos, params: dict[str, str]) -> None:
    seed_transactions(fake)
    assert raw(fake, "GET", "transactions", params=params).status_code == 400


def test_invalid_yes_no_filter(fake: FakeAplos) -> None:
    response = raw(fake, "GET", "accounts", params={"f_enabled": "maybe"})
    assert response.status_code == 400
    assert "expected y or n" in error_message(response)


@pytest.mark.parametrize("params", [{"page_num": "0"}, {"page_size": "x"}, {"page_size": "-1"}])
def test_invalid_paging_parameters(fake: FakeAplos, params: dict[str, str]) -> None:
    assert raw(fake, "GET", "funds", params=params).status_code == 400


def test_supported_filters_are_published() -> None:
    assert "f_name" in SUPPORTED_FILTERS["funds"]
    assert "f_tagname" in SUPPORTED_FILTERS["tags"]
    assert "f_reconciled" not in SUPPORTED_FILTERS["transactions"]


# --- Missing records ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.accounts.get(9999),
        lambda c: c.funds.get(9999),
        lambda c: c.purposes.get(9999),
        lambda c: c.tags.get(9999),
        lambda c: c.payables.get(9999),
        lambda c: c.receivables.get(9999),
        lambda c: c.contributions.get(9999),
        lambda c: c.individual_contributions.get(9999),
    ],
)
def test_missing_records_raise_not_found(api: Api, call: Callable[[Any], Any]) -> None:
    with pytest.raises(aplos.NotFoundError):
        api(call)


@pytest.mark.parametrize(
    "call",
    [lambda c: c.contacts.get(9999), lambda c: c.transactions.get(9999)],
)
def test_missing_contacts_and_transactions_are_server_errors(
    api: Api, call: Callable[[Any], Any]
) -> None:
    with pytest.raises(aplos.InternalServerError) as excinfo:
        api(call)
    assert excinfo.value.code == aplos.ErrorCode.SERVICE_ERROR


def test_empty_200_for_missing_accounts(fake: FakeAplos) -> None:
    body = raw(fake, "GET", "accounts/9999").json()
    assert body["data"] == {}
    assert body["meta"]["resource_count"] == 0


def test_writes_to_missing_records(api: Api) -> None:
    purpose = models.PurposeInput(name="X", income_account=4000, fund=1)
    with pytest.raises(aplos.NotFoundError):
        api(lambda c: c.purposes.update(9999, purpose))
    with pytest.raises(aplos.NotFoundError):
        api(lambda c: c.purposes.delete(9999))
    with pytest.raises(aplos.InternalServerError):
        api(lambda c: c.transactions.delete(9999))
    with pytest.raises(aplos.NotFoundError):
        api(lambda c: c.payables.pay(9999, paid_date=dt.date(2025, 1, 1), cash_account=1000))


# --- Transactions ---------------------------------------------------------------------------


def transaction_input(memo: str = "Rent", **extra: Any) -> models.TransactionInput:
    return models.TransactionInput(
        date=dt.date(2025, 2, 1),
        memo=memo,
        lines=[
            models.LineInput(amount=Decimal("100.50"), account=5000, fund=1, note="out"),
            models.LineInput(amount=Decimal("-100.50"), account=1000, fund=models.FundRef(id=1)),
        ],
        **extra,
    )


def test_transaction_round_trip(fake: FakeAplos, api: Api) -> None:
    created = api(lambda c: c.transactions.create(transaction_input(note="n")))
    assert created.id == 1
    assert created.amount == Decimal("100.50")
    assert created.lines[0].fund == models.FundSummary(id=1, name="General Fund")
    assert created.lines[0].account.name == "Operating Expense"
    assert created.lines[0].note == "out"
    assert created.in_closed_period is False
    assert fake.get(models.Transaction, created.id).memo == "Rent"

    fetched = api(lambda c: c.transactions.get(created.id, all_tags=True))
    assert fetched == created
    assert api(lambda c: c.transactions.list())[0].lines is None

    updated = api(lambda c: c.transactions.update(created.id, transaction_input("Rent 2")))
    assert (updated.id, updated.memo, updated.created) == (created.id, "Rent 2", created.created)
    assert len(fake.all(models.Transaction)) == 1

    assert api(lambda c: c.transactions.delete(created.id)) is None
    with pytest.raises(aplos.InternalServerError):
        api(lambda c: c.transactions.get(created.id))
    # IDs are not reused after a delete.
    assert api(lambda c: c.transactions.create(transaction_input())).id == 2


def test_unbalanced_transaction_is_rejected(fake: FakeAplos) -> None:
    # The input model checks this too, so send the body directly.
    body = {
        "date": "2025-02-01",
        "lines": [
            {"amount": 10, "account": {"account_number": 5000}, "fund": {"id": 1}},
            {"amount": -10, "account": {"account_number": 1000}, "fund": {"id": 2}},
        ],
    }
    response = raw(fake, "POST", "transactions", json=body)
    assert response.status_code == 422
    assert response.json()["exception"]["code"] == aplos.ErrorCode.LINES_OUT_OF_BALANCE
    assert fake.all(models.Transaction) == []


def test_transaction_contacts(fake: FakeAplos, api: Api) -> None:
    by_id = api(lambda c: c.transactions.create(transaction_input(contact={"id": 2})))
    assert by_id.contact is not None
    assert (by_id.contact.id, by_id.contact.name) == (2, "Jane Smith")

    # A name that matches an existing contact reuses it, case-insensitively.
    existing = api(lambda c: c.transactions.create(transaction_input(contact={"name": "APLOS"})))
    assert existing.contact is not None
    assert existing.contact.id == 1
    existing = api(
        lambda c: c.transactions.create(
            transaction_input(contact={"firstname": "jane", "lastname": "smith"})
        )
    )
    assert existing.contact is not None
    assert existing.contact.id == 2

    # Otherwise one is created, once.
    for _ in range(2):
        fresh = api(
            lambda c: c.transactions.create(
                transaction_input(contact={"firstname": "Bob", "lastname": "Jones"})
            )
        )
        assert fresh.contact is not None
        assert fresh.contact.id == 3
    assert fake.get(models.Contact, 3).type == "individual"
    company = api(
        lambda c: c.transactions.create(transaction_input(contact={"companyname": "Acme"}))
    )
    assert company.contact is not None
    assert fake.get(models.Contact, company.contact.id).type == "company"
    person = api(
        lambda c: c.transactions.create(
            transaction_input(contact={"name": "Ann Lee", "type": "individual", "email": "a@b.c"})
        )
    )
    assert person.contact is not None
    created = fake.get(models.Contact, person.contact.id)
    assert (created.firstname, created.lastname, created.email) == ("Ann", "Lee", "a@b.c")
    named = api(
        lambda c: c.transactions.create(
            transaction_input(contact={"name": "Single", "type": "individual"})
        )
    )
    assert named.contact is not None
    assert fake.get(models.Contact, named.contact.id).lastname is None


def seed_transactions(fake: FakeAplos) -> None:
    fake.add(
        models.Transaction(
            id=1,
            date=dt.date(2025, 1, 10),
            amount=Decimal(100),
            memo="Rent",
            note="monthly",
            contact=models.ContactSummary(id=1, companyname="Aplos"),
            modified=dt.datetime(2025, 1, 10, tzinfo=UTC),
            lines=[line(1, 100, 5000, 1), line(2, -100, 1000, 1)],
        )
    )
    fake.add(
        models.Transaction(
            id=2,
            date=dt.date(2025, 3, 5),
            amount=Decimal(50),
            memo="Supplies",
            contact=models.ContactSummary(id=2, firstname="Jane", lastname="Smith"),
            modified=dt.datetime(2025, 3, 5, tzinfo=UTC),
            lines=[line(3, 50, 4000, 2), line(4, -50, 1000, 2)],
        )
    )
    fake.add(models.Transaction(id=3, date=dt.date(2025, 4, 1)))  # no lines, contact, or amount


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"account_number": 5000}, [1]),
        ({"account_number": 1000}, [1, 2]),
        ({"amount": Decimal(50)}, [2]),
        ({"amount": 50.0}, [2]),
        ({"contact_id": 2}, [2]),
        ({"contact_name": "SMITH"}, [2]),
        ({"contact_name": "jane smith"}, [2]),
        ({"fund_id": 2}, [2]),
        ({"memo": "rent"}, [1]),
        ({"note": "MONTH"}, [1]),
        ({"start_date": dt.date(2025, 3, 5)}, [2, 3]),
        ({"end_date": dt.date(2025, 3, 5)}, [1, 2]),
        ({"updated_since": dt.datetime(2025, 2, 1, tzinfo=UTC)}, [2]),
        ({"memo": "rent", "fund_id": 1}, [1]),
        ({"memo": "rent", "fund_id": 2}, []),
    ],
)
def test_transaction_filters(
    fake: FakeAplos, api: Api, kwargs: dict[str, Any], expected: list[int]
) -> None:
    seed_transactions(fake)
    assert ids(api(lambda c: c.transactions.list(**kwargs))) == expected


# --- Payables and receivables ---------------------------------------------------------------


def bill_input(model: type[Any], account_field: str, **extra: Any) -> Any:
    return model(
        bill_date=dt.date(2025, 2, 1),
        **{account_field: 2000},
        lines=[models.LineInput(amount=Decimal(40), account=5000, fund=1)],
        **extra,
    )


def assert_not_available(api: Api, call: Callable[[Any], object]) -> None:
    with pytest.raises(aplos.APIStatusError) as excinfo:
        api(call)
    assert excinfo.value.status_code == 405
    assert excinfo.value.code == aplos.ErrorCode.NOT_AVAILABLE


def test_paying_or_receiving_twice_is_not_available(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Account(account_number=2000, name="Accounts"))
    payable = api(lambda c: c.payables.create(bill_input(models.PayableInput, "liability_account")))
    pay = lambda c: c.payables.pay(  # noqa: E731
        payable.id, paid_date=dt.date(2025, 2, 5), cash_account=1000
    )
    api(pay)
    assert_not_available(api, pay)
    receivable = api(
        lambda c: c.receivables.create(bill_input(models.ReceivableInput, "asset_account"))
    )
    receive = lambda c: c.receivables.receive(  # noqa: E731
        receivable.id, received_date=dt.date(2025, 2, 5), cash_account=1000
    )
    api(receive)
    assert_not_available(api, receive)
    # The refused second payment changed nothing.
    assert fake.get(models.Payable, payable.id).paid == Decimal(40)


def test_write_responses_carry_a_posted_message(fake: FakeAplos) -> None:
    fake.add(models.Account(account_number=2000, name="Accounts"))
    inp = bill_input(models.PayableInput, "liability_account").model_dump(mode="json")
    created = raw(fake, "POST", "payables", json=inp).json()
    assert created["message"] == f"posted: {created['data']['payable']['id']}"
    record_id = created["data"]["payable"]["id"]
    assert raw(fake, "PUT", f"payables/{record_id}", json=inp).json()["message"] == (
        f"posted: {record_id}"
    )
    pay = {"paid_date": "2025-02-05", "cash_account": {"account_number": 1000}}
    assert raw(fake, "PUT", f"payables/{record_id}/pay", json=pay).json()["message"] == (
        f"posted: {record_id}"
    )
    # Reads and deletes have no message.
    assert "message" not in raw(fake, "GET", f"payables/{record_id}").json()
    assert "message" not in raw(fake, "GET", "payables").json()
    other = raw(fake, "POST", "payables", json=inp).json()["data"]["payable"]["id"]
    assert "message" not in raw(fake, "DELETE", f"payables/{other}").json()


def test_payable_lifecycle(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Account(account_number=2000, name="Accounts Payable"))
    inp = bill_input(models.PayableInput, "liability_account", reference_num="INV-1", note="Bill")
    created = api(lambda c: c.payables.create(inp))
    assert (created.amount, created.paid) == (Decimal(40), Decimal(0))
    assert created.liability_account is not None
    assert created.liability_account.name == "Accounts Payable"

    paid = api(
        lambda c: c.payables.pay(created.id, paid_date=dt.date(2025, 2, 5), cash_account=1000)
    )
    assert paid.paid == Decimal(40)
    assert fake.get(models.Payable, created.id).paid == Decimal(40)
    # Updating keeps what was paid.
    updated = api(lambda c: c.payables.update(created.id, inp))
    assert (updated.paid, updated.created) == (Decimal(40), created.created)

    assert api(lambda c: c.payables.list())[0].lines is None
    # A paid payable can't be deleted (real Aplos needs the payment transaction deleted first).
    assert_not_available(api, lambda c: c.payables.delete(created.id))
    unpaid = api(lambda c: c.payables.create(inp))
    api(lambda c: c.payables.delete(unpaid.id))
    assert [p.id for p in fake.all(models.Payable)] == [created.id]


def test_receivable_lifecycle(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Account(account_number=2000, name="Accounts Receivable"))
    inp = bill_input(models.ReceivableInput, "asset_account", reference_num="R-1")
    created = api(lambda c: c.receivables.create(inp))
    assert (created.amount, created.received) == (Decimal(40), Decimal(0))
    received = api(
        lambda c: c.receivables.receive(
            created.id, received_date=dt.date(2025, 2, 5), cash_account=1000
        )
    )
    assert received.received == Decimal(40)
    assert api(lambda c: c.receivables.get(created.id)).received == Decimal(40)
    assert api(lambda c: c.receivables.update(created.id, inp)).received == Decimal(40)
    assert_not_available(api, lambda c: c.receivables.delete(created.id))
    unreceived = api(lambda c: c.receivables.create(inp))
    api(lambda c: c.receivables.delete(unreceived.id))
    assert [r.id for r in fake.all(models.Receivable)] == [created.id]


def test_bill_filters(fake: FakeAplos, api: Api) -> None:
    for record_id, bill_date, ref in [
        (1, dt.date(2025, 1, 1), "A-1"),
        (2, dt.date(2025, 6, 1), "B"),
    ]:
        fake.add(
            models.Payable(
                id=record_id,
                bill_date=bill_date,
                reference_num=ref,
                note=f"note {ref}",
                amount=Decimal(10 * record_id),
                contact=models.ContactSummary(id=record_id, companyname=f"Vendor {record_id}"),
                lines=[line(record_id, 10 * record_id, 5000 + record_id, record_id)],
            )
        )
        fake.add(models.Receivable(id=record_id, bill_date=bill_date, reference_num=ref))
    assert ids(api(lambda c: c.payables.list(reference_number="B"))) == [2]
    assert ids(api(lambda c: c.payables.list(start_date=dt.date(2025, 3, 1)))) == [2]
    assert ids(api(lambda c: c.payables.list(end_date=dt.date(2025, 3, 1)))) == [1]
    assert ids(api(lambda c: c.payables.list(note="NOTE a"))) == [1]
    assert ids(api(lambda c: c.payables.list(contact_name="vendor 2"))) == [2]
    assert ids(api(lambda c: c.payables.list(account_number=5001, fund_id=1))) == [1]
    assert ids(api(lambda c: c.payables.list(amount=20))) == [2]
    assert ids(api(lambda c: c.receivables.list(reference_number="A-1"))) == [1]


def test_pay_validates_its_body(fake: FakeAplos) -> None:
    fake.add(models.Payable(id=1))
    assert (
        raw(fake, "PUT", "payables/1/pay", json={"cash_account": {"account_number": 1}}).status_code
        == 422
    )
    assert raw(fake, "PUT", "payables/1/pay", content=b"nope").status_code == 422
    # ``received_date`` is a receivables field.
    body = {"received_date": "2025-01-01", "cash_account": {"account_number": 1}}
    assert raw(fake, "PUT", "payables/1/pay", json=body).status_code == 422


# --- Contributions and purposes ---------------------------------------------------------------


def test_purpose_lifecycle(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Fund(id=99, name="Legacy Fund"))
    created = api(
        lambda c: c.purposes.create(
            models.PurposeInput(name="Missions", income_account=4000, fund=2)
        )
    )
    assert created.id == 3
    assert created.is_enabled is True
    assert created.fund == models.FundSummary(id=2, name="Building Fund")
    assert created.income_account == models.AccountSummary(account_number=4000, name="Donations")

    new = models.PurposeInput(name="Missions 2", income_account=4000, fund=99, is_enabled=False)
    updated = api(lambda c: c.purposes.update(created.id, new))
    assert (updated.name, updated.is_enabled, updated.created) == (
        "Missions 2",
        False,
        created.created,
    )
    assert updated.fund == models.FundSummary(id=99, name="Legacy Fund")
    assert ids(api(lambda c: c.purposes.list(enabled=True))) == [1]
    assert ids(api(lambda c: c.purposes.list(name="mission"))) == [3]
    api(lambda c: c.purposes.delete(created.id))
    assert 3 not in [p.id for p in fake.all(models.Purpose)]


def contribution_input() -> models.ContributionInput:
    return models.ContributionInput(
        date=dt.date(2025, 5, 1),
        name="Sunday",
        deposit_account=1000,
        expense_account=5000,
        expense_contact={"id": 1},
        lines=[
            models.ContributionLineInput(
                contact={"id": 2},
                purpose=1,
                amount=Decimal(25),
                expense_amount=Decimal(1),
                ntd_amount=Decimal(2),
                is_ntd=True,
                note="gift",
            ),
            models.ContributionLineInput(
                contact={"firstname": "Walk", "lastname": "In"},
                purpose=models.PurposeRef(id=99),
                amount=Decimal(10),
            ),
        ],
    )


def test_contribution_lifecycle(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Purpose(id=99, name="Walk-in"))
    created = api(lambda c: c.contributions.create(contribution_input()))
    assert created.amount == Decimal(35)
    assert (created.expense_amount, created.ntd_amount) == (Decimal(1), Decimal(2))
    assert created.deposit_account == models.AccountSummary(account_number=1000, name="Checking")
    assert created.expense_account is not None
    assert created.expense_contact is not None
    assert created.expense_contact.companyname == "Aplos"
    first, second = created.lines
    assert first.purpose == models.PurposeSummary(id=1, name="Tithes")
    assert second.purpose == models.PurposeSummary(id=99, name="Walk-in")
    assert first.contribution_id == created.id
    assert first.contact is not None
    assert first.contact.name == "Jane Smith"

    assert api(lambda c: c.contributions.get(created.id)) == created
    minimal = models.ContributionInput(
        date=dt.date(2025, 5, 2),
        deposit_account=1000,
        lines=[
            models.ContributionLineInput(
                contact={"id": 2},
                purpose=1,
                amount=Decimal(5),
            )
        ],
    )
    updated = api(lambda c: c.contributions.update(created.id, minimal))
    assert (updated.created, updated.expense_account) == (created.created, None)
    api(lambda c: c.contributions.delete(created.id))
    assert fake.all(models.Contribution) == []


def test_individual_contribution_lifecycle(fake: FakeAplos, api: Api) -> None:
    inp = models.IndividualContributionInput(
        contact={"id": 2},
        date=dt.date(2025, 5, 1),
        purpose=2,
        amount=Decimal(12),
        note="n",
    )
    created = api(lambda c: c.individual_contributions.create(inp))
    assert created.purpose == models.PurposeSummary(id=2, name="Capital")
    assert created.amount == Decimal(12)
    assert api(lambda c: c.individual_contributions.get(created.id)) == created
    updated = api(lambda c: c.individual_contributions.update(created.id, inp))
    assert updated.created == created.created
    api(lambda c: c.individual_contributions.delete(created.id))
    assert fake.all(models.IndividualContribution) == []


def test_contribution_filters(fake: FakeAplos, api: Api) -> None:
    jane = models.ContactSummary(id=2, firstname="Jane", lastname="Smith")
    acme = models.ContactSummary(id=1, companyname="Aplos")
    for record_id, contact, date, modified in [
        (1, jane, dt.date(2025, 1, 1), dt.datetime(2025, 1, 1, tzinfo=UTC)),
        (2, acme, dt.date(2025, 6, 1), dt.datetime(2025, 6, 1, tzinfo=UTC)),
    ]:
        fake.add(
            models.Contribution(
                id=record_id,
                date=date,
                modified=modified,
                lines=[models.ContributionLine(id=record_id, contact=contact)],
            )
        )
        fake.add(
            models.IndividualContribution(
                id=record_id, date=date, modified=modified, contact=contact
            )
        )
    fake.add(models.Contribution(id=3, lines=[models.ContributionLine(id=9)]))
    fake.add(models.IndividualContribution(id=3))
    for resource in ("contributions", "individual_contributions"):
        check_contribution_filters(api, resource)


def check_contribution_filters(api: Api, resource: str) -> None:
    def run(**kwargs: Any) -> list[int]:
        return ids(api(lambda c: getattr(c, resource).list(**kwargs)))

    assert run() == [1, 2, 3]
    assert run(contact_id=1) == [2]
    assert run(contact_name="smith") == [1]
    assert run(start_date=dt.date(2025, 3, 1)) == [2]
    assert run(end_date=dt.date(2025, 3, 1)) == [1]
    assert run(updated_since=dt.datetime(2025, 3, 1, tzinfo=UTC)) == [2]


# --- Partners -------------------------------------------------------------------------------


def test_partner_verify(fake: FakeAplos, api: Api) -> None:
    assert api(lambda c: c.partners.verify("acct-1")).authorized is False
    fake.authorized_accounts.add("acct-1")
    result = api(lambda c: c.partners.verify("acct-1"))
    assert (result.aplos_account_id, result.authorized) == ("acct-1", True)


def test_partner_verify_requires_the_account_id(fake: FakeAplos) -> None:
    assert raw(fake, "GET", "partners/verify").status_code == 422


# --- Auth -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({}, aplos.ErrorCode.MISSING_TOKEN),
        ({"Authorization": "Bearer abc"}, aplos.ErrorCode.MISSING_TOKEN),  # no colon
        ({"Authorization": "Bearer: abc"}, aplos.ErrorCode.REVOKED_TOKEN),
    ],
)
def test_bad_authorization_header(fake: FakeAplos, headers: dict[str, str], code: int) -> None:
    with httpx.Client(transport=fake.transport) as http:
        response = http.get("https://app.aplos.com/hermes/api/v1/funds", headers=headers)
    assert response.status_code == 401
    assert response.json()["exception"]["code"] == code


def test_wrong_client_id(fake: FakeAplos) -> None:
    client = fake.client(client_id="someone-else")
    with pytest.raises(aplos.AuthenticationError) as excinfo:
        client.funds.list().__iter__().__next__()
    assert excinfo.value.code == aplos.ErrorCode.CLIENT_INVALID


def test_token_is_cached_and_refreshed_after_expiry(fake: FakeAplos, api: Api) -> None:
    def auth_calls() -> int:
        return len(fake.requests) - len(fake.api_requests)

    api(lambda c: c.funds.list())
    api(lambda c: c.funds.list())
    assert auth_calls() == 1  # the test's client for this mode fetched one token

    fake.expire_token()
    assert ids(api(lambda c: c.funds.list())) == [1, 2]  # 401 (expired), refresh, retry
    assert auth_calls() == 2
    rejected = [r for r in fake.api_requests if r.headers["authorization"].endswith("token-1")]
    assert len(rejected) == 3


def test_auth_endpoint_rejects_other_methods(fake: FakeAplos) -> None:
    with httpx.Client(transport=fake.transport) as http:
        post = http.post(f"https://app.aplos.com/hermes/api/v1/auth/{fake.client_id}")
        extra = http.get(f"https://app.aplos.com/hermes/api/v1/auth/{fake.client_id}/more")
    assert post.status_code == extra.status_code == 404


# --- Routing --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "nonsense"),
        ("GET", "funds/abc"),
        ("GET", "funds/1/2/3"),
        ("GET", "payables/1/pay"),
        ("PUT", "payables/1/frobnicate"),
        ("PUT", "funds/1/pay"),
        ("PATCH", "funds"),
        ("PATCH", "funds/1"),
        ("POST", "partners/verify"),
        ("GET", ""),
    ],
)
def test_unknown_routes_name_the_route(fake: FakeAplos, method: str, path: str) -> None:
    response = raw(fake, method, path)
    assert response.status_code == 404
    assert "aplos.testing has no route for" in error_message(response)
    assert method in error_message(response)


def test_path_outside_the_api_is_a_404(fake: FakeAplos) -> None:
    token = fake.client()._access_token()
    with httpx.Client(transport=fake.transport) as http:
        response = http.get(
            "https://app.aplos.com/elsewhere", headers={"Authorization": f"Bearer: {token}"}
        )
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "accounts"),
        ("PUT", "accounts/1000"),
        ("DELETE", "accounts/1000"),
        ("PUT", "accounts"),
        ("DELETE", "contacts"),
        ("POST", "funds"),
        ("PUT", "tags/1"),
        ("DELETE", "taxtags/1"),
        ("POST", "taxtags"),
    ],
)
def test_read_only_resources_reject_writes(fake: FakeAplos, method: str, path: str) -> None:
    response = raw(fake, method, path, json={})
    assert response.status_code == 405
    assert response.json()["exception"]["code"] == aplos.ErrorCode.NOT_AVAILABLE


def test_collection_put_and_delete_are_not_available(fake: FakeAplos) -> None:
    assert raw(fake, "PUT", "transactions").status_code == 405
    assert raw(fake, "DELETE", "payables").status_code == 405


def test_invalid_request_bodies(fake: FakeAplos) -> None:
    bad_json = raw(fake, "POST", "transactions", content=b"not json")
    assert bad_json.status_code == 422
    assert bad_json.json()["exception"]["code"] == aplos.ErrorCode.MISSING_INPUT
    invalid = raw(fake, "POST", "transactions", json={"bogus": 1})
    assert invalid.status_code == 422
    assert invalid.json()["exception"]["code"] == aplos.ErrorCode.INVALID_DATA
    assert raw(fake, "PUT", "transactions/1", json={"bogus": 1}).status_code in {422, 500}


# --- The fake itself ------------------------------------------------------------------------


def test_requests_are_recorded(fake: FakeAplos) -> None:
    client = fake.client()
    list(client.funds.list())
    client.funds.get(1)
    assert [(r.method, r.url.path) for r in fake.requests] == [
        ("GET", f"/hermes/api/v1/auth/{fake.client_id}"),
        ("GET", "/hermes/api/v1/funds"),
        ("GET", "/hermes/api/v1/funds/1"),
    ]
    assert [r.url.path for r in fake.api_requests] == [
        "/hermes/api/v1/funds",
        "/hermes/api/v1/funds/1",
    ]
    fake.requests.clear()
    assert fake.api_requests == []


def test_client_kwargs() -> None:
    fake = FakeAplos(client_id="mine")
    assert fake.client().max_retries == 0
    assert fake.client(max_retries=3).max_retries == 3
    assert fake.async_client(max_retries=1).max_retries == 1
    assert fake.client().client_id == "mine"


def test_private_key_is_shared() -> None:
    assert FakeAplos().private_key is FakeAplos().private_key


def test_stores_are_isolated_per_instance() -> None:
    a, b = FakeAplos(), FakeAplos()
    a.add(models.Fund(id=1))
    assert b.all(models.Fund) == []


def test_add_get_all(fake: FakeAplos) -> None:
    fund = models.Fund(id=9, name="Nine")
    assert fake.add(fund) is fund
    fund.name = "mutated after add"
    stored = fake.get(models.Fund, 9)
    assert stored.name == "Nine"
    stored.name = "mutated after get"
    assert fake.get(models.Fund, 9).name == "Nine"
    assert [f.id for f in fake.all(models.Fund)] == [1, 2, 9]
    assert fake.get(models.Account, 1000).name == "Checking"  # accounts are keyed by number


def test_add_errors(fake: FakeAplos) -> None:
    with pytest.raises(ValueError, match="already exists"):
        fake.add(models.Fund(id=1))
    with pytest.raises(TypeError, match="can't store"):
        fake.add(models.FundRef(id=1))
    with pytest.raises(TypeError, match="doesn't store"):
        fake.get(models.FundRef, 1)
    with pytest.raises(KeyError):
        fake.get(models.Fund, 404)


# --- strict_refs ---------------------------------------------------------------------------


def _assert_rejected(call: Callable[[Any], Any], api: Api, field: str, needle: str) -> None:
    with pytest.raises(aplos.UnprocessableEntityError) as info:
        api(call)
    error = info.value
    assert error.code == aplos.ErrorCode.REQUIRED_DATA
    assert needle in error.message
    assert "seed it with fake.add(" in error.message
    assert "exception" not in error.body  # Aplos's validation shape has only ``errors``
    assert list(error.errors) == [field]
    [entry] = error.errors[field]
    assert entry["field"] == field
    assert entry["code"] == 4001
    assert needle in entry["message"]


def test_strict_refs_reject_unknown_references(fake: FakeAplos, api: Api) -> None:
    assert fake.strict_refs is True
    unknown_fund = models.TransactionInput(
        date=dt.date(2025, 2, 1),
        lines=[
            models.LineInput(amount=Decimal(5), account=5000, fund=777),
            models.LineInput(amount=Decimal(-5), account=1000, fund=777),
        ],
    )
    _assert_rejected(
        lambda c: c.transactions.create(unknown_fund), api, "fund-0", "no fund with id 777"
    )
    _assert_rejected(
        lambda c: c.transactions.create(transaction_input(contact={"id": 77})),
        api,
        "contact",
        "no contact with id 77",
    )
    unknown_account = models.TransactionInput(
        date=dt.date(2025, 2, 1),
        lines=[
            models.LineInput(amount=Decimal(5), account=8888, fund=1),
            models.LineInput(amount=Decimal(-5), account=1000, fund=1),
        ],
    )
    _assert_rejected(
        lambda c: c.transactions.create(unknown_account),
        api,
        "account-0",
        "no account with number 8888",
    )
    _assert_rejected(
        lambda c: c.purposes.create(models.PurposeInput(name="X", income_account=4000, fund=777)),
        api,
        "fund",
        "no fund with id 777",
    )
    bad_purpose = models.IndividualContributionInput(
        contact={"id": 2}, date=dt.date(2025, 5, 1), purpose=99, amount=Decimal(1)
    )
    _assert_rejected(
        lambda c: c.individual_contributions.create(bad_purpose),
        api,
        "purpose",
        "no purpose with id 99",
    )
    assert fake.all(models.Transaction) == []
    assert fake.all(models.Purpose)[-1].id == 2  # nothing was stored


def test_rejected_write_leaves_no_contact_or_id_behind(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Account(account_number=2000, name="Accounts Payable"))
    contacts_before = fake.all(models.Contact)
    bad_bill = models.PayableInput(
        bill_date=dt.date(2025, 2, 1),
        liability_account=9999,
        contact={"companyname": "Vendor"},
        lines=[models.LineInput(amount=Decimal(40), account=5000, fund=1)],
    )
    _assert_rejected(
        lambda c: c.payables.create(bad_bill),
        api,
        "liability_account",
        "no account with number 9999",
    )
    bad_gift = models.IndividualContributionInput(
        contact={"firstname": "New", "lastname": "Donor"},
        date=dt.date(2025, 5, 1),
        purpose=99,
        amount=Decimal(1),
    )
    _assert_rejected(
        lambda c: c.individual_contributions.create(bad_gift),
        api,
        "purpose",
        "no purpose with id 99",
    )
    assert fake.all(models.Contact) == contacts_before

    good_bill = models.PayableInput(
        bill_date=dt.date(2025, 2, 1),
        liability_account=2000,
        contact={"companyname": "Vendor"},
        lines=[models.LineInput(amount=Decimal(40), account=5000, fund=1)],
    )
    created = api(lambda c: c.payables.create(good_bill))
    assert created.id == 1
    assert created.contact is not None
    assert created.contact.id == len(contacts_before) + 1  # the ID the rejected write would take


def test_rejected_update_leaves_no_contact_behind(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Account(account_number=2000, name="Accounts Payable"))
    good = bill_input(models.PayableInput, "liability_account")
    created = api(lambda c: c.payables.create(good))
    contacts_before = fake.all(models.Contact)
    bad = models.PayableInput(
        bill_date=dt.date(2025, 2, 1),
        liability_account=9999,
        contact={"companyname": "Other"},
        lines=[models.LineInput(amount=Decimal(40), account=5000, fund=1)],
    )
    _assert_rejected(
        lambda c: c.payables.update(created.id, bad),
        api,
        "liability_account",
        "no account with number",
    )
    assert fake.all(models.Contact) == contacts_before


def test_pay_and_receive_reject_an_unknown_cash_account(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Payable(id=1, amount=Decimal(10)))
    fake.add(models.Receivable(id=1, amount=Decimal(10)))
    _assert_rejected(
        lambda c: c.payables.pay(1, paid_date=dt.date(2025, 2, 5), cash_account=9999),
        api,
        "cash_account",
        "no account with number 9999",
    )
    _assert_rejected(
        lambda c: c.receivables.receive(1, received_date=dt.date(2025, 2, 5), cash_account=9999),
        api,
        "cash_account",
        "no account with number 9999",
    )
    assert fake.get(models.Payable, 1).paid in (None, Decimal(0))
    assert fake.get(models.Receivable, 1).received in (None, Decimal(0))


def test_lenient_refs_accept_unknown_references(fake: FakeAplos, api: Api) -> None:
    fake.strict_refs = False
    created = api(lambda c: c.transactions.create(transaction_input(contact={"id": 77})))
    assert created.contact == models.ContactSummary(id=77)
    purpose = api(
        lambda c: c.purposes.create(models.PurposeInput(name="X", income_account=4001, fund=99))
    )
    assert purpose.fund == models.FundSummary(id=99)
    assert purpose.income_account == models.AccountSummary(account_number=4001)
    gift = api(
        lambda c: c.individual_contributions.create(
            models.IndividualContributionInput(
                contact={"id": 2}, date=dt.date(2025, 5, 1), purpose=98, amount=Decimal(1)
            )
        )
    )
    assert gift.purpose == models.PurposeSummary(id=98)


def test_strict_refs_constructor_argument() -> None:
    assert FakeAplos().strict_refs is True
    assert FakeAplos(strict_refs=False).strict_refs is False


def test_non_ascii_digit_ids_are_a_route_error(fake: FakeAplos) -> None:
    response = raw(fake, "GET", "funds/\u00b2")
    assert response.status_code == 404
    assert "no route" in error_message(response)


def test_unbalanced_transaction_uses_the_balance_code(fake: FakeAplos) -> None:
    body: dict[str, Any] = {
        "date": "2025-02-01",
        "lines": [
            {"amount": 5, "account": 5000, "fund": 1},
            {"amount": -4, "account": 1000, "fund": 1},
        ],
    }
    response = raw(fake, "POST", "transactions", json=body)
    assert response.json()["exception"]["code"] == aplos.ErrorCode.LINES_OUT_OF_BALANCE
    body["lines"][0]["amount"] = "x"  # a different validation failure
    response = raw(fake, "POST", "transactions", json=body)
    assert response.json()["exception"]["code"] == aplos.ErrorCode.INVALID_DATA


def test_contribution_list_has_only_the_summary_fields(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Purpose(id=99, name="Walk-in"))
    created = api(lambda c: c.contributions.create(contribution_input()))
    (listed,) = api(lambda c: c.contributions.list())
    assert set(listed.model_dump(exclude_none=True, exclude={"lines"})) == {
        "id",
        "name",
        "date",
        "created",
        "modified",
    }
    assert listed.lines is None
    assert listed.amount is None
    assert api(lambda c: c.contributions.get(created.id)).amount == Decimal(35)
    # Filters still read the stored record, which has lines.
    assert ids(api(lambda c: c.contributions.list(contact_id=2))) == [created.id]


def test_last_updated_filter_uses_created_when_never_modified(fake: FakeAplos, api: Api) -> None:
    fake.add(models.Contact(id=10, created=dt.datetime(2025, 6, 1, tzinfo=UTC)))
    fake.add(models.Transaction(id=10, created=dt.datetime(2025, 6, 1, tzinfo=UTC)))
    fake.add(models.Contribution(id=10, created=dt.datetime(2025, 6, 1, tzinfo=UTC)))
    since = dt.datetime(2025, 3, 1, tzinfo=UTC)
    assert 10 in ids(api(lambda c: c.contacts.list(updated_since=since)))
    assert ids(api(lambda c: c.transactions.list(updated_since=since))) == [10]
    assert ids(api(lambda c: c.contributions.list(updated_since=since))) == [10]


def test_fake_clients_close_their_http_client(fake: FakeAplos) -> None:
    client = fake.client()
    client.close()
    assert client._http.is_closed
    own = httpx.Client(transport=fake.transport)
    client = fake.client(http_client=own)
    client.close()
    assert not own.is_closed
    own.close()


def test_async_fake_client_closes_its_http_client(fake: FakeAplos) -> None:
    async def run() -> None:
        client = fake.async_client()
        await client.aclose()
        assert client._http.is_closed
        own = httpx.AsyncClient(transport=fake.transport)
        client = fake.async_client(http_client=own)
        await client.aclose()
        assert not own.is_closed
        await own.aclose()

    anyio.run(run)


def test_list_meta_names_the_supported_filters() -> None:
    body = raw(make_fake(), "GET", "funds").json()
    assert list(body["meta"]["available_filters"]) == ["f_accountnumber", "f_name"]
    assert isinstance(body["meta"]["available_filters"], dict)
    assert all(isinstance(v, str) for v in body["meta"]["available_filters"].values())
    assert body["meta"]["resource_count"] == 2
