"""Read-only resources: the API documents no writes for these."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aplos._params import build_params
from aplos._resources._base import AsyncResource, SyncResource, path_id, pick_match
from aplos.models import Account, Contact, Fund, TagCategory, TaxTagCategory

if TYPE_CHECKING:
    import datetime as dt

    from aplos._pagination import AsyncPaginator, SyncPaginator
    from aplos.models import AccountCategory, ContactType


class Accounts(SyncResource):
    """The chart of accounts. Accounts are identified by account number."""

    def list(
        self,
        *,
        category: AccountCategory | None = None,
        enabled: bool | None = None,
        name: str | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Account]:
        """Iterate over accounts. ``name`` matches any part of the name, case-insensitively."""
        params = build_params(f_type=category, f_enabled=enabled, f_name=name)
        return self._list(
            "accounts", Account, list_key="accounts", params=params, page_size=page_size
        )

    def find(self, name: str, *, enabled: bool | None = None) -> Account:
        """Return the account named exactly ``name`` (case-insensitive, surrounding whitespace
        ignored), optionally only among enabled or disabled accounts.

        Raises ``NoMatchError`` or ``AmbiguousMatchError`` unless exactly one matches.
        """
        name = name.strip()
        found = list(self.list(name=name, enabled=enabled))
        return pick_match("account", name, found, lambda a: a.account_number)

    def get(self, account_number: int) -> Account:
        return self._retrieve(
            f"accounts/{path_id(account_number)}", Account, key="account", list_key="accounts"
        )


class AsyncAccounts(AsyncResource):
    """The chart of accounts. Accounts are identified by account number."""

    def list(
        self,
        *,
        category: AccountCategory | None = None,
        enabled: bool | None = None,
        name: str | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Account]:
        """Iterate over accounts. ``name`` matches any part of the name, case-insensitively."""
        params = build_params(f_type=category, f_enabled=enabled, f_name=name)
        return self._list(
            "accounts", Account, list_key="accounts", params=params, page_size=page_size
        )

    async def find(self, name: str, *, enabled: bool | None = None) -> Account:
        """Return the account named exactly ``name`` (case-insensitive, surrounding whitespace
        ignored), optionally only among enabled or disabled accounts.

        Raises ``NoMatchError`` or ``AmbiguousMatchError`` unless exactly one matches.
        """
        name = name.strip()
        found = [m async for m in self.list(name=name, enabled=enabled)]
        return pick_match("account", name, found, lambda a: a.account_number)

    async def get(self, account_number: int) -> Account:
        return await self._retrieve(
            f"accounts/{path_id(account_number)}", Account, key="account", list_key="accounts"
        )


class Contacts(SyncResource):
    """People and companies."""

    def list(
        self,
        *,
        email: str | None = None,
        name: str | None = None,
        contact_type: ContactType | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Contact]:
        """Iterate over contacts matching every given filter.

        ``email`` and ``name`` match any part of the field (``name`` covers first, last, and
        company names), case-insensitively. ``updated_since`` must be timezone-aware.
        """
        params = build_params(
            f_email=email, f_name=name, f_type=contact_type, f_lastupdated=updated_since
        )
        return self._list(
            "contacts", Contact, list_key="contacts", params=params, page_size=page_size
        )

    def get(self, contact_id: int) -> Contact:
        """Fetch one contact, including all emails, phones, and addresses."""
        return self._retrieve(
            f"contacts/{path_id(contact_id)}", Contact, key="contact", list_key="contacts"
        )


class AsyncContacts(AsyncResource):
    """People and companies."""

    def list(
        self,
        *,
        email: str | None = None,
        name: str | None = None,
        contact_type: ContactType | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Contact]:
        """Iterate over contacts matching every given filter.

        ``email`` and ``name`` match any part of the field (``name`` covers first, last, and
        company names), case-insensitively. ``updated_since`` must be timezone-aware.
        """
        params = build_params(
            f_email=email, f_name=name, f_type=contact_type, f_lastupdated=updated_since
        )
        return self._list(
            "contacts", Contact, list_key="contacts", params=params, page_size=page_size
        )

    async def get(self, contact_id: int) -> Contact:
        """Fetch one contact, including all emails, phones, and addresses."""
        return await self._retrieve(
            f"contacts/{path_id(contact_id)}", Contact, key="contact", list_key="contacts"
        )


class Funds(SyncResource):
    def list(
        self,
        *,
        balance_account_number: int | None = None,
        name: str | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Fund]:
        """Iterate over funds. ``name`` matches any part of the name, case-insensitively."""
        params = build_params(f_accountnumber=balance_account_number, f_name=name)
        return self._list("funds", Fund, list_key="funds", params=params, page_size=page_size)

    def find(self, name: str) -> Fund:
        """Return the fund named exactly ``name`` (case-insensitive, surrounding whitespace
        ignored).

        Raises ``NoMatchError`` or ``AmbiguousMatchError`` unless exactly one matches.
        """
        name = name.strip()
        return pick_match("fund", name, list(self.list(name=name)), lambda f: f.id)

    def get(self, fund_id: int) -> Fund:
        return self._retrieve(f"funds/{path_id(fund_id)}", Fund, key="fund", list_key="funds")


class AsyncFunds(AsyncResource):
    def list(
        self,
        *,
        balance_account_number: int | None = None,
        name: str | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Fund]:
        """Iterate over funds. ``name`` matches any part of the name, case-insensitively."""
        params = build_params(f_accountnumber=balance_account_number, f_name=name)
        return self._list("funds", Fund, list_key="funds", params=params, page_size=page_size)

    async def find(self, name: str) -> Fund:
        """Return the fund named exactly ``name`` (case-insensitive, surrounding whitespace
        ignored).

        Raises ``NoMatchError`` or ``AmbiguousMatchError`` unless exactly one matches.
        """
        name = name.strip()
        found = [m async for m in self.list(name=name)]
        return pick_match("fund", name, found, lambda f: f.id)

    async def get(self, fund_id: int) -> Fund:
        return await self._retrieve(f"funds/{path_id(fund_id)}", Fund, key="fund", list_key="funds")


class Tags(SyncResource):
    """Accounting tags, organized as categories containing groups of tags."""

    def list(
        self, *, name: str | None = None, page_size: int | None = None
    ) -> SyncPaginator[TagCategory]:
        """Iterate over tag categories, filtered to tags whose name contains ``name``."""
        return self._list(
            "tags",
            TagCategory,
            list_key="tagcategories",
            params=build_params(f_tagname=name),
            page_size=page_size,
        )

    def get(self, tag_id: int) -> TagCategory:
        """Fetch a tag, returned within its category and group."""
        return self._retrieve(
            f"tags/{path_id(tag_id)}", TagCategory, key="tagcategory", list_key="tagcategories"
        )


class AsyncTags(AsyncResource):
    """Accounting tags, organized as categories containing groups of tags."""

    def list(
        self, *, name: str | None = None, page_size: int | None = None
    ) -> AsyncPaginator[TagCategory]:
        """Iterate over tag categories, filtered to tags whose name contains ``name``."""
        return self._list(
            "tags",
            TagCategory,
            list_key="tagcategories",
            params=build_params(f_tagname=name),
            page_size=page_size,
        )

    async def get(self, tag_id: int) -> TagCategory:
        """Fetch a tag, returned within its category and group."""
        return await self._retrieve(
            f"tags/{path_id(tag_id)}", TagCategory, key="tagcategory", list_key="tagcategories"
        )


class TaxTags(SyncResource):
    """Tax tags (e.g. Form 990 lines), organized by category."""

    def list(
        self, *, name: str | None = None, page_size: int | None = None
    ) -> SyncPaginator[TaxTagCategory]:
        """Iterate over tax tag categories, filtered to tags whose name contains ``name``."""
        return self._list(
            "taxtags",
            TaxTagCategory,
            list_key="tagcategories",
            params=build_params(f_taxtagname=name),
            page_size=page_size,
        )


class AsyncTaxTags(AsyncResource):
    """Tax tags (e.g. Form 990 lines), organized by category."""

    def list(
        self, *, name: str | None = None, page_size: int | None = None
    ) -> AsyncPaginator[TaxTagCategory]:
        """Iterate over tax tag categories, filtered to tags whose name contains ``name``."""
        return self._list(
            "taxtags",
            TaxTagCategory,
            list_key="tagcategories",
            params=build_params(f_taxtagname=name),
            page_size=page_size,
        )
