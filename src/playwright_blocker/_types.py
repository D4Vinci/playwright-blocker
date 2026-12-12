from collections.abc import Awaitable, Callable
from re import Pattern
from typing import Protocol


class Request(Protocol):
    @property
    def url(self) -> str: ...

    @property
    def resource_type(self) -> str: ...

    @property
    def frame(self) -> object: ...

    def is_navigation_request(self) -> bool: ...


class SyncRoute(Protocol):
    @property
    def request(self) -> Request: ...

    def abort(self) -> None: ...

    def fallback(self) -> None: ...


class AsyncRoute(Protocol):
    @property
    def request(self) -> Request: ...

    def abort(self) -> Awaitable[None]: ...

    def fallback(self) -> Awaitable[None]: ...


class SyncRouteHandler(Protocol):
    pattern: str | Pattern[str]

    def __call__(self, route: SyncRoute) -> None: ...


class AsyncRouteHandler(Protocol):
    pattern: str | Pattern[str]

    def __call__(self, route: AsyncRoute) -> Awaitable[None]: ...


class SyncPage(Protocol):
    @property
    def context(self) -> object: ...

    @property
    def main_frame(self) -> object: ...

    def route(self, url: str | Pattern[str], handler: Callable[[SyncRoute], None]) -> object: ...


class AsyncPage(Protocol):
    @property
    def context(self) -> object: ...

    @property
    def main_frame(self) -> object: ...

    def route(self, url: str | Pattern[str], handler: Callable[[AsyncRoute], Awaitable[None]]) -> Awaitable[object]: ...
