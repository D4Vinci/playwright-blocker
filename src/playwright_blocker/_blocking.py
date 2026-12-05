from collections.abc import Awaitable, Callable, Iterable
from logging import INFO, Formatter, Logger, StreamHandler, getLogger
from urllib.parse import urlparse

from ._types import AsyncPage, AsyncRoute, Request, SyncPage, SyncRoute

EXTRA_RESOURCES = frozenset(
    {"font", "image", "media", "beacon", "object", "imageset", "texttrack", "websocket", "csp_report", "stylesheet"}
)


def _validate_page(page: SyncPage | AsyncPage) -> None:
    if getattr(page, "context", None) is None or not callable(getattr(page, "route", None)):
        raise TypeError("Expected a Playwright-compatible Page.")


def _get_logger() -> Logger:
    if isinstance(Logger.manager.loggerDict.get("scrapling"), Logger):
        return getLogger("scrapling")
    logger = getLogger("playwright_blocker")
    if not logger.handlers:
        logger.setLevel(INFO)
        handler = StreamHandler()
        handler.setFormatter(Formatter("[%(asctime)s] %(levelname)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(handler)
    return logger


def _is_domain_blocked(hostname: str, domains: frozenset[str]) -> bool:
    """Check if a hostname matches any blocked domain using O(1) frozenset lookups.

    Walks up the hostname's suffix chain: for "tracker.ads.doubleclick.net",
    checks "tracker.ads.doubleclick.net", "ads.doubleclick.net", "doubleclick.net".

    :param hostname: The hostname to check.
    :param domains: A frozenset of blocked domain names.
    :return: True if the hostname or any of its parent domains is in the blocked set.
    """
    if hostname in domains:
        return True
    idx = hostname.find(".")
    while idx != -1:
        suffix = hostname[idx + 1 :]
        if "." in suffix and suffix in domains:
            return True
        idx = hostname.find(".", idx + 1)
    return False


def _domains(block_ads: bool, blocked_domains: Iterable[str] | None) -> frozenset[str]:
    domains = frozenset(blocked_domains or ())
    if block_ads:
        from ._domains import AD_DOMAINS

        domains |= AD_DOMAINS
    return domains


def _navigates(route: SyncRoute | AsyncRoute, page: SyncPage | AsyncPage) -> bool:
    try:
        return route.request.is_navigation_request() and route.request.frame == page.main_frame
    except Exception:
        return False


def _blocked(request: Request, disable_resources: bool, domains: frozenset[str], logger: Logger) -> bool:
    if disable_resources and request.resource_type in EXTRA_RESOURCES:
        logger.debug(f'Blocking background resource "{request.url}" of type "{request.resource_type}"')
        return True
    if domains and _is_domain_blocked(hostname := urlparse(request.url).hostname or "", domains):
        logger.debug(f'Blocking request to blocked domain "{hostname}" ({request.url})')
        return True
    return False


def inject(
    page: SyncPage,
    *,
    block_ads: bool = True,
    blocked_domains: Iterable[str] | None = None,
    disable_resources: bool = False,
) -> Callable[[SyncRoute], None]:
    """Install blocking on a sync page and return its removable route handler."""
    _validate_page(page)
    custom_domains = frozenset(blocked_domains or ())
    domains = _domains(block_ads, custom_domains)
    log = _get_logger()

    def handler(route: SyncRoute) -> None:
        if _blocked(route.request, disable_resources, custom_domains if _navigates(route, page) else domains, log):
            route.abort()
        else:
            route.fallback()

    if disable_resources or domains:
        page.route("**/*", handler)
    return handler


async def inject_async(
    page: AsyncPage,
    *,
    block_ads: bool = True,
    blocked_domains: Iterable[str] | None = None,
    disable_resources: bool = False,
) -> Callable[[AsyncRoute], Awaitable[None]]:
    """Install blocking on an async page and return its removable route handler."""
    _validate_page(page)
    custom_domains = frozenset(blocked_domains or ())
    domains = _domains(block_ads, custom_domains)
    log = _get_logger()

    async def handler(route: AsyncRoute) -> None:
        if _blocked(route.request, disable_resources, custom_domains if _navigates(route, page) else domains, log):
            await route.abort()
        else:
            await route.fallback()

    if disable_resources or domains:
        await page.route("**/*", handler)
    return handler
