from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pydantic
import pytest

from aplos import models


def test_response_parses_documented_payload() -> None:
    # From the "Get" example in docs/aplos-api/12-api-calls-accounting-transactions.md
    raw = json.loads(
        """{
          "id": 1, "memo": "A memo too", "note": "My first transaction", "date": "2014-12-31",
          "amount": 123.45,
          "contact": {"id": 1, "companyname": "Aplos", "type": "company"},
          "created": "2014-12-31T01:23:45.678-0700",
          "lines": [
            {"id": 1, "amount": 123.45, "account": {"account_number": 1000, "name": "Cash"},
             "fund": {"id": 1, "name": "General Fund"}},
            {"id": 2, "amount": -123.45,
             "account": {"account_number": 4000, "name": "Donation Income"},
             "fund": {"id": 1, "name": "General Fund"}}
          ]
        }""",
        parse_float=Decimal,
    )

    transaction = models.Transaction.model_validate(raw)

    assert transaction.date == dt.date(2014, 12, 31)
    assert transaction.amount == Decimal("123.45")
    assert transaction.created == dt.datetime(
        2014, 12, 31, 1, 23, 45, 678000, tzinfo=dt.timezone(dt.timedelta(hours=-7))
    )
    assert transaction.contact is not None
    assert transaction.contact.companyname == "Aplos"
    assert [line.amount for line in transaction.lines] == [Decimal("123.45"), Decimal("-123.45")]
    assert transaction.modified is None


def test_response_keeps_undocumented_fields() -> None:
    fund = models.Fund.model_validate({"id": 1, "name": "General", "brand_new_field": 7})

    assert fund.model_extra == {"brand_new_field": 7}


def test_input_rejects_unknown_fields() -> None:
    with pytest.raises(pydantic.ValidationError, match="extra"):
        models.FundRef.model_validate({"id": 1, "nmae": "typo"})


def test_money_serializes_as_json_number() -> None:
    line = models.LineInput(
        amount=Decimal("123.45"),
        account=models.AccountRef(account_number=1000),
        fund=models.FundRef(id=1),
    )

    assert json.loads(line.model_dump_json()) == {
        "amount": 123.45,
        "account": {"account_number": 1000},
        "fund": {"id": 1},
        "note": None,
    }
    assert (
        models.LineInput.model_validate({**line.model_dump(), "amount": "100.00"}).model_dump(
            mode="json"
        )["amount"]
        == 100
    )


def test_money_accepts_floats_without_binary_noise() -> None:
    line = models.LineInput(
        amount=0.1,
        account=models.AccountRef(account_number=1000),
        fund=models.FundRef(id=1),
    )

    assert line.amount == Decimal("0.1")


def test_transaction_input_serializes_for_the_api() -> None:
    transaction = models.TransactionInput(
        date=dt.date(2015, 6, 1),
        note="My first transaction",
        contact=models.ContactInput(companyname="Aplos", type="company"),
        lines=[
            models.LineInput(
                amount=Decimal("123.45"),
                account=models.AccountRef(account_number=1000),
                fund=models.FundRef(id=1),
            ),
            models.LineInput(
                amount=Decimal("-123.45"),
                account=models.AccountRef(account_number=4000),
                fund=models.FundRef(id=1),
            ),
        ],
    )

    assert transaction.model_dump(mode="json", exclude_none=True) == {
        "date": "2015-06-01",
        "note": "My first transaction",
        "contact": {"companyname": "Aplos", "type": "company"},
        "lines": [
            {"amount": 123.45, "account": {"account_number": 1000}, "fund": {"id": 1}},
            {"amount": -123.45, "account": {"account_number": 4000}, "fund": {"id": 1}},
        ],
    }


def test_transaction_input_requires_lines() -> None:
    with pytest.raises(pydantic.ValidationError, match="lines"):
        models.TransactionInput(date=dt.date(2015, 6, 1), lines=[])


def test_contact_input_requires_an_id_or_name() -> None:
    with pytest.raises(pydantic.ValidationError, match="needs an id or a name"):
        models.ContactInput(type="individual", email="someone@example.org")


@pytest.mark.parametrize(
    "fields", [{"id": 1}, {"lastname": "Donor"}, {"companyname": "Aplos"}, {"name": "Bank"}]
)
def test_contact_input_accepts_any_identifier(fields: dict[str, object]) -> None:
    models.ContactInput.model_validate(fields)


def test_contact_input_rejects_unknown_type() -> None:
    with pytest.raises(pydantic.ValidationError):
        models.ContactInput.model_validate({"id": 1, "type": "robot"})


def test_all_public_models_are_exported() -> None:
    exported = {
        name
        for name, value in vars(models).items()
        if isinstance(value, type)
        and issubclass(value, pydantic.BaseModel)
        and not name.startswith("_")
        and value.__module__ == models.__name__
    }

    assert exported <= set(models.__all__)


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "1234567890123.456"])
def test_money_rejects_values_that_cannot_be_sent_exactly(amount: str) -> None:
    with pytest.raises(pydantic.ValidationError):
        models.LineInput(
            amount=Decimal(amount),
            account=models.AccountRef(account_number=1000),
            fund=models.FundRef(id=1),
        )


def test_largest_money_value_round_trips_exactly() -> None:
    line = models.LineInput(
        amount=Decimal("9999999999999.99"),
        account=models.AccountRef(account_number=1000),
        fund=models.FundRef(id=1),
    )

    assert json.loads(line.model_dump_json(), parse_float=Decimal)["amount"] == line.amount
