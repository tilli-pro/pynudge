"""Fixtures that run one test against both clients."""

import asyncio
import inspect
from collections.abc import Callable
from typing import Any

import pytest

from pynudge._client import AsyncNudgeClient, NudgeClient
from pynudge._transport import NudgeRequest, NudgeResponse

Handler = Callable[[NudgeRequest], NudgeResponse]


class _SyncTransport:
    def __init__(self, handler: Handler) -> None:
        self._handler = handler

    def request(self, request: NudgeRequest) -> NudgeResponse:
        return self._handler(request)


class _AsyncTransport:
    def __init__(self, handler: Handler) -> None:
        self._handler = handler

    async def request(self, request: NudgeRequest) -> NudgeResponse:
        return self._handler(request)


class _Blocking:
    """An async client, or one of its namespaces, with every coroutine method run to its end."""

    def __init__(self, target: object) -> None:
        self._target = target

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._target, name)
        if inspect.iscoroutinefunction(value):
            return lambda *args, **kwargs: asyncio.run(value(*args, **kwargs))
        return value if callable(value) else _Blocking(value)


@pytest.fixture(params=["sync", "async"])
def make_client(request: pytest.FixtureRequest) -> Callable[..., Any]:
    """`make_client(handler, **client_options)`: a client whose methods are all synchronous.

    Tests that use it must not be coroutines.
    """

    def make(handler: Handler, **options: Any) -> Any:
        options = {"api_key": "test-api-key", **options}
        if request.param == "sync":
            return NudgeClient(transport=_SyncTransport(handler), **options)
        return _Blocking(AsyncNudgeClient(transport=_AsyncTransport(handler), **options))

    return make
