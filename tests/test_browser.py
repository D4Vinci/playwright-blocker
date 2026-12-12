import socket
from collections.abc import Iterator
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from threading import Thread
from typing import Any
from unittest.mock import Mock

import pytest

from playwright_blocker import inject, inject_async


@pytest.fixture
def site() -> Iterator[tuple[str, list[str]]]:
    received: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received.append(self.path)
            if self.path in ("/", "/removed.html", "/main.html"):
                scripts = (
                    '<script src="http://doubleclick.net:{port}/ad.js"></script>'
                    '<script src="http://sub.doubleclick.net:{port}/subad.js"></script>'
                    if self.path != "/removed.html"
                    else ""
                )
                frame = '<iframe src="/frame.html"></iframe>' if self.path == "/main.html" else ""
                body = (
                    '<!DOCTYPE html><html><head><link rel="icon" href="data:,">'
                    '<link rel="stylesheet" href="/style.css"></head><body>'
                    '<img src="/image.svg" alt="test">'
                    + frame
                    + scripts
                    + '<script src="http://ads.test:{port}/custom.js"></script>'
                    '<script src="http://notads.test:{port}/allowed.js"></script>'
                    "</body></html>"
                ).format(port=server.server_port)
                content_type = "text/html"
            elif self.path.endswith(".js"):
                body = f"document.body.dataset.loaded = (document.body.dataset.loaded || '') + {self.path!r} + ',';"
                content_type = "application/javascript"
            elif self.path.endswith(".css"):
                body, content_type = "body { color: green; }", "text/css"
            else:
                body, content_type = '<svg xmlns="http://www.w3.org/2000/svg"/>', "image/svg+xml"
            encoded = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


LAUNCH_ARGS = [
    "--no-proxy-server",
    "--host-resolver-rules=MAP *.test 127.0.0.1, MAP doubleclick.net 127.0.0.1, MAP *.doubleclick.net 127.0.0.1",
]


def check_blocked(received: list[str], failed: list[str], loaded: str | None) -> None:
    assert set(received) == {"/", "/allowed.js"}
    assert loaded == "/allowed.js,"
    for path in ("/ad.js", "/subad.js", "/custom.js", "/style.css", "/image.svg"):
        assert any(url.endswith(path) for url in failed), (path, failed)


def check_removed(received: list[str], loaded: str | None) -> None:
    assert set(received) == {"/removed.html", "/custom.js", "/allowed.js", "/style.css", "/image.svg"}
    assert loaded == "/custom.js,/allowed.js,"


def record_failure(failed: list[str], request: Any) -> None:
    failed.append(request.url)


def fulfill_page(route: Any, body: str) -> Any:
    return route.fulfill(content_type="text/html", body=f"<body>{body}</body>")


@pytest.mark.browser
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
def test_sync_browser_blocking_and_removal(backend: str, site: tuple[str, list[str]]) -> None:
    url, received = site
    failed: list[str] = []
    with import_module(f"{backend}.sync_api").sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=LAUNCH_ARGS)
        try:
            context = browser.new_context(service_workers="block")
            for block_ads in (False, True):
                with pytest.raises(TypeError, match="Expected a Playwright-compatible Page"):
                    inject(context, block_ads=block_ads)
            page = context.new_page()
            handler = inject(page, blocked_domains={"ads.test"}, disable_resources=True)
            page.on("requestfailed", partial(record_failure, failed))
            page.goto(url, wait_until="networkidle")
            check_blocked(received, failed, page.locator("body").get_attribute("data-loaded"))
            other_page = context.new_page()
            received.clear()
            other_page.goto(f"{url}/removed.html", wait_until="networkidle")
            check_removed(received, other_page.locator("body").get_attribute("data-loaded"))
            other_page.close()
            page.unroute(handler.pattern, handler)
            received.clear()
            page.goto(f"{url}/removed.html", wait_until="networkidle")
            check_removed(received, page.locator("body").get_attribute("data-loaded"))
            context.close()
        finally:
            browser.close()


@pytest.mark.browser
@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
async def test_async_browser_blocking_and_removal(backend: str, site: tuple[str, list[str]]) -> None:
    url, received = site
    failed: list[str] = []
    async with import_module(f"{backend}.async_api").async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=LAUNCH_ARGS)
        try:
            context = await browser.new_context(service_workers="block")
            for block_ads in (False, True):
                with pytest.raises(TypeError, match="Expected a Playwright-compatible Page"):
                    await inject_async(context, block_ads=block_ads)
            page = await context.new_page()
            handler = await inject_async(page, blocked_domains={"ads.test"}, disable_resources=True)
            page.on("requestfailed", partial(record_failure, failed))
            await page.goto(url, wait_until="networkidle")
            check_blocked(received, failed, await page.locator("body").get_attribute("data-loaded"))
            other_page = await context.new_page()
            received.clear()
            await other_page.goto(f"{url}/removed.html", wait_until="networkidle")
            check_removed(received, await other_page.locator("body").get_attribute("data-loaded"))
            await other_page.close()
            await page.unroute(handler.pattern, handler)
            received.clear()
            await page.goto(f"{url}/removed.html", wait_until="networkidle")
            check_removed(received, await page.locator("body").get_attribute("data-loaded"))
            await context.close()
        finally:
            await browser.close()


@pytest.mark.browser
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
@pytest.mark.parametrize("block_private_ips", [False, True])
def test_sync_allowed_requests_reach_context_routes(
    backend: str, block_private_ips: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver = Mock(side_effect=AssertionError("Unexpected DNS lookup"))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    with import_module(f"{backend}.sync_api").sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            context = browser.new_context(service_workers="block")
            context.route("**/*", partial(fulfill_page, body="Mocked"))
            page = context.new_page()
            inject(page, block_private_ips=block_private_ips)
            page.goto("https://wait.test/", timeout=5000)
            assert page.locator("body").inner_text() == "Mocked"
            resolver.assert_not_called()
        finally:
            browser.close()


@pytest.mark.browser
@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
@pytest.mark.parametrize("block_private_ips", [False, True])
async def test_async_allowed_requests_reach_context_routes(
    backend: str, block_private_ips: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolver = Mock(side_effect=AssertionError("Unexpected DNS lookup"))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    async with import_module(f"{backend}.async_api").async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(service_workers="block")
            await context.route("**/*", partial(fulfill_page, body="Mocked"))
            page = await context.new_page()
            await inject_async(page, block_private_ips=block_private_ips)
            await page.goto("https://wait.test/", timeout=5000)
            assert await page.locator("body").inner_text() == "Mocked"
            resolver.assert_not_called()
        finally:
            await browser.close()


@pytest.fixture
def private_listener() -> Iterator[tuple[str, socket.socket]]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(0.1)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/", listener


@pytest.mark.browser
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
def test_sync_private_ip_blocking_and_removal(backend: str, private_listener: tuple[str, socket.socket]) -> None:
    url, listener = private_listener
    api = import_module(f"{backend}.sync_api")
    with api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=LAUNCH_ARGS)
        try:
            context = browser.new_context(service_workers="block")
            page = context.new_page()
            handler = inject(page, block_ads=False, block_private_ips=True)
            with pytest.raises(api.Error, match="net::ERR_FAILED"):
                page.goto(url, timeout=5000)
            with pytest.raises(socket.timeout):
                with listener.accept()[0]:
                    pass
            page.unroute(handler.pattern, handler)
            context.route("**/*", partial(fulfill_page, body="Removed"))
            page.goto(url, timeout=5000)
            assert page.locator("body").inner_text() == "Removed"
        finally:
            browser.close()


@pytest.mark.browser
@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
async def test_async_private_ip_blocking_and_removal(backend: str, private_listener: tuple[str, socket.socket]) -> None:
    url, listener = private_listener
    api = import_module(f"{backend}.async_api")
    async with api.async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=LAUNCH_ARGS)
        try:
            context = await browser.new_context(service_workers="block")
            page = await context.new_page()
            handler = await inject_async(page, block_ads=False, block_private_ips=True)
            with pytest.raises(api.Error, match="net::ERR_FAILED"):
                await page.goto(url, timeout=5000)
            with pytest.raises(socket.timeout):
                with listener.accept()[0]:
                    pass
            await page.unroute(handler.pattern, handler)
            await context.route("**/*", partial(fulfill_page, body="Removed"))
            await page.goto(url, timeout=5000)
            assert await page.locator("body").inner_text() == "Removed"
        finally:
            await browser.close()


@pytest.mark.browser
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
@pytest.mark.parametrize("host", ["doubleclick.net", "sub.doubleclick.net"])
def test_sync_ad_site_navigation(backend: str, host: str, site: tuple[str, list[str]]) -> None:
    url, received = site
    url = url.replace("127.0.0.1", host) + "/main.html"
    failed: list[str] = []
    api = import_module(f"{backend}.sync_api")
    with api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=LAUNCH_ARGS)
        try:
            context = browser.new_context(service_workers="block")
            page = context.new_page()
            inject(page, blocked_domains={"ads.test"})
            page.on("requestfailed", partial(record_failure, failed))
            page.goto(url, wait_until="networkidle", timeout=5000)
            assert set(received) == {"/main.html", "/allowed.js"}
            assert page.locator("body").get_attribute("data-loaded") == "/allowed.js,"
            assert len(failed) == 6
            for path in ("/ad.js", "/subad.js", "/custom.js", "/style.css", "/image.svg", "/frame.html"):
                assert any(request.endswith(path) for request in failed), (path, failed)
            received.clear()
            other_page = context.new_page()
            inject(other_page, blocked_domains={"doubleclick.net"})
            with pytest.raises(api.Error, match="net::ERR_FAILED"):
                other_page.goto(url, timeout=5000)
            assert not received
        finally:
            browser.close()


@pytest.mark.browser
@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["playwright", "patchright"])
@pytest.mark.parametrize("host", ["doubleclick.net", "sub.doubleclick.net"])
async def test_async_ad_site_navigation(backend: str, host: str, site: tuple[str, list[str]]) -> None:
    url, received = site
    url = url.replace("127.0.0.1", host) + "/main.html"
    failed: list[str] = []
    api = import_module(f"{backend}.async_api")
    async with api.async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=LAUNCH_ARGS)
        try:
            context = await browser.new_context(service_workers="block")
            page = await context.new_page()
            await inject_async(page, blocked_domains={"ads.test"})
            page.on("requestfailed", partial(record_failure, failed))
            await page.goto(url, wait_until="networkidle", timeout=5000)
            assert set(received) == {"/main.html", "/allowed.js"}
            assert await page.locator("body").get_attribute("data-loaded") == "/allowed.js,"
            assert len(failed) == 6
            for path in ("/ad.js", "/subad.js", "/custom.js", "/style.css", "/image.svg", "/frame.html"):
                assert any(request.endswith(path) for request in failed), (path, failed)
            received.clear()
            other_page = await context.new_page()
            await inject_async(other_page, blocked_domains={"doubleclick.net"})
            with pytest.raises(api.Error, match="net::ERR_FAILED"):
                await other_page.goto(url, timeout=5000)
            assert not received
        finally:
            await browser.close()
