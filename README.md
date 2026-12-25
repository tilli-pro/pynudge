# pynudge

A typed Python client for the [Nudge](https://nudge.net) API: send a message by template over email or SMS,
read delivery stats, and read and change recipient preferences. There is a sync client and an `asyncio`
client, every failed call raises one typed error, and tests run against a fake transport with no network.

> **Pre-release (`0.0.1`).** Names can change before `0.1.0`. Later steps add OTP, WhatsApp and IVR sends,
> direct send, multi-channel send, more stats and preference operations, batch, surveys and CTA. **None of
> these is in the package yet.** It is the Python sibling of
> [nudge.js](https://github.com/tilli-pro/nudge.js); see [Differences from nudge.js](#differences-from-nudgejs).

## Install

Until the first release, install from git:

```sh
pip install git+https://github.com/tilli-pro/pynudge
```

Python 3.11 or later. The one direct dependency is `httpx` 0.27 or later. The package is for servers only,
because the API key is a secret that must never reach a browser or an app you ship to users.

## Client

Create one client per API key and share it. Every argument of every method is keyword-only.

```python
import os

from pynudge import NudgeClient

nudge = NudgeClient(api_key=os.environ["NUDGE_API_KEY"])
```

| Option | Default | Meaning |
|---|---|---|
| `api_key` | required | The raw key, without a `Bearer ` prefix. Visible ASCII, with whitespace only at the edges. |
| `base_url` | `DEFAULT_BASE_URL`, `https://app.nudge.net/api` | The API root, which ends in `/api`. The SDK appends the versioned routes. |
| `timeout` | `10.0` | Seconds, above 0 and at most `600.0` (10 minutes). |
| `http_client` | a client the SDK creates | An `httpx.Client`, or an `httpx.AsyncClient` for `AsyncNudgeClient`, to reuse. Not allowed together with `transport`. |
| `transport` | the HTTP transport | Replaces the HTTP transport. Tests pass a fake. |

The API roots are production `https://app.nudge.net/api` (the default), staging `https://staging.nudge.net/api`
and QA `https://qa.nudge.net/api`. A root without `/api` reaches no route.

The key is stripped of whitespace at its edges, so a key read from a file with a trailing newline works. A key
with a space or any other character that is not visible ASCII inside it is refused, so `Bearer <key>` is too. A
`base_url` must be an `http` or `https` URL with a host; one that carries credentials
(`https://user:pass@host/api`), a query, a fragment or whitespace is refused.

Options are checked when the client is created: a bad option raises a `NudgeError` with code `invalid` at once.

### Sync, async and closing

`NudgeClient` and `AsyncNudgeClient` take the same options and have the same methods; on the async one the
methods are awaited. Both are context managers:

```python
with NudgeClient(api_key=os.environ["NUDGE_API_KEY"]) as client:
    client.stats.list(channel="email", time_zone="UTC")
```

```python
import asyncio

from pynudge import AsyncNudgeClient, Recipient


async def main() -> None:
    async with AsyncNudgeClient(api_key=os.environ["NUDGE_API_KEY"]) as client:
        await client.send(
            external_ref="welcome",
            channel="email",
            to=Recipient(email="recipient@example.com"),
            merge_tags={"firstName": "Sam", "link": "https://example.com/start"},
            idempotency_key="billing-service:production:welcome:user-43:email",
        )


asyncio.run(main())
```

Outside a `with` block, call `close()`, or `await aclose()`. Closing closes only an HTTP client that the SDK
created: an `http_client` or a `transport` you passed stays yours to close.

### Timeouts

Every method takes `timeout=`, in seconds, which replaces the client's timeout for that call:

```python
nudge.stats.list(channel="email", time_zone="UTC", timeout=30.0)
```

A timeout is at most `600.0` seconds (10 minutes), on the client and per call. A longer one is refused as
`invalid`, not shortened.

The HTTP transport hands the timeout to `httpx`, which applies it to each phase of a request (connect, write,
read, pool), not as one total deadline. There is no cancel signal: an async caller cancels the task, and a sync
call cannot be cancelled. A cancelled call raises `asyncio.CancelledError`, not a `NudgeError`, and Nudge may
already have acted on it.

### Your own HTTP client

An `http_client` is used as you configured it: its default headers, `auth` and cookies apply to every request,
as do its proxy and TLS settings. A client-level `auth` **replaces the API key header**, so do not set one. The
SDK follows no redirect, whichever client sends the request, because a followed redirect could carry the key to
another host.

An event hook that raises, such as one that calls `raise_for_status()`, hides the answer from the SDK: a real
status then becomes `network`, and its meaning is lost. Leave judging the status to the SDK.

### Transports

`HttpTransport(api_key=..., base_url=..., http_client=...)` is what `NudgeClient` uses by default, and
`AsyncHttpTransport` is its async form. A transport has one method, `request`, which takes a `NudgeRequest` and
returns a `NudgeResponse`; the `Transport` and `AsyncTransport` protocols describe it. A transport moves bytes
and never judges a status: the client does that, so every transport behaves the same. It signals that no
response arrived by raising. A custom transport signals a timeout by raising the builtin `TimeoutError`, which
becomes `timeout`; any other exception becomes `network`, and so does returning anything but a `NudgeResponse`.
A `NudgeError` it raises itself passes through unchanged, including its `retryable`. A custom transport must
apply `request.timeout` itself. A `NudgeRequest` carries `json`, `form` (a tuple of `NudgeFormPart`), or
neither; no operation in this version uses `form`. A client given a `transport` still requires and checks
`api_key`.

## Send

```python
from pynudge import Recipient

result = nudge.send(
    external_ref="welcome",
    channel="email",
    to=Recipient(email="recipient@example.com"),
    merge_tags={"firstName": "Sam", "link": "https://example.com/start"},
    idempotency_key="billing-service:production:welcome:user-42:email",
    recipient_id="user-42",
)
print(result.notification_log_id)

nudge.send(
    nudge_id=1001,
    channel="sms",
    to=Recipient(phone="+15550100001"),
    merge_tags={"firstName": "Sam"},
    idempotency_key="billing-service:production:welcome:user-42:sms",
)
```

- Name the template with exactly one of `external_ref` (its `NudgeExternalRef`) and `nudge_id`. Nudge looks an
  external ref up per channel, so the email record and the SMS record are separate and share the ref.
- `channel` is `"email"` or `"sms"` for now.
- One call sends one channel to one recipient. Two channels are two calls. An address or number with a comma is
  refused, because Nudge would split it into several recipients.
- A `Recipient` carries exactly the field for its channel: `email` for email, `phone` for SMS. Giving the other
  field too is refused. A phone number carries its country code.
- `merge_tags` maps tag names, without `%`, to string values. Names are unique ignoring case. Nudge refuses the
  tags it generates itself (such as `Unsubscribe`, `ManagePreferences` and `PaymentUrl`), and refuses a call
  that omits a tag the template uses. Extra tags are accepted.
- `recipient_id` is stored on the log and keys Nudge's per-recipient rate limit; without it the address does.
  When given, it must not be blank.
- A returned `SendResult` means Nudge accepted the send, not that it was delivered. Read delivery from the
  stats. It has `accepted` (always `True`), `notification_log_id` (the one log Nudge created) and `fan_out`. An
  answer without exactly one log id is not a result: an empty id raises `rejected` (nothing was queued), an
  error text in its place `invalid`, and a missing id or several ids `server`.
- `fan_out` is `()` unless a rule on the Nudge account sends the same nudge on other channels too. Then it
  holds one `SendLeg` for each channel the rule added (see [Errors](#errors)).

## Idempotency

An idempotency key makes a retry safe: a repeat of a send that already succeeded answers the first send's log
id instead of sending again.

- The caller generates the key; the SDK never does. A random key made inside the SDK would be different on
  every retry and protect nothing. A key is 1 to 200 characters and not blank; anything else is refused as
  `invalid` before a request is made.
- Nudge scopes a key to the whole account, across every ref and channel. Every caller and every deployment that
  uses the same Nudge account shares that space, so a key must be unique account-wide, not only within the
  caller's own database: prefix it with the consumer and its deployment, and build it from a value that
  survives a database reset where ids restart. For example `billing-service:production:<invoice id>:<channel>`.
- Nudge keeps a key five minutes by default, and records it only after a successful send. A failed send is not
  recorded, so its retry sends again, and two overlapping attempts with the same key can both send.
- That window is not durable deduplication. A caller that must send once keeps its own record of what it sent,
  and treats the key as protection for a quick retry only.
- A retry passes the same key, and retries only an error whose `retryable` is `True` (see [Errors](#errors)).
  Without a key `retryable` is `False` after a `server`, `network` or `timeout` error, because Nudge may have
  sent and a repeat would send again.

## Stats

```python
from datetime import datetime

page = nudge.stats.list(
    channel="email",
    time_zone="America/New_York",
    email="recipient@example.com",
    from_=datetime(2026, 10, 11),
    to=datetime(2026, 10, 11, 23, 59, 59),
    top=50,
)
for entry in page.entries:
    print(entry.notification_log_id, entry.status_text, entry.scheduled_on)
```

- `channel` is `"email"` or `"sms"` for now, here and in `details`. `time_zone` is an IANA name.
- `from_` and `to` are naive `datetime`s, the wall time in `time_zone`, and are sent to the second. An aware
  one is refused. The times in the results are strings, wall time in the same zone.
- Nudge returns the logs scheduled in `[from_, to + 24 hours)`: it adds a day after `to`. The SDK sends `to`
  unchanged and does not compensate, so filter the entries if you need a hard end. Without `from_` the window
  starts 7 days ago; without `to` it ends 24 hours from now.
- `top` is 1 to 100 (Nudge's default is 10) and `skip` is 0 or more. The page does not expose a total: page
  until `len(page.entries) < top`.
- `notification_log_id`, `recipient_id` and `email` filter the list. `None` means no filter. A blank or
  non-string value is refused as `invalid`, so that an unset variable does not list every recipient's logs.
- `phone` is sent as its digits only, because Nudge stores logged numbers bare and matches them exactly; it
  must hold at least one digit. `status` is Nudge's `NotificationLogStatus` number.

A `NotificationLogPage` holds `entries`, a tuple of `NotificationLogEntry`: `notification_log_id`,
`recipient_id`, `email`, `phone`, `scheduled_on`, `sent_on`, `status`, `status_text`, `failure_description`,
`nudge_name` and `clicks_count`.

```python
details = nudge.stats.details(
    channel="email",
    notification_log_id="00000000-0000-4000-8000-000000000001",
)
print(details.status, details.payment_url, details.custom_fields, details.merge_tags)
```

A `NotificationDetails` also has `notification_log_id`, `recipient_id`, `email` and `phone`. `merge_tags` is a
tuple of `DetailMergeTag` (`name`, `value`, `is_service_tag`), and is `()` when Nudge has archived the log and
sends `null`.

## Preferences

```python
from datetime import UTC

from pynudge import PreferenceChange

current = nudge.preferences.get(recipient_id="user-42")
history = nudge.preferences.history(recipient_id="user-42")

nudge.preferences.update(
    recipient_id="user-42",
    email="recipient@example.com",
    changes=[
        PreferenceChange(
            preference_type="newsletter",
            email=True,
            sms=False,
            unsubscribe_reason="too many messages",
        )
    ],
    consent_date=datetime(2026, 10, 11, 9, 0, tzinfo=UTC),
)
```

- `get` and `history` return a tuple of `RecipientPreference`: `preference_type`, `channel`, `is_subscribed`,
  `last_modified_on`, `modified_by`, `unsubscribe_reason`, `terms_version`, `ip_address` and
  `confirmation_sent_on`.
- `channel` is lower-case and one of the eight names Nudge has: `email`, `sms`, `whatsapp`, `push`, `ivr`,
  `webform`, `print` and `wallet` (the type `PreferenceChannel`). A row on any other channel is left out.
- `update` needs at least one of `recipient_id`, `email` and `phone`, none of those given blank, and a list or
  tuple of at least one `PreferenceChange`. Pass a phone number with its country code.
- `preference_type` is a category's external preference ref, or its name. A flag left as `None` is not sent. An
  unknown category raises `invalid`.
- `unsubscribe_reason` is at most 100 characters. `consent_date` is an aware `datetime`, sent as UTC; a naive
  one is refused. `update` also takes `ip_address` and `terms_version`, and returns `None`.
- All three take `custom_fields`, a mapping of names to string values.

## Errors

Every failed call raises a `NudgeError`; no method returns a failure. Branch on `code`, whose type is
`NudgeErrorCode`:

| Code | Meaning | `retryable` |
|---|---|---|
| `unauthorized` | The key is missing, unknown, or not allowed from this IP address. | no |
| `not-found` | The ref or id has no active nudge on that channel, or the log id is unknown. | no |
| `invalid` | Refused by the SDK or by Nudge as malformed or not permitted: merge tags, phone numbers, account limits, balance, an unknown route. | no |
| `rejected` | Nudge processed the send and did not send it: the recipient is unsubscribed (`nudge_err_code` 138), suppressed (146), has given no consent (147), is on the do-not-call list (148) or has a reassigned number (149); or the recipient failed, or nothing was queued. | no |
| `conflict` | Reserved: no route in this version answers 409. | no |
| `rate-limited` | The account's or the recipient's limit. Nudge did not carry the call out. | yes |
| `server` | Nudge failed, or answered a success it could not have meant. | when safe |
| `network` | No usable response. The outcome is unknown and Nudge may have sent. | when safe |
| `timeout` | No response within `timeout`. The outcome is unknown and Nudge may have sent. | when safe |

`retryable` is `True` only when repeating this exact call is safe and can help. "When safe" means that a repeat
cannot do the work twice: a read, a preference update, or a send that carries an `idempotency_key`. A send
without a key is not retryable after a `timeout`, `network` or `server` error. `retryable` is a fact, not a
schedule: the SDK retries nothing and keeps no queue.

```python
import logging

from pynudge import NudgeError

logger = logging.getLogger(__name__)

try:
    nudge.send(
        external_ref="welcome",
        channel="sms",
        to=Recipient(phone="+15550100002"),
        merge_tags={"firstName": "Sam"},
    )
except NudgeError as error:
    logger.warning("%s (retryable=%s)", error, error.retryable)
```

A `NudgeError` has these attributes:

| Attribute | Meaning |
|---|---|
| `code` | One of the codes above. |
| `operation` | `send`, `stats.list`, `stats.details`, `preferences.get`, `preferences.history` or `preferences.update`; `NudgeClient` or `HttpTransport` for a bad option. |
| `status` | The HTTP status, `None` when there was no response or no request. |
| `retryable` | Whether to repeat the call, as above. |
| `transient` | `True` for `rate-limited`, `server`, `network` and `timeout`: the kind of failure that can pass by itself, whether or not a repeat is safe. Decide on a repeat with `retryable`. |
| `retry_after_seconds` | On `rate-limited`: a `Retry-After` header, or the wait Nudge names, rounded up to whole seconds. `None` when Nudge names no wait. |
| `nudge_err_code` | Nudge's own error number, when the body carries one. |
| `notification_log_id` | The log behind a `rejected` send, when Nudge created one. |
| `fan_out` | A tuple of `SendLeg`, `()` when there is none. |
| `server_message` | Nudge's own text, which may name the recipient. |

- `str(error)` is only `nudge <operation>: <code>`, plus ` (HTTP <status>)` when there is a status.
  `server_message` is not in `str`, `repr` or `args`, but it is an ordinary attribute: a serialiser that dumps
  every attribute copies it. Read it deliberately.
- A `SendLeg` is `channel`, `accepted`, `notification_log_id`, `code` (one of the codes above, `None` when
  accepted) and `nudge_err_code`. `channel` has the type `Channel`. The type of a send's `channel` is
  `SendChannel`, which already names channels that later versions add; only `email` and `sms` are accepted now.
  The leg of the channel you asked for is not in `fan_out`: the result or the error itself reports it. When the
  send you asked for fails and a leg was accepted, that channel was sent, so `retryable` is `False` whatever
  the code: a repeat would send it again.
- For `network` and `timeout`, `__cause__` is the exception the transport raised, if it raised one. The HTTP
  transport raises a builtin `TimeoutError`, or a builtin `ConnectionError` for any other `httpx` failure; its
  message is the name of the `httpx` class, such as `ConnectError`, and it chains nothing further.

## Testing with the fake transport

`pynudge.testing` has `FakeTransport`, which stands in for Nudge, and `AsyncFakeTransport` for the async
client. It checks each send against a catalogue you declare, one `FakeTemplate` per Nudge record:

```python
from pynudge import NudgeClient, Recipient
from pynudge.testing import FakeTemplate, FakeTransport

templates = [
    FakeTemplate(external_ref="welcome", channel="email", merge_tags=("firstName", "link")),
    FakeTemplate(external_ref="welcome", channel="sms", merge_tags=("firstName",), nudge_id=1001),
    FakeTemplate(external_ref="receipt", channel="email", merge_tags=()),
]

fake = FakeTransport(templates=templates)
client = NudgeClient(api_key="test-api-key", transport=fake)

client.send(
    external_ref="welcome",
    channel="email",
    to=Recipient(email="recipient@example.com"),
    merge_tags={"firstName": "Sam", "link": "https://example.com/start"},
)
assert fake.sent[0].to == Recipient(email="recipient@example.com")
assert fake.requests[0].path == "v2/Nudge/Send"
```

- An `external_ref` or `nudge_id` with no template on that channel raises `not-found`; a tag set that differs
  from the template's raises `invalid`. A repeated `idempotency_key` answers the first send's log id and is
  recorded once. Log ids count up from `00000000-0000-4000-8000-000000000001`.
- `sent` holds the accepted first sends as `SentMessage` records read back from the wire body, so a test also
  checks the SDK's wire mapping. `requests` holds every request, in order.
- `intercept` returns a `NudgeResponse` for a request, or `None` to let the fake answer. Use it to reach the
  error codes. Raise `TimeoutError` from it to get `timeout`, and any other exception to get `network`. It is a
  plain function for both fakes.

```python
from pynudge import NudgeRequest, NudgeResponse


def throttle(request: NudgeRequest) -> NudgeResponse | None:
    if request.operation == "send":
        return NudgeResponse(status=429, headers={}, body=None)
    return None


throttled = NudgeClient(
    api_key="test-api-key",
    transport=FakeTransport(templates=templates, intercept=throttle),
)
```

- Every operation other than `send` answers `invalid` until you script it with `intercept`.
- The fake is stricter than Nudge on purpose: it compares refs and tag names exactly and requires equal tag
  sets, where Nudge ignores case in refs and accepts extra tags. A test that passes on the fake implies Nudge
  accepts the call when the records exist as declared; the converse need not hold. Check the records themselves
  with a real send.
- The fake uses no timer and no randomness, so it never times out by itself. A catalogue in which a send could
  match two templates, or a `nudge_id` that is not a positive integer, raises `ValueError`.

## Differences from nudge.js

The comparison is with nudge.js 1.0, which is not released yet: in 0.2.0, for example, `send` is
`sendByTemplate`. For what both have, the routes, wire fields and error codes are the same. The surface follows
Python:

| nudge.js | pynudge |
|---|---|
| `createNudgeClient(options)` | `NudgeClient(...)` and `AsyncNudgeClient(...)`, both context managers |
| `createHttpTransport`, `createFakeTransport` | `HttpTransport` / `AsyncHttpTransport`, `FakeTransport` / `AsyncFakeTransport` (in `pynudge.testing`) |
| `isNudgeError(e)` | `isinstance(e, NudgeError)` |
| `fetch` | `http_client` |
| `timeoutMs`, whole milliseconds, one deadline | `timeout`, seconds, applied to each phase of a request |
| `{ signal, timeoutMs }` as a last argument | a `timeout=` keyword; no `signal` |
| one input object per call | keyword-only arguments; `external_ref` or `nudge_id`; `Recipient` and `PreferenceChange` dataclasses |
| `from` | `from_` |
| arrays and plain objects in results | tuples and frozen dataclasses |
| time strings as input | a naive `datetime` for stats `from_` and `to`, an aware one for `consent_date`; results keep strings |
| `serverMessage` is non-enumerable | `server_message` is left out of `str`, `repr` and `args` |

pynudge is also deliberately stricter, or different, here:

- **Stats filters:** a `notification_log_id`, `recipient_id` or `email` filter that is supplied but blank or not
  a string is refused as `invalid`; nudge.js sends it as given. `None` means no filter.
- **Credentials in `base_url`** (`https://user:pass@host/...`) are refused as `invalid`, and so are a query, a
  fragment and whitespace.
- **Recipients:** a `Recipient` must carry exactly the field for its channel; nudge.js ignores the others.
- **Your own `http_client`** is used as given: its default headers, `auth` and cookies apply, and a
  client-level `auth` would replace the API key header. The SDK follows no redirect.
- **The API key** is stripped of edge whitespace, so a key read from a file with a trailing newline works.
- **`retryable`** means "repeating this exact call is safe": a send without an idempotency key is not retryable
  after a `timeout`, `network` or `server` error.

## Security notes

- The API key is kept by the HTTP transport. It is sent raw in the `authorization` header, as Nudge expects.
  The SDK never logs it and attaches it to no error.
- The HTTP transport puts no `httpx` exception, and so no request, on an error's `__cause__` or `__context__`.
  A request that cannot be encoded raises `invalid` with no chained exception.
- **Two limits.** An exception other than an `httpx` one, raised by your own `http_client`'s hooks, `auth` or
  transport, or anything raised by a custom `Transport`, reaches `__cause__` as that code raised it, with
  whatever it holds. And a tool that captures the local variables of traceback frames (an error reporter with
  local-variable capture on, for example) can still see your input and the client object.
- An `http://` `base_url` sends the key in clear text. Use `https://` for anything but a local test server.
- The HTTP client that pynudge creates honours the proxy environment variables (`HTTPS_PROXY` and similar), as
  `httpx` does. Pass your own `http_client` with `trust_env=False` to ignore them.
- The SDK writes no logs. `httpx` itself logs each request's method, URL and status at `INFO` on the `httpx`
  logger.
- A `NudgeError`'s own attributes carry no request input, and its message never holds Nudge's text, a
  recipient, a merge-tag value or the key. Treat `server_message` as possibly naming the recipient.
- Keep the key on the server, out of your repository; read it from the environment or a secret store.

## Licence

MIT. See `LICENSE`.
