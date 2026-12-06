from collections.abc import Awaitable, Callable, Iterable
from logging import INFO, Formatter, Logger, StreamHandler, getLogger
from urllib.parse import urlsplit

from ._types import AsyncPage, AsyncRoute, Request, SyncPage, SyncRoute
from ._validation import validate_url

EXTRA_RESOURCES = frozenset(
    {"font", "image", "media", "beacon", "object", "imageset", "texttrack", "websocket", "csp_report", "stylesheet"}
)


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
        self._custom_domains = frozenset(blocked_domains or ())
        self._domains = self._custom_domains
        if block_ads:
            from ._domains import AD_DOMAINS

            self._domains = AD_DOMAINS | self._custom_domains if self._custom_domains else AD_DOMAINS
        self._disable_resources = disable_resources
        self._block_private_ips = block_private_ips
        self._logger = self._get_logger()
        self.enabled = bool(disable_resources or self._domains or block_private_ips)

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

    def handle(self, route: SyncRoute) -> None:
        if self._blocked(route.request):
            route.abort()
        else:
            route.fallback()

    async def handle_async(self, route: AsyncRoute) -> None:
        if self._blocked(route.request):
            await route.abort()
        else:
            await route.fallback()


def inject(
    page: SyncPage,
    *,
    block_ads: bool = True,
    blocked_domains: Iterable[str] | None = None,
    disable_resources: bool = False,
    block_private_ips: bool = False,
) -> Callable[[SyncRoute], None]:
    """Install blocking on a sync page and return its removable route handler."""
    blocker = _Blocker(page, block_ads, blocked_domains, disable_resources, block_private_ips)
    handler = blocker.handle
    if blocker.enabled:
        page.route("**/*", handler)
    return handler


async def inject_async(
    page: AsyncPage,
    *,
    block_ads: bool = True,
    blocked_domains: Iterable[str] | None = None,
    disable_resources: bool = False,
    block_private_ips: bool = False,
) -> Callable[[AsyncRoute], Awaitable[None]]:
    """Install blocking on an async page and return its removable route handler."""
    blocker = _Blocker(page, block_ads, blocked_domains, disable_resources, block_private_ips)
    handler = blocker.handle_async
    if blocker.enabled:
        await page.route("**/*", handler)
    return handler
