import logging
from collections.abc import Callable
from io import StringIO
from re import fullmatch
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from playwright_blocker import inject, inject_async


@pytest.fixture(autouse=True)
def isolated_loggers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logging.Logger.manager, "loggerDict", {})


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def async_mode(request: pytest.FixtureRequest) -> bool:
    return bool(request.param)


async def install(async_mode: bool, **options: Any) -> Callable[..., Any]:
    target = Mock(context=Mock())
    handler: Callable[..., Any]
    if async_mode:
        target.route = AsyncMock()
        handler = await inject_async(target, block_ads=False, blocked_domains={"ads.test"}, **options)
    else:
        handler = inject(target, block_ads=False, blocked_domains={"ads.test"}, **options)
    target.route.assert_called_once_with(handler.pattern, handler)
    return handler


async def dispatch(async_mode: bool, handler: Callable[..., Any]) -> None:
    route = Mock(request=Mock(url="https://ads.test/ad.js", resource_type="script"))
    if async_mode:
        route.abort = AsyncMock()
        await handler(route)
        route.abort.assert_awaited_once_with()
    else:
        handler(route)
        route.abort.assert_called_once_with()
    route.continue_.assert_not_called()


@pytest.mark.asyncio
async def test_registered_logger_without_handlers_is_selected(async_mode: bool) -> None:
    logger = logging.getLogger("scrapling")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    handler = await install(async_mode)
    with patch.object(logger, "handle", wraps=logger.handle) as handle:
        await dispatch(async_mode, handler)
        handle.assert_called_once()
        record = handle.call_args.args[0]
        assert record.name == "scrapling" and record.levelno == logging.DEBUG
    assert not logger.handlers and logger.level == logging.DEBUG and not logger.propagate
    assert "playwright_blocker" not in logging.Logger.manager.loggerDict


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["scrapling", "playwright_blocker"])
async def test_existing_logger_settings_are_preserved(async_mode: bool, name: str) -> None:
    output = StringIO()
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    stream = logging.StreamHandler(output)
    formatter = logging.Formatter("%(name)s: %(message)s")
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    handler = await install(async_mode)
    await dispatch(async_mode, handler)
    assert output.getvalue() == f'{name}: Blocking request to blocked domain "ads.test" (https://ads.test/ad.js)\n'
    assert logger.handlers == [stream] and stream.formatter is formatter
    assert logger.level == logging.DEBUG and not logger.propagate


@pytest.mark.asyncio
async def test_fallback_defaults_and_repeated_installs(async_mode: bool, capsys: pytest.CaptureFixture[str]) -> None:
    handler = await install(async_mode)
    logger = logging.getLogger("playwright_blocker")
    assert logger.level == logging.INFO and len(logger.handlers) == 1
    assert "scrapling" not in logging.Logger.manager.loggerDict
    await dispatch(async_mode, handler)
    assert capsys.readouterr().err == ""
    logger.info("ready")
    assert fullmatch(r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] INFO: ready\n", capsys.readouterr().err)
    logger.setLevel(logging.DEBUG)
    original = logger.handlers[0]
    handler = await install(async_mode)
    await dispatch(async_mode, handler)
    assert logger.level == logging.DEBUG and logger.handlers == [original]
    output = capsys.readouterr()
    assert not output.out and output.err.count("Blocking request") == 1
    assert '] DEBUG: Blocking request to blocked domain "ads.test" (https://ads.test/ad.js)\n' in output.err


@pytest.mark.asyncio
async def test_placeholder_is_not_an_existing_logger(async_mode: bool) -> None:
    logging.getLogger("scrapling.child")
    assert isinstance(logging.Logger.manager.loggerDict["scrapling"], logging.PlaceHolder)
    handler = await install(async_mode)
    logger = logging.getLogger("playwright_blocker")
    logger.setLevel(logging.DEBUG)
    with patch.object(logger, "handle", wraps=logger.handle) as handle:
        await dispatch(async_mode, handler)
        handle.assert_called_once()
        assert handle.call_args.args[0].name == "playwright_blocker"
    assert isinstance(logging.Logger.manager.loggerDict["scrapling"], logging.PlaceHolder)


@pytest.mark.asyncio
async def test_logger_registered_after_an_earlier_install_is_selected(async_mode: bool) -> None:
    first = await install(async_mode)
    fallback = logging.getLogger("playwright_blocker")
    fallback.setLevel(logging.DEBUG)
    with patch.object(fallback, "handle", wraps=fallback.handle) as fallback_handle:
        await dispatch(async_mode, first)
        logger = logging.getLogger("scrapling")
        logger.setLevel(logging.DEBUG)
        second = await install(async_mode)
        with patch.object(logger, "handle", wraps=logger.handle) as handle:
            await dispatch(async_mode, second)
            await dispatch(async_mode, first)
            handle.assert_called_once()
            assert handle.call_args.args[0].name == "scrapling"
        assert fallback_handle.call_count == 2


@pytest.mark.asyncio
async def test_logger_argument_is_removed(async_mode: bool) -> None:
    with pytest.raises(TypeError, match="logger"):
        await install(async_mode, logger=logging.getLogger("custom"))
