from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aplos._params import build_params
from aplos._resources._base import AsyncResource, SyncResource, path_id, to_json
from aplos.models import AccountRef, Payable, PayableInput

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Mapping
    from decimal import Decimal

    from aplos._pagination import AsyncPaginator, SyncPaginator

_PATH = "payables"
_KEY = "payable"
_LIST_KEY = "payables"


def _filters(
    *,
    account_number: int | None,
    amount: Decimal | float | None,
    contact_id: int | None,
    contact_name: str | None,
    fund_id: int | None,
    note: str | None,
    reference_number: str | None,
    start_date: dt.date | None,
    end_date: dt.date | None,
) -> dict[str, str]:
    return build_params(
        f_accountnumber=account_number,
        f_amount=amount,
        f_contact=contact_id,
        f_contactname=contact_name,
        f_fund=fund_id,
        f_note=note,
        f_referencenum=reference_number,
        f_rangestart=start_date,
        f_rangeend=end_date,
    )


def _payment(paid_date: dt.date, cash_account: int | AccountRef) -> dict[str, Any]:
    account = (
        cash_account
        if isinstance(cash_account, AccountRef)
        else AccountRef(account_number=cash_account)
    )
    return {"paid_date": paid_date.isoformat(), "cash_account": account.model_dump(mode="json")}


class Payables(SyncResource):
    """Bills the organization owes (accounts payable)."""

    def list(
        self,
        *,
        account_number: int | None = None,
        amount: Decimal | float | None = None,
        contact_id: int | None = None,
        contact_name: str | None = None,
        fund_id: int | None = None,
        note: str | None = None,
        reference_number: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Payable]:
        """Iterate over payables matching every given filter.

        ``amount`` is the payable total (always positive). ``start_date`` and ``end_date``
        are inclusive. Text filters match any part of the field, case-insensitively.
        """
        params = _filters(
            account_number=account_number,
            amount=amount,
            contact_id=contact_id,
            contact_name=contact_name,
            fund_id=fund_id,
            note=note,
            reference_number=reference_number,
            start_date=start_date,
            end_date=end_date,
        )
        return self._list(_PATH, Payable, list_key=_LIST_KEY, params=params, page_size=page_size)

    def get(self, payable_id: int, *, all_tags: bool = False) -> Payable:
        """Fetch one payable, including its lines."""
        params = build_params(allTags=True) if all_tags else None
        return self._retrieve(
            f"{_PATH}/{path_id(payable_id)}", Payable, key=_KEY, list_key=_LIST_KEY, params=params
        )

    def create(self, payable: PayableInput | Mapping[str, Any]) -> Payable:
        return self._write(
            "POST",
            _PATH,
            Payable,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PayableInput, payable),
        )

    def update(self, payable_id: int, payable: PayableInput | Mapping[str, Any]) -> Payable:
        """Replace a payable, including all of its lines."""
        return self._write(
            "PUT",
            f"{_PATH}/{path_id(payable_id)}",
            Payable,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PayableInput, payable),
        )

    def delete(self, payable_id: int) -> None:
        self._delete(f"{_PATH}/{path_id(payable_id)}")

    def pay(
        self, payable_id: int, *, paid_date: dt.date, cash_account: int | AccountRef
    ) -> Payable:
        """Record payment of a payable from ``cash_account`` (an account number or ref)."""
        return self._write(
            "PUT",
            f"{_PATH}/{path_id(payable_id)}/pay",
            Payable,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=_payment(paid_date, cash_account),
            # Records a payment; a retry after a lost response could record it twice.
            idempotent=False,
        )


class AsyncPayables(AsyncResource):
    """Bills the organization owes (accounts payable)."""

    def list(
        self,
        *,
        account_number: int | None = None,
        amount: Decimal | float | None = None,
        contact_id: int | None = None,
        contact_name: str | None = None,
        fund_id: int | None = None,
        note: str | None = None,
        reference_number: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Payable]:
        """Iterate over payables matching every given filter.

        ``amount`` is the payable total (always positive). ``start_date`` and ``end_date``
        are inclusive. Text filters match any part of the field, case-insensitively.
        """
        params = _filters(
            account_number=account_number,
            amount=amount,
            contact_id=contact_id,
            contact_name=contact_name,
            fund_id=fund_id,
            note=note,
            reference_number=reference_number,
            start_date=start_date,
            end_date=end_date,
        )
        return self._list(_PATH, Payable, list_key=_LIST_KEY, params=params, page_size=page_size)

    async def get(self, payable_id: int, *, all_tags: bool = False) -> Payable:
        """Fetch one payable, including its lines."""
        params = build_params(allTags=True) if all_tags else None
        return await self._retrieve(
            f"{_PATH}/{path_id(payable_id)}", Payable, key=_KEY, list_key=_LIST_KEY, params=params
        )

    async def create(self, payable: PayableInput | Mapping[str, Any]) -> Payable:
        return await self._write(
            "POST",
            _PATH,
            Payable,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PayableInput, payable),
        )

    async def update(self, payable_id: int, payable: PayableInput | Mapping[str, Any]) -> Payable:
        """Replace a payable, including all of its lines."""
        return await self._write(
            "PUT",
            f"{_PATH}/{path_id(payable_id)}",
            Payable,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PayableInput, payable),
        )

    async def delete(self, payable_id: int) -> None:
        await self._delete(f"{_PATH}/{path_id(payable_id)}")

    async def pay(
        self, payable_id: int, *, paid_date: dt.date, cash_account: int | AccountRef
    ) -> Payable:
        """Record payment of a payable from ``cash_account`` (an account number or ref)."""
        return await self._write(
            "PUT",
            f"{_PATH}/{path_id(payable_id)}/pay",
            Payable,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=_payment(paid_date, cash_account),
            # Records a payment; a retry after a lost response could record it twice.
            idempotent=False,
        )
