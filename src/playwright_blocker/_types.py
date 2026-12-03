from collections.abc import Awaitable, Callable
from typing import Protocol


class Request(Protocol):
    @property
    def url(self) -> str: ...

    @property
    def resource_type(self) -> str: ...


class SyncRoute(Protocol):
    @property
    def request(self) -> Request: ...

    def abort(self) -> None: ...

    def continue_(self) -> None: ...


class AsyncRoute(Protocol):
    @property
    def request(self) -> Request: ...

    def abort(self) -> Awaitable[None]: ...

    def continue_(self) -> Awaitable[None]: ...


class SyncPage(Protocol):
    @property
    def context(self) -> object: ...

    def route(self, url: str, handler: Callable[[SyncRoute], None]) -> object: ...


class AsyncPage(Protocol):
    @property
    def context(self) -> object: ...

    def route(self, url: str, handler: Callable[[AsyncRoute], Awaitable[None]]) -> Awaitable[object]: ...
