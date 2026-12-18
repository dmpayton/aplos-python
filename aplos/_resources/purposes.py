from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aplos._params import build_params
from aplos._resources._base import AsyncResource, SyncResource, path_id, pick_match, to_json
from aplos.models import Purpose, PurposeInput

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aplos._pagination import AsyncPaginator, SyncPaginator

_PATH = "purposes"
_KEY = "purpose"
_LIST_KEY = "purposes"


class Purposes(SyncResource):
    """Contribution purposes, each linked to an income account and fund."""

    def list(
        self,
        *,
        enabled: bool | None = None,
        name: str | None = None,
        page_size: int | None = None,
    ) -> SyncPaginator[Purpose]:
        """Iterate over purposes. ``name`` matches any part of the name, case-insensitively."""
        params = build_params(f_enabled=enabled, f_name=name)
        return self._list(_PATH, Purpose, list_key=_LIST_KEY, params=params, page_size=page_size)

    def find(self, name: str, *, enabled: bool | None = None) -> Purpose:
        """Return the purpose named exactly ``name`` (case-insensitive, surrounding whitespace
        ignored), optionally only among enabled or disabled purposes.

        Raises ``NoMatchError`` or ``AmbiguousMatchError`` unless exactly one matches.
        """
        name = name.strip()
        found = list(self.list(name=name, enabled=enabled))
        return pick_match("purpose", name, found, lambda p: p.id)

    def get(self, purpose_id: int) -> Purpose:
        return self._retrieve(
            f"{_PATH}/{path_id(purpose_id)}", Purpose, key=_KEY, list_key=_LIST_KEY
        )

    def create(self, purpose: PurposeInput | Mapping[str, Any]) -> Purpose:
        return self._write(
            "POST",
            _PATH,
            Purpose,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PurposeInput, purpose),
        )

    def update(self, purpose_id: int, purpose: PurposeInput | Mapping[str, Any]) -> Purpose:
        return self._write(
            "PUT",
            f"{_PATH}/{path_id(purpose_id)}",
            Purpose,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PurposeInput, purpose),
        )

    def delete(self, purpose_id: int) -> None:
        self._delete(f"{_PATH}/{path_id(purpose_id)}")


class AsyncPurposes(AsyncResource):
    """Contribution purposes, each linked to an income account and fund."""

    def list(
        self,
        *,
        enabled: bool | None = None,
        name: str | None = None,
        page_size: int | None = None,
    ) -> AsyncPaginator[Purpose]:
        """Iterate over purposes. ``name`` matches any part of the name, case-insensitively."""
        params = build_params(f_enabled=enabled, f_name=name)
        return self._list(_PATH, Purpose, list_key=_LIST_KEY, params=params, page_size=page_size)

    async def find(self, name: str, *, enabled: bool | None = None) -> Purpose:
        """Return the purpose named exactly ``name`` (case-insensitive, surrounding whitespace
        ignored), optionally only among enabled or disabled purposes.

        Raises ``NoMatchError`` or ``AmbiguousMatchError`` unless exactly one matches.
        """
        name = name.strip()
        found = [m async for m in self.list(name=name, enabled=enabled)]
        return pick_match("purpose", name, found, lambda p: p.id)

    async def get(self, purpose_id: int) -> Purpose:
        return await self._retrieve(
            f"{_PATH}/{path_id(purpose_id)}", Purpose, key=_KEY, list_key=_LIST_KEY
        )

    async def create(self, purpose: PurposeInput | Mapping[str, Any]) -> Purpose:
        return await self._write(
            "POST",
            _PATH,
            Purpose,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PurposeInput, purpose),
        )

    async def update(self, purpose_id: int, purpose: PurposeInput | Mapping[str, Any]) -> Purpose:
        return await self._write(
            "PUT",
            f"{_PATH}/{path_id(purpose_id)}",
            Purpose,
            key=_KEY,
            list_key=_LIST_KEY,
            json_body=to_json(PurposeInput, purpose),
        )

    async def delete(self, purpose_id: int) -> None:
        await self._delete(f"{_PATH}/{path_id(purpose_id)}")
