"""Every resource method, run against both the sync and the async client.

Response payloads are trimmed from the examples in ``docs/aplos-api/``.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import httpx
import pydantic
import pytest

import aplos
from aplos import models
from tests.conftest import envelope, error_body

if TYPE_CHECKING:
    from collections.abc import Callable

    import respx

    from tests.conftest import Api

CONTACT = {"id": 1, "companyname": "Aplos", "type": "company"}
LINES = [
    {
        "id": 1,
        "amount": 75,
        "note": "From fund 1",
        "account": {"account_number": 5000, "name": "Operating Expense"},
        "fund": {"id": 1, "name": "General Fund"},
    },
    {
        "id": 2,
        "amount": 25,
        "account": {"account_number": 5000, "name": "Operating Expense"},
        "fund": {"id": 2, "name": "Building Fund"},
    },
]
LINE_INPUTS = [
    {"amount": "75", "account": {"account_number": 5000}, "fund": {"id": 1}},
    {"amount": "25", "account": {"account_number": 5000}, "fund": {"id": 2}},
]
LINE_JSON = [
    {"amount": 75, "account": {"account_number": 5000}, "fund": {"id": 1}},
    {"amount": 25, "account": {"account_number": 5000}, "fund": {"id": 2}},
]
DELETED = {"version": "v2_0_0", "message": "deleted: 2", "status": 200}


def request_json(route: respx.Route) -> Any:
    return json.loads(route.calls.last.request.content)


def query(route: respx.Route) -> dict[str, str]:
    return dict(route.calls.last.request.url.params)


# --- Pagination ---------------------------------------------------------------------------


def test_list_follows_pages_until_no_next_link(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("funds")
    route.side_effect = [
        httpx.Response(200, json=envelope("funds", [{"id": 1}, {"id": 2}], next_page=True)),
        httpx.Response(200, json=envelope("funds", [{"id": 3}])),
    ]

    funds = api(lambda c: c.funds.list(name="fund", page_size=2))

    assert [fund.id for fund in funds] == [1, 2, 3]
    assert [dict(call.request.url.params) for call in route.calls] == [
        {"f_name": "fund", "page_num": "1", "page_size": "2"},
        {"f_name": "fund", "page_num": "2", "page_size": "2"},
    ]


def test_list_stops_on_an_empty_page(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("funds").respond(json=envelope("funds", [], next_page=True))

    assert api(lambda c: c.funds.list()) == []
    assert route.call_count == 1


@pytest.mark.parametrize("body", [{"status": 200}, {"status": 200, "data": None}])
def test_list_treats_missing_data_as_empty(
    api: Api, mock_api: respx.MockRouter, body: dict[str, Any]
) -> None:
    mock_api.get("funds").respond(json=body)

    assert api(lambda c: c.funds.list()) == []


def test_list_rejects_malformed_data(api: Api, mock_api: respx.MockRouter) -> None:
    mock_api.get("funds").respond(json={"data": {"funds": {"id": 1}}})

    with pytest.raises(aplos.APIResponseValidationError, match="no 'funds' list"):
        api(lambda c: c.funds.list())


def test_list_is_lazy_and_restartable(client: aplos.Aplos, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("funds").respond(json=envelope("funds", [{"id": 1}]))

    funds = client.funds.list()
    assert route.call_count == 0
    assert [f.id for f in funds] == [1]
    assert [f.id for f in funds] == [1]
    assert route.call_count == 2


def test_invalid_page_size(api: Api) -> None:
    with pytest.raises(ValueError, match="page_size"):
        api(lambda c: c.funds.list(page_size=0))


# --- Accounts, contacts, funds ------------------------------------------------------------


def test_accounts(api: Api, mock_api: respx.MockRouter) -> None:
    account = {
        "account_number": 1000,
        "name": "Cash",
        "category": "asset",
        "account_group": {"id": 1, "name": "Cash", "seq": 1},
        "is_enabled": True,
        "type": "Register",
        "activity": "cash",
    }
    list_route = mock_api.get("accounts").respond(json=envelope("accounts", [account]))
    mock_api.get("accounts/1000").respond(json=envelope("account", account))

    accounts = api(lambda c: c.accounts.list(category="asset", enabled=True, name="cash"))
    fetched = api(lambda c: c.accounts.get(1000))

    assert query(list_route) == {
        "f_type": "asset",
        "f_enabled": "y",
        "f_name": "cash",
        "page_num": "1",
    }
    assert accounts == [fetched]
    assert fetched.account_group == models.AccountGroup(id=1, name="Cash", seq=1)


def test_contacts(api: Api, mock_api: respx.MockRouter) -> None:
    list_route = mock_api.get("contacts").respond(
        json=envelope("contacts", [{"id": 1, "firstname": "Example", "type": "individual"}])
    )
    # The documented "get" response wraps the single contact in a list.
    mock_api.get("contacts/1").respond(
        json=envelope(
            "contacts",
            [
                {
                    "id": 1,
                    "firstname": "Example",
                    "emails": [{"name": "Work", "address": "e@aplos.com", "is_primary": True}],
                    "phones": [{"name": "Mobile", "telnum": "1.888.274.1316"}],
                    "addresses": [{"name": "Work", "street1": "487 W Shaw Ave", "city": "Fresno"}],
                }
            ],
        )
    )
    since = dt.datetime(2024, 1, 1, tzinfo=dt.UTC)

    contacts = api(
        lambda c: c.contacts.list(
            email="aplos.com", name="ex", contact_type="individual", updated_since=since
        )
    )
    contact = api(lambda c: c.contacts.get(1))

    assert query(list_route) == {
        "f_email": "aplos.com",
        "f_name": "ex",
        "f_type": "individual",
        "f_lastupdated": "2024-01-01T00:00:00.000+0000",
        "page_num": "1",
    }
    assert contacts[0].firstname == "Example"
    assert contact.emails[0].address == "e@aplos.com"
    assert contact.phones[0].telnum == "1.888.274.1316"
    assert contact.addresses[0].city == "Fresno"


def test_get_rejects_ambiguous_list_response(api: Api, mock_api: respx.MockRouter) -> None:
    mock_api.get("contacts/1").respond(json=envelope("contacts", [{"id": 1}, {"id": 2}]))

    with pytest.raises(aplos.APIResponseValidationError, match="no 'contact' object"):
        api(lambda c: c.contacts.get(1))


def test_funds(api: Api, mock_api: respx.MockRouter) -> None:
    fund = {
        "id": 1,
        "name": "General Fund",
        "balance_account_name": "General Fund Balance",
        "balance_account_number": 3000,
    }
    list_route = mock_api.get("funds").respond(json=envelope("funds", [fund]))
    mock_api.get("funds/1").respond(json=envelope("fund", fund))

    funds = api(lambda c: c.funds.list(balance_account_number=3000))

    assert query(list_route) == {"f_accountnumber": "3000", "page_num": "1"}
    assert funds == [api(lambda c: c.funds.get(1))]


# --- Tags ---------------------------------------------------------------------------------


def test_tags(api: Api, mock_api: respx.MockRouter) -> None:
    category = {
        "id": 1,
        "name": "Custom",
        "tag_groups": [{"id": 1, "name": "All Tags", "tags": [{"id": 2, "name": "West"}]}],
    }
    list_route = mock_api.get("tags").respond(json=envelope("tagcategories", [category]))
    mock_api.get("tags/2").respond(json=envelope("tagcategories", [category]))

    categories = api(lambda c: c.tags.list(name="west"))
    fetched = api(lambda c: c.tags.get(2))

    assert query(list_route) == {"f_tagname": "west", "page_num": "1"}
    assert categories == [fetched]
    assert fetched.tag_groups[0].tags == [models.Tag(id=2, name="West")]


def test_tax_tags(api: Api, mock_api: respx.MockRouter) -> None:
    category = {
        "id": 1,
        "name": "Contributions and Grants",
        "type": "revenue",
        "tax_tags": [{"id": 1, "name": "Federated Campaigns"}],
    }
    route = mock_api.get("taxtags").respond(json=envelope("tagcategories", [category]))

    categories = api(lambda c: c.tax_tags.list(name="campaign"))

    assert query(route) == {"f_taxtagname": "campaign", "page_num": "1"}
    assert categories[0].tax_tags == [models.TaxTag(id=1, name="Federated Campaigns")]


# --- Transactions -------------------------------------------------------------------------

TRANSACTION = {
    "id": 2,
    "note": "My first transaction",
    "date": "2015-06-01",
    "amount": 100,
    "contact": CONTACT,
    "created": "2014-12-31T01:23:45.678-0700",
    "lines": LINES,
}
TRANSACTION_INPUT = {
    "date": "2015-06-01",
    "note": "My first transaction",
    "contact": {"companyname": "Aplos", "type": "company"},
    "lines": [
        {"amount": "75", "account": {"account_number": 5000}, "fund": {"id": 1}},
        {"amount": "-75", "account": {"account_number": 1000}, "fund": {"id": 1}},
    ],
}
TRANSACTION_JSON = {
    **TRANSACTION_INPUT,
    "lines": [
        {"amount": 75, "account": {"account_number": 5000}, "fund": {"id": 1}},
        {"amount": -75, "account": {"account_number": 1000}, "fund": {"id": 1}},
    ],
}


def test_transactions_list_filters(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("transactions").respond(json=envelope("transactions", [TRANSACTION]))

    transactions = api(
        lambda c: c.transactions.list(
            account_number=1000,
            amount=Decimal("123.45"),
            contact_id=1,
            contact_name="aplos",
            fund_id=2,
            memo="memo",
            note="note",
            start_date=dt.date(2015, 1, 1),
            end_date=dt.date(2015, 12, 31),
            reconciled=False,
            tag_name="west",
            tax_tag_name="grants",
            updated_since=dt.datetime(2015, 1, 1, tzinfo=dt.UTC),
        )
    )

    assert transactions[0].lines[0].amount == 75
    assert query(route) == {
        "f_accountnumber": "1000",
        "f_amount": "123.45",
        "f_contact": "1",
        "f_contactname": "aplos",
        "f_fund": "2",
        "f_memo": "memo",
        "f_note": "note",
        "f_rangestart": "2015-01-01",
        "f_rangeend": "2015-12-31",
        "f_reconciled": "n",
        "f_tagname": "west",
        "f_taxtagname": "grants",
        "f_lastupdated": "2015-01-01T00:00:00.000+0000",
        "page_num": "1",
    }


def test_transactions_crud(api: Api, mock_api: respx.MockRouter) -> None:
    get = mock_api.get("transactions/2").respond(json=envelope("transaction", TRANSACTION))
    create = mock_api.post("transactions").respond(json=envelope("transaction", TRANSACTION))
    update = mock_api.put("transactions/2").respond(json=envelope("transaction", TRANSACTION))
    delete = mock_api.delete("transactions/2").respond(json=DELETED)

    fetched = api(lambda c: c.transactions.get(2, all_tags=True))
    created = api(lambda c: c.transactions.create(TRANSACTION_INPUT))
    updated = api(
        lambda c: c.transactions.update(
            2, models.TransactionInput.model_validate(TRANSACTION_INPUT)
        )
    )
    assert api(lambda c: c.transactions.delete(2)) is None

    assert query(get) == {"allTags": "y"}
    assert fetched == created == updated
    assert fetched.contact == models.ContactSummary(**CONTACT)
    assert request_json(create) == request_json(update) == TRANSACTION_JSON
    assert delete.called


def test_get_without_all_tags_sends_no_params(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("transactions/2").respond(json=envelope("transaction", TRANSACTION))

    api(lambda c: c.transactions.get(2))

    assert query(route) == {}


def test_invalid_input_fails_before_any_request(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.post("transactions")

    with pytest.raises(pydantic.ValidationError):
        api(lambda c: c.transactions.create({"date": "2015-06-01", "lines": [], "typo": 1}))

    assert not route.called


def test_unbalanced_transaction_fails_before_any_request(
    api: Api, mock_api: respx.MockRouter
) -> None:
    route = mock_api.post("transactions")

    with pytest.raises(pydantic.ValidationError, match=r"fund 1 is off by 25.00"):
        api(
            lambda c: c.transactions.create(
                {
                    "date": "2015-06-01",
                    "lines": [
                        {"amount": 75, "account": 5000, "fund": 1},
                        {"amount": -50, "account": 1000, "fund": 1},
                    ],
                }
            )
        )

    assert not route.called


def test_wrong_input_model_type_is_rejected(api: Api) -> None:
    payable = models.PayableInput.model_validate(
        {
            "bill_date": "2015-01-01",
            "liability_account": {"account_number": 2000},
            "lines": LINE_INPUTS,
        }
    )

    with pytest.raises(TypeError, match="Expected TransactionInput"):
        api(lambda c: c.transactions.create(payable))


# --- Payables and receivables -------------------------------------------------------------

PAYABLE = {
    "id": 2,
    "bill_date": "2014-12-31",
    "due_date": "2015-01-15",
    "reference_num": "1000",
    "contact": CONTACT,
    "amount": 100,
    "paid": 100,
    "liability_account": {"account_number": 2000, "name": "Accounts Payable"},
    "lines": LINES,
}
PAYABLE_INPUT = {
    "bill_date": "2014-12-31",
    "due_date": "2015-01-15",
    "reference_num": "1000",
    "contact": {"companyname": "Aplos", "type": "company"},
    "liability_account": {"account_number": 2000},
    "lines": LINE_INPUTS,
}
BILL_FILTERS: dict[str, Any] = {
    "account_number": 5000,
    "amount": 100,
    "contact_id": 1,
    "contact_name": "aplos",
    "fund_id": 1,
    "note": "first",
    "reference_number": "1000",
    "start_date": dt.date(2014, 1, 1),
    "end_date": dt.date(2014, 12, 31),
}
BILL_QUERY = {
    "f_accountnumber": "5000",
    "f_amount": "100",
    "f_contact": "1",
    "f_contactname": "aplos",
    "f_fund": "1",
    "f_note": "first",
    "f_referencenum": "1000",
    "f_rangestart": "2014-01-01",
    "f_rangeend": "2014-12-31",
    "page_num": "1",
}


def test_payables(api: Api, mock_api: respx.MockRouter) -> None:
    list_route = mock_api.get("payables").respond(json=envelope("payables", [PAYABLE]))
    get = mock_api.get("payables/2").respond(json=envelope("payable", PAYABLE))
    create = mock_api.post("payables").respond(json=envelope("payable", PAYABLE))
    update = mock_api.put("payables/2").respond(json=envelope("payable", PAYABLE))
    delete = mock_api.delete("payables/2").respond(json=DELETED)
    pay = mock_api.put("payables/2/pay").respond(json=envelope("payable", PAYABLE))

    listed = api(lambda c: c.payables.list(**BILL_FILTERS))
    fetched = api(lambda c: c.payables.get(2, all_tags=True))
    created = api(lambda c: c.payables.create(PAYABLE_INPUT))
    updated = api(lambda c: c.payables.update(2, PAYABLE_INPUT))
    api(lambda c: c.payables.delete(2))
    paid = api(lambda c: c.payables.pay(2, paid_date=dt.date(2015, 1, 15), cash_account=1000))
    cash = models.Account(account_number=1000, name="Cash")
    api(lambda c: c.payables.pay(2, paid_date=dt.date(2015, 1, 15), cash_account=cash))

    assert query(list_route) == BILL_QUERY
    assert query(get) == {"allTags": "y"}
    assert listed == [fetched] == [created] == [updated] == [paid]
    assert fetched.paid == 100
    assert fetched.liability_account == models.AccountSummary(
        account_number=2000, name="Accounts Payable"
    )
    assert request_json(create) == request_json(update) == {**PAYABLE_INPUT, "lines": LINE_JSON}
    assert request_json(pay) == {
        "paid_date": "2015-01-15",
        "cash_account": {"account_number": 1000},
    }
    assert delete.called


RECEIVABLE = {
    **{k: v for k, v in PAYABLE.items() if k not in ("paid", "liability_account")},
    "received": 100,
    "asset_account": {"account_number": 1100, "name": "Accounts Receivable"},
}
RECEIVABLE_INPUT = {
    **{k: v for k, v in PAYABLE_INPUT.items() if k != "liability_account"},
    "asset_account": {"account_number": 1100},
}


def test_receivables(api: Api, mock_api: respx.MockRouter) -> None:
    list_route = mock_api.get("receivables").respond(json=envelope("receivables", [RECEIVABLE]))
    get = mock_api.get("receivables/2").respond(json=envelope("receivable", RECEIVABLE))
    create = mock_api.post("receivables").respond(json=envelope("receivable", RECEIVABLE))
    update = mock_api.put("receivables/2").respond(json=envelope("receivable", RECEIVABLE))
    delete = mock_api.delete("receivables/2").respond(json=DELETED)
    receive = mock_api.put("receivables/2/receive").respond(json=envelope("receivable", RECEIVABLE))

    listed = api(lambda c: c.receivables.list(**BILL_FILTERS))
    fetched = api(lambda c: c.receivables.get(2, all_tags=True))
    created = api(lambda c: c.receivables.create(RECEIVABLE_INPUT))
    updated = api(lambda c: c.receivables.update(2, RECEIVABLE_INPUT))
    api(lambda c: c.receivables.delete(2))
    received = api(
        lambda c: c.receivables.receive(
            2,
            received_date=dt.date(2015, 1, 15),
            cash_account=models.AccountRef(account_number=1000),
        )
    )

    assert query(list_route) == BILL_QUERY
    assert query(get) == {"allTags": "y"}
    assert listed == [fetched] == [created] == [updated] == [received]
    assert fetched.received == 100
    assert fetched.asset_account == models.AccountSummary(
        account_number=1100, name="Accounts Receivable"
    )
    assert request_json(create) == request_json(update) == {**RECEIVABLE_INPUT, "lines": LINE_JSON}
    assert request_json(receive) == {
        "received_date": "2015-01-15",
        "cash_account": {"account_number": 1000},
    }
    assert delete.called


# --- Contributions and purposes -----------------------------------------------------------

CONTRIBUTION_FILTERS: dict[str, Any] = {
    "contact_id": 1,
    "contact_name": "donor",
    "start_date": dt.date(2016, 1, 1),
    "end_date": dt.date(2016, 12, 31),
    "updated_since": dt.datetime(2016, 1, 1, tzinfo=dt.UTC),
}
CONTRIBUTION_QUERY = {
    "f_contact": "1",
    "f_contactname": "donor",
    "f_rangestart": "2016-01-01",
    "f_rangeend": "2016-12-31",
    "f_lastupdated": "2016-01-01T00:00:00.000+0000",
    "page_num": "1",
}
CONTRIBUTION = {
    "id": 1000,
    "name": "My new contribution",
    "date": "2016-04-26",
    "source_url": "http://www.sample.org",
    "lines": [
        {
            "id": 3000,
            "contribution_id": 1000,
            "contact": {"id": 1, "firstname": "New", "lastname": "Donor", "type": "individual"},
            "purpose": {"id": 1, "name": "General"},
            "amount": 100,
            "is_ntd": True,
            "ntd_amount": 2,
            "expense_amount": 3.2,
        }
    ],
    "deposit_transaction_id": 2000,
    "deposit_account": {"account_number": 1010, "name": "Cash"},
    "expense_contact": {"id": 4000, "name": "Bank of Aplos", "type": "company"},
    "amount": 100,
    "expense_amount": 3.2,
}
CONTRIBUTION_INPUT = {
    "name": "My new contribution",
    "date": "2016-04-26",
    "deposit_account": {"account_number": 1010},
    "expense_account": {"account_number": 5000},
    "expense_contact": {"name": "Bank of Aplos"},
    "lines": [
        {
            "contact": {"firstname": "New", "lastname": "Donor", "type": "individual"},
            "purpose": {"id": 1},
            "amount": 100,
            "expense_amount": "3.2",
            "is_ntd": True,
        }
    ],
}


def test_contributions(api: Api, mock_api: respx.MockRouter) -> None:
    list_route = mock_api.get("contributions").respond(
        json=envelope("contributions", [CONTRIBUTION])
    )
    mock_api.get("contributions/1000").respond(json=envelope("contribution", CONTRIBUTION))
    create = mock_api.post("contributions").respond(json=envelope("contribution", CONTRIBUTION))
    update = mock_api.put("contributions/1000").respond(json=envelope("contribution", CONTRIBUTION))
    delete = mock_api.delete("contributions/1000").respond(json=DELETED)

    listed = api(lambda c: c.contributions.list(**CONTRIBUTION_FILTERS))
    fetched = api(lambda c: c.contributions.get(1000))
    created = api(lambda c: c.contributions.create(CONTRIBUTION_INPUT))
    updated = api(lambda c: c.contributions.update(1000, CONTRIBUTION_INPUT))
    api(lambda c: c.contributions.delete(1000))

    assert query(list_route) == CONTRIBUTION_QUERY
    assert listed == [fetched] == [created] == [updated]
    assert fetched.lines[0].expense_amount == Decimal("3.2")
    assert fetched.expense_contact is not None
    assert fetched.expense_contact.name == "Bank of Aplos"
    sent = request_json(create)
    assert sent == request_json(update)
    assert sent["lines"][0]["expense_amount"] == 3.2
    assert delete.called


INDIVIDUAL = {
    "id": 1,
    "contact": {"id": 1, "firstname": "Aplos", "lastname": "Donor"},
    "date": "2019-12-31",
    "purpose": {"id": 1, "name": "General"},
    "note": "Example contribution",
    "amount": 123.45,
    "ntd_amount": 5.00,
    "is_ntd": False,
    "expense_amount": 12.34,
}
INDIVIDUAL_INPUT = {
    "contact": {"id": 1},
    "date": "2019-12-31",
    "purpose": {"id": 1},
    "amount": "123.45",
    "is_ntd": False,
}


def test_individual_contributions(api: Api, mock_api: respx.MockRouter) -> None:
    list_route = mock_api.get("individual_contributions").respond(
        json=envelope("contributions", [INDIVIDUAL])
    )
    mock_api.get("individual_contributions/1").respond(json=envelope("contribution", INDIVIDUAL))
    create = mock_api.post("individual_contributions").respond(
        json=envelope("contribution", INDIVIDUAL)
    )
    update = mock_api.put("individual_contributions/1").respond(
        json=envelope("contribution", INDIVIDUAL)
    )
    delete = mock_api.delete("individual_contributions/1").respond(json=DELETED)

    listed = api(lambda c: c.individual_contributions.list(**CONTRIBUTION_FILTERS))
    fetched = api(lambda c: c.individual_contributions.get(1))
    created = api(lambda c: c.individual_contributions.create(INDIVIDUAL_INPUT))
    updated = api(lambda c: c.individual_contributions.update(1, INDIVIDUAL_INPUT))
    api(lambda c: c.individual_contributions.delete(1))

    assert query(list_route) == CONTRIBUTION_QUERY
    assert listed == [fetched] == [created] == [updated]
    assert fetched.amount == Decimal("123.45")
    assert request_json(create) == request_json(update) == {**INDIVIDUAL_INPUT, "amount": 123.45}
    assert delete.called


PURPOSE = {
    "id": 32940,
    "name": "My new purpose",
    "is_enabled": True,
    "is_unlinked": False,
    "income_account": {"account_number": 4002, "name": "Interest Income"},
    "fund": {"id": 5000, "name": "Sample fund"},
}
PURPOSE_INPUT = {
    "name": "My new purpose",
    "is_enabled": True,
    "income_account": {"account_number": 4002},
    "fund": {"id": 5000},
}


def test_purposes(api: Api, mock_api: respx.MockRouter) -> None:
    list_route = mock_api.get("purposes").respond(json=envelope("purposes", [PURPOSE]))
    mock_api.get("purposes/32940").respond(json=envelope("purpose", PURPOSE))
    create = mock_api.post("purposes").respond(json=envelope("purpose", PURPOSE))
    update = mock_api.put("purposes/32940").respond(json=envelope("purpose", PURPOSE))
    delete = mock_api.delete("purposes/32940").respond(json=DELETED)

    listed = api(lambda c: c.purposes.list(enabled=True, name="new"))
    fetched = api(lambda c: c.purposes.get(32940))
    created = api(lambda c: c.purposes.create(PURPOSE_INPUT))
    updated = api(lambda c: c.purposes.update(32940, models.PurposeInput(**PURPOSE_INPUT)))
    api(lambda c: c.purposes.delete(32940))

    assert query(list_route) == {"f_enabled": "y", "f_name": "new", "page_num": "1"}
    assert listed == [fetched] == [created] == [updated]
    assert fetched.fund == models.FundSummary(id=5000, name="Sample fund")
    assert request_json(create) == request_json(update) == PURPOSE_INPUT
    assert delete.called


# --- Partners -----------------------------------------------------------------------------


def test_partner_verify_authorized(api: Api, mock_api: respx.MockRouter) -> None:
    route = mock_api.get("partners/verify").respond(
        json=envelope("partner_verification", {"aplos_account_id": "org-1", "authorized": True})
    )

    verification = api(lambda c: c.partners.verify("org-1"))

    assert verification == models.PartnerVerification(aplos_account_id="org-1", authorized=True)
    request = route.calls.last.request
    assert request.url.params["api-client-id"] == "org-1"
    assert request.headers["aplos-account-id"] == "org-1"


def test_partner_verify_unauthorized_returns_result(api: Api, mock_api: respx.MockRouter) -> None:
    body = {
        **error_body(422, "Client is not authorized to access the given account.", 1006),
        "data": {"partner_verification": {"aplos_account_id": "org-1", "authorized": False}},
    }
    mock_api.get("partners/verify").respond(422, json=body)

    verification = api(lambda c: c.partners.verify("org-1"))

    assert verification.authorized is False


@pytest.mark.parametrize(
    "body",
    [
        error_body(422, "Nope.", 1006),
        {"data": {"partner_verification": {"authorized": "maybe"}}},
    ],
)
def test_partner_verify_other_errors_raise(
    api: Api, mock_api: respx.MockRouter, body: dict[str, Any]
) -> None:
    mock_api.get("partners/verify").respond(422, json=body)

    with pytest.raises(aplos.UnprocessableEntityError):
        api(lambda c: c.partners.verify("org-1"))


@pytest.mark.parametrize("bad_id", ["12/pay", "../payables/9", "7", 1.0, True, None])
@pytest.mark.parametrize(
    "call",
    [
        lambda c, i: c.transactions.get(i),
        lambda c, i: c.transactions.delete(i),
        lambda c, i: c.payables.pay(i, paid_date=dt.date(2025, 1, 1), cash_account=1000),
        lambda c, i: c.receivables.receive(i, received_date=dt.date(2025, 1, 1), cash_account=1000),
        lambda c, i: c.accounts.get(i),
    ],
    ids=["get", "delete", "pay", "receive", "account"],
)
def test_non_integer_ids_never_reach_the_url(
    api: Api, mock_api: respx.MockRouter, bad_id: object, call: Callable[[Any, Any], Any]
) -> None:
    # A string ID like "12/pay" would otherwise turn an update into a payment.
    with pytest.raises(TypeError, match="Expected an integer ID"):
        api(lambda c: call(c, bad_id))

    assert not [r for r in mock_api.calls if "auth/" not in str(r.request.url)]


def test_integer_like_ids_are_accepted(api: Api, mock_api: respx.MockRouter) -> None:
    class Index:
        def __index__(self) -> int:
            return 1

    mock_api.get("funds/1").respond(json=envelope("fund", {"id": 1, "name": "General"}))

    assert api(lambda c: c.funds.get(Index())).id == 1
