"""The transports on `httpx`. No other module of the package imports it."""

import json
import re

import httpx

from pynudge._transport import NudgeFormPart, NudgeRequest, NudgeResponse
from pynudge._validate import fail

DEFAULT_BASE_URL = "https://app.nudge.net/api"

_HTTP_WHITESPACE = "\t\n\r "
# The key as a header value: visible ASCII only, with at most HTTP whitespace around it.
# Anything else inside it can make the HTTP stack raise an error that quotes the whole key.
_HEADER_SAFE_KEY = re.compile(r"[\t\n\r ]*[\x21-\x7e]+[\t\n\r ]*")


def check_connection_options(operation: str, api_key: object, base_url: object) -> None:
    """Refuse a key or a base URL that no request could be sent with. `base_url` may be None."""
    if not isinstance(api_key, str) or _HEADER_SAFE_KEY.fullmatch(api_key) is None:
        fail(operation)
    if base_url is not None and not _is_http_root(base_url):
        fail(operation)


def _is_http_root(base_url: object) -> bool:
    if not isinstance(base_url, str):
        return False
    try:
        url = httpx.URL(base_url)
        # `httpx` would send credentials in the URL as Basic auth, in place of the key.
        return url.scheme in ("http", "https") and url.host != "" and url.userinfo == b""
    except (httpx.InvalidURL, ValueError):
        return False


def _file_entry(part: NudgeFormPart) -> tuple[str | None, str | bytes] | tuple[str, bytes, str]:
    """One part as `httpx` takes it in `files`. Without a filename it is a plain field."""
    if part.content is None:
        return (None, part.value or "")
    return (part.filename or "", part.content, part.content_type or "application/octet-stream")


def _read_response(response: httpx.Response) -> NudgeResponse:
    text = response.text
    body: object = None
    if text != "":
        try:
            body = json.loads(text)
        except ValueError:
            body = text
    # `httpx` gives the names in lower case.
    return NudgeResponse(response.status_code, dict(response.headers.items()), body)


class _Connection:
    """The key and the API root, and how a `NudgeRequest` becomes an `httpx.Request`."""

    def __init__(self, api_key: str, base_url: str | None) -> None:
        check_connection_options("HttpTransport", api_key, base_url)
        self.__api_key = api_key.strip(_HTTP_WHITESPACE)
        self._root = (DEFAULT_BASE_URL if base_url is None else base_url).rstrip("/")

    def _build(
        self, client: httpx.Client | httpx.AsyncClient, request: NudgeRequest
    ) -> httpx.Request:
        if request.json is not None and request.form is not None:
            fail(request.operation)
        headers = {"authorization": self.__api_key, "accept": "application/json"}
        content: bytes | None = None
        files: list[tuple[str, tuple[str | None, str | bytes] | tuple[str, bytes, str]]] | None
        files = None
        if request.form is not None:
            # Every part goes in `files`: `httpx` would put `data` fields before all of them.
            # No content-type: `httpx` writes it, with the boundary it chose.
            files = [(part.name, _file_entry(part)) for part in request.form]
        elif request.json is not None:
            # Serialised here, so that a value that is not JSON is told apart from a failed send.
            try:
                content = json.dumps(
                    request.json, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ).encode()
            except (TypeError, ValueError):
                fail(request.operation)
            headers["content-type"] = "application/json"
        return client.build_request(
            request.method,
            f"{self._root}/{request.path}",
            params=request.query or None,
            headers=headers,
            content=content,
            files=files,
            timeout=request.timeout,
        )


class HttpTransport(_Connection):
    """A `Transport` on `httpx.Client`."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(api_key, base_url)
        self._owns_client = http_client is None
        self._client = httpx.Client() if http_client is None else http_client

    def request(self, request: NudgeRequest) -> NudgeResponse:
        built = self._build(self._client, request)
        try:
            # A followed redirect could carry the key to another host.
            response = self._client.send(built, follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise TimeoutError() from exc
        return _read_response(response)

    def close(self) -> None:
        """Close the client, if this transport created it."""
        if self._owns_client:
            self._client.close()


class AsyncHttpTransport(_Connection):
    """An `AsyncTransport` on `httpx.AsyncClient`."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(api_key, base_url)
        self._owns_client = http_client is None
        self._client = httpx.AsyncClient() if http_client is None else http_client

    async def request(self, request: NudgeRequest) -> NudgeResponse:
        built = self._build(self._client, request)
        try:
            # A followed redirect could carry the key to another host.
            response = await self._client.send(built, follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise TimeoutError() from exc
        return _read_response(response)

    async def aclose(self) -> None:
        """Close the client, if this transport created it."""
        if self._owns_client:
            await self._client.aclose()
