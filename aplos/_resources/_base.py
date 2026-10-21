"""CRUD plumbing shared by every resource."""

from __future__ import annotations

import operator
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from aplos._pagination import AsyncPaginator, SyncPaginator, check_page_size, page_params

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aplos._base_client import ModelT
    from aplos._client import Aplos, AsyncAplos


def path_id(value: object) -> int:
    """Check that a record ID is an integer before it goes into a URL path.

    IDs are typed ``int``, but nothing enforces that at runtime. A string such as ``"12/pay"`` or
    ``"../payables/9"`` would otherwise send the request to a different endpoint, with the
    client's full credentials. Integer-like types (``numpy.int64``, ...) are accepted.
    """
    if not isinstance(value, bool):
        try:
            return operator.index(value)  # type: ignore[arg-type]
        except TypeError:
            pass
    msg = f"Expected an integer ID, got {type(value).__name__}: {value!r}"
    raise TypeError(msg)


def coerce(model: type[ModelT], value: BaseModel | Mapping[str, Any]) -> ModelT:
    """Accept either an input model instance or a plain mapping to validate into one."""
    if isinstance(value, model):
        return value
    if isinstance(value, BaseModel):
        msg = f"Expected {model.__name__} or a mapping, got {type(value).__name__}."
        raise TypeError(msg)
    return model.model_validate(value)


def to_json(model: type[BaseModel], value: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
    """Validate request data against its input model and serialize it for the API."""
    return coerce(model, value).model_dump(mode="json", exclude_none=True)


class SyncResource:
    def __init__(self, client: Aplos) -> None:
        self._client = client

    def _retrieve(
        self,
        path: str,
        model: type[ModelT],
        *,
        key: str,
        list_key: str,
        params: Mapping[str, str] | None = None,
    ) -> ModelT:
        result = self._client._request("GET", path, params=params)
        return result.one(model, key=key, list_key=list_key)

    def _list(
        self,
        path: str,
        model: type[ModelT],
        *,
        list_key: str,
        params: Mapping[str, str],
        page_size: int | None,
    ) -> SyncPaginator[ModelT]:
        check_page_size(page_size)

        def fetch_page(page_num: int) -> tuple[list[ModelT], bool]:
            result = self._client._request(
                "GET", path, params={**params, **page_params(page_num, page_size)}
            )
            return result.many(model, list_key=list_key), result.has_more

        return SyncPaginator(fetch_page)

    def _write(
        self,
        method: str,
        path: str,
        model: type[ModelT],
        *,
        key: str,
        list_key: str,
        json_body: dict[str, Any],
        idempotent: bool | None = None,
    ) -> ModelT:
        result = self._client._request(method, path, json_body=json_body, idempotent=idempotent)
        return result.one(model, key=key, list_key=list_key)

    def _delete(self, path: str) -> None:
        self._client._request("DELETE", path)


class AsyncResource:
    def __init__(self, client: AsyncAplos) -> None:
        self._client = client

    async def _retrieve(
        self,
        path: str,
        model: type[ModelT],
        *,
        key: str,
        list_key: str,
        params: Mapping[str, str] | None = None,
    ) -> ModelT:
        result = await self._client._request("GET", path, params=params)
        return result.one(model, key=key, list_key=list_key)

    def _list(
        self,
        path: str,
        model: type[ModelT],
        *,
        list_key: str,
        params: Mapping[str, str],
        page_size: int | None,
    ) -> AsyncPaginator[ModelT]:
        check_page_size(page_size)

        async def fetch_page(page_num: int) -> tuple[list[ModelT], bool]:
            result = await self._client._request(
                "GET", path, params={**params, **page_params(page_num, page_size)}
            )
            return result.many(model, list_key=list_key), result.has_more

        return AsyncPaginator(fetch_page)

    async def _write(
        self,
        method: str,
        path: str,
        model: type[ModelT],
        *,
        key: str,
        list_key: str,
        json_body: dict[str, Any],
        idempotent: bool | None = None,
    ) -> ModelT:
        result = await self._client._request(
            method, path, json_body=json_body, idempotent=idempotent
        )
        return result.one(model, key=key, list_key=list_key)

    async def _delete(self, path: str) -> None:
        await self._client._request("DELETE", path)
