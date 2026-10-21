from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aplos._params import build_params
from aplos._resources._base import AsyncResource, SyncResource, path_id, to_json
from aplos.models import (
    Contribution,
    ContributionInput,
    IndividualContribution,
    IndividualContributionInput,
)

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Mapping

    from aplos._pagination import AsyncPaginator, SyncPaginator

_PATH = "contributions"
_INDIVIDUAL_PATH = "individual_contributions"
# Both endpoints wrap their data under the same keys.
_KEY = "contribution"
_LIST_KEY = "contributions"


def _filters(
    *,
    contact_id: int | None,
    contact_name: str | None,
    start_date: dt.date | None,
    end_date: dt.date | None,
    updated_since: dt.datetime | None,
) -> dict[str, str]:
    return build_params(
        f_contact=contact_id,
        f_contactname=contact_name,
        f_rangestart=start_date,
        f_rangeend=end_date,
        f_lastupdated=updated_since,
    )


class Contributions(SyncResource):
    """Contribution records: deposits made up of one or more donors' gifts."""

    def list(
        self,
        *,
        contact_id: int | None = None,
        contact_name: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Contribution]:
        """Iterate over contribution records matching every given filter.

        ``start_date`` and ``end_date`` are inclusive; ``updated_since`` must be
        timezone-aware. ``contact_name`` matches any part of a name, case-insensitively.
        """
        params = _filters(
            contact_id=contact_id,
            contact_name=contact_name,
            start_date=start_date,
            end_date=end_date,
            updated_since=updated_since,
        )
        return self._list(
            _PATH, Contribution, list_key=_LIST_KEY, params=params, page_size=page_size
        )

    def get(self, contribution_id: int) -> Contribution:
        return self._retrieve(
            f"{_PATH}/{path_id(contribution_id)}", Contribution, key=_KEY, list_key=_LIST_KEY
        )

    def create(self, contribution: ContributionInput | Mapping[str, Any]) -> Contribution:
        return self._write(
            "POST",
            _PATH,
            Contribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(ContributionInput, contribution),
        )

    def update(
        self, contribution_id: int, contribution: ContributionInput | Mapping[str, Any]
    ) -> Contribution:
        """Replace a contribution record, including all of its lines."""
        return self._write(
            "PUT",
            f"{_PATH}/{path_id(contribution_id)}",
            Contribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(ContributionInput, contribution),
        )

    def delete(self, contribution_id: int) -> None:
        self._delete(f"{_PATH}/{path_id(contribution_id)}")


class AsyncContributions(AsyncResource):
    """Contribution records: deposits made up of one or more donors' gifts."""

    def list(
        self,
        *,
        contact_id: int | None = None,
        contact_name: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Contribution]:
        """Iterate over contribution records matching every given filter.

        ``start_date`` and ``end_date`` are inclusive; ``updated_since`` must be
        timezone-aware. ``contact_name`` matches any part of a name, case-insensitively.
        """
        params = _filters(
            contact_id=contact_id,
            contact_name=contact_name,
            start_date=start_date,
            end_date=end_date,
            updated_since=updated_since,
        )
        return self._list(
            _PATH, Contribution, list_key=_LIST_KEY, params=params, page_size=page_size
        )

    async def get(self, contribution_id: int) -> Contribution:
        return await self._retrieve(
            f"{_PATH}/{path_id(contribution_id)}", Contribution, key=_KEY, list_key=_LIST_KEY
        )

    async def create(self, contribution: ContributionInput | Mapping[str, Any]) -> Contribution:
        return await self._write(
            "POST",
            _PATH,
            Contribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(ContributionInput, contribution),
        )

    async def update(
        self, contribution_id: int, contribution: ContributionInput | Mapping[str, Any]
    ) -> Contribution:
        """Replace a contribution record, including all of its lines."""
        return await self._write(
            "PUT",
            f"{_PATH}/{path_id(contribution_id)}",
            Contribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(ContributionInput, contribution),
        )

    async def delete(self, contribution_id: int) -> None:
        await self._delete(f"{_PATH}/{path_id(contribution_id)}")


class IndividualContributions(SyncResource):
    """Single donors' contributions."""

    def list(
        self,
        *,
        contact_id: int | None = None,
        contact_name: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[IndividualContribution]:
        """Iterate over individual contributions matching every given filter.

        ``start_date`` and ``end_date`` are inclusive; ``updated_since`` must be
        timezone-aware. ``contact_name`` matches any part of a name, case-insensitively.
        """
        params = _filters(
            contact_id=contact_id,
            contact_name=contact_name,
            start_date=start_date,
            end_date=end_date,
            updated_since=updated_since,
        )
        return self._list(
            _INDIVIDUAL_PATH,
            IndividualContribution,
            list_key=_LIST_KEY,
            params=params,
            page_size=page_size,
        )

    def get(self, contribution_id: int) -> IndividualContribution:
        return self._retrieve(
            f"{_INDIVIDUAL_PATH}/{path_id(contribution_id)}",
            IndividualContribution,
            key=_KEY,
            list_key=_LIST_KEY,
        )

    def create(
        self, contribution: IndividualContributionInput | Mapping[str, Any]
    ) -> IndividualContribution:
        return self._write(
            "POST",
            _INDIVIDUAL_PATH,
            IndividualContribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(IndividualContributionInput, contribution),
        )

    def update(
        self,
        contribution_id: int,
        contribution: IndividualContributionInput | Mapping[str, Any],
    ) -> IndividualContribution:
        return self._write(
            "PUT",
            f"{_INDIVIDUAL_PATH}/{path_id(contribution_id)}",
            IndividualContribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(IndividualContributionInput, contribution),
        )

    def delete(self, contribution_id: int) -> None:
        self._delete(f"{_INDIVIDUAL_PATH}/{path_id(contribution_id)}")


class AsyncIndividualContributions(AsyncResource):
    """Single donors' contributions."""

    def list(
        self,
        *,
        contact_id: int | None = None,
        contact_name: str | None = None,
        start_date: dt.date | None = None,
        end_date: dt.date | None = None,
        updated_since: dt.datetime | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[IndividualContribution]:
        """Iterate over individual contributions matching every given filter.

        ``start_date`` and ``end_date`` are inclusive; ``updated_since`` must be
        timezone-aware. ``contact_name`` matches any part of a name, case-insensitively.
        """
        params = _filters(
            contact_id=contact_id,
            contact_name=contact_name,
            start_date=start_date,
            end_date=end_date,
            updated_since=updated_since,
        )
        return self._list(
            _INDIVIDUAL_PATH,
            IndividualContribution,
            list_key=_LIST_KEY,
            params=params,
            page_size=page_size,
        )

    async def get(self, contribution_id: int) -> IndividualContribution:
        return await self._retrieve(
            f"{_INDIVIDUAL_PATH}/{path_id(contribution_id)}",
            IndividualContribution,
            key=_KEY,
            list_key=_LIST_KEY,
        )

    async def create(
        self, contribution: IndividualContributionInput | Mapping[str, Any]
    ) -> IndividualContribution:
        return await self._write(
            "POST",
            _INDIVIDUAL_PATH,
            IndividualContribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(IndividualContributionInput, contribution),
        )

    async def update(
        self,
        contribution_id: int,
        contribution: IndividualContributionInput | Mapping[str, Any],
    ) -> IndividualContribution:
        return await self._write(
            "PUT",
            f"{_INDIVIDUAL_PATH}/{path_id(contribution_id)}",
            IndividualContribution,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(IndividualContributionInput, contribution),
        )

    async def delete(self, contribution_id: int) -> None:
        await self._delete(f"{_INDIVIDUAL_PATH}/{path_id(contribution_id)}")
