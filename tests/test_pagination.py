from __future__ import annotations

import anyio
import pytest

from aplos import AsyncPaginator, SyncPaginator

PAGES = [[1, 2], [3, 4], [5]]


class Fetcher:
    def __init__(self, pages: list[list[int]] = PAGES) -> None:
        self.pages = pages
        self.requested: list[int] = []

    def sync(self, page_num: int) -> tuple[list[int], bool]:
        self.requested.append(page_num)
        return self.pages[page_num - 1], page_num < len(self.pages)

    async def async_(self, page_num: int) -> tuple[list[int], bool]:
        return self.sync(page_num)


def sync_paginator(fetcher: Fetcher) -> SyncPaginator[int]:
    return SyncPaginator(fetcher.sync)


def async_paginator(fetcher: Fetcher) -> AsyncPaginator[int]:
    return AsyncPaginator(fetcher.async_)


def test_sync_first_fetches_one_page() -> None:
    fetcher = Fetcher()
    assert sync_paginator(fetcher).first() == 1
    assert fetcher.requested == [1]


def test_sync_first_of_nothing_is_none() -> None:
    fetcher = Fetcher([[]])
    assert sync_paginator(fetcher).first() is None


def test_sync_to_list_collects_everything() -> None:
    fetcher = Fetcher()
    assert sync_paginator(fetcher).to_list() == [1, 2, 3, 4, 5]
    assert fetcher.requested == [1, 2, 3]


@pytest.mark.parametrize(("limit", "expected", "pages"), [(3, [1, 2, 3], [1, 2]), (2, [1, 2], [1])])
def test_sync_to_list_stops_fetching_at_the_limit(
    limit: int, expected: list[int], pages: list[int]
) -> None:
    fetcher = Fetcher()
    assert sync_paginator(fetcher).to_list(limit=limit) == expected
    assert fetcher.requested == pages


def test_sync_to_list_limit_larger_than_the_data() -> None:
    assert sync_paginator(Fetcher()).to_list(limit=50) == [1, 2, 3, 4, 5]


def test_sync_to_list_zero_limit_makes_no_request() -> None:
    fetcher = Fetcher()
    assert sync_paginator(fetcher).to_list(limit=0) == []
    assert fetcher.requested == []


def test_sync_to_list_negative_limit_is_an_error() -> None:
    with pytest.raises(ValueError, match="limit"):
        sync_paginator(Fetcher()).to_list(limit=-1)


def test_async_first_fetches_one_page() -> None:
    fetcher = Fetcher()
    assert anyio.run(async_paginator(fetcher).first) == 1
    assert fetcher.requested == [1]


def test_async_first_of_nothing_is_none() -> None:
    assert anyio.run(async_paginator(Fetcher([[]])).first) is None


def test_async_to_list_collects_everything() -> None:
    fetcher = Fetcher()
    assert anyio.run(async_paginator(fetcher).to_list) == [1, 2, 3, 4, 5]
    assert fetcher.requested == [1, 2, 3]


@pytest.mark.parametrize(("limit", "expected", "pages"), [(3, [1, 2, 3], [1, 2]), (2, [1, 2], [1])])
def test_async_to_list_stops_fetching_at_the_limit(
    limit: int, expected: list[int], pages: list[int]
) -> None:
    fetcher = Fetcher()

    async def run() -> list[int]:
        return await async_paginator(fetcher).to_list(limit=limit)

    assert anyio.run(run) == expected
    assert fetcher.requested == pages


def test_async_to_list_zero_limit_makes_no_request() -> None:
    fetcher = Fetcher()

    async def run() -> list[int]:
        return await async_paginator(fetcher).to_list(limit=0)

    assert anyio.run(run) == []
    assert fetcher.requested == []


def test_async_to_list_negative_limit_is_an_error() -> None:
    async def run() -> list[int]:
        return await async_paginator(Fetcher()).to_list(limit=-1)

    with pytest.raises(ValueError, match="limit"):
        anyio.run(run)
