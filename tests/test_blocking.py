import socket
from inspect import iscoroutinefunction
from logging import DEBUG
from re import Pattern
from threading import get_ident
from typing import Any
from unittest.mock import AsyncMock, Mock, PropertyMock

import pytest

from playwright_blocker import inject, inject_async, validate_url
from playwright_blocker._blocking import EXTRA_RESOURCES
from playwright_blocker._domains import AD_DOMAINS
from playwright_blocker._types import AsyncRouteHandler, SyncRouteHandler

RouteHandler = SyncRouteHandler | AsyncRouteHandler


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def async_mode(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


async def install(async_mode: bool, **options: Any) -> tuple[Mock, RouteHandler]:
    target = Mock(context=Mock())
    handler: RouteHandler
    if async_mode:
        target.route = AsyncMock()
        handler = await inject_async(target, **options)
    else:
        handler = inject(target, **options)
    assert iscoroutinefunction(handler) is async_mode
    return target, handler


async def dispatch(
    async_mode: bool,
    handler: RouteHandler,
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
        result = handler(route)
        assert result is not None
        await result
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
        ("https://ads.test./banner", True),
        ("https://cdn.ads.test./banner", True),
        ("https://ADS.TEST.:8443/banner", True),
        ("https://notads.test/banner", False),
        ("https://notads.test./banner", False),
        ("https://ads.test.safe.test/banner", False),
        ("https://ads.test.safe.test./banner", False),
        ("https://safe.test/ads.test", False),
        ("https://ads.test@safe.test/banner", False),
        ("https://safe.test/?host=ads.test", False),
        ("data:text/plain,ads.test", False),
        ("about:blank", False),
    ],
)
async def test_domain_boundaries(async_mode: bool, url: str, blocked: bool) -> None:
    target, handler = await install(async_mode, block_ads=False, blocked_domains={"ads.test"})
    assert isinstance(handler.pattern, Pattern)
    assert bool(handler.pattern.search(url)) is blocked
    target.route.assert_called_once_with(handler.pattern, handler)
    if async_mode:
        target.route.assert_awaited_once_with(handler.pattern, handler)
    check_action(await dispatch(async_mode, handler, url), async_mode, blocked)


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["doubleclick.net", "sub.doubleclick.net", "googlesyndication.com", "custom.test"])
async def test_bundled_and_custom_domains(async_mode: bool, domain: str) -> None:
    _, handler = await install(async_mode, blocked_domains={"custom.test"})
    check_action(await dispatch(async_mode, handler, f"https://{domain}/script.js"), async_mode, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("domain", ["doubleclick.net", "sub.doubleclick.net", "doubleclick.net."])
async def test_main_navigation_allows_bundled_domains(async_mode: bool, domain: str) -> None:
    page, handler = await install(async_mode)
    route = await dispatch(async_mode, handler, f"https://{domain}/", navigation=True, frame=page.main_frame)
    check_action(route, async_mode, False)


@pytest.mark.asyncio
@pytest.mark.parametrize("block_ads", [False, True])
@pytest.mark.parametrize("domain", ["doubleclick.net", "sub.doubleclick.net", "custom.test", "custom.test."])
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
        result = handler(route)
        assert result is not None
        await result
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
@pytest.mark.parametrize("second_async", [False, True], ids=["second-sync", "second-async"])
async def test_injections_keep_separate_settings(async_mode: bool, second_async: bool) -> None:
    first_page, first = await install(
        async_mode, blocked_domains={"first.test"}, disable_resources=True, block_private_ips=True
    )
    second_page, second = await install(second_async, block_ads=False, blocked_domains={"second.test"})
    for url, resource_type, first_blocked, second_blocked in (
        ("https://first.test/", "document", True, False),
        ("https://second.test/", "document", False, True),
        ("https://safe.test/image.png", "image", True, False),
        ("http://127.0.0.1/", "document", True, False),
        ("https://doubleclick.net/script.js", "script", True, False),
    ):
        check_action(await dispatch(async_mode, first, url, resource_type), async_mode, first_blocked)
        check_action(await dispatch(second_async, second, url, resource_type), second_async, second_blocked)
    for mode, page, handler in ((async_mode, first_page, first), (second_async, second_page, second)):
        route = await dispatch(mode, handler, "https://doubleclick.net/", navigation=True, frame=page.main_frame)
        check_action(route, mode, False)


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


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{}, {"block_private_ips": False}])
async def test_private_ip_validation_is_optional(
    async_mode: bool, options: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    validator = Mock(side_effect=AssertionError("Validation must be disabled"))
    monkeypatch.setattr("playwright_blocker._blocking.validate_url", validator)
    target, handler = await install(async_mode, block_ads=False, **options)
    target.route.assert_not_called()
    check_action(await dispatch(async_mode, handler, "http://127.0.0.1/"), async_mode, False)
    validator.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "url", "resource_type", "navigation"),
    [
        ({"block_ads": False, "disable_resources": True}, "https://safe.test/image.png", "image", False),
        ({"block_ads": False, "blocked_domains": {"blocked.test"}}, "https://blocked.test/", "document", True),
        ({"block_ads": True}, "https://doubleclick.net/script.js", "script", False),
    ],
)
async def test_rejected_requests_skip_ip_validation(
    async_mode: bool,
    options: dict[str, Any],
    url: str,
    resource_type: str,
    navigation: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    validator = Mock(side_effect=AssertionError("Rejected requests must skip IP validation"))
    resolver = Mock(side_effect=AssertionError("Rejected requests must skip DNS"))
    monkeypatch.setattr("playwright_blocker._blocking.validate_url", validator)
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    page, handler = await install(async_mode, block_private_ips=True, **options)
    route = await dispatch(async_mode, handler, url, resource_type, navigation, page.main_frame)
    check_action(route, async_mode, True)
    validator.assert_not_called()
    resolver.assert_not_called()


@pytest.mark.asyncio
async def test_private_ip_option_installs_a_route(async_mode: bool) -> None:
    target, handler = await install(async_mode, block_ads=False, block_private_ips=True)
    assert isinstance(handler.pattern, Pattern)
    target.route.assert_called_once_with(handler.pattern, handler)
    assert target.route.call_args.args[1] is handler
    if async_mode:
        target.route.assert_awaited_once_with(handler.pattern, handler)
    check_action(await dispatch(async_mode, handler, "https://1.1.1.1/"), async_mode, False)
    target.unroute.assert_not_called()
    target.unroute_all.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest/"])
@pytest.mark.parametrize("kind", ["main", "frame", "resource"])
async def test_private_ips_block_all_request_kinds(async_mode: bool, url: str, kind: str) -> None:
    page, handler = await install(async_mode, block_ads=False, block_private_ips=True)
    route = await dispatch(
        async_mode,
        handler,
        url,
        "fetch" if kind == "resource" else "document",
        navigation=kind != "resource",
        frame=page.main_frame if kind != "frame" else Mock(),
    )
    check_action(route, async_mode, True)


@pytest.mark.asyncio
async def test_ad_navigation_still_validates_the_url(async_mode: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    validator = Mock(wraps=validate_url)
    resolver = Mock(side_effect=AssertionError("Unexpected DNS lookup"))
    monkeypatch.setattr("playwright_blocker._blocking.validate_url", validator)
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    page, handler = await install(async_mode, block_private_ips=True)
    route = await dispatch(async_mode, handler, "https://doubleclick.net/", navigation=True, frame=page.main_frame)
    check_action(route, async_mode, False)
    validator.assert_called_once_with("https://doubleclick.net/")
    resolver.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://localhost/", "https://private.test/", "http://127.0.0.1.test/"])
@pytest.mark.parametrize("kind", ["main", "frame", "resource"])
async def test_hostnames_pass_without_dns(
    async_mode: bool, url: str, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver = Mock(side_effect=AssertionError("Unexpected DNS lookup"))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    page, handler = await install(async_mode, block_ads=False, block_private_ips=True)
    route = await dispatch(
        async_mode,
        handler,
        url,
        "fetch" if kind == "resource" else "document",
        navigation=kind != "resource",
        frame=page.main_frame if kind != "frame" else Mock(),
    )
    check_action(route, async_mode, False)
    resolver.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    ["http://user-secret:password-secret@blocked.test/?token=query-secret", "http://[bad-host/?token=query-secret"],
)
async def test_early_blocks_keep_url_secrets_out_of_logs(
    async_mode: bool, url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(DEBUG, logger="scrapling")
    resolver = Mock(side_effect=AssertionError("Rejected requests must skip DNS"))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    _, handler = await install(async_mode, block_private_ips=True, blocked_domains={"blocked.test"})
    check_action(await dispatch(async_mode, handler, url), async_mode, True)
    resolver.assert_not_called()
    assert caplog.records
    assert all(secret not in caplog.text for secret in (url, "user-secret", "password-secret", "query-secret"))


@pytest.mark.asyncio
@pytest.mark.parametrize("disable_resources", [False, True])
@pytest.mark.parametrize(
    "url",
    [
        "http://user-secret:password-secret@127.0.0.1/?token=query-secret",
        "http://127.0.0.1/?token=query-secret",
        "http://[bad-host/?token=query-secret",
    ],
)
async def test_validation_logs_do_not_expose_urls(
    async_mode: bool, url: str, disable_resources: bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(DEBUG, logger="scrapling")
    _, handler = await install(async_mode, block_ads=False, block_private_ips=True, disable_resources=disable_resources)
    check_action(await dispatch(async_mode, handler, url, "image"), async_mode, True)
    assert caplog.records
    assert all(secret not in caplog.text for secret in (url, "user-secret", "password-secret", "query-secret"))


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://1.1.1.1/", "https://private.test/"])
async def test_async_validation_uses_the_current_thread(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    thread_ids: list[int] = []

    def validate(value: str) -> None:
        thread_ids.append(get_ident())
        validate_url(value)

    monkeypatch.setattr("playwright_blocker._blocking.validate_url", validate)
    _, handler = await install(True, block_ads=False, block_private_ips=True)
    check_action(await dispatch(True, handler, url), True, False)
    assert thread_ids == [get_ident()]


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


@pytest.mark.asyncio
async def test_disable_resources_uses_wildcard_pattern(async_mode: bool) -> None:
    target, handler = await install(async_mode, block_ads=False, disable_resources=True)
    assert handler.pattern == "**/*"
    target.route.assert_called_once_with("**/*", handler)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "matched"),
    [
        ("http://127.0.0.1/", True),
        ("http://127.1/", True),
        ("http://2130706433/", True),
        ("http://0x7f000001/", True),
        ("http://0177.0.0.1/", True),
        ("http://127.0.0.1./", True),
        ("http://[::1]/", True),
        ("http://[fe80::1%25en0]/", True),
        ("http://%31%32%37.0.0.1/", True),
        ("http://１２７.０.０.１/", True),
        ("http://127。0。0。1/", True),
        ("http://127.0.0.1\\@safe.test/", True),
        ("http://[bad-host/?token=secret", True),
        ("http://user:pass@127.0.0.1/", True),
        (f"http://{'a' * 64}.test/", True),
        ("http://a..b/", True),
        ("http://.bad/", True),
        ("https://safe.test/", False),
        ("https://cdn.example.com:8443/app.js?next=http%3A%2F%2F127.0.0.1", False),
        ("https://127.0.0.1.test/", False),
        ("https://xn--bcher-kva.test/", False),
        ("https://safe.test/café?q=1", False),
        ("data:text/plain,127.0.0.1", False),
        ("about:blank", False),
    ],
)
async def test_private_ip_route_pattern_filtering(async_mode: bool, url: str, matched: bool) -> None:
    _, handler = await install(async_mode, block_ads=False, block_private_ips=True)
    assert isinstance(handler.pattern, Pattern)
    assert bool(handler.pattern.search(url)) is matched
