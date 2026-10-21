from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aplos._params import build_params
from aplos._resources._base import AsyncResource, SyncResource, path_id, to_json
from aplos.models import Transaction, TransactionInput

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Mapping
    from decimal import Decimal

    from aplos._pagination import AsyncPaginator, SyncPaginator

_PATH = "transactions"
_KEY = "transaction"


def _filters(
    *,
    account_number: int | None,
    amount: Decimal | float | None,
    contact_id: int | None,
    contact_name: str | None,
    fund_id: int | None,
    memo: str | None,
    note: str | None,
    start_date: dt.date | None,
    end_date: dt.date | None,
    reconciled: bool | None,
    tag_name: str | None,
    tax_tag_name: str | None,
    updated_since: dt.datetime | None,
) -> dict[str, str]:
    return build_params(
        f_accountnumber=account_number,
        f_amount=amount,
        f_contact=contact_id,
        f_contactname=contact_name,
        f_fund=fund_id,
        f_memo=memo,
        f_note=note,
        f_rangestart=start_date,
        f_rangeend=end_date,
        f_reconciled=reconciled,
        f_tagname=tag_name,
        f_taxtagname=tax_tag_name,
        f_lastupdated=updated_since,
    )


class Transactions(SyncResource):
    """Accounting transactions (journal entries)."""

    def list(
        self,
        *,
        account_number: int | None = None,
        amount: Decimal | float | None = None,
        contact_id: int | None = None,
        contact_name: str | None = None,
        fund_id: int | None = None,
        memo: str | None = None,
        note: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        reconciled: bool | None = None,
        tag_name: str | None = None,
        tax_tag_name: str | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Transaction]:
        """Iterate over transactions matching every given filter.

        ``amount`` is the transaction total (always positive). ``start_date`` and ``end_date``
        are inclusive. ``updated_since`` must be timezone-aware. Text filters match any part
        of the field, case-insensitively.
        """
        params = _filters(
            account_number=account_number,
            amount=amount,
            contact_id=contact_id,
            contact_name=contact_name,
            fund_id=fund_id,
            memo=memo,
            note=note,
            start_date=start_date,
            end_date=end_date,
            reconciled=reconciled,
            tag_name=tag_name,
            tax_tag_name=tax_tag_name,
            updated_since=updated_since,
        )
        return self._list(
            _PATH, Transaction, list_key="transactions", params=params, page_size=page_size
        )

    def get(self, transaction_id: int, *, all_tags: bool = False) -> Transaction:
        """Fetch one transaction, including its lines."""
        params = build_params(allTags=True) if all_tags else None
        return self._retrieve(
            f"{_PATH}/{path_id(transaction_id)}",
            Transaction,
            key=_KEY,
            list_key="transactions",
            params=params,
        )

    def create(self, transaction: TransactionInput | Mapping[str, Any]) -> Transaction:
        return self._write(
            "POST",
            _PATH,
            Transaction,
            key=_KEY,
            list_key="transactions",
            json_body=to_json(TransactionInput, transaction),
        )

    def update(
        self, transaction_id: int, transaction: TransactionInput | Mapping[str, Any]
    ) -> Transaction:
        """Replace a transaction, including all of its lines."""
        return self._write(
            "PUT",
            f"{_PATH}/{path_id(transaction_id)}",
            Transaction,
            key=_KEY,
            list_key="transactions",
            json_body=to_json(TransactionInput, transaction),
        )

    def delete(self, transaction_id: int) -> None:
        self._delete(f"{_PATH}/{path_id(transaction_id)}")


class AsyncTransactions(AsyncResource):
    """Accounting transactions (journal entries)."""

    def list(
        self,
        *,
        account_number: int | None = None,
        amount: Decimal | float | None = None,
        contact_id: int | None = None,
        contact_name: str | None = None,
        fund_id: int | None = None,
        memo: str | None = None,
        note: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        reconciled: bool | None = None,
        tag_name: str | None = None,
        tax_tag_name: str | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Transaction]:
        """Iterate over transactions matching every given filter.

        ``amount`` is the transaction total (always positive). ``start_date`` and ``end_date``
        are inclusive. ``updated_since`` must be timezone-aware. Text filters match any part
        of the field, case-insensitively.
        """
        params = _filters(
            account_number=account_number,
            amount=amount,
            contact_id=contact_id,
            contact_name=contact_name,
            fund_id=fund_id,
            memo=memo,
            note=note,
            start_date=start_date,
            end_date=end_date,
            reconciled=reconciled,
            tag_name=tag_name,
            tax_tag_name=tax_tag_name,
            updated_since=updated_since,
        )
        return self._list(
            _PATH, Transaction, list_key="transactions", params=params, page_size=page_size
        )

    async def get(self, transaction_id: int, *, all_tags: bool = False) -> Transaction:
        """Fetch one transaction, including its lines."""
        params = build_params(allTags=True) if all_tags else None
        return await self._retrieve(
            f"{_PATH}/{path_id(transaction_id)}",
            Transaction,
            key=_KEY,
            list_key="transactions",
            params=params,
        )

    async def create(self, transaction: TransactionInput | Mapping[str, Any]) -> Transaction:
        return await self._write(
            "POST",
            _PATH,
            Transaction,
            key=_KEY,
            list_key="transactions",
            json_body=to_json(TransactionInput, transaction),
        )

    async def update(
        self, transaction_id: int, transaction: TransactionInput | Mapping[str, Any]
    ) -> Transaction:
        """Replace a transaction, including all of its lines."""
        return await self._write(
            "PUT",
            f"{_PATH}/{path_id(transaction_id)}",
            Transaction,
            key=_KEY,
            list_key="transactions",
            json_body=to_json(TransactionInput, transaction),
        )

    async def delete(self, transaction_id: int) -> None:
        await self._delete(f"{_PATH}/{path_id(transaction_id)}")
