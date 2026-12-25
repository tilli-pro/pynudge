import asyncio
import json
import logging
import os
import uuid
from collections.abc import Callable
from email import message_from_bytes
from email.message import Message
from typing import Any

import httpx
import pytest

import pynudge
from pynudge._client import AsyncNudgeClient, NudgeClient
from pynudge._errors import NudgeError
from pynudge._http import (
    DEFAULT_BASE_URL,
    AsyncHttpTransport,
    HttpTransport,
    check_connection_options,
)
from pynudge._send import Recipient
from pynudge._transport import NudgeFormPart, NudgeRequest, NudgeResponse

BASE_URL = "https://nudge.example.com/api"
API_KEY = "test-api-key"

_Client = httpx.Client
_AsyncClient = httpx.AsyncClient

CSV = b"a,b\n1,2\n"
IMPORT_FORM = (
    NudgeFormPart("Channel", value="0"),
    NudgeFormPart("Delimiter", value=","),
    NudgeFormPart("NudgeIds", value="7"),
    NudgeFormPart("NudgeIds", value="8"),
    NudgeFormPart("File", filename="r.csv", content_type="text/csv", content=CSV),
)


class Rig:
    """One kind of transport, with every client it creates answering from `handler`."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.seen: list[httpx.Request] = []
        self.created: list[httpx.Client | httpx.AsyncClient] = []
        self.handler: Callable[[httpx.Request], httpx.Response] = lambda _: httpx.Response(200)

    def mock(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            return self.handler(request)

        return httpx.MockTransport(handle)

    def client(self, **options: Any) -> httpx.Client | httpx.AsyncClient:
        """A client of the caller's own, to pass as `http_client`."""
        cls = _Client if self.kind == "sync" else _AsyncClient
        return cls(transport=self.mock(), **options)

    def build(self, **options: Any) -> HttpTransport | AsyncHttpTransport:
        options = {"api_key": API_KEY, "base_url": BASE_URL, **options}
        cls = HttpTransport if self.kind == "sync" else AsyncHttpTransport
        return cls(**options)

    def send(self, request: NudgeRequest, **options: Any) -> NudgeResponse:
        transport = self.build(**options)
        if isinstance(transport, HttpTransport):
            return transport.request(request)
        return asyncio.run(transport.request(request))

    @staticmethod
    def close(transport: HttpTransport | AsyncHttpTransport) -> None:
        if isinstance(transport, HttpTransport):
            transport.close()
        else:
            asyncio.run(transport.aclose())


@pytest.fixture(params=["sync", "async"])
def rig(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Rig:
    rig = Rig(request.param)

    class MockedClient(_Client):
        def __init__(self, **options: Any) -> None:
            super().__init__(transport=rig.mock(), **options)
            rig.created.append(self)

    class MockedAsyncClient(_AsyncClient):
        def __init__(self, **options: Any) -> None:
            super().__init__(transport=rig.mock(), **options)
            rig.created.append(self)

    monkeypatch.setattr(httpx, "Client", MockedClient)
    monkeypatch.setattr(httpx, "AsyncClient", MockedAsyncClient)
    return rig


def send_request(**overrides: Any) -> NudgeRequest:
    fields: dict[str, Any] = {"operation": "send", "method": "POST", "path": "v2/Nudge/Send"}
    return NudgeRequest(**{**fields, **overrides})


def import_request(**overrides: Any) -> NudgeRequest:
    fields: dict[str, Any] = {
        "operation": "batch.import",
        "method": "POST",
        "path": "v1/ContactData/Import",
        "form": IMPORT_FORM,
    }
    return NudgeRequest(**{**fields, **overrides})


def parts_of(request: httpx.Request) -> list[Message]:
    head = b"content-type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    message = message_from_bytes(head + request.content)
    assert message.is_multipart()
    return [part for part in message.get_payload() if isinstance(part, Message)]


def name_of(part: Message) -> object:
    return part.get_param("name", header="content-disposition")


def assert_invalid(error: NudgeError, operation: str) -> None:
    assert (error.code, error.operation, error.status) == ("invalid", operation, None)
    assert error.retryable is False
    assert str(error) == f"nudge {operation}: invalid"


_HTTPX_ERRORS = (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, httpx.CookieConflict)
_PACKAGE = os.path.dirname(pynudge.__file__) + os.sep


def chain_of(error: BaseException) -> list[BaseException]:
    """The error and everything reachable from it through `__cause__` and `__context__`."""
    found: list[BaseException] = []
    todo: list[BaseException | None] = [error]
    while todo:
        current = todo.pop()
        if current is not None and all(current is not seen for seen in found):
            found.append(current)
            todo += [current.__cause__, current.__context__]
    return found


def assert_clean(error: BaseException, secret: str, *, frames: bool = True) -> None:
    """Nothing an error reporter can reach from `error` holds a request or `secret`."""
    for link in chain_of(error):
        assert not isinstance(link, _HTTPX_ERRORS), repr(type(link))
        assert not hasattr(link, "request")
        for text in (str(link), repr(link), repr(link.args)):
            assert secret not in text
        # Reporters also record the locals of the frames on a traceback.
        traceback = link.__traceback__ if frames else None
        while traceback is not None:
            frame = traceback.tb_frame
            if frame.f_code.co_filename.startswith(_PACKAGE):
                for name, value in frame.f_locals.items():
                    assert not isinstance(value, httpx.Request), name
                    try:
                        shown = repr(value)
                    except RecursionError:  # the too-deep body itself
                        continue
                    assert secret not in shown, name
            traceback = traceback.tb_next


def raising(failure: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(failure, httpx.RequestError):
            failure.request = request  # as `httpx` does for a real failure
        raise failure

    return handler


def test_json_request_on_the_wire(rig: Rig):
    rig.send(send_request(json={"a": 1}, timeout=3.0), base_url=BASE_URL + "/")
    [seen] = rig.seen
    assert seen.method == "POST"
    assert str(seen.url) == "https://nudge.example.com/api/v2/Nudge/Send"
    assert seen.headers["authorization"] == "test-api-key"
    assert seen.headers["accept"] == "application/json"
    assert seen.headers["content-type"] == "application/json"
    assert json.loads(seen.content) == {"a": 1}
    assert not {"x-account-id", "x-tenant", "x-forwarded-for"} & set(seen.headers)
    assert seen.extensions["timeout"] == {"connect": 3.0, "read": 3.0, "write": 3.0, "pool": 3.0}


def test_get_sends_the_query_and_no_body(rig: Rig):
    query = {"channel": "Email", "notificationLogId": "x y&z"}
    rig.send(send_request(method="GET", path="v1/Stats", query=query))
    [seen] = rig.seen
    assert seen.method == "GET"
    assert seen.url.path == "/api/v1/Stats"
    assert dict(seen.url.params) == query
    assert seen.content == b""
    assert "content-type" not in seen.headers
    assert seen.headers["authorization"] == API_KEY
    assert seen.headers["accept"] == "application/json"


@pytest.mark.parametrize("query", [None, {}])
def test_no_question_mark_without_a_query(rig: Rig, query: dict[str, str] | None):
    rig.send(send_request(query=query))
    assert str(rig.seen[0].url) == f"{BASE_URL}/v2/Nudge/Send"


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        (BASE_URL + "//", f"{BASE_URL}/v2/Nudge/Send"),
        ("http://localhost:8080/api", "http://localhost:8080/api/v2/Nudge/Send"),
        (None, f"{DEFAULT_BASE_URL}/v2/Nudge/Send"),
    ],
)
def test_base_url_joins_the_path(rig: Rig, base_url: str | None, expected: str):
    rig.send(send_request(), base_url=base_url)
    assert str(rig.seen[0].url) == expected


def test_default_base_url_is_the_production_root():
    assert DEFAULT_BASE_URL == "https://app.nudge.net/api"


@pytest.mark.parametrize(
    ("text", "body"),
    [
        ('{"a":1}', {"a": 1}),
        ('[{"a":1}]', [{"a": 1}]),
        ("<html>", "<html>"),
        ("", None),
        ('\ufeff{"a":1}', {"a": 1}),
        ('\ufeff\ufeff{"a":1}', '\ufeff{"a":1}'),  # one mark only is stripped
        ("\ufeff<html>", "<html>"),
        ("\ufeff", None),
    ],
)
def test_response_body_is_json_else_text_else_none(rig: Rig, text: str, body: object):
    rig.handler = lambda _: httpx.Response(200, text=text)
    assert rig.send(send_request()).body == body


def test_response_is_returned_without_classifying(rig: Rig):
    rig.handler = lambda _: httpx.Response(
        500, headers={"Retry-After": "30"}, text='{"HasErrors":true}'
    )
    response = rig.send(send_request())
    assert response.status == 500
    assert response.headers["retry-after"] == "30"
    assert all(name == name.lower() for name in response.headers)
    assert response.body == {"HasErrors": True}
    assert len(rig.seen) == 1


@pytest.mark.parametrize("follow", [None, True])
def test_redirect_is_not_followed(rig: Rig, follow: bool | None):
    rig.handler = lambda _: httpx.Response(307, headers={"location": "https://evil.example.com/"})
    options = {} if follow is None else {"http_client": rig.client(follow_redirects=follow)}
    response = rig.send(send_request(json={"a": 1}), **options)
    assert response.status == 307
    assert response.headers["location"] == "https://evil.example.com/"
    assert len(rig.seen) == 1


def send_twice(rig: Rig, **options: Any) -> list[httpx.Request]:
    """Two requests through one transport, the first of which is answered with a cookie."""
    rig.handler = lambda _: httpx.Response(200, headers={"set-cookie": "session=abc; Path=/"})
    transport = rig.build(**options)
    for _ in range(2):
        if isinstance(transport, HttpTransport):
            transport.request(send_request())
        else:
            asyncio.run(transport.request(send_request()))
    return rig.seen


def test_created_client_keeps_no_cookie(rig: Rig):
    seen = send_twice(rig)
    assert len(seen) == 2
    assert all("cookie" not in request.headers for request in seen)
    [client] = rig.created
    assert list(client.cookies.jar) == []


def test_given_client_keeps_its_own_cookies(rig: Rig):
    seen = send_twice(rig, http_client=rig.client(cookies={"own": "1"}))
    assert seen[0].headers["cookie"] == "own=1"
    assert "session=abc" in seen[1].headers["cookie"]


def test_form_is_sent_as_multipart_in_order_with_repeats(rig: Rig):
    rig.send(import_request(query={"dryRun": "true"}, timeout=3.0))
    [seen] = rig.seen
    assert str(seen.url) == f"{BASE_URL}/v1/ContactData/Import?dryRun=true"
    assert seen.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert seen.headers["authorization"] == API_KEY
    assert seen.headers["accept"] == "application/json"
    assert seen.extensions["timeout"]["read"] == 3.0
    parts = parts_of(seen)
    assert [name_of(p) for p in parts] == ["Channel", "Delimiter", "NudgeIds", "NudgeIds", "File"]
    assert [p.get_payload(decode=True) for p in parts] == [b"0", b",", b"7", b"8", CSV]
    for value_part in parts[:4]:
        assert value_part.get_filename() is None
        assert "content-type" not in value_part
    assert parts[4].get_filename() == "r.csv"
    assert parts[4].get_content_type() == "text/csv"


def test_form_file_keeps_its_bytes_whatever_they_are(rig: Rig):
    content = bytes([0, 255, 13, 10, 45, 45, 128, 0])
    part = NudgeFormPart(
        "File", filename="contacts 2026.txt", content_type="text/plain", content=content
    )
    rig.send(import_request(form=(part,)))
    seen = rig.seen[0]
    assert b'name="File"; filename="contacts 2026.txt"\r\nContent-Type: text/plain' in seen.content
    assert b"\r\n\r\n" + content + b"\r\n--" in seen.content


def test_json_and_form_together_is_invalid(rig: Rig):
    with pytest.raises(NudgeError) as caught:
        rig.send(import_request(json={"a": 1}))
    assert_invalid(caught.value, "batch.import")
    assert rig.seen == []


def nested(depth: int) -> object:
    value: object = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    "value",
    [uuid.UUID(int=0), float("nan"), "recipient@example.com\ud800", nested(200_000)],
    ids=["uuid", "nan", "surrogate", "too-deep"],
)
def test_json_that_cannot_be_serialised_is_invalid(rig: Rig, value: object):
    with pytest.raises(NudgeError) as caught:
        rig.send(send_request(json={"a": value}), api_key="sk-SECRET")
    assert_invalid(caught.value, "send")
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert_clean(caught.value, "sk-SECRET")
    assert rig.seen == []


@pytest.mark.parametrize(
    "request_",
    [
        send_request(method="GET", query={"recipient": "private\ud800"}),
        send_request(method="GET", query={"private\ud800": "x"}),
        import_request(form=(NudgeFormPart("Channel", value="private\ud800"),)),
        import_request(form=(NudgeFormPart("private\ud800", value="0"),)),
        import_request(
            form=(NudgeFormPart("File", filename="private\ud800", content=b"a"),),
        ),
    ],
    ids=["query-value", "query-name", "form-value", "form-name", "filename"],
)
def test_text_that_cannot_be_encoded_is_invalid(rig: Rig, request_: NudgeRequest):
    with pytest.raises(NudgeError) as caught:
        rig.send(request_, api_key="sk-SECRET")
    assert_invalid(caught.value, request_.operation)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert_clean(caught.value, "sk-SECRET")
    # The caller's own input stays in the locals of the frames; it must not be on an error.
    assert_clean(caught.value, "private", frames=False)
    assert rig.seen == []


@pytest.mark.parametrize("key", ["test-api-key\n", " \ttest-api-key\r\n "])
def test_key_with_edge_whitespace_is_stripped_and_sent(rig: Rig, key: str):
    rig.send(send_request(), api_key=key)
    assert rig.seen[0].headers["authorization"] == "test-api-key"


@pytest.mark.parametrize("key", ["", "   ", "Bearer abc", "ab\ncd", "a\x00b", "k\u00e9y", None, 5])
def test_bad_key_is_invalid(rig: Rig, key: object):
    with pytest.raises(NudgeError) as caught:
        rig.build(api_key=key)
    assert_invalid(caught.value, "HttpTransport")
    assert rig.created == []


@pytest.mark.parametrize(
    "url",
    ["", "/api", "nudge.example.com/api", "ftp://x/api", "https://", "https://x:port/api", 5],
)
def test_bad_base_url_is_invalid(rig: Rig, url: object):
    with pytest.raises(NudgeError) as caught:
        rig.build(base_url=url)
    assert_invalid(caught.value, "HttpTransport")
    assert rig.created == []


@pytest.mark.parametrize(
    "url",
    [
        "https://u:p@nudge.example.com/api",
        "https://u@nudge.example.com/api",
        "https://:p@nudge.example.com/api",
    ],
)
def test_base_url_with_credentials_is_invalid_and_not_shown(rig: Rig, url: str):
    with pytest.raises(NudgeError) as caught:
        rig.build(base_url=url)
    assert_invalid(caught.value, "HttpTransport")
    shown = (str(caught.value), repr(caught.value), repr(caught.value.args))
    for text in shown:
        assert "u:p" not in text
        assert "nudge.example.com" not in text
    assert rig.created == []


@pytest.mark.parametrize(
    "url",
    [
        "https://nudge.example.com/api?x=1",
        "https://nudge.example.com/api?",
        "https://nudge.example.com/api#f",
        "https://nudge.example.com/api#",
        "https://nudge.example.com/api ",
        " https://nudge.example.com/api",
        "https://nudge.example.com/api\n",
        "https://nudge.example.com/a pi",
        "https://nudge.exa mple.com",
        "https://nudge.example.com/api\u00a0",
    ],
)
def test_base_url_that_would_build_a_wrong_url_is_invalid_and_not_shown(rig: Rig, url: str):
    with pytest.raises(NudgeError) as caught:
        rig.build(base_url=url)
    assert_invalid(caught.value, "HttpTransport")
    assert len(chain_of(caught.value)) == 1
    # The caller's own input stays in the locals of the frames; it must not be on an error.
    assert_clean(caught.value, "nudge.exa", frames=False)
    assert rig.created == []


def test_base_url_with_an_at_sign_in_the_path_is_accepted(rig: Rig):
    rig.send(send_request(), base_url="https://nudge.example.com/a@b")
    assert rig.seen[0].headers["authorization"] == API_KEY


def test_check_connection_options_names_the_operation_and_hides_the_key():
    check_connection_options("NudgeClient", API_KEY, None)
    check_connection_options("NudgeClient", " \tkey\n", BASE_URL)
    with pytest.raises(NudgeError) as caught:
        check_connection_options("NudgeClient", "sk-live-SECRET\nx", None)
    assert_invalid(caught.value, "NudgeClient")
    assert "SECRET" not in repr(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (httpx.ReadTimeout("quotes sk-SECRET"), TimeoutError),
        (httpx.ConnectTimeout("quotes sk-SECRET"), TimeoutError),
        (httpx.ConnectError("quotes sk-SECRET"), ConnectionError),
        (httpx.LocalProtocolError("Illegal header value b'sk-SECRET'"), ConnectionError),
        (httpx.TooManyRedirects("quotes sk-SECRET"), ConnectionError),
        (httpx.InvalidURL("quotes sk-SECRET"), ConnectionError),
        (httpx.StreamConsumed(), ConnectionError),
        (httpx.CookieConflict("quotes sk-SECRET"), ConnectionError),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else "",
)
def test_httpx_failure_becomes_a_builtin_error_without_the_request(
    rig: Rig, failure: Exception, expected: type[Exception]
):
    rig.handler = raising(failure)
    with pytest.raises(expected) as caught:
        rig.send(send_request(json={"a": 1}), api_key="sk-SECRET")
    assert type(caught.value) is expected
    assert caught.value.args == (type(failure).__name__,)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert_clean(caught.value, "sk-SECRET")


@pytest.mark.parametrize(
    ("failure", "code"),
    [(httpx.ConnectError("quotes sk-SECRET"), "network"), (httpx.ReadTimeout("x"), "timeout")],
    ids=["connect", "timeout"],
)
def test_client_error_chain_does_not_reach_the_request(rig: Rig, failure: Exception, code: str):
    rig.handler = raising(failure)
    options: dict[str, Any] = {"api_key": "sk-SECRET", "http_client": rig.client()}
    message: dict[str, Any] = {
        "channel": "email",
        "external_ref": "fixture-ref",
        "to": Recipient(email="recipient-1@example.com"),
        "merge_tags": {},
    }
    with pytest.raises(NudgeError) as caught:
        if rig.kind == "sync":
            NudgeClient(**options).send(**message)
        else:
            asyncio.run(AsyncNudgeClient(**options).send(**message))
    assert caught.value.code == code
    assert len(chain_of(caught.value)) == 2
    assert_clean(caught.value, "sk-SECRET")


def test_repr_does_not_show_the_key(rig: Rig):
    transport = rig.build(api_key="sk-SECRET")
    assert "SECRET" not in repr(transport)
    assert "SECRET" not in str(transport)


def test_nothing_is_printed_or_logged_with_the_key(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)
    rig.handler = lambda _: httpx.Response(500)
    rig.send(send_request(), api_key="sk-SECRET")
    assert capsys.readouterr() == ("", "")
    assert "SECRET" not in caplog.text
    assert not [r for r in caplog.records if r.name.startswith("pynudge")]


def test_given_client_is_used_and_not_closed(rig: Rig):
    client = rig.client()
    transport = rig.build(http_client=client)
    rig.close(transport)
    assert not client.is_closed
    assert rig.send(send_request(), http_client=client).status == 200
    assert rig.created == []


def test_created_client_is_closed(rig: Rig):
    transport = rig.build()
    [client] = rig.created
    assert not client.is_closed
    rig.close(transport)
    assert client.is_closed
