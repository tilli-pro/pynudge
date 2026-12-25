"""What passes between the client and a transport."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Generic, Literal, Protocol, TypeVar

from pynudge._errors import Channel


@dataclass(frozen=True, slots=True)
class NudgeFormPart:
    """One multipart/form-data part: a value, or a file with the last three fields."""

    name: str
    value: str | None = None
    filename: str | None = None
    content_type: str | None = None
    content: bytes | None = None


@dataclass(frozen=True, slots=True)
class NudgeRequest:
    operation: str
    method: Literal["GET", "POST"]
    path: str
    query: Mapping[str, str] | None = None
    json: object | None = None  # never together with form
    form: tuple[NudgeFormPart, ...] | None = None
    timeout: float = 10.0  # seconds


@dataclass(frozen=True, slots=True)
class NudgeResponse:
    status: int
    headers: Mapping[str, str]  # lower-case names
    body: object  # parsed JSON, else text, else None


class Transport(Protocol):
    """Moves bytes and never judges a status.

    It signals no response by raising: `TimeoutError` means "timeout", any other `Exception`
    means "network".
    """

    def request(self, request: NudgeRequest) -> NudgeResponse: ...


class AsyncTransport(Protocol):
    """`Transport` for the async client."""

    async def request(self, request: NudgeRequest) -> NudgeResponse: ...


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Operation(Generic[T]):
    """One validated call: what to send, and how to read a success."""

    request: NudgeRequest
    read: Callable[[NudgeResponse], T | None]  # None means "cannot prove success"
    replay_safe: bool = True
    requested_channel: Channel | None = None  # the channel of a single-channel send
