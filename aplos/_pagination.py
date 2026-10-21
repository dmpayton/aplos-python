"""Lazy iterators over paginated list endpoints."""

from __future__ import annotations

from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

T = TypeVar("T")


def page_params(page_num: int, page_size: int | None) -> dict[str, str]:
    params = {"page_num": str(page_num)}
    if page_size is not None:
        params["page_size"] = str(page_size)
    return params


def check_page_size(page_size: int | None) -> None:
    if page_size is not None and page_size < 1:
        msg = f"page_size must be at least 1, got {page_size}."
        raise ValueError(msg)


class SyncPaginator(Generic[T]):
    """Iterates every item of a list endpoint, fetching pages lazily as needed.

    No request is made until iteration starts, and each new iteration starts again from the
    first page.
    """

    __slots__ = ("_fetch_page",)

    def __init__(self, fetch_page: Callable[[int], tuple[list[T], bool]]) -> None:
        self._fetch_page = fetch_page

    def __iter__(self) -> Iterator[T]:
        page_num = 1
        while True:
            items, has_more = self._fetch_page(page_num)
            yield from items
            if not has_more or not items:
                return
            page_num += 1


class AsyncPaginator(Generic[T]):
    """Asynchronously iterates every item of a list endpoint, fetching pages lazily.

    No request is made until iteration starts, and each new iteration starts again from the
    first page.
    """

    __slots__ = ("_fetch_page",)

    def __init__(self, fetch_page: Callable[[int], Awaitable[tuple[list[T], bool]]]) -> None:
        self._fetch_page = fetch_page

    async def __aiter__(self) -> AsyncIterator[T]:
        page_num = 1
        while True:
            items, has_more = await self._fetch_page(page_num)
            for item in items:
                yield item
            if not has_more or not items:
                return
            page_num += 1
