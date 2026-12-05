from collections.abc import Callable
from inspect import iscoroutinefunction
from logging import DEBUG
from typing import Any
from unittest.mock import AsyncMock, Mock, PropertyMock

import pytest

from playwright_blocker import inject, inject_async
from playwright_blocker._blocking import EXTRA_RESOURCES
from playwright_blocker._domains import AD_DOMAINS


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def async_mode(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


async def install(async_mode: bool, **options: Any) -> tuple[Mock, Callable[..., Any]]:
    target = Mock(context=Mock())
    handler: Callable[..., Any]
    if async_mode:
        target.route = AsyncMock()
        handler = await inject_async(target, **options)
    else:
        handler = inject(target, **options)
    assert iscoroutinefunction(handler) is async_mode
    return target, handler


async def dispatch(
    async_mode: bool,
    handler: Callable[..., Any],
    url: str,
    resource_type: str = "document",
    navigation: bool = False,
    frame: object | None = None,
) -> Mock:
    route = Mock()
    route.request.url = url
    route.request.resource_type = resource_type
    route.request.is_navigation_request.return_value = navigation
    route.request.frame = frame or Mock()
    if async_mode:
        route.abort = AsyncMock()
        route.fallback = AsyncMock()
        await handler(route)
    else:
        handler(route)
    return route


def check_action(route: Mock, async_mode: bool, blocked: bool) -> None:
    called, unused = (route.abort, route.fallback) if blocked else (route.fallback, route.abort)
    route.continue_.assert_not_called()
    unused.assert_not_called()
    called.assert_called_once_with()
    if async_mode:
        called.assert_awaited_once_with()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "blocked"),
    [
        ("https://ads.test/banner", True),
        ("https://cdn.ads.test/banner", True),
        ("https://deep.cdn.ads.test/banner", True),
        ("https://ADS.TEST:8443/banner", True),
        ("https://notads.test/banner", False),
        ("https://ads.test.safe.test/banner", False),
        ("https://safe.test/ads.test", False),
        ("https://ads.test@safe.test/banner", False),
        ("https://safe.test/?host=ads.test", False),
        ("data:text/plain,ads.test", False),
        ("about:blank", False),
    ],
)
async def test_domain_boundaries(async_mode: bool, url: str, blocked: bool) -> None:
    target, handler = await install(async_mode, block_ads=False, blocked_domains={"ads.test"})
    target.route.assert_called_once_with("**/*", handler)
    if async_mode:
        target.route.assert_awaited_once_with("**/*", handler)
    check_action(await dispatch(async_mode, handler, url), async_mode, blocked)


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["doubleclick.net", "sub.doubleclick.net", "googlesyndication.com", "custom.test"])
async def test_bundled_and_custom_domains(async_mode: bool, domain: str) -> None:
    _, handler = await install(async_mode, blocked_domains={"custom.test"})
    check_action(await dispatch(async_mode, handler, f"https://{domain}/script.js"), async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["doubleclick.net", "sub.doubleclick.net"])
async def test_main_navigation_allows_bundled_domains(async_mode: bool, domain: str) -> None:
    page, handler = await install(async_mode)
    route = await dispatch(async_mode, handler, f"https://{domain}/", navigation=True, frame=page.main_frame)
    check_action(route, async_mode, False)


@pytest.mark.asyncio
@pytest.mark.parametrize("block_ads", [False, True])
@pytest.mark.parametrize("domain", ["doubleclick.net", "sub.doubleclick.net", "custom.test"])
async def test_explicit_domains_block_main_navigation(async_mode: bool, block_ads: bool, domain: str) -> None:
    page, handler = await install(
        async_mode, block_ads=block_ads, blocked_domains=iter(["doubleclick.net", "custom.test"])
    )
    route = await dispatch(async_mode, handler, f"https://{domain}/", navigation=True, frame=page.main_frame)
    check_action(route, async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("resource_type", ["script", "image", "fetch"])
async def test_bundled_domains_block_main_frame_resources(async_mode: bool, resource_type: str) -> None:
    page, handler = await install(async_mode)
    route = await dispatch(
        async_mode, handler, "https://doubleclick.net/resource", resource_type, frame=page.main_frame
    )
    check_action(route, async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("detached", [False, True])
async def test_bundled_domains_block_iframe_navigation(async_mode: bool, detached: bool) -> None:
    page, handler = await install(async_mode)
    frame = Mock(parent_frame=None if detached else page.main_frame)
    route = await dispatch(async_mode, handler, "https://doubleclick.net/", navigation=True, frame=frame)
    check_action(route, async_mode, True)


@pytest.mark.asyncio
async def test_unavailable_frame_keeps_ad_domain_blocked(async_mode: bool) -> None:
    _, handler = await install(async_mode)
    request = Mock(url="https://doubleclick.net/", resource_type="document")
    request.is_navigation_request.return_value = True
    type(request).frame = PropertyMock(side_effect=RuntimeError("Frame unavailable"))
    route = Mock(request=request, abort=AsyncMock() if async_mode else Mock())
    if async_mode:
        await handler(route)
    else:
        handler(route)
    check_action(route, async_mode, True)


@pytest.mark.asyncio
async def test_custom_only_allows_bundled_ad_domains(async_mode: bool) -> None:
    _, handler = await install(async_mode, block_ads=False, blocked_domains={"custom.test"})
    check_action(await dispatch(async_mode, handler, "https://doubleclick.net/script.js"), async_mode, False)
    check_action(await dispatch(async_mode, handler, "https://custom.test/script.js"), async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("domains", [None, set[str](), list[str]()])
async def test_no_rules_leave_routing_untouched(async_mode: bool, domains: Any) -> None:
    target, handler = await install(async_mode, block_ads=False, blocked_domains=domains)
    target.route.assert_not_called()
    check_action(await dispatch(async_mode, handler, "https://safe.test/"), async_mode, False)


@pytest.mark.asyncio
async def test_domains_are_copied_without_changing_the_caller_set(async_mode: bool) -> None:
    domains = {"custom.test"}
    _, handler = await install(async_mode, blocked_domains=domains)
    assert domains == {"custom.test"}
    domains.clear()
    domains.add("safe.test")
    check_action(await dispatch(async_mode, handler, "https://custom.test/"), async_mode, True)
    check_action(await dispatch(async_mode, handler, "https://safe.test/"), async_mode, False)


@pytest.mark.asyncio
async def test_domain_iterators_are_saved_once(async_mode: bool) -> None:
    _, handler = await install(async_mode, block_ads=False, blocked_domains=iter(["one.test", "two.test"]))
    for domain in ("one.test", "two.test", "one.test"):
        check_action(await dispatch(async_mode, handler, f"https://{domain}/"), async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "resource_type",
    ["font", "image", "media", "beacon", "object", "imageset", "texttrack", "websocket", "csp_report", "stylesheet"],
)
async def test_disabled_resource_types(async_mode: bool, resource_type: str) -> None:
    _, handler = await install(async_mode, block_ads=False, disable_resources=True)
    check_action(await dispatch(async_mode, handler, "https://safe.test/file", resource_type), async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("resource_type", ["document", "script", "xhr", "fetch", "other"])
async def test_allowed_resource_types(async_mode: bool, resource_type: str) -> None:
    _, handler = await install(async_mode, block_ads=False, disable_resources=True)
    check_action(await dispatch(async_mode, handler, "https://safe.test/file", resource_type), async_mode, False)


@pytest.mark.asyncio
async def test_resources_are_allowed_by_default(async_mode: bool) -> None:
    _, handler = await install(async_mode)
    check_action(await dispatch(async_mode, handler, "https://safe.test/file.png", "image"), async_mode, False)


@pytest.mark.asyncio
async def test_resource_rules_and_domain_rules_work_together(async_mode: bool) -> None:
    _, handler = await install(async_mode, blocked_domains={"custom.test"}, disable_resources=True)
    for url, resource_type in [
        ("https://safe.test/file.png", "image"),
        ("https://custom.test/api", "fetch"),
        ("https://doubleclick.net/script.js", "script"),
    ]:
        check_action(await dispatch(async_mode, handler, url, resource_type), async_mode, True)
    check_action(await dispatch(async_mode, handler, "https://safe.test/api", "fetch"), async_mode, False)


@pytest.mark.asyncio
async def test_blocked_requests_log_the_reason(async_mode: bool, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(DEBUG, logger="scrapling")
    _, handler = await install(async_mode, disable_resources=True)
    await dispatch(async_mode, handler, "https://safe.test/file.png", "image")
    await dispatch(async_mode, handler, "https://doubleclick.net/ad.js", "script")
    await dispatch(async_mode, handler, "https://safe.test/api", "fetch")
    assert caplog.record_tuples == [
        ("scrapling", DEBUG, 'Blocking background resource "https://safe.test/file.png" of type "image"'),
        ("scrapling", DEBUG, 'Blocking request to blocked domain "doubleclick.net" (https://doubleclick.net/ad.js)'),
    ]


@pytest.mark.asyncio
async def test_installs_do_not_remove_existing_routes(async_mode: bool) -> None:
    target, _ = await install(async_mode)
    target.unroute.assert_not_called()
    target.unroute_all.assert_not_called()


def test_bundled_data() -> None:
    assert isinstance(AD_DOMAINS, frozenset)
    assert len(AD_DOMAINS) > 1000
    assert {"doubleclick.net", "googlesyndication.com"} <= AD_DOMAINS
    assert set(EXTRA_RESOURCES) == {
        "font",
        "image",
        "media",
        "beacon",
        "object",
        "imageset",
        "texttrack",
        "websocket",
        "csp_report",
        "stylesheet",
    }
