"""The sync and async clients: build an operation, move it, judge and read the answer."""

import inspect
from collections.abc import Awaitable, Mapping, Sequence
from datetime import datetime
from typing import Protocol, Self, TypeVar

import httpx

from pynudge._classify import classify_no_response, classify_response
from pynudge._errors import Channel, NudgeError
from pynudge._http import AsyncHttpTransport, HttpTransport, check_connection_options
from pynudge._preferences import (
    PreferenceChange,
    RecipientPreference,
    preferences_lookup_operation,
    preferences_update_operation,
)
from pynudge._send import Recipient, SendResult, send_operation
from pynudge._stats import (
    NotificationDetails,
    NotificationLogPage,
    stats_details_operation,
    stats_list_operation,
)
from pynudge._transport import AsyncTransport, NudgeResponse, Operation, Transport
from pynudge._validate import fail, require_timeout
from pynudge._wire import SendChannel

_DEFAULT_TIMEOUT = 10.0  # seconds

T = TypeVar("T")


class _Run(Protocol):
    def __call__(self, operation: Operation[T]) -> T: ...


class _AsyncRun(Protocol):
    def __call__(self, operation: Operation[T]) -> Awaitable[T]: ...


def _check_options(
    api_key: object, base_url: object, timeout: object, http_client: object, transport: object
) -> None:
    operation = "NudgeClient"
    # Checked here too, because a supplied transport never sees the key or the URL.
    check_connection_options(operation, api_key, base_url)
    # None means "the client's own" in a call, and here there is nothing to fall back on.
    if timeout is None:
        fail(operation)
    require_timeout(timeout, operation)
    if http_client is not None and transport is not None:
        fail(operation)


def _call_timeout(per_call: float | None, default: float, operation: str) -> float:
    require_timeout(per_call, operation)
    return default if per_call is None else float(per_call)


def _finish(operation: Operation[T], response: object) -> T:
    """Judge and read what the transport returned, which a caller's own can get wrong."""
    name = operation.request.operation
    if not isinstance(response, NudgeResponse):
        if inspect.iscoroutine(response):  # an async transport given to the sync client
            response.close()  # or Python warns that it was never awaited
        raise NudgeError(code="network", operation=name, replay_safe=operation.replay_safe)
    error = classify_response(
        name,
        response,
        replay_safe=operation.replay_safe,
        requested_channel=operation.requested_channel,
    )
    if error is not None:
        raise error
    value = operation.read(response)
    if value is None:
        raise NudgeError(
            code="server",
            operation=name,
            status=response.status,
            replay_safe=operation.replay_safe,
        )
    return value


class Stats:
    """The notification log."""

    def __init__(self, run: _Run, timeout: float) -> None:
        self._run = run
        self._timeout = timeout

    def list(
        self,
        *,
        channel: Channel,
        time_zone: str,
        notification_log_id: str | None = None,
        recipient_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        status: int | None = None,
        from_: datetime | None = None,
        to: datetime | None = None,
        skip: int | None = None,
        top: int | None = None,
        timeout: float | None = None,
    ) -> NotificationLogPage:
        return self._run(
            stats_list_operation(
                channel=channel,
                time_zone=time_zone,
                notification_log_id=notification_log_id,
                recipient_id=recipient_id,
                email=email,
                phone=phone,
                status=status,
                from_=from_,
                to=to,
                skip=skip,
                top=top,
                timeout=_call_timeout(timeout, self._timeout, "stats.list"),
            )
        )

    def details(
        self,
        *,
        channel: SendChannel,
        notification_log_id: str,
        timeout: float | None = None,
    ) -> NotificationDetails:
        return self._run(
            stats_details_operation(
                channel=channel,
                notification_log_id=notification_log_id,
                timeout=_call_timeout(timeout, self._timeout, "stats.details"),
            )
        )


class Preferences:
    """A recipient's preferences."""

    def __init__(self, run: _Run, timeout: float) -> None:
        self._run = run
        self._timeout = timeout

    def get(
        self,
        *,
        recipient_id: str,
        custom_fields: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[RecipientPreference, ...]:
        return self._run(
            preferences_lookup_operation(
                "preferences.get",
                recipient_id=recipient_id,
                custom_fields=custom_fields,
                timeout=_call_timeout(timeout, self._timeout, "preferences.get"),
            )
        )

    def history(
        self,
        *,
        recipient_id: str,
        custom_fields: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[RecipientPreference, ...]:
        return self._run(
            preferences_lookup_operation(
                "preferences.history",
                recipient_id=recipient_id,
                custom_fields=custom_fields,
                timeout=_call_timeout(timeout, self._timeout, "preferences.history"),
            )
        )

    def update(
        self,
        *,
        changes: Sequence[PreferenceChange],
        recipient_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        custom_fields: Mapping[str, str] | None = None,
        consent_date: datetime | None = None,
        ip_address: str | None = None,
        terms_version: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self._run(
            preferences_update_operation(
                changes=changes,
                recipient_id=recipient_id,
                email=email,
                phone=phone,
                custom_fields=custom_fields,
                consent_date=consent_date,
                ip_address=ip_address,
                terms_version=terms_version,
                timeout=_call_timeout(timeout, self._timeout, "preferences.update"),
            )
        )


class NudgeClient:
    """The Nudge API. Every failure of a call is a `NudgeError`; nothing is retried."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        http_client: httpx.Client | None = None,
        transport: Transport | None = None,
    ) -> None:
        _check_options(api_key, base_url, timeout, http_client, transport)
        self._owned: HttpTransport | None = None  # only a transport built here is closed here
        if transport is None:
            transport = self._owned = HttpTransport(
                api_key=api_key, base_url=base_url, http_client=http_client
            )
        self._transport = transport
        self._timeout = float(timeout)
        self.stats = Stats(self._run, self._timeout)
        self.preferences = Preferences(self._run, self._timeout)

    def send(
        self,
        *,
        channel: SendChannel,
        to: Recipient,
        merge_tags: Mapping[str, str],
        external_ref: str | None = None,
        nudge_id: int | None = None,
        idempotency_key: str | None = None,
        recipient_id: str | None = None,
        timeout: float | None = None,
    ) -> SendResult:
        """Send one Nudge. Only with an `idempotency_key` is a repeat safe."""
        return self._run(
            send_operation(
                channel=channel,
                to=to,
                merge_tags=merge_tags,
                external_ref=external_ref,
                nudge_id=nudge_id,
                idempotency_key=idempotency_key,
                recipient_id=recipient_id,
                timeout=_call_timeout(timeout, self._timeout, "send"),
            )
        )

    def close(self) -> None:
        """Close the HTTP client, if this client created it."""
        if self._owned is not None:
            self._owned.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _run(self, operation: Operation[T]) -> T:
        try:
            response = self._transport.request(operation.request)
        except NudgeError:
            raise
        except Exception as exc:
            raise classify_no_response(
                operation.request.operation, exc, replay_safe=operation.replay_safe
            ) from exc
        return _finish(operation, response)


class AsyncStats:
    """`Stats` for the async client."""

    def __init__(self, run: _AsyncRun, timeout: float) -> None:
        self._run = run
        self._timeout = timeout

    async def list(
        self,
        *,
        channel: Channel,
        time_zone: str,
        notification_log_id: str | None = None,
        recipient_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        status: int | None = None,
        from_: datetime | None = None,
        to: datetime | None = None,
        skip: int | None = None,
        top: int | None = None,
        timeout: float | None = None,
    ) -> NotificationLogPage:
        return await self._run(
            stats_list_operation(
                channel=channel,
                time_zone=time_zone,
                notification_log_id=notification_log_id,
                recipient_id=recipient_id,
                email=email,
                phone=phone,
                status=status,
                from_=from_,
                to=to,
                skip=skip,
                top=top,
                timeout=_call_timeout(timeout, self._timeout, "stats.list"),
            )
        )

    async def details(
        self,
        *,
        channel: SendChannel,
        notification_log_id: str,
        timeout: float | None = None,
    ) -> NotificationDetails:
        return await self._run(
            stats_details_operation(
                channel=channel,
                notification_log_id=notification_log_id,
                timeout=_call_timeout(timeout, self._timeout, "stats.details"),
            )
        )


class AsyncPreferences:
    """`Preferences` for the async client."""

    def __init__(self, run: _AsyncRun, timeout: float) -> None:
        self._run = run
        self._timeout = timeout

    async def get(
        self,
        *,
        recipient_id: str,
        custom_fields: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[RecipientPreference, ...]:
        return await self._run(
            preferences_lookup_operation(
                "preferences.get",
                recipient_id=recipient_id,
                custom_fields=custom_fields,
                timeout=_call_timeout(timeout, self._timeout, "preferences.get"),
            )
        )

    async def history(
        self,
        *,
        recipient_id: str,
        custom_fields: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[RecipientPreference, ...]:
        return await self._run(
            preferences_lookup_operation(
                "preferences.history",
                recipient_id=recipient_id,
                custom_fields=custom_fields,
                timeout=_call_timeout(timeout, self._timeout, "preferences.history"),
            )
        )

    async def update(
        self,
        *,
        changes: Sequence[PreferenceChange],
        recipient_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        custom_fields: Mapping[str, str] | None = None,
        consent_date: datetime | None = None,
        ip_address: str | None = None,
        terms_version: str | None = None,
        timeout: float | None = None,
    ) -> None:
        await self._run(
            preferences_update_operation(
                changes=changes,
                recipient_id=recipient_id,
                email=email,
                phone=phone,
                custom_fields=custom_fields,
                consent_date=consent_date,
                ip_address=ip_address,
                terms_version=terms_version,
                timeout=_call_timeout(timeout, self._timeout, "preferences.update"),
            )
        )


class AsyncNudgeClient:
    """`NudgeClient` for `asyncio`."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        http_client: httpx.AsyncClient | None = None,
        transport: AsyncTransport | None = None,
    ) -> None:
        _check_options(api_key, base_url, timeout, http_client, transport)
        self._owned: AsyncHttpTransport | None = None  # only a transport built here is closed here
        if transport is None:
            transport = self._owned = AsyncHttpTransport(
                api_key=api_key, base_url=base_url, http_client=http_client
            )
        self._transport = transport
        self._timeout = float(timeout)
        self.stats = AsyncStats(self._run, self._timeout)
        self.preferences = AsyncPreferences(self._run, self._timeout)

    async def send(
        self,
        *,
        channel: SendChannel,
        to: Recipient,
        merge_tags: Mapping[str, str],
        external_ref: str | None = None,
        nudge_id: int | None = None,
        idempotency_key: str | None = None,
        recipient_id: str | None = None,
        timeout: float | None = None,
    ) -> SendResult:
        """Send one Nudge. Only with an `idempotency_key` is a repeat safe."""
        return await self._run(
            send_operation(
                channel=channel,
                to=to,
                merge_tags=merge_tags,
                external_ref=external_ref,
                nudge_id=nudge_id,
                idempotency_key=idempotency_key,
                recipient_id=recipient_id,
                timeout=_call_timeout(timeout, self._timeout, "send"),
            )
        )

    async def aclose(self) -> None:
        """Close the HTTP client, if this client created it."""
        if self._owned is not None:
            await self._owned.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def _run(self, operation: Operation[T]) -> T:
        try:
            response = await self._transport.request(operation.request)
        except NudgeError:
            raise
        except Exception as exc:
            raise classify_no_response(
                operation.request.operation, exc, replay_safe=operation.replay_safe
            ) from exc
        return _finish(operation, response)
