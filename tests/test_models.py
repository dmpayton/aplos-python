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
    assert transaction.lines is not None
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


def _txn(*lines: tuple[str, int]) -> models.TransactionInput:
    return models.TransactionInput(
        date=dt.date(2015, 6, 1),
        lines=[
            models.LineInput(amount=Decimal(amount), account=1000, fund=fund)
            for amount, fund in lines
        ],
    )


def test_transaction_input_accepts_balanced_lines() -> None:
    assert _txn(("10.50", 1), ("-10.50", 1))
    assert _txn(("10", 1), ("-10", 1), ("5", 2), ("-5", 2))


def test_transaction_input_rejects_unbalanced_fund() -> None:
    with pytest.raises(pydantic.ValidationError, match=r"fund 1 is off by 25.00"):
        _txn(("100", 1), ("-75", 1))


def test_balance_error_reports_the_exact_amount() -> None:
    # Rounding to cents would call this "off by 0.00".
    with pytest.raises(pydantic.ValidationError, match=r"fund 1 is off by 0\.001\b"):
        _txn(("10.005", 1), ("-10.004", 1))
    with pytest.raises(pydantic.ValidationError, match=r"fund 1 is off by -100\.00\b"):
        _txn(("-100", 1), ("0", 1))
    with pytest.raises(pydantic.ValidationError, match=r"fund 1 is off by 0\.5000001\b"):
        _txn(("1.5000001", 1), ("-1", 1))


def test_transaction_input_balances_per_fund_not_overall() -> None:
    with pytest.raises(pydantic.ValidationError, match=r"fund 1 is off by 5.00; fund 2 is off by"):
        _txn(("5", 1), ("-5", 2))


def test_transaction_input_needs_two_lines() -> None:
    with pytest.raises(pydantic.ValidationError, match="at least 2"):
        _txn(("0", 1))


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


class TestRefShorthand:
    """Request models accept a number, a ref, a mapping, or a fetched model for accounts,
    funds, and purposes, and always send the same ref JSON."""

    @pytest.mark.parametrize(
        "fund",
        [
            1,
            models.FundRef(id=1),
            {"id": 1},
            models.Fund(id=1, name="General", balance_account_number=3000),
            models.FundSummary(id=1, name="General"),
        ],
        ids=["int", "ref", "mapping", "fund", "summary"],
    )
    @pytest.mark.parametrize(
        "account",
        [
            1000,
            models.AccountRef(account_number=1000),
            {"account_number": 1000},
            models.Account(account_number=1000, name="Cash", category="asset"),
            models.AccountSummary(account_number=1000, name="Cash"),
        ],
        ids=["int", "ref", "mapping", "account", "summary"],
    )
    def test_line_accepts_every_form(self, account: object, fund: object) -> None:
        line = models.LineInput(amount=Decimal("5.00"), account=account, fund=fund)

        assert line.account == models.AccountRef(account_number=1000)
        assert line.fund == models.FundRef(id=1)
        assert line.model_dump(mode="json", exclude_none=True) == {
            "amount": 5,
            "account": {"account_number": 1000},
            "fund": {"id": 1},
        }

    @pytest.mark.parametrize(
        "purpose",
        [7, models.PurposeRef(id=7), models.Purpose(id=7), models.PurposeSummary(id=7)],
    )
    def test_purpose(self, purpose: object) -> None:
        contribution = models.IndividualContributionInput(
            contact={"id": 1}, date=dt.date(2025, 1, 1), purpose=purpose, amount=Decimal(10)
        )

        assert contribution.model_dump(mode="json")["purpose"] == {"id": 7}

    @pytest.mark.parametrize(
        "fund",
        [
            True,
            "1",
            1.5,
            None,
            {"id": 1, "name": "extra fields are still rejected"},
            # Another resource's ID must never be used as a fund's by accident.
            models.Transaction(id=1),
            models.AccountRef(account_number=1),
            models.Purpose(id=1),
        ],
    )
    def test_rejects_anything_else(self, fund: object) -> None:
        with pytest.raises(pydantic.ValidationError):
            models.LineInput(amount=Decimal(1), account=1000, fund=fund)

    def test_optional_account_stays_optional(self) -> None:
        contribution = models.ContributionInput(
            date=dt.date(2025, 1, 1),
            deposit_account=1000,
            lines=[{"contact": {"id": 1}, "purpose": 7, "amount": Decimal(10)}],
        )

        assert contribution.expense_account is None
        assert "expense_account" not in contribution.model_dump(mode="json", exclude_none=True)


def test_transaction_live_only_fields_and_unloaded_lines() -> None:
    listed = models.Transaction.model_validate({"id": 1, "is_reconciled": False, "id_number": 6})
    assert listed.is_reconciled is False
    assert listed.id_number == 6
    assert listed.lines is None  # lists don't include lines
    assert "lines" not in listed.model_dump(exclude_none=True)
    assert models.Contact.model_validate({"id": 1}).emails is None


def test_empty_object_for_optional_nested_summary_is_none() -> None:
    contribution = models.Contribution.model_validate(
        {
            "id": 1,
            "expense_account": {},
            "expense_contact": {},
            "deposit_account": {"account_number": 1000},
            "lines": [{"id": 2, "contact": {}, "purpose": {}}],
        }
    )
    assert contribution.expense_account is None
    assert contribution.expense_contact is None
    assert contribution.deposit_account == models.AccountSummary(account_number=1000)
    assert contribution.lines is not None
    assert contribution.lines[0].contact is None
    assert contribution.lines[0].purpose is None


def test_empty_object_for_fund_and_account_summaries_is_none() -> None:
    line = models.Line.model_validate({"id": 1, "amount": 5, "account": {}, "fund": {}})
    assert line.account is None
    assert line.fund is None


def test_non_empty_invalid_summary_still_fails() -> None:
    with pytest.raises(pydantic.ValidationError):
        models.Line.model_validate({"id": 1, "amount": 5, "account": {"name": "x"}})


def test_input_models_do_not_accept_empty_object_as_none() -> None:
    with pytest.raises(pydantic.ValidationError):
        models.LineInput.model_validate({"amount": 5, "account": {}})
