import asyncio
import gc
import inspect
import logging
import warnings
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from test_http import assert_clean

from pynudge._client import AsyncNudgeClient, NudgeClient, _finish
from pynudge._errors import NudgeError
from pynudge._preferences import (
    PreferenceChange,
    preferences_lookup_operation,
    preferences_update_operation,
)
from pynudge._send import Recipient, SendResult, send_operation
from pynudge._stats import stats_details_operation, stats_list_operation
from pynudge._transport import NudgeRequest, NudgeResponse, Operation
from pynudge.testing import AsyncFakeTransport

MakeClient = Callable[..., Any]

API_KEY = "test-api-key"
BASE_URL = "https://nudge.example.com/api"
EMAIL = "recipient-1@example.com"
G1 = "00000000-0000-4000-8000-000000000001"
G2 = "00000000-0000-4000-8000-000000000002"


def reply(body: object, status: int = 200) -> NudgeResponse:
    return NudgeResponse(status, {}, body)


OK = reply({"HasErrors": False, "Code": 200, "NotificationLogId": G1})
SERVER_ERROR = {"HasErrors": True, "Code": 500, "Error": "Internal Error"}

SEND: dict[str, Any] = {
    "external_ref": "fixture-ref",
    "channel": "email",
    "to": Recipient(email=EMAIL),
    "merge_tags": {"fixtureTag": "fixture value"},
}
CHANGE = PreferenceChange(preference_type="Fixture category", email=True)

# operation name -> (method path on the client, keyword arguments, accepting body, verb, URL path)
CALLS: dict[str, tuple[str, dict[str, Any], object, str, str]] = {
    "send": ("send", SEND, OK.body, "POST", "v2/Nudge/Send"),
    "stats.list": (
        "stats.list",
        {"channel": "sms", "time_zone": "UTC"},
        {"data": {"pageData": []}},
        "POST",
        "v1/NotificationStats",
    ),
    "stats.details": (
        "stats.details",
        {"channel": "email", "notification_log_id": G1},
        {"data": {"id": G1, "status": "Delivered", "mergeTags": None}},
        "GET",
        "v1/NotificationStats/GetNotificationDetails",
    ),
    "preferences.get": (
        "preferences.get",
        {"recipient_id": "fixture-recipient"},
        [],
        "POST",
        "v1/CustomerPreference/Get",
    ),
    "preferences.history": (
        "preferences.history",
        {"recipient_id": "fixture-recipient"},
        [],
        "POST",
        "v1/CustomerPreference/GetHistory",
    ),
    "preferences.update": (
        "preferences.update",
        {"recipient_id": "fixture-recipient", "changes": [CHANGE]},
        {"data": {"success": True}},
        "POST",
        "v1/CustomerPreference/Update",
    ),
}


class Recorder:
    """A handler that keeps every request and gives one answer, or raises it."""

    def __init__(self, answer: NudgeResponse | BaseException = OK) -> None:
        self.answer = answer
        self.requests: list[NudgeRequest] = []

    def __call__(self, request: NudgeRequest) -> NudgeResponse:
        self.requests.append(request)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def call(client: Any, operation: str, **extra: Any) -> Any:
    method_path, arguments, *_ = CALLS[operation]
    method = client
    for name in method_path.split("."):
        method = getattr(method, name)
    return method(**arguments, **extra)


def failure(client: Any, operation: str, **extra: Any) -> NudgeError:
    with pytest.raises(NudgeError) as caught:
        call(client, operation, **extra)
    return caught.value


# Results


def test_send_returns_the_result(make_client: MakeClient) -> None:
    client = make_client(Recorder())
    assert call(client, "send") == SendResult(notification_log_id=G1)


@pytest.mark.parametrize("operation", CALLS)
def test_each_method_sends_its_own_request(make_client: MakeClient, operation: str) -> None:
    _, _, body, verb, path = CALLS[operation]
    handler = Recorder(reply(body))
    call(make_client(handler), operation)
    [request] = handler.requests
    assert (request.operation, request.method, request.path) == (operation, verb, path)


def test_update_returns_none(make_client: MakeClient) -> None:
    client = make_client(Recorder(reply({"data": {"success": True}})))
    assert call(client, "preferences.update") is None


# Failures


def test_failure_raises_classified_error(make_client: MakeClient) -> None:
    error = failure(make_client(Recorder(reply(None, status=429))), "send")
    assert (error.code, error.operation, error.status) == ("rate-limited", "send", 429)


def test_success_body_that_cannot_prove_success_is_server(make_client: MakeClient) -> None:
    client = make_client(Recorder(reply({"data": {"success": False}})))
    error = failure(client, "preferences.update")
    assert (error.code, error.operation, error.status) == ("server", "preferences.update", 200)
    assert error.retryable is True


def test_unreadable_success_of_an_unsafe_call_is_not_retryable() -> None:
    # No body of today's operations gets here with replay_safe False, so the operation is made up.
    operation: Operation[object] = Operation(
        request=NudgeRequest(operation="send", method="POST", path="p"),
        read=lambda _: None,
        replay_safe=False,
    )
    with pytest.raises(NudgeError) as caught:
        _finish(operation, OK)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "server",
        200,
        False,
    )


def test_invalid_input_makes_no_request(make_client: MakeClient) -> None:
    handler = Recorder()
    client = make_client(handler)
    bad: list[tuple[str, Callable[[], Any]]] = [
        ("send", lambda: client.send(**{**SEND, "external_ref": ""})),
        ("stats.list", lambda: client.stats.list(channel="email", time_zone="")),
        ("stats.details", lambda: client.stats.details(channel="email", notification_log_id="")),
        ("preferences.get", lambda: client.preferences.get(recipient_id=" ")),
        ("preferences.history", lambda: client.preferences.history(recipient_id="")),
        ("preferences.update", lambda: client.preferences.update(recipient_id="r", changes=[])),
    ]
    for operation, run in bad:
        with pytest.raises(NudgeError) as caught:
            run()
        error = caught.value
        assert (error.code, error.operation, error.status) == ("invalid", operation, None)
    assert handler.requests == []


def test_timeout_without_a_key_is_not_retryable(make_client: MakeClient) -> None:
    error = failure(make_client(Recorder(TimeoutError())), "send")
    assert (error.code, error.retryable) == ("timeout", False)


def test_timeout_with_a_key_is_retryable(make_client: MakeClient) -> None:
    error = failure(make_client(Recorder(TimeoutError())), "send", idempotency_key="key-1")
    assert (error.code, error.retryable) == ("timeout", True)


def test_read_timeout_is_retryable(make_client: MakeClient) -> None:
    error = failure(make_client(Recorder(TimeoutError())), "stats.list")
    assert (error.code, error.retryable) == ("timeout", True)


def test_500_without_a_key_is_not_retryable_but_429_is(make_client: MakeClient) -> None:
    handler = Recorder(reply(SERVER_ERROR, status=500))
    client = make_client(handler)
    error = failure(client, "send")
    assert (error.code, error.status, error.retryable) == ("server", 500, False)
    assert len(handler.requests) == 1  # nothing is retried

    handler.answer = reply(None, status=429)
    assert failure(client, "send").retryable is True


def leg(channel: int) -> dict[str, object]:
    return {"channel": channel, "errCode": 0, "errors": [], "notificationLogId": G2}


def test_fan_out_reaches_the_error(make_client: MakeClient) -> None:
    client = make_client(Recorder(reply({**SERVER_ERROR, "Results": [leg(1)]}, status=500)))
    error = failure(client, "send", idempotency_key="key-1")
    [sms] = error.fan_out
    assert (sms.channel, sms.accepted, sms.notification_log_id) == ("sms", True, G2)
    assert error.retryable is False


def test_an_unreadable_leg_leaves_the_others_on_the_error(make_client: MakeClient) -> None:
    results = [{"channel": 0, "errCode": 143}, leg(1), leg(9)]
    client = make_client(Recorder(reply({**SERVER_ERROR, "Results": results}, status=500)))
    error = failure(client, "send", idempotency_key="key-1")
    assert [(one.channel, one.accepted) for one in error.fan_out] == [("sms", True)]
    assert (error.code, error.retryable) == ("server", False)


def test_requested_channel_is_not_part_of_fan_out(make_client: MakeClient) -> None:
    client = make_client(Recorder(reply({**SERVER_ERROR, "Results": [leg(0)]}, status=500)))
    error = failure(client, "send", idempotency_key="key-1")
    assert (error.fan_out, error.retryable) == ((), True)


def test_transport_exception_is_network(make_client: MakeClient) -> None:
    cause = KeyError("x")
    error = failure(make_client(Recorder(cause)), "send")
    assert (error.code, error.operation, error.status) == ("network", "send", None)
    assert error.__cause__ is cause


def test_timeout_keeps_the_original_as_cause(make_client: MakeClient) -> None:
    cause = TimeoutError()
    assert failure(make_client(Recorder(cause)), "stats.details").__cause__ is cause


@pytest.mark.parametrize("answer", [None, OK.body, "text", (200, {}, OK.body)])
@pytest.mark.parametrize("keyed", [True, False])
def test_an_answer_that_is_no_response_is_network(
    make_client: MakeClient, answer: Any, keyed: bool
) -> None:
    client = make_client(Recorder(answer), api_key="sk-SECRET")
    error = failure(client, "send", **({"idempotency_key": "key-1"} if keyed else {}))
    assert (error.code, error.operation, error.status) == ("network", "send", None)
    assert error.retryable is keyed
    assert (error.__cause__, error.__context__) == (None, None)
    assert_clean(error, "sk-SECRET")


def test_a_coroutine_in_place_of_a_response_is_network_and_is_closed(
    make_client: MakeClient,
) -> None:
    async def answer() -> NudgeResponse:
        raise AssertionError("not expected to run")

    made: list[Any] = []

    def handler(request: NudgeRequest) -> Any:
        made.append(answer())
        return made[-1]

    error = failure(make_client(handler, api_key="sk-SECRET"), "stats.list")
    assert (error.code, error.operation, error.retryable) == ("network", "stats.list", True)
    assert_clean(error, "sk-SECRET")
    assert inspect.getcoroutinestate(made[0]) == inspect.CORO_CLOSED


def test_an_async_fake_given_to_the_sync_client_is_network() -> None:
    transport: Any = AsyncFakeTransport(templates=[])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        error = failure(NudgeClient(api_key=API_KEY, transport=transport), "send")
        gc.collect()
    assert (error.code, error.retryable) == ("network", False)
    assert [str(warning.message) for warning in caught] == []


def test_nudge_error_from_transport_is_not_rewrapped(make_client: MakeClient) -> None:
    raised = NudgeError(code="invalid", operation="send")
    error = failure(make_client(Recorder(raised)), "send")
    assert error is raised
    assert error.__cause__ is None


def test_keyboard_interrupt_passes_through() -> None:
    class Interrupted:
        def request(self, request: NudgeRequest) -> NudgeResponse:
            raise KeyboardInterrupt

    client = NudgeClient(api_key=API_KEY, transport=Interrupted())
    with pytest.raises(KeyboardInterrupt):
        client.send(**SEND)


async def test_cancelled_error_passes_through() -> None:
    class Cancelled:
        async def request(self, request: NudgeRequest) -> NudgeResponse:
            raise asyncio.CancelledError

    client = AsyncNudgeClient(api_key=API_KEY, transport=Cancelled())
    with pytest.raises(asyncio.CancelledError):
        await client.send(**SEND)


def test_logs_and_prints_nothing(
    make_client: MakeClient,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG, logger="pynudge")
    handler = Recorder()
    client = make_client(handler)
    call(client, "send")
    handler.answer = reply(SERVER_ERROR, status=500)
    failure(client, "send")
    with pytest.raises(NudgeError):
        client.send(**{**SEND, "external_ref": ""})
    assert [record for record in caplog.records if record.name.startswith("pynudge")] == []
    assert capsys.readouterr() == ("", "")


def test_error_holds_none_of_the_input(make_client: MakeClient) -> None:
    body = {"HasErrors": True, "Code": 400, "Error": "Missing merge tags: fixtureTag"}
    client = make_client(Recorder(reply(body, status=400)))
    error = failure(
        client,
        "send",
        idempotency_key="key-1",
        recipient_id="secret-recipient",
    )
    rendered = [str(error), repr(error), *(str(value) for value in vars(error).values())]
    for secret in (EMAIL, "fixture value", "key-1", "secret-recipient", API_KEY):
        assert all(secret not in text for text in rendered)


# Timeout


@pytest.mark.parametrize("operation", CALLS)
@pytest.mark.parametrize("options", [{}, {"timeout": None}])
def test_client_timeout_reaches_the_request(
    make_client: MakeClient, operation: str, options: dict[str, Any]
) -> None:
    handler = Recorder(reply(CALLS[operation][2]))
    call(make_client(handler, timeout=4), operation, **options)
    [request] = handler.requests
    assert request.timeout == 4.0
    assert type(request.timeout) is float


def test_default_timeout_is_ten_seconds(make_client: MakeClient) -> None:
    handler = Recorder()
    call(make_client(handler), "send")
    assert handler.requests[0].timeout == 10.0
    assert type(handler.requests[0].timeout) is float


@pytest.mark.parametrize("operation", CALLS)
def test_per_call_timeout_overrides(make_client: MakeClient, operation: str) -> None:
    handler = Recorder(reply(CALLS[operation][2]))
    client = make_client(handler, timeout=4.0)
    call(client, operation, timeout=30)
    call(client, operation)
    assert [request.timeout for request in handler.requests] == [30.0, 4.0]
    assert type(handler.requests[0].timeout) is float


def test_timeout_of_exactly_ten_minutes_is_accepted(make_client: MakeClient) -> None:
    for operation in CALLS:
        handler = Recorder(reply(CALLS[operation][2]))
        call(make_client(handler, timeout=600.0), operation)
        call(make_client(handler), operation, timeout=600.0)
        assert [request.timeout for request in handler.requests] == [600.0, 600.0]


BAD_TIMEOUTS = [
    *(0, -1, float("inf"), float("nan"), "10", True, 600.0001, 601),
    pytest.param(10**400, id="huge"),  # float() of it would raise OverflowError
]


@pytest.mark.parametrize("t", BAD_TIMEOUTS)
def test_bad_timeout_is_invalid(make_client: MakeClient, t: Any) -> None:
    with pytest.raises(NudgeError) as caught:
        make_client(Recorder(), timeout=t)
    assert (caught.value.code, caught.value.operation) == ("invalid", "NudgeClient")

    handler = Recorder()
    client = make_client(handler)
    for operation in CALLS:
        error = failure(client, operation, timeout=t)
        assert (error.code, error.operation, error.status) == ("invalid", operation, None)
    assert handler.requests == []


def test_client_timeout_cannot_be_none(make_client: MakeClient) -> None:
    with pytest.raises(NudgeError) as caught:
        make_client(Recorder(), timeout=None)
    assert (caught.value.code, caught.value.operation) == ("invalid", "NudgeClient")


# Construction, closing and shape

CLIENTS: list[type[NudgeClient] | type[AsyncNudgeClient]] = [NudgeClient, AsyncNudgeClient]


class UnusedTransport:
    """Fits either client; never asked for anything."""

    closed = False

    def request(self, request: NudgeRequest) -> Any:
        raise AssertionError("not expected")

    def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.parametrize("cls", CLIENTS)
def test_http_client_and_transport_together_is_invalid(cls: Any) -> None:
    http_client: Any = httpx.Client() if cls is NudgeClient else httpx.AsyncClient()
    with pytest.raises(NudgeError) as caught:
        cls(api_key=API_KEY, http_client=http_client, transport=UnusedTransport())
    assert (caught.value.code, caught.value.operation) == ("invalid", "NudgeClient")


@pytest.mark.parametrize("cls", CLIENTS)
@pytest.mark.parametrize(
    "options",
    [{"api_key": " "}, {"api_key": "a b"}, {"api_key": None}, {"base_url": "nudge.example.com"}],
)
@pytest.mark.parametrize("supplied", [True, False])
def test_bad_key_is_invalid_even_with_a_transport(
    cls: Any, options: dict[str, Any], supplied: bool
) -> None:
    transport = UnusedTransport() if supplied else None
    with pytest.raises(NudgeError) as caught:
        cls(**{"api_key": API_KEY, "transport": transport, **options})
    assert (caught.value.code, caught.value.operation) == ("invalid", "NudgeClient")


@pytest.mark.parametrize("cls", CLIENTS)
def test_repr_does_not_show_the_key(cls: Any) -> None:
    for client in (cls(api_key=API_KEY), cls(api_key=API_KEY, transport=UnusedTransport())):
        for part in (client, client.stats, client.preferences):
            assert API_KEY not in repr(part)
            assert API_KEY not in str(vars(part))


def test_http_client_reaches_the_wire() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OK.body)

    http_client = httpx.Client(transport=httpx.MockTransport(handle))
    with NudgeClient(api_key=API_KEY, base_url=BASE_URL, http_client=http_client) as client:
        assert client.send(**SEND) == SendResult(notification_log_id=G1)
    assert str(seen[0].url) == f"{BASE_URL}/v2/Nudge/Send"
    assert seen[0].headers["authorization"] == API_KEY
    assert not http_client.is_closed


async def test_async_http_client_reaches_the_wire() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OK.body)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    async with AsyncNudgeClient(
        api_key=API_KEY, base_url=BASE_URL, http_client=http_client
    ) as client:
        assert await client.send(**SEND) == SendResult(notification_log_id=G1)
    assert str(seen[0].url) == f"{BASE_URL}/v2/Nudge/Send"
    assert seen[0].headers["authorization"] == API_KEY
    assert not http_client.is_closed


def test_close_closes_the_transport_it_built_only(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[httpx.Client] = []

    class Recorded(httpx.Client):
        def __init__(self, **options: Any) -> None:
            super().__init__(**options)
            built.append(self)

    monkeypatch.setattr(httpx, "Client", Recorded)

    client = NudgeClient(api_key=API_KEY)
    client.close()
    assert built[0].is_closed

    with NudgeClient(api_key=API_KEY) as entered:
        assert isinstance(entered, NudgeClient)
        assert not built[1].is_closed
    assert built[1].is_closed

    supplied = UnusedTransport()
    with NudgeClient(api_key=API_KEY, transport=supplied):
        pass
    assert not supplied.closed
    assert len(built) == 2


async def test_aclose_closes_the_transport_it_built_only(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[httpx.AsyncClient] = []

    class Recorded(httpx.AsyncClient):
        def __init__(self, **options: Any) -> None:
            super().__init__(**options)
            built.append(self)

    monkeypatch.setattr(httpx, "AsyncClient", Recorded)

    client = AsyncNudgeClient(api_key=API_KEY)
    await client.aclose()
    assert built[0].is_closed

    async with AsyncNudgeClient(api_key=API_KEY) as entered:
        assert isinstance(entered, AsyncNudgeClient)
        assert not built[1].is_closed
    assert built[1].is_closed

    supplied = UnusedTransport()
    async with AsyncNudgeClient(api_key=API_KEY, transport=supplied):
        pass
    assert not supplied.closed
    assert len(built) == 2


def test_methods_take_keywords_only(make_client: MakeClient) -> None:
    client = make_client(Recorder())
    for method in (
        client.send,
        client.stats.list,
        client.stats.details,
        client.preferences.get,
        client.preferences.history,
        client.preferences.update,
    ):
        with pytest.raises(TypeError):
            method("welcome")


def public_names(value: object) -> set[str]:
    return {name for name in dir(value) if not name.startswith("_")}


def test_sync_and_async_expose_the_same_methods() -> None:
    sync = NudgeClient(api_key=API_KEY, transport=UnusedTransport())
    asynchronous = AsyncNudgeClient(api_key=API_KEY, transport=UnusedTransport())
    pairs: list[tuple[object, object]] = [
        (sync, asynchronous),
        (sync.stats, asynchronous.stats),
        (sync.preferences, asynchronous.preferences),
    ]
    assert public_names(sync) - {"close"} == public_names(asynchronous) - {"aclose"}
    for ours, theirs in pairs:
        for name in public_names(ours) - {"close", "stats", "preferences"}:
            mine, other = getattr(ours, name), getattr(theirs, name)
            assert inspect.signature(mine).parameters == inspect.signature(other).parameters
            assert not inspect.iscoroutinefunction(mine)
            assert inspect.iscoroutinefunction(other)
        if ours is not sync:
            assert public_names(ours) == public_names(theirs)


def keywords(function: Callable[..., Any]) -> dict[str, tuple[Any, Any, Any]]:
    return {
        name: (parameter.kind, parameter.default, parameter.annotation)
        for name, parameter in inspect.signature(function).parameters.items()
        if name not in ("operation", "timeout")
    }


def test_methods_take_the_keywords_of_their_operations() -> None:
    client = NudgeClient(api_key=API_KEY, transport=UnusedTransport())
    builders: list[tuple[Callable[..., Any], Callable[..., Any]]] = [
        (client.send, send_operation),
        (client.stats.list, stats_list_operation),
        (client.stats.details, stats_details_operation),
        (client.preferences.get, preferences_lookup_operation),
        (client.preferences.history, preferences_lookup_operation),
        (client.preferences.update, preferences_update_operation),
    ]
    for method, builder in builders:
        assert keywords(method) == keywords(builder)
        timeout = inspect.signature(method).parameters["timeout"]
        assert (timeout.default, timeout.annotation) == (None, float | None)
