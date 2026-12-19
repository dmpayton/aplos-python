"""Data models for Aplos API resources.

Response models (``Transaction``, ``Contact``, ...) accept and keep fields that aren't
documented, so the client keeps working when Aplos adds data. Input models (``...Input``
and ``...Ref``) reject unknown fields, so typos fail fast instead of being silently dropped.

Monetary amounts are :class:`~decimal.Decimal` and are sent to the API as JSON numbers.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self, TypeVar, cast

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    PlainValidator,
    SerializationInfo,
    model_validator,
)

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "Account",
    "AccountCategory",
    "AccountGroup",
    "AccountLike",
    "AccountRef",
    "AccountSummary",
    "Contact",
    "ContactAddress",
    "ContactEmail",
    "ContactInput",
    "ContactPhone",
    "ContactSummary",
    "ContactType",
    "Contribution",
    "ContributionInput",
    "ContributionLine",
    "ContributionLineInput",
    "Fund",
    "FundLike",
    "FundRef",
    "FundSummary",
    "IndividualContribution",
    "IndividualContributionInput",
    "Line",
    "LineInput",
    "Money",
    "PartnerVerification",
    "Payable",
    "PayableInput",
    "Purpose",
    "PurposeInput",
    "PurposeLike",
    "PurposeRef",
    "PurposeSummary",
    "Receivable",
    "ReceivableInput",
    "Tag",
    "TagCategory",
    "TagGroup",
    "TaxTag",
    "TaxTagCategory",
    "Transaction",
    "TransactionInput",
]


#: Start of the message of the error raised for unbalanced transaction lines.
UNBALANCED_MESSAGE = "Transaction lines must balance per fund"


def _to_json_number(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def _exact(total: Decimal) -> str:
    """Format an amount exactly, with at least two decimal places (25 -> 25.00)."""
    text = format(total.normalize(), "f")
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


#: A monetary amount: a ``Decimal`` in Python, a JSON number on the wire. Limited to 15
#: significant digits (about a trillion with cents), which a float represents exactly.
Money = Annotated[
    Decimal,
    Field(allow_inf_nan=False, max_digits=15),
    PlainSerializer(_to_json_number, return_type=int | float, when_used="json"),
]

ContactType = Literal["individual", "company"]
AccountCategory = Literal["asset", "liability", "equity", "income", "expense"]


class _Response(BaseModel):
    model_config = ConfigDict(extra="allow")


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- References and summaries embedded in other resources ---------------------------------


class AccountSummary(_Response):
    """An account as embedded in another resource."""

    account_number: int
    name: str | None = None


class FundSummary(_Response):
    """A fund as embedded in another resource."""

    id: int
    name: str | None = None


class PurposeSummary(_Response):
    """A purpose as embedded in another resource."""

    id: int
    name: str | None = None


class ContactSummary(_Response):
    """A contact as embedded in another resource."""

    id: int
    firstname: str | None = None
    lastname: str | None = None
    companyname: str | None = None
    name: str | None = None
    type: str | None = None
    email: str | None = None
    # Undocumented, but present in live responses.
    is_accounting: bool | None = None
    is_dm: bool | None = None


def _empty_to_none(value: Any) -> Any:
    """Aplos sends ``{}`` for an optional nested record that isn't set; treat it as absent."""
    return None if isinstance(value, dict) and not value else value


_OptAccount = Annotated[AccountSummary | None, BeforeValidator(_empty_to_none)]
_OptFund = Annotated[FundSummary | None, BeforeValidator(_empty_to_none)]
_OptPurpose = Annotated[PurposeSummary | None, BeforeValidator(_empty_to_none)]
_OptContact = Annotated[ContactSummary | None, BeforeValidator(_empty_to_none)]


class AccountRef(_Input):
    """Identifies an existing account by number in a request."""

    account_number: int


class FundRef(_Input):
    """Identifies an existing fund by ID in a request."""

    id: int


class PurposeRef(_Input):
    """Identifies an existing purpose by ID in a request."""

    id: int


class ContactInput(_Input):
    """A contact in a request: an existing one by ``id``, or matched or created by name."""

    id: int | None = None
    firstname: str | None = None
    lastname: str | None = None
    companyname: str | None = None
    name: str | None = None
    type: ContactType | None = None
    email: str | None = None

    @model_validator(mode="after")
    def _require_identifier(self) -> Self:
        if all(
            value is None
            for value in (self.id, self.firstname, self.lastname, self.companyname, self.name)
        ):
            msg = "A contact needs an id or a name (firstname, lastname, companyname, or name)."
            raise ValueError(msg)
        return self


# --- Accounts, funds, and tags ------------------------------------------------------------


class AccountGroup(_Response):
    id: int
    name: str | None = None
    seq: int | None = None


class Account(_Response):
    """A chart-of-accounts entry. Accounts are identified by ``account_number``."""

    account_number: int
    name: str | None = None
    category: str | None = None
    account_group: AccountGroup | None = None
    is_enabled: bool | None = None
    type: str | None = None
    activity: str | None = None


class Fund(_Response):
    id: int
    name: str | None = None
    balance_account_name: str | None = None
    balance_account_number: int | None = None


class Tag(_Response):
    id: int
    name: str | None = None


class TagGroup(_Response):
    id: int
    name: str | None = None
    tags: list[Tag] = Field(default_factory=list)


class TagCategory(_Response):
    """A category of accounting tags, with its groups and tags."""

    id: int
    name: str | None = None
    type: str | None = None
    tag_groups: list[TagGroup] = Field(default_factory=list)


class TaxTag(_Response):
    id: int
    name: str | None = None


class TaxTagCategory(_Response):
    """A category of tax tags (e.g. 990 revenue lines), with its tags."""

    id: int
    name: str | None = None
    type: str | None = None
    tax_tags: list[TaxTag] = Field(default_factory=list)


# --- Contacts and purposes ----------------------------------------------------------------


class ContactEmail(_Response):
    name: str | None = None
    address: str | None = None
    is_primary: bool | None = None


class ContactPhone(_Response):
    name: str | None = None
    telnum: str | None = None
    is_primary: bool | None = None


class ContactAddress(_Response):
    name: str | None = None
    is_primary: bool | None = None
    street1: str | None = None
    street2: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    postal_code: str | None = None


class Contact(_Response):
    """A person or company.

    ``emails``, ``phones``, and ``addresses`` are only in ``get``; in ``list`` they're ``None``.
    """

    id: int
    firstname: str | None = None
    lastname: str | None = None
    companyname: str | None = None
    type: str | None = None
    email: str | None = None
    emails: list[ContactEmail] | None = None
    phones: list[ContactPhone] | None = None
    addresses: list[ContactAddress] | None = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None
    # Undocumented, but present in live responses.
    is_accounting: bool | None = None
    is_dm: bool | None = None


class Purpose(_Response):
    """A contribution purpose, linked to an income account and fund."""

    id: int
    name: str | None = None
    description: str | None = None
    is_enabled: bool | None = None
    is_unlinked: bool | None = None
    seq: int | None = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None
    income_account: _OptAccount = None
    fund: _OptFund = None


_RefT = TypeVar("_RefT", bound=BaseModel)


def _ref_converter(ref: type[_RefT], key: str, *sources: type[BaseModel]) -> Callable[[Any], _RefT]:
    """Accept a ref, a plain number, a matching fetched model, or a mapping, as ``ref``.

    Only the listed models are unwrapped: passing, say, a ``Transaction`` where a fund belongs is
    an error, not a silent use of the transaction's ID.
    """

    def convert(value: Any) -> _RefT:
        if isinstance(value, ref):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            value = {key: value}
        elif isinstance(value, sources):
            value = {key: getattr(value, key)}
        return ref.model_validate(value)

    return convert


def _dump_ref(value: BaseModel, info: SerializationInfo) -> Any:
    # The aliases below are unions for type checkers only; after validation the value is
    # always a ref model, so serialize it as one instead of letting pydantic guess.
    return value.model_dump(mode=info.mode, exclude_none=info.exclude_none)


_REF_SERIALIZER = PlainSerializer(_dump_ref)

to_account_ref = _ref_converter(AccountRef, "account_number", Account, AccountSummary)
to_fund_ref = _ref_converter(FundRef, "id", Fund, FundSummary)
to_purpose_ref = _ref_converter(PurposeRef, "id", Purpose, PurposeSummary)

#: An account in a request: an account number, an ``AccountRef``, or a fetched ``Account``.
AccountLike = Annotated[
    AccountRef | Account | AccountSummary | int, PlainValidator(to_account_ref), _REF_SERIALIZER
]
#: A fund in a request: a fund ID, a ``FundRef``, or a fetched ``Fund``.
FundLike = Annotated[
    FundRef | Fund | FundSummary | int, PlainValidator(to_fund_ref), _REF_SERIALIZER
]
#: A purpose in a request: a purpose ID, a ``PurposeRef``, or a fetched ``Purpose``.
PurposeLike = Annotated[
    PurposeRef | Purpose | PurposeSummary | int, PlainValidator(to_purpose_ref), _REF_SERIALIZER
]


class PurposeInput(_Input):
    name: str
    income_account: AccountLike
    fund: FundLike
    description: str | None = None
    is_enabled: bool | None = None


# --- Transactions, payables, and receivables ----------------------------------------------


class Line(_Response):
    """One line of a transaction, payable, or receivable."""

    id: int
    amount: Money
    account: _OptAccount = None
    fund: _OptFund = None
    note: str | None = None


class LineInput(_Input):
    """One line of a transaction, payable, or receivable in a request."""

    amount: Money
    account: AccountLike
    fund: FundLike
    note: str | None = None


class Transaction(_Response):
    """An accounting transaction. ``lines`` are only included by ``get`` and writes."""

    id: int
    date: dt.date | None = None
    amount: Money | None = None
    memo: str | None = None
    note: str | None = None
    contact: _OptContact = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None
    #: Undocumented, but present in live responses: the date falls in a closed period.
    in_closed_period: bool | None = None
    #: Undocumented, but present in live responses on bank-imported transactions.
    is_reconciled: bool | None = None
    #: Undocumented, but present in live responses on some transactions (e.g. transfers).
    id_number: int | None = None
    #: Only included by ``get`` and writes; ``None`` in ``list`` results.
    lines: list[Line] | None = None


class TransactionInput(_Input):
    """A transaction to create or replace. Line amounts must balance (sum to zero) per fund."""

    date: dt.date
    lines: list[LineInput] = Field(min_length=2)
    note: str | None = None
    memo: str | None = None
    contact: ContactInput | None = None

    @model_validator(mode="after")
    def _check_balanced(self) -> Self:
        totals: dict[int, Decimal] = {}
        for line in self.lines:
            fund_id = cast("FundRef", line.fund).id  # validated to a FundRef
            totals[fund_id] = totals.get(fund_id, Decimal(0)) + line.amount
        off = [f"fund {fund} is off by {_exact(total)}" for fund, total in totals.items() if total]
        if off:
            msg = f"{UNBALANCED_MESSAGE}: {'; '.join(off)}"
            raise ValueError(msg)
        return self


class Payable(_Response):
    """A bill owed (accounts payable). ``lines`` are only included by ``get`` and writes."""

    id: int
    bill_date: dt.date | None = None
    due_date: dt.date | None = None
    reference_num: str | None = None
    note: str | None = None
    contact: _OptContact = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None
    amount: Money | None = None
    paid: Money | None = None
    liability_account: _OptAccount = None
    #: Only included by ``get`` and writes; ``None`` in ``list`` results.
    lines: list[Line] | None = None


class PayableInput(_Input):
    bill_date: dt.date
    liability_account: AccountLike
    lines: list[LineInput] = Field(min_length=1)
    due_date: dt.date | None = None
    reference_num: str | None = None
    note: str | None = None
    contact: ContactInput | None = None


class Receivable(_Response):
    """An amount owed to the organization. ``lines`` are only included by ``get`` and writes."""

    id: int
    bill_date: dt.date | None = None
    due_date: dt.date | None = None
    reference_num: str | None = None
    note: str | None = None
    contact: _OptContact = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None
    amount: Money | None = None
    received: Money | None = None
    asset_account: _OptAccount = None
    #: Only included by ``get`` and writes; ``None`` in ``list`` results.
    lines: list[Line] | None = None


class ReceivableInput(_Input):
    bill_date: dt.date
    asset_account: AccountLike
    lines: list[LineInput] = Field(min_length=1)
    due_date: dt.date | None = None
    reference_num: str | None = None
    note: str | None = None
    contact: ContactInput | None = None


# --- Contributions ------------------------------------------------------------------------


class ContributionLine(_Response):
    """One donor's gift within a contribution record."""

    id: int
    contribution_id: int | None = None
    contact: _OptContact = None
    purpose: _OptPurpose = None
    note: str | None = None
    amount: Money | None = None
    is_ntd: bool | None = None
    ntd_amount: Money | None = None
    expense_amount: Money | None = None


class ContributionLineInput(_Input):
    contact: ContactInput
    purpose: PurposeLike
    amount: Money
    note: str | None = None
    expense_amount: Money | None = None
    is_ntd: bool | None = None
    ntd_amount: Money | None = None


class Contribution(_Response):
    """A contribution record (deposit), made of one or more donor lines."""

    id: int
    name: str | None = None
    description: str | None = None
    date: dt.date | None = None
    source_url: str | None = None
    #: Only included by ``get`` and writes; ``None`` in ``list`` results.
    lines: list[ContributionLine] | None = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None
    deposit_transaction_id: int | None = None
    deposit_account: _OptAccount = None
    expense_account: _OptAccount = None
    expense_contact: _OptContact = None
    amount: Money | None = None
    expense_amount: Money | None = None
    ntd_amount: Money | None = None


class ContributionInput(_Input):
    date: dt.date
    deposit_account: AccountLike
    lines: list[ContributionLineInput] = Field(min_length=1)
    name: str | None = None
    description: str | None = None
    source_url: str | None = None
    expense_account: AccountLike | None = None
    expense_contact: ContactInput | None = None


class IndividualContribution(_Response):
    """A single donor's contribution."""

    id: int
    contact: _OptContact = None
    date: dt.date | None = None
    purpose: _OptPurpose = None
    note: str | None = None
    amount: Money | None = None
    is_ntd: bool | None = None
    ntd_amount: Money | None = None
    expense_amount: Money | None = None
    created: dt.datetime | None = None
    modified: dt.datetime | None = None


class IndividualContributionInput(_Input):
    contact: ContactInput
    date: dt.date
    purpose: PurposeLike
    amount: Money
    note: str | None = None
    is_ntd: bool | None = None
    ntd_amount: Money | None = None
    expense_amount: Money | None = None


# --- Partners -----------------------------------------------------------------------------


class PartnerVerification(_Response):
    """Whether this API client is authorized to access an Aplos account."""

    aplos_account_id: str
    authorized: bool
