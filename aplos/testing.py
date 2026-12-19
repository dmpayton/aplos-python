"""An in-memory fake of the Aplos API, for testing code that uses this library.

:class:`FakeAplos` serves Aplos's wire format (auth handshake, response envelopes, pagination,
error bodies) through an ``httpx`` mock transport. The real :class:`aplos.Aplos` and
:class:`aplos.AsyncAplos` clients run unchanged against it, so your tests exercise the same
code paths as production, with no hand-written HTTP mocks::

    from aplos import models
    from aplos.testing import FakeAplos

    fake = FakeAplos()
    fake.add(models.Fund(id=1, name="General Fund"))
    fake.add(models.Account(account_number=1000, name="Checking", category="asset"))

    client = fake.client()  # or fake.async_client()
    assert [f.name for f in client.funds.list()] == ["General Fund"]

    tx = client.transactions.create({...})
    assert fake.get(models.Transaction, tx.id).memo == "..."

What is and isn't faithful
--------------------------
* Every endpoint the client exposes works: list (with ``page_num``/``page_size``), get, and, for
  the resources that allow it, create, update, delete, and ``pay``/``receive``. Writes validate
  the body with the real input models and return the record the way the API does: references
  become summaries (a ``FundRef`` becomes a ``FundSummary`` carrying the stored fund's name).
* ``lines`` (transactions, payables, receivables) and a contact's ``emails``/``phones``/
  ``addresses`` are only returned by ``get`` and writes, as in the real API.
* Missing records behave as verified against the live API: accounts, funds, and purposes give
  an empty 200 (the client raises ``NotFoundError``); contacts and transactions give a 500 with
  code 5000. For the other resources the docs say nothing, so the fake answers 404.
  Updating or deleting a missing record is always a 404 (or the 500 above): a guess.
* Accounts, contacts, funds, tags, and tax tags are read-only (405, code 3001), as documented.
* Filters listed in :data:`SUPPORTED_FILTERS` are implemented. The client can also send
  ``reconciled``, ``tag_name`` and ``tax_tag_name`` filters on transactions; those aren't
  modelled and, like any unknown filter or query parameter, fail loudly with a 400 saying
  "aplos.testing does not support filter ..." rather than being ignored and making a test
  pass wrongly.
* References are checked by default: an account number, fund, purpose, or contact ID the fake
  doesn't hold is a 422 (code 4001) naming the missing record, in Aplos's validation shape:
  ``{"errors": {"<field>": [{"field", "code", "message"}]}}`` with no ``exception``, which the
  client exposes as ``exc.errors``. Verified against Aplos: that shape, and the
  ``account-<line index>`` field name for an unknown account on a transaction line. Guessed:
  every other field name (``fund-<n>``, ``purpose-<n>``, ``contact``, ``liability_account``,
  ``deposit_account``, ``cash_account``, ...) and the message. Pass ``strict_refs=False`` to
  accept unknown references and return summaries without a name. Aplos's own checks are only
  partly known, so this is a convenience that catches typos, not a faithful rule.
* Paying an already paid payable, or receiving an already received receivable, is a 405 with code
  3001, as in Aplos. So is deleting a paid payable or a received receivable. Real Aplos allows
  that delete once the payment transaction is deleted, but the fake never creates that
  transaction, so it always refuses.
* Every create, update, ``pay`` and ``receive`` response carries ``"message": "posted: <id>"``.
* Not modelled:

  - ``pay``/``receive`` don't create the accounting transaction Aplos would, and creating a
    contribution doesn't create its deposit transaction. Deleting a contribution in real Aplos
    also deletes that deposit transaction; the fake has nothing to delete.
  - The ``aplos-account-id`` header is ignored, there's no rate limiting, and a created record's
    ``modified`` time is the current time.
  - Disabled accounts, account-type checks (error 4007), closed periods (4008), and payables or
    receivables with negative totals.
  - A zero-amount payable or receivable counts as unpaid even after ``pay``/``receive``, so it
    can be paid again and deleted. Aplos's behavior there is unknown.
  - DELETE responses carry no ``message``, but that isn't verified against Aplos; they may
    carry one.
* A guess, not documented Aplos behavior: a write whose contact has no ID reuses an existing
  contact with the same name, and otherwise creates one.
* Defaults you may trip over: ``page_size`` defaults to 50; ``GET`` accepts ``allTags`` but
  there are no tags on lines to return.

The private key is generated once per process (2048-bit generation takes a moment) and shared
by every :class:`FakeAplos`. It protects nothing real, so don't use it for anything else.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import functools
import itertools
import json
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Final, Literal, TypeVar
from urllib.parse import unquote

import httpx
import pydantic
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from aplos._base_client import DEFAULT_BASE_URL
from aplos._client import Aplos, AsyncAplos
from aplos._exceptions import ErrorCode
from aplos.models import (
    UNBALANCED_MESSAGE,
    Account,
    AccountRef,
    AccountSummary,
    Contact,
    ContactInput,
    ContactSummary,
    Contribution,
    ContributionInput,
    ContributionLine,
    Fund,
    FundSummary,
    IndividualContribution,
    IndividualContributionInput,
    Line,
    LineInput,
    PartnerVerification,
    Payable,
    PayableInput,
    Purpose,
    PurposeInput,
    PurposeSummary,
    Receivable,
    ReceivableInput,
    TagCategory,
    TaxTagCategory,
    Transaction,
    TransactionInput,
    to_account_ref,
    to_fund_ref,
    to_purpose_ref,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping

    from pydantic import BaseModel

__all__ = ["SUPPORTED_FILTERS", "FakeAplos"]

ModelT = TypeVar("ModelT", bound="BaseModel")

_API_PREFIX: Final = httpx.URL(DEFAULT_BASE_URL).path  # "/hermes/api/v1/"
_VERSION: Final = "v2_0_0"
_DEFAULT_PAGE_SIZE: Final = 50
_TOKEN_LIFETIME: Final = dt.timedelta(minutes=30)


@functools.cache
def _shared_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _ApiError(Exception):
    def __init__(
        self,
        status: int,
        message: str,
        code: int | None = None,
        data: dict[str, Any] | None = None,
        errors: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.data = data
        self.errors = errors


def _envelope(
    data: Mapping[str, Any] | None = None,
    *,
    meta: Mapping[str, Any] | None = None,
    links: Mapping[str, Any] | None = None,
    message: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"version": _VERSION, "status": 200}
    if message is not None:
        body["message"] = message
    if meta is not None:
        body["meta"] = dict(meta)
    if links is not None:
        body["links"] = dict(links)
    body["data"] = dict(data or {})
    return body


def _error_body(error: _ApiError) -> dict[str, Any]:
    if error.errors is not None:  # a validation error has ``errors`` and no ``exception``
        return {"version": _VERSION, "status": error.status, "errors": error.errors}
    exception: dict[str, Any] = {"message": error.message}
    if error.code is not None:
        exception["code"] = error.code
    body: dict[str, Any] = {"version": _VERSION, "status": error.status}
    if error.data is not None:
        body["data"] = error.data
    body["exception"] = exception
    return body


# --- Filters ------------------------------------------------------------------------------
# A filter is ``(record, raw_value) -> matches``. Values arrive as the strings the client sends.


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)


def _text(get: Callable[[Any], Iterable[str | None]]) -> Callable[[Any, str], bool]:
    """Case-insensitive substring match against any of the strings ``get`` returns."""
    return lambda item, value: any(value.lower() in s.lower() for s in get(item) if s)


def _equals(get: Callable[[Any], Iterable[object]]) -> Callable[[Any, str], bool]:
    return lambda item, value: value in {str(v) for v in get(item) if v is not None}


def _amount(get: Callable[[Any], Decimal | None]) -> Callable[[Any, str], bool]:
    return lambda item, value: get(item) == Decimal(value)


def _yes_no(get: Callable[[Any], bool | None]) -> Callable[[Any, str], bool]:
    def check(item: Any, value: str) -> bool:
        if value not in {"y", "n"}:
            msg = f"expected y or n, got {value!r}"
            raise ValueError(msg)
        return bool(get(item)) == (value == "y")

    return check


def _on_or_after(get: Callable[[Any], dt.date | None]) -> Callable[[Any, str], bool]:
    def check(item: Any, value: str) -> bool:
        actual = get(item)
        return actual is not None and actual >= dt.date.fromisoformat(value)

    return check


def _on_or_before(get: Callable[[Any], dt.date | None]) -> Callable[[Any, str], bool]:
    def check(item: Any, value: str) -> bool:
        actual = get(item)
        return actual is not None and actual <= dt.date.fromisoformat(value)

    return check


def _updated_since(get: Callable[[Any], dt.datetime | None]) -> Callable[[Any, str], bool]:
    def check(item: Any, value: str) -> bool:
        actual = get(item)
        return actual is not None and _aware(actual) >= _aware(dt.datetime.fromisoformat(value))

    return check


def _names(contact: Any) -> list[str | None]:
    parts = [getattr(contact, f, None) for f in ("firstname", "lastname", "companyname", "name")]
    full = " ".join(p for p in (parts[0], parts[1]) if p)
    return [*parts, full or None]


def _contacts(item: Any) -> list[Any]:
    """The contacts a record is linked to (contributions link one per line)."""
    lines = getattr(item, "lines", None) if isinstance(item, Contribution) else None
    if lines is not None:
        return [line.contact for line in lines if line.contact is not None]
    return [item.contact] if getattr(item, "contact", None) is not None else []


def _line_accounts(item: Any) -> list[int]:
    return [line.account.account_number for line in item.lines or () if line.account is not None]


def _line_funds(item: Any) -> list[int]:
    return [line.fund.id for line in item.lines or () if line.fund is not None]


_CONTACT_FILTERS: Final[dict[str, Callable[[Any, str], bool]]] = {
    "f_contact": _equals(lambda i: [c.id for c in _contacts(i)]),
    "f_contactname": _text(lambda i: [n for c in _contacts(i) for n in _names(c)]),
}
_LINE_FILTERS: Final[dict[str, Callable[[Any, str], bool]]] = {
    **_CONTACT_FILTERS,
    "f_accountnumber": _equals(_line_accounts),
    "f_amount": _amount(lambda i: i.amount),
    "f_fund": _equals(_line_funds),
    "f_note": _text(lambda i: [i.note]),
}


def _bill_filters(
    date_field: str, *extra: tuple[str, Callable[[Any, str], bool]]
) -> dict[str, Callable[[Any, str], bool]]:
    return {
        **_LINE_FILTERS,
        "f_rangestart": _on_or_after(lambda i: getattr(i, date_field)),
        "f_rangeend": _on_or_before(lambda i: getattr(i, date_field)),
        **dict(extra),
    }


def _dated_filters() -> dict[str, Callable[[Any, str], bool]]:
    return {
        **_CONTACT_FILTERS,
        "f_rangestart": _on_or_after(lambda i: i.date),
        "f_rangeend": _on_or_before(lambda i: i.date),
        "f_lastupdated": _updated_since(lambda i: i.modified or i.created),
    }


def _prune_tags(category: TagCategory, needle: str) -> TagCategory | None:
    groups = []
    for group in category.tag_groups:
        tags = [t for t in group.tags if needle.lower() in (t.name or "").lower()]
        if tags:
            groups.append(group.model_copy(update={"tags": tags}))
    return category.model_copy(update={"tag_groups": groups}) if groups else None


def _prune_tax_tags(category: TaxTagCategory, needle: str) -> TaxTagCategory | None:
    tags = [t for t in category.tax_tags if needle.lower() in (t.name or "").lower()]
    return category.model_copy(update={"tax_tags": tags}) if tags else None


def _find_tag(categories: Mapping[int, Any], tag_id: int) -> TagCategory | None:
    """A tag within its category and group, as ``GET tags/{id}`` returns it."""
    for category in categories.values():
        for group in category.tag_groups:
            for tag in group.tags:
                if tag.id == tag_id:
                    only_group = group.model_copy(update={"tags": [tag]})
                    return category.model_copy(update={"tag_groups": [only_group]})  # type: ignore[no-any-return]
    return None


# --- Builders: turn a request model into the record the API returns ------------------------


def _total(amounts: Iterable[Decimal]) -> Decimal:
    return sum(amounts, Decimal(0))


def _split_name(contact: ContactInput) -> tuple[str | None, str | None, str | None]:
    """(first, last, company) for a contact to create. A bare ``name`` is split for people."""
    if not contact.name:
        return contact.firstname, contact.lastname, contact.companyname
    if contact.type == "individual":
        first, _, last = contact.name.partition(" ")
        return first, last or None, None
    return None, None, contact.name


def _summary(contact: Contact) -> ContactSummary:
    first_last = " ".join(p for p in (contact.firstname, contact.lastname) if p)
    return ContactSummary(
        id=contact.id,
        firstname=contact.firstname,
        lastname=contact.lastname,
        companyname=contact.companyname,
        name=contact.companyname or first_last or None,
        type=contact.type,
        email=contact.email,
    )


@dataclass(frozen=True, slots=True)
class _Spec:
    """Everything the fake needs to know about one resource."""

    name: str  # URL path segment
    model: type[BaseModel]
    list_key: str
    key: str
    id_field: str = "id"
    missing: Literal["empty", "server_error", "not_found"] = "not_found"
    filters: Mapping[str, Callable[[Any, str], bool]] = field(default_factory=dict)
    pruners: Mapping[str, Callable[[Any, str], Any]] = field(default_factory=dict)
    #: Fields that only appear in ``get`` and write responses, not in lists.
    detail_only: tuple[str, ...] = ()
    can_get: bool = True
    input_model: type[BaseModel] | None = None
    build: Callable[[FakeAplos, Any, int, Any], BaseModel] | None = None
    actions: tuple[str, ...] = ()
    lookup: Callable[[Mapping[int, Any], int], Any] | None = None


def _build_transaction(
    fake: FakeAplos, inp: TransactionInput, record_id: int, existing: Transaction | None
) -> Transaction:
    lines = fake._lines(inp.lines)
    now = fake._now()
    return Transaction(
        id=record_id,
        date=inp.date,
        amount=_total(line.amount for line in lines if line.amount > 0),
        memo=inp.memo,
        note=inp.note,
        contact=fake._contact(inp.contact, "contact"),
        created=existing.created if existing else now,
        modified=now,
        in_closed_period=False,
        lines=lines,
    )


def _build_payable(
    fake: FakeAplos, inp: PayableInput, record_id: int, existing: Payable | None
) -> Payable:
    lines = fake._lines(inp.lines)
    now = fake._now()
    return Payable(
        id=record_id,
        bill_date=inp.bill_date,
        due_date=inp.due_date,
        reference_num=inp.reference_num,
        note=inp.note,
        contact=fake._contact(inp.contact, "contact"),
        created=existing.created if existing else now,
        modified=now,
        amount=_total(line.amount for line in lines),
        paid=existing.paid if existing else Decimal(0),
        liability_account=fake._account_summary(
            to_account_ref(inp.liability_account), "liability_account"
        ),
        lines=lines,
    )


def _build_receivable(
    fake: FakeAplos, inp: ReceivableInput, record_id: int, existing: Receivable | None
) -> Receivable:
    lines = fake._lines(inp.lines)
    now = fake._now()
    return Receivable(
        id=record_id,
        bill_date=inp.bill_date,
        due_date=inp.due_date,
        reference_num=inp.reference_num,
        note=inp.note,
        contact=fake._contact(inp.contact, "contact"),
        created=existing.created if existing else now,
        modified=now,
        amount=_total(line.amount for line in lines),
        received=existing.received if existing else Decimal(0),
        asset_account=fake._account_summary(to_account_ref(inp.asset_account), "asset_account"),
        lines=lines,
    )


def _build_contribution(
    fake: FakeAplos, inp: ContributionInput, record_id: int, existing: Contribution | None
) -> Contribution:
    lines = [
        ContributionLine(
            id=fake._next_line_id(),
            contribution_id=record_id,
            contact=fake._contact(line.contact, f"contact-{index}"),
            purpose=fake._purpose_summary(to_purpose_ref(line.purpose).id, f"purpose-{index}"),
            note=line.note,
            amount=line.amount,
            is_ntd=line.is_ntd,
            ntd_amount=line.ntd_amount,
            expense_amount=line.expense_amount,
        )
        for index, line in enumerate(inp.lines)
    ]
    now = fake._now()
    return Contribution(
        id=record_id,
        name=inp.name,
        description=inp.description,
        date=inp.date,
        source_url=inp.source_url,
        lines=lines,
        created=existing.created if existing else now,
        modified=now,
        deposit_account=fake._account_summary(
            to_account_ref(inp.deposit_account), "deposit_account"
        ),
        expense_account=(
            fake._account_summary(to_account_ref(inp.expense_account), "expense_account")
            if inp.expense_account is not None
            else None
        ),
        expense_contact=fake._contact(inp.expense_contact, "expense_contact"),
        amount=_total(line.amount for line in inp.lines),
        expense_amount=_total(line.expense_amount or Decimal(0) for line in inp.lines),
        ntd_amount=_total(line.ntd_amount or Decimal(0) for line in inp.lines),
    )


def _build_individual_contribution(
    fake: FakeAplos,
    inp: IndividualContributionInput,
    record_id: int,
    existing: IndividualContribution | None,
) -> IndividualContribution:
    now = fake._now()
    return IndividualContribution(
        id=record_id,
        contact=fake._contact(inp.contact, "contact"),
        date=inp.date,
        purpose=fake._purpose_summary(to_purpose_ref(inp.purpose).id, "purpose"),
        note=inp.note,
        amount=inp.amount,
        is_ntd=inp.is_ntd,
        ntd_amount=inp.ntd_amount,
        expense_amount=inp.expense_amount,
        created=existing.created if existing else now,
        modified=now,
    )


def _build_purpose(
    fake: FakeAplos, inp: PurposeInput, record_id: int, existing: Purpose | None
) -> Purpose:
    fund = fake._fund_summary(to_fund_ref(inp.fund).id, "fund")
    now = fake._now()
    return Purpose(
        id=record_id,
        name=inp.name,
        description=inp.description,
        is_enabled=True if inp.is_enabled is None else inp.is_enabled,
        seq=existing.seq if existing else record_id,
        created=existing.created if existing else now,
        modified=now,
        income_account=fake._account_summary(to_account_ref(inp.income_account), "income_account"),
        fund=fund,
    )


class _Payment(pydantic.BaseModel):
    """The body of ``pay`` and ``receive``; ``date_field`` differs between the two."""

    model_config = pydantic.ConfigDict(extra="forbid")
    cash_account: AccountRef


class _PaymentDate(_Payment):
    paid_date: dt.date


class _ReceiptDate(_Payment):
    received_date: dt.date


_ACTIONS: Final[dict[tuple[str, str], tuple[type[_Payment], str]]] = {
    ("payables", "pay"): (_PaymentDate, "paid"),
    ("receivables", "receive"): (_ReceiptDate, "received"),
}

_SPECS: Final[tuple[_Spec, ...]] = (
    _Spec(
        "accounts",
        Account,
        "accounts",
        "account",
        id_field="account_number",
        missing="empty",
        filters={
            "f_type": _equals(lambda a: [a.category]),
            "f_enabled": _yes_no(lambda a: a.is_enabled),
            "f_name": _text(lambda a: [a.name]),
        },
    ),
    _Spec(
        "contacts",
        Contact,
        "contacts",
        "contact",
        missing="server_error",
        filters={
            "f_email": _text(lambda c: [c.email, *(e.address for e in c.emails or ())]),
            "f_name": _text(_names),
            "f_type": _equals(lambda c: [c.type]),
            "f_lastupdated": _updated_since(lambda c: c.modified or c.created),
        },
        detail_only=("emails", "phones", "addresses"),
    ),
    _Spec(
        "funds",
        Fund,
        "funds",
        "fund",
        missing="empty",
        filters={
            "f_accountnumber": _equals(lambda f: [f.balance_account_number]),
            "f_name": _text(lambda f: [f.name]),
        },
    ),
    _Spec(
        "tags",
        TagCategory,
        "tagcategories",
        "tagcategory",
        pruners={"f_tagname": _prune_tags},
        lookup=_find_tag,
    ),
    _Spec(
        "taxtags",
        TaxTagCategory,
        "tagcategories",
        "tagcategory",
        pruners={"f_taxtagname": _prune_tax_tags},
        can_get=False,
    ),
    _Spec(
        "purposes",
        Purpose,
        "purposes",
        "purpose",
        missing="empty",
        filters={
            "f_enabled": _yes_no(lambda p: p.is_enabled),
            "f_name": _text(lambda p: [p.name]),
        },
        input_model=PurposeInput,
        build=_build_purpose,
    ),
    _Spec(
        "transactions",
        Transaction,
        "transactions",
        "transaction",
        missing="server_error",
        filters=_bill_filters(
            "date",
            ("f_memo", _text(lambda t: [t.memo])),
            ("f_lastupdated", _updated_since(lambda t: t.modified or t.created)),
        ),
        detail_only=("lines",),
        input_model=TransactionInput,
        build=_build_transaction,
    ),
    _Spec(
        "payables",
        Payable,
        "payables",
        "payable",
        filters=_bill_filters(
            "bill_date", ("f_referencenum", _equals(lambda p: [p.reference_num]))
        ),
        detail_only=("lines",),
        input_model=PayableInput,
        build=_build_payable,
        actions=("pay",),
    ),
    _Spec(
        "receivables",
        Receivable,
        "receivables",
        "receivable",
        filters=_bill_filters(
            "bill_date", ("f_referencenum", _equals(lambda r: [r.reference_num]))
        ),
        detail_only=("lines",),
        input_model=ReceivableInput,
        build=_build_receivable,
        actions=("receive",),
    ),
    _Spec(
        "contributions",
        Contribution,
        "contributions",
        "contribution",
        filters=_dated_filters(),
        # The list response has only id, name, date, created, and modified.
        detail_only=(
            "description",
            "source_url",
            "lines",
            "deposit_transaction_id",
            "deposit_account",
            "expense_account",
            "expense_contact",
            "amount",
            "expense_amount",
            "ntd_amount",
        ),
        input_model=ContributionInput,
        build=_build_contribution,
    ),
    _Spec(
        "individual_contributions",
        IndividualContribution,
        "contributions",
        "contribution",
        filters=_dated_filters(),
        input_model=IndividualContributionInput,
        build=_build_individual_contribution,
    ),
)

#: The ``f_...`` filters each endpoint supports, by URL path. Anything else is rejected.
SUPPORTED_FILTERS: Final[dict[str, frozenset[str]]] = {
    spec.name: frozenset({*spec.filters, *spec.pruners}) for spec in _SPECS
}


class FakeAplos:
    """An in-memory Aplos API. See the module docstring for what it does and doesn't model.

    Args:
        client_id: The client ID the fake's auth endpoint answers to.
        strict_refs: When true (the default), a write that refers to an account, fund, purpose,
            or contact ID the fake doesn't hold is rejected with a 422. When false, such
            references are accepted and come back as summaries without a name.

    Attributes:
        requests: Every :class:`httpx.Request` received, in order, *including* the auth calls
            (use :attr:`api_requests` to leave those out). Clear it with ``requests.clear()``.
        authorized_accounts: Account IDs that ``partners.verify`` reports as authorized.
        transport: The ``httpx.MockTransport``; pass it to your own ``httpx`` client if you
            build clients yourself.
    """

    def __init__(self, *, client_id: str = "fake-client-id", strict_refs: bool = True) -> None:
        self.client_id = client_id
        self.strict_refs = strict_refs
        self.requests: list[httpx.Request] = []
        self.authorized_accounts: set[str] = set()
        self.transport = httpx.MockTransport(self._handle)
        self._stores: dict[str, dict[int, Any]] = {spec.name: {} for spec in _SPECS}
        self._specs = {spec.name: spec for spec in _SPECS}
        self._by_model = {spec.model: spec for spec in _SPECS}
        self._high_water: defaultdict[str, int] = defaultdict(int)
        self._line_ids = itertools.count(1)
        self._token_counter = itertools.count(1)
        self._valid_tokens: set[str] = set()
        self._expired_tokens: set[str] = set()

    # --- Public API -----------------------------------------------------------------------

    @property
    def private_key(self) -> rsa.RSAPrivateKey:
        """The RSA key the fake's tokens are encrypted for (shared by all instances)."""
        return _shared_key()

    @property
    def api_requests(self) -> list[httpx.Request]:
        """:attr:`requests` without the auth calls."""
        return [r for r in self.requests if self._route(r)[0:1] != ["auth"]]

    def client(self, **kwargs: Any) -> Aplos:
        """A real :class:`aplos.Aplos` wired to this fake. Extra keyword arguments go to it.

        ``max_retries`` defaults to 0 so failures show up immediately.
        """
        client = Aplos(
            **self._client_kwargs(kwargs, lambda: httpx.Client(transport=self.transport))
        )
        client._owns_http = "http_client" not in kwargs
        return client

    def async_client(self, **kwargs: Any) -> AsyncAplos:
        """A real :class:`aplos.AsyncAplos` wired to this fake. Takes the same arguments."""
        client = AsyncAplos(
            **self._client_kwargs(kwargs, lambda: httpx.AsyncClient(transport=self.transport))
        )
        client._owns_http = "http_client" not in kwargs
        return client

    def add(self, model: ModelT) -> ModelT:
        """Seed a record (``Fund``, ``Account``, ``Transaction``, ...) and return it.

        Raises:
            TypeError: for models the API doesn't serve (e.g. input models).
            ValueError: if a record with that ID is already stored.
        """
        spec = self._by_model.get(type(model))
        if spec is None:
            msg = f"aplos.testing can't store {type(model).__name__} records."
            raise TypeError(msg)
        record_id = getattr(model, spec.id_field)
        if record_id in self._stores[spec.name]:
            msg = f"A {type(model).__name__} with {spec.id_field}={record_id} already exists."
            raise ValueError(msg)
        self._stores[spec.name][record_id] = model.model_copy(deep=True)
        return model

    def get(self, model: type[ModelT], record_id: int) -> ModelT:
        """Read a stored record back, e.g. to assert on what the code under test wrote.

        Raises:
            KeyError: if there is no such record.
        """
        stored = self._stores[self._spec_for(model).name][record_id]
        return stored.model_copy(deep=True)  # type: ignore[no-any-return]

    def all(self, model: type[ModelT]) -> list[ModelT]:
        """Every stored record of a type, in insertion order."""
        stores = self._stores[self._spec_for(model).name]
        return [record.model_copy(deep=True) for record in stores.values()]

    def expire_token(self) -> None:
        """Make every token issued so far answer 401 "expired", to test token refresh."""
        self._expired_tokens |= self._valid_tokens
        self._valid_tokens.clear()

    # --- Helpers for builders -------------------------------------------------------------

    def _spec_for(self, model: type[BaseModel]) -> _Spec:
        try:
            return self._by_model[model]
        except KeyError:
            msg = f"aplos.testing doesn't store {model.__name__} records."
            raise TypeError(msg) from None

    def _client_kwargs(
        self, kwargs: dict[str, Any], make_http: Callable[[], Any]
    ) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "client_id": self.client_id,
            "private_key": self.private_key,
            "base_url": DEFAULT_BASE_URL,
            "max_retries": 0,
        }
        if "http_client" not in kwargs:
            defaults["http_client"] = make_http()
        return {**defaults, **kwargs}

    @staticmethod
    def _now() -> dt.datetime:
        return dt.datetime.now(dt.UTC)

    def _next_line_id(self) -> int:
        return next(self._line_ids)

    def _next_id(self, name: str) -> int:
        highest = max(self._high_water[name], *self._stores[name], 0)
        self._high_water[name] = highest + 1
        return highest + 1

    def _unknown(self, field: str, what: str) -> _ApiError:
        """A 422 in Aplos's validation shape, keyed by the request field that failed."""
        message = f"aplos.testing: no {what} (seed it with fake.add(...))"
        entry = {"field": field, "code": ErrorCode.REQUIRED_DATA, "message": message}
        return _ApiError(422, message, errors={field: [entry]})

    def _account_summary(self, ref: AccountRef, field: str) -> AccountSummary:
        account = self._stores["accounts"].get(ref.account_number)
        if account is None and self.strict_refs:
            raise self._unknown(field, f"account with number {ref.account_number}")
        return AccountSummary(
            account_number=ref.account_number, name=account.name if account else None
        )

    def _fund_summary(self, fund_id: int, field: str) -> FundSummary:
        fund = self._stores["funds"].get(fund_id)
        if fund is None and self.strict_refs:
            raise self._unknown(field, f"fund with id {fund_id}")
        return FundSummary(id=fund_id, name=fund.name if fund else None)

    def _purpose_summary(self, purpose_id: int, field: str) -> PurposeSummary:
        purpose = self._stores["purposes"].get(purpose_id)
        if purpose is None and self.strict_refs:
            raise self._unknown(field, f"purpose with id {purpose_id}")
        return PurposeSummary(id=purpose_id, name=purpose.name if purpose else None)

    def _lines(self, inputs: list[LineInput]) -> list[Line]:
        lines = []
        for index, line in enumerate(inputs):
            lines.append(
                Line(
                    id=self._next_line_id(),
                    amount=line.amount,
                    account=self._account_summary(to_account_ref(line.account), f"account-{index}"),
                    fund=self._fund_summary(to_fund_ref(line.fund).id, f"fund-{index}"),
                    note=line.note,
                )
            )
        return lines

    def _contact(self, contact: ContactInput | None, field: str) -> ContactSummary | None:
        """Resolve a request's contact: by ID, else by name, else create it, as Aplos does."""
        if contact is None:
            return None
        store = self._stores["contacts"]
        if contact.id is not None:
            found = store.get(contact.id)
            if found is None:
                if self.strict_refs:
                    raise self._unknown(field, f"contact with id {contact.id}")
                return ContactSummary(id=contact.id)
            return _summary(found)
        first, last, company = _split_name(contact)
        wanted = (company or f"{first or ''} {last or ''}".strip()).lower()
        for found in store.values():
            if _summary(found).name and (_summary(found).name or "").lower() == wanted:
                return _summary(found)
        now = self._now()
        created = Contact(
            id=self._next_id("contacts"),
            firstname=first,
            lastname=last,
            companyname=company,
            type=contact.type or ("company" if company else "individual"),
            email=contact.email,
            created=now,
            modified=now,
        )
        store[created.id] = created
        return _summary(created)

    # --- Request handling -----------------------------------------------------------------

    def _route(self, request: httpx.Request) -> list[str]:
        """The path segments after the API prefix; empty if the request isn't under it."""
        path = request.url.path
        if not path.startswith(_API_PREFIX):
            return []
        return [unquote(part) for part in path.removeprefix(_API_PREFIX).split("/") if part]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        try:
            body = self._dispatch(request)
            return httpx.Response(200, json=body)
        except _ApiError as error:
            return httpx.Response(error.status, json=_error_body(error))

    def _no_route(self, request: httpx.Request) -> _ApiError:
        return _ApiError(404, f"aplos.testing has no route for {request.method} {request.url.path}")

    def _dispatch(self, request: httpx.Request) -> dict[str, Any]:
        segments = self._route(request)
        if segments[:1] == ["auth"]:
            return self._auth(request, segments)
        self._check_token(request)
        method = request.method
        if segments == ["partners", "verify"] and method == "GET":
            return self._verify_partner(request)
        spec = self._specs.get(segments[0]) if segments else None
        if spec is None:
            raise self._no_route(request)
        rest = segments[1:]
        if not rest:
            if method == "GET":
                return self._list(spec, request)
            if method == "POST":
                return self._create(spec, request)
            raise self._not_available(spec, request, known=method in {"PUT", "DELETE"})
        digits = rest[0].removeprefix("-")
        if not (digits.isascii() and digits.isdigit()) or len(rest) > 2:
            raise self._no_route(request)
        record_id = int(rest[0])
        if len(rest) == 2:
            if method == "PUT" and rest[1] in spec.actions:
                return self._action(spec, record_id, rest[1], request)
            raise self._no_route(request)
        if method == "GET" and spec.can_get:
            return self._get(spec, record_id)
        if method == "PUT":
            return self._update(spec, record_id, request)
        if method == "DELETE":
            return self._delete(spec, record_id)
        raise self._not_available(spec, request, known=method == "GET")

    def _not_available(self, spec: _Spec, request: httpx.Request, *, known: bool) -> _ApiError:
        if known or request.method in {"POST", "PUT", "DELETE"}:
            return _ApiError(
                405, f"{request.method} {spec.name} is not available.", ErrorCode.NOT_AVAILABLE
            )
        return self._no_route(request)  # pragma: no cover - HEAD/PATCH/etc.

    # --- Auth -----------------------------------------------------------------------------

    def _auth(self, request: httpx.Request, segments: list[str]) -> dict[str, Any]:
        if request.method != "GET" or len(segments) != 2:
            raise self._no_route(request)
        if segments[1] != self.client_id:
            raise _ApiError(401, "Client is invalid.", ErrorCode.CLIENT_INVALID)
        token = f"fake-token-{next(self._token_counter)}"
        self._valid_tokens.add(token)
        encrypted = self.private_key.public_key().encrypt(token.encode(), padding.PKCS1v15())
        expires = (self._now() + _TOKEN_LIFETIME).strftime("%Y-%m-%dT%H:%M:%S.000%z")
        return {
            "version": _VERSION,
            "status": 200,
            "data": {"expires": expires, "token": base64.b64encode(encrypted).decode()},
        }

    def _check_token(self, request: httpx.Request) -> None:
        header = request.headers.get("authorization")
        if not header or not header.startswith("Bearer: "):
            raise _ApiError(401, "Missing access token.", ErrorCode.MISSING_TOKEN)
        token = header.removeprefix("Bearer: ")
        if token in self._expired_tokens:
            raise _ApiError(401, "Access token has expired.", ErrorCode.EXPIRED_TOKEN)
        if token not in self._valid_tokens:
            raise _ApiError(401, "Access token is invalid.", ErrorCode.REVOKED_TOKEN)

    def _verify_partner(self, request: httpx.Request) -> dict[str, Any]:
        account_id = request.url.params.get("api-client-id")
        if account_id is None:
            raise _ApiError(422, "api-client-id is required.", ErrorCode.MISSING_INPUT)
        authorized = account_id in self.authorized_accounts
        result = PartnerVerification(aplos_account_id=account_id, authorized=authorized)
        data = {"partner_verification": result.model_dump(mode="json")}
        if authorized:
            return _envelope(data)
        # An unauthorized verification is an error response that still carries the result.
        raise _ApiError(
            422,
            "Client is not authorized to access the given account.",
            ErrorCode.CLIENT_UNAUTHORIZED,
            data,
        )

    # --- Resource operations --------------------------------------------------------------

    def _dump(self, spec: _Spec, record: BaseModel, *, detail: bool) -> dict[str, Any]:
        exclude = set() if detail else set(spec.detail_only)
        return record.model_dump(mode="json", exclude_none=True, exclude=exclude)

    def _missing(self, spec: _Spec, record_id: int, *, write: bool = False) -> dict[str, Any]:
        if spec.missing == "empty" and not write:
            return _envelope(meta={"resource_count": 0})
        if spec.missing == "server_error":
            raise _ApiError(500, "Internal server error.", ErrorCode.SERVICE_ERROR)
        raise _ApiError(404, f"No {spec.key} with id {record_id} (aplos.testing).")

    def _find(self, spec: _Spec, record_id: int) -> Any:
        store = self._stores[spec.name]
        return spec.lookup(store, record_id) if spec.lookup else store.get(record_id)

    def _list(self, spec: _Spec, request: httpx.Request) -> dict[str, Any]:
        params = dict(request.url.params.multi_items())
        page_num = self._positive(params.pop("page_num", "1"), "page_num")
        page_size = self._positive(params.pop("page_size", str(_DEFAULT_PAGE_SIZE)), "page_size")
        items: list[Any] = list(self._stores[spec.name].values())
        for name, value in params.items():
            try:
                if name in spec.filters:
                    items = [i for i in items if spec.filters[name](i, value)]
                elif name in spec.pruners:
                    items = [p for i in items if (p := spec.pruners[name](i, value)) is not None]
                else:
                    kind = "filter" if name.startswith("f_") else "query parameter"
                    raise _ApiError(
                        400,
                        f"aplos.testing does not support {kind} {name} on {spec.name}.",
                        ErrorCode.INVALID_DATA,
                    )
            except (ValueError, InvalidOperation) as exc:
                raise _ApiError(
                    400, f"Invalid value {value!r} for {name}: {exc}", ErrorCode.INVALID_DATA_FORMAT
                ) from exc
        start = (page_num - 1) * page_size
        page = items[start : start + page_size]
        base = f"/api/v1/{spec.name}?page_size={page_size}&page_num="
        links = {"self": f"{base}{page_num}"}
        if start + page_size < len(items):
            links["next"] = f"{base}{page_num + 1}"
        # The real API lists each supported filter with a description of it.
        available = dict.fromkeys(
            sorted({*spec.filters, *spec.pruners}), "Supported by aplos.testing"
        )
        return _envelope(
            {spec.list_key: [self._dump(spec, i, detail=False) for i in page]},
            meta={"resource_count": len(page), "available_filters": available},
            links=links,
        )

    @staticmethod
    def _positive(value: str, name: str) -> int:
        try:
            number = int(value)
        except ValueError:
            number = 0
        if number < 1:
            raise _ApiError(400, f"{name} must be a positive integer.", ErrorCode.INVALID_DATA)
        return number

    def _get(self, spec: _Spec, record_id: int) -> dict[str, Any]:
        record = self._find(spec, record_id)
        if record is None:
            return self._missing(spec, record_id)
        return self._one(spec, record, f"/api/v1/{spec.name}/{record_id}")

    def _one(
        self, spec: _Spec, record: BaseModel, link: str, *, posted: bool = False
    ) -> dict[str, Any]:
        return _envelope(
            {spec.key: self._dump(spec, record, detail=True)},
            meta={"resource_count": 1},
            links={"self": link},
            message=f"posted: {record.id}" if posted else None,  # type: ignore[attr-defined]
        )

    def _body(self, spec: _Spec, request: httpx.Request) -> Any:
        assert spec.input_model is not None  # noqa: S101 - routes only exist for writable specs
        try:
            raw = json.loads(request.content)
        except ValueError:
            raise _ApiError(
                422, "A JSON request body is required.", ErrorCode.MISSING_INPUT
            ) from None
        try:
            return spec.input_model.model_validate(raw)
        except pydantic.ValidationError as exc:
            # The input models only check what the SDK itself knows Aplos requires, which is
            # less than Aplos checks. Use Aplos's own code for the balance rule.
            unbalanced = any(
                error["type"] == "value_error"
                and not error["loc"]
                and UNBALANCED_MESSAGE in error["msg"]
                for error in exc.errors()
            )
            code = ErrorCode.LINES_OUT_OF_BALANCE if unbalanced else ErrorCode.INVALID_DATA
            raise _ApiError(422, str(exc), code) from exc

    def _writable(self, spec: _Spec, request: httpx.Request) -> None:
        if spec.build is None:
            raise self._not_available(spec, request, known=True)

    @contextlib.contextmanager
    def _rollback_on_rejection(self) -> Iterator[None]:
        """Undo side effects of a build (contacts created by name, IDs taken) if it's rejected."""
        contacts = dict(self._stores["contacts"])
        high_water = self._high_water.copy()
        try:
            yield
        except _ApiError:
            self._stores["contacts"].clear()
            self._stores["contacts"].update(contacts)
            self._high_water.clear()
            self._high_water.update(high_water)
            raise

    def _create(self, spec: _Spec, request: httpx.Request) -> dict[str, Any]:
        self._writable(spec, request)
        assert spec.build is not None  # noqa: S101
        inp = self._body(spec, request)
        with self._rollback_on_rejection():
            record_id = self._next_id(spec.name)
            record = spec.build(self, inp, record_id, None)
        self._stores[spec.name][record_id] = record
        return self._one(spec, record, f"/api/v1/{spec.name}/{record_id}", posted=True)

    def _update(self, spec: _Spec, record_id: int, request: httpx.Request) -> dict[str, Any]:
        self._writable(spec, request)
        assert spec.build is not None  # noqa: S101
        existing = self._stores[spec.name].get(record_id)
        if existing is None:
            return self._missing(spec, record_id, write=True)
        inp = self._body(spec, request)
        with self._rollback_on_rejection():
            record = spec.build(self, inp, record_id, existing)
        self._stores[spec.name][record_id] = record
        return self._one(spec, record, f"/api/v1/{spec.name}/{record_id}", posted=True)

    def _delete(self, spec: _Spec, record_id: int) -> dict[str, Any]:
        if spec.build is None:
            raise _ApiError(405, f"DELETE {spec.name} is not available.", ErrorCode.NOT_AVAILABLE)
        if record_id not in self._stores[spec.name]:
            return self._missing(spec, record_id, write=True)
        for (name, _), (_, attribute) in _ACTIONS.items():
            if name == spec.name and getattr(self._stores[name][record_id], attribute):
                # Real Aplos allows this once the payment transaction is deleted; the fake never
                # creates that transaction, so it always refuses.
                raise _ApiError(
                    405, f"DELETE {spec.name} is not available.", ErrorCode.NOT_AVAILABLE
                )
        del self._stores[spec.name][record_id]
        return _envelope()

    def _action(
        self, spec: _Spec, record_id: int, action: str, request: httpx.Request
    ) -> dict[str, Any]:
        record = self._stores[spec.name].get(record_id)
        if record is None:
            return self._missing(spec, record_id, write=True)
        body_model, attribute = _ACTIONS[spec.name, action]
        if getattr(record, attribute):
            raise _ApiError(405, f"{action} {spec.name} is not available.", ErrorCode.NOT_AVAILABLE)
        try:
            body = body_model.model_validate(json.loads(request.content))
        except ValueError as exc:  # includes pydantic.ValidationError and bad JSON
            raise _ApiError(422, str(exc), ErrorCode.INVALID_DATA) from exc
        self._account_summary(
            body.cash_account, "cash_account"
        )  # rejects an unknown account in strict mode
        updated = record.model_copy(update={attribute: record.amount, "modified": self._now()})
        self._stores[spec.name][record_id] = updated
        return self._one(spec, updated, f"/api/v1/{spec.name}/{record_id}", posted=True)
