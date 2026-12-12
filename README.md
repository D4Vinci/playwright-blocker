# playwright-blocker

A plugin library for any Playwright-based library that allows blocking ads, domains, and resource types through injectors. Supports sync and async pages, with optional IP checks to reduce SSRF risk.

This library was ported from the blocking code inside [Scrapling](https://github.com/D4Vinci/Scrapling).

## Install

Requires Python 3.10 or newer.

```bash
python -m pip install playwright-blocker
```

## Sync

```python
from playwright.sync_api import sync_playwright
from playwright_blocker import inject

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    try:
        context = browser.new_context(service_workers="block")
        page = context.new_page()
        inject(page)
        page.goto("https://example.com")
        print(page.title())
    finally:
        browser.close()
```

## Async

```python
import asyncio

from playwright.async_api import async_playwright
from playwright_blocker import inject_async


async def main():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            context = await browser.new_context(service_workers="block")
            page = await context.new_page()
            await inject_async(page)
            await page.goto("https://example.com")
            print(await page.title())
        finally:
            await browser.close()


asyncio.run(main())
```

## Options

Pass the page first and options by name.

| Argument            | Default | Effect                                                                   |
|---------------------|---------|--------------------------------------------------------------------------|
| `block_ads`         | `True`  | Block the bundled ad and tracking domains.                               |
| `blocked_domains`   | `None`  | Add domain names to block. Accepts a set or another iterable of strings. |
| `disable_resources` | `False` | Block the resource types listed below.                                   |
| `block_private_ips` | `False` | Block unsafe IP addresses written in intercepted URLs.                   |

Blocked requests are logged at `DEBUG` level.

```python
handler = inject(
    page,
    blocked_domains={"ads.example.com", "tracker.example.net"},
    disable_resources=True,
)
```

To remove the installed route later, call `page.unroute(handler.pattern, handler)` (or `await page.unroute(handler.pattern, handler)` in async code).

Use lowercase hostnames without a scheme, path or port. Domain rules include subdomains.

Bundled ad domains are allowed for main-page navigation. Explicit `blocked_domains` apply to all requests.

`disable_resources=True` blocks these resource types: `font`, `image`, `media`, `beacon`, `object`, `imageset`, `texttrack`, `websocket`, `csp_report`, and `stylesheet`. These rules apply to HTTP routes; they do not intercept WebSocket connections.

To use only your own domains, pass `block_ads=False`.

## IP checks

`block_private_ips=True` blocks non-public IP addresses written in intercepted request URLs. Checks use `netaddr` without DNS lookups or target connections.

```python
handler = inject(page, block_ads=False, block_private_ips=True)
```

Use the same check without Playwright:

```python
from playwright_blocker import validate_url

validate_url("https://1.1.1.1")
```

`validate_url(url)` checks only the host IP. Pass a valid, normalized absolute URL. It returns `None` or raises `ValueError` for a blocked IP or an unreadable host.

Hostnames, including `localhost` and names that resolve to private IPs, pass this check.

[Page routes](https://playwright.dev/python/docs/api/class-page#page-route) do not cover HTTP redirect targets, initial popup requests, or Service Worker traffic.

Use `service_workers="block"` and enforce destination IP rules with a firewall or proxy for SSRF protection across DNS and redirects.

## Development

```bash
python -m pip install -e ".[test,dev]"
python -m playwright install chromium
python -m patchright install chromium
python -m pytest
mypy src tests
pyright src tests
ruff check .
ruff format --check .
python -m build
python -m twine check dist/*
```

## Domain list and license

The bundled domains were extracted from [Peter Lowe's ad and tracking server list](https://pgl.yoyo.org/adservers/), using its [plain hostname format](https://pgl.yoyo.org/adservers/serverlist.php?hostformat=plain&showintro=0&startyear=2000&mimetype=plaintext).

The code is under the [BSD 3-Clause license](LICENSE).

---
<div align="center"><small>Designed & crafted with ❤️ by Karim Shoair.</small></div><br>
