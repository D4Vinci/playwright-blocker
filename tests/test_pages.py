from collections.abc import Awaitable, Callable
from re import Pattern
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from playwright_blocker import inject, inject_async
from playwright_blocker._types import AsyncRoute, SyncRoute


class CompatiblePage:
    context = object()
    main_frame = object()

    def __init__(self) -> None:
        self.routes: list[tuple[str | Pattern[str], Callable[[SyncRoute], None]]] = []

    def route(self, url: str | Pattern[str], handler: Callable[[SyncRoute], None]) -> None:
        self.routes.append((url, handler))


class CompatibleAsyncPage:
    context = object()
    main_frame = object()

    def __init__(self) -> None:
        self.routes: list[tuple[str | Pattern[str], Callable[[AsyncRoute], Awaitable[None]]]] = []

    async def route(self, url: str | Pattern[str], handler: Callable[[AsyncRoute], Awaitable[None]]) -> None:
        self.routes.append((url, handler))


@pytest.mark.asyncio
@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("block_ads", [False, True])
@pytest.mark.parametrize(
    "target",
    [
        None,
        object(),
        SimpleNamespace(route=Mock()),
        SimpleNamespace(context=None, route=Mock()),
        SimpleNamespace(context=object(), route=None),
    ],
    ids=["none", "object", "context", "missing-context", "noncallable-route"],
)
async def test_rejects_non_pages(async_mode: bool, block_ads: bool, target: Any) -> None:
    with pytest.raises(TypeError, match="Expected a Playwright-compatible Page"):
        if async_mode:
            await inject_async(target, block_ads=block_ads)
        else:
            inject(target, block_ads=block_ads)
    if isinstance(route := getattr(target, "route", None), Mock):
        route.assert_not_called()


def test_accepts_a_compatible_page() -> None:
    page = CompatiblePage()
    handler = inject(page, block_ads=False, blocked_domains={"ads.test"})
    assert page.routes == [(handler.pattern, handler)]
    route = Mock(request=Mock(url="https://ads.test/ad.js", resource_type="script"))
    handler(route)
    route.abort.assert_called_once_with()
    route.fallback.assert_not_called()


@pytest.mark.asyncio
async def test_accepts_a_compatible_async_page() -> None:
    page = CompatibleAsyncPage()
    handler = await inject_async(page, block_ads=False, blocked_domains={"ads.test"})
    assert page.routes == [(handler.pattern, handler)]
    route = Mock(request=Mock(url="https://ads.test/ad.js", resource_type="script"), abort=AsyncMock())
    await handler(route)
    route.abort.assert_awaited_once_with()
    route.fallback.assert_not_called()
