from collections.abc import Iterable
from functools import lru_cache
from logging import INFO, Formatter, Logger, StreamHandler, getLogger
from re import IGNORECASE, Pattern, compile as re_compile, escape as re_escape
from typing import cast
from urllib.parse import urlsplit

from ._types import AsyncPage, AsyncRoute, AsyncRouteHandler, Request, SyncPage, SyncRoute, SyncRouteHandler
from ._validation import validate_url

EXTRA_RESOURCES = frozenset(
    {"font", "image", "media", "beacon", "object", "imageset", "texttrack", "websocket", "csp_report", "stylesheet"}
)

_IP_OR_INVALID_HOST = (
    r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}\.?(?:[:/?#\\]|$)"
    r"|[^/?#]*[^a-z0-9.:/?#-]"
    r"|[^/?#]*\.\."
    r"|\."
    r"|[^/?#]*[^./:?#\\]{64}"
)


@lru_cache(maxsize=1)
def _ad_domains_alt() -> str:
    from ._domains import AD_DOMAINS

    return "|".join(re_escape(domain) for domain in sorted(AD_DOMAINS))


@lru_cache(maxsize=64)
def _compile_route_pattern(
    block_ads: bool,
    custom_domains: frozenset[str],
    block_private_ips: bool,
) -> Pattern[str]:
    parts: list[str] = []
    domain_alts: list[str] = []
    if block_ads:
        domain_alts.append(_ad_domains_alt())
    if custom_domains:
        domain_alts.append("|".join(re_escape(domain) for domain in sorted(custom_domains)))
    if domain_alts:
        parts.append(rf"(?:[^/?#\\]*\.)?(?:{'|'.join(domain_alts)})\.?(?:[:/?#\\]|$)")
        if not block_private_ips:
            parts.append(r"[^/?#]*\[")
    if block_private_ips:
        parts.append(_IP_OR_INVALID_HOST)
    return re_compile(rf"^[^/\\]+[/\\]{{2}}(?:[^/@?#\\]*@)?(?:{'|'.join(parts)})", IGNORECASE)


class _Blocker:
    def __init__(
        self,
        page: SyncPage | AsyncPage,
        block_ads: bool,
        blocked_domains: Iterable[str] | None,
        disable_resources: bool,
        block_private_ips: bool,
    ) -> None:
        if getattr(page, "context", None) is None or not callable(getattr(page, "route", None)):
            raise TypeError("Expected a Playwright-compatible Page.")
        self._page = page
        self._block_ads = block_ads
        self._custom_domains = frozenset(domain for domain in (blocked_domains or ()) if domain)
        self._domains = self._custom_domains
        if block_ads:
            from ._domains import AD_DOMAINS

            self._domains = AD_DOMAINS | self._custom_domains if self._custom_domains else AD_DOMAINS
        self._disable_resources = disable_resources
        self._block_private_ips = block_private_ips
        self._logger = self._get_logger()
        self.enabled = bool(disable_resources or self._domains or block_private_ips)
        self.pattern: str | Pattern[str] = (
            "**/*"
            if disable_resources or not self.enabled
            else _compile_route_pattern(block_ads, self._custom_domains, block_private_ips)
        )

    @staticmethod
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

    @staticmethod
    def _is_domain_blocked(hostname: str, domains: frozenset[str]) -> bool:
        if hostname in domains:
            return True
        idx = hostname.find(".")
        while idx != -1:
            suffix = hostname[idx + 1 :]
            if "." in suffix and suffix in domains:
                return True
            idx = hostname.find(".", idx + 1)
        return False

    def _navigates(self, request: Request) -> bool:
        try:
            return request.is_navigation_request() and request.frame == self._page.main_frame
        except Exception:
            return False

    def _blocked(self, request: Request) -> bool:
        if self._disable_resources and request.resource_type in EXTRA_RESOURCES:
            self._logger.debug(
                'Blocking background resource "%s" of type "%s"',
                "<redacted>" if self._block_private_ips else request.url,
                request.resource_type,
            )
            return True
        domains = self._custom_domains if self._block_ads and self._navigates(request) else self._domains
        if domains:
            try:
                hostname = (urlsplit(request.url).hostname or "").removesuffix(".")
            except ValueError:
                self._logger.debug("Blocking invalid request URL.")
                return True
            if self._is_domain_blocked(hostname, domains):
                self._logger.debug(
                    'Blocking request to blocked domain "%s" (%s)',
                    hostname,
                    "<redacted>" if self._block_private_ips else request.url,
                )
                return True
        if self._block_private_ips:
            try:
                validate_url(request.url)
            except ValueError as error:
                self._logger.debug("Blocking unsafe request: %s", error)
                return True
        return False

    def make_sync_handler(self) -> SyncRouteHandler:
        def handle(route: SyncRoute) -> None:
            if self._blocked(route.request):
                route.abort()
            else:
                route.fallback()

        handler = cast(SyncRouteHandler, handle)
        handler.pattern = self.pattern
        return handler

    def make_async_handler(self) -> AsyncRouteHandler:
        async def handle(route: AsyncRoute) -> None:
            if self._blocked(route.request):
                await route.abort()
            else:
                await route.fallback()

        handler = cast(AsyncRouteHandler, handle)
        handler.pattern = self.pattern
        return handler


def inject(
    page: SyncPage,
    *,
    block_ads: bool = True,
    blocked_domains: Iterable[str] | None = None,
    disable_resources: bool = False,
    block_private_ips: bool = False,
) -> SyncRouteHandler:
    """Install blocking on a sync page and return its removable route handler."""
    blocker = _Blocker(page, block_ads, blocked_domains, disable_resources, block_private_ips)
    handler = blocker.make_sync_handler()
    if blocker.enabled:
        page.route(blocker.pattern, handler)
    return handler


async def inject_async(
    page: AsyncPage,
    *,
    block_ads: bool = True,
    blocked_domains: Iterable[str] | None = None,
    disable_resources: bool = False,
    block_private_ips: bool = False,
) -> AsyncRouteHandler:
    """Install blocking on an async page and return its removable route handler."""
    blocker = _Blocker(page, block_ads, blocked_domains, disable_resources, block_private_ips)
    handler = blocker.make_async_handler()
    if blocker.enabled:
        await page.route(blocker.pattern, handler)
    return handler
