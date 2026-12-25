"""Each recorded exchange, on both clients: the request sent and what comes back."""

import asyncio
import inspect
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fixture_outcomes import FIXTURE_OUTCOMES, OK, Fails, placeholder_id

from pynudge._classify import classify_response
from pynudge._client import AsyncNudgeClient, NudgeClient
from pynudge._errors import NudgeError, SendLeg
from pynudge._http import AsyncHttpTransport, HttpTransport
from pynudge._preferences import PreferenceChange, RecipientPreference
from pynudge._send import Recipient, SendResult
from pynudge._stats import (
    DetailMergeTag,
    NotificationDetails,
    NotificationLogEntry,
    NotificationLogPage,
)
from pynudge._transport import NudgeRequest, NudgeResponse

FIXTURES_DIR = Path(__file__).parent / "fixtures"
BASE_URL = "https://nudge.example.com/api"
API_KEY = "test-api-key"
EMAIL = "recipient-1@example.com"
PHONE = "+15550100001"
TAGS = {"fixtureTag": "fixture value"}


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def operation_of(name: str) -> str:
    return name.rsplit(".", 1)[0]


NAMES = sorted(path.stem for path in FIXTURES_DIR.glob("*.json"))

# Requests the client never sends, each with why.
TRANSPORT_ONLY = [
    "send.duplicate-tag",  # one tag name twice, ignoring case: refused locally
    "send.logid-empty",  # the push channel, which this step does not send on
    "send.problem-details",  # a body Nudge cannot bind, on purpose
    "send.recipient-failed",  # two comma-joined recipients: refused locally
]

# The legs an account rule added, written from the recorded Results and independent of src/.
FAN_OUT: dict[str, tuple[SendLeg, ...]] = {
    "send.fanout-accepted": (
        SendLeg(
            channel="sms",
            accepted=False,
            code="invalid",
            nudge_err_code=115,
            notification_log_id=None,
        ),
    ),
    "send.fanout-rejected": (
        SendLeg(channel="sms", accepted=True, notification_log_id=placeholder_id(2)),
    ),
}

RETRY_AFTER = {"send.rate-limited-recipient": 2468}

# A client call, on either client: the async one returns a coroutine.
Call = Callable[[Any], Any]


def send(**changes: Any) -> Call:
    arguments: dict[str, Any] = {
        "external_ref": "fixture-ref",
        "channel": "email",
        "to": Recipient(email=EMAIL),
        "merge_tags": TAGS,
        **changes,
    }
    return lambda client: client.send(**arguments)


def send_sms(**changes: Any) -> Call:
    return send(**{"channel": "sms", "to": Recipient(phone=PHONE), **changes})


def list_window(client: Any) -> Any:
    body = load_fixture("stats.list.window")["request"]["body"]
    return client.stats.list(
        channel="email",
        time_zone=body["ianaTimeZoneId"],
        email=body["email"],
        from_=datetime.fromisoformat(body["fromTime"]),
        to=datetime.fromisoformat(body["toTime"]),
        top=body["top"],
    )


def update_first_change(name: str) -> Call:
    first = load_fixture(name)["request"]["body"]["preferences"][0]
    change = PreferenceChange(preference_type=first["preferenceType"], email=True)
    return lambda client: client.preferences.update(
        recipient_id="fixture-recipient", email=EMAIL, changes=[change]
    )


def details(client: Any) -> Any:
    return client.stats.details(channel="email", notification_log_id=placeholder_id(1))


def get(client: Any) -> Any:
    return client.preferences.get(recipient_id="fixture-recipient")


def history(client: Any) -> Any:
    return client.preferences.history(recipient_id="fixture-recipient")


plain_email = send()
keyed_email = send(idempotency_key=placeholder_id(1))

CALLS: dict[str, Call] = {
    "send.accepted": keyed_email,
    "send.replay": keyed_email,
    "send.unknown-ref": send(external_ref="fixture-ref-unknown"),
    "send.inactive-nudge": send(external_ref="fixture-ref-inactive"),
    "send.missing-merge-tag": send(merge_tags={}),
    "send.link-tag-refused": send(
        merge_tags={**TAGS, "Unsubscribe": "https://example.com/unsubscribe"}
    ),
    "send.unauthorized-key": plain_email,
    "send.ip-not-allowed": plain_email,
    "send.rate-limited-account": plain_email,
    "send.rate-limited-recipient": plain_email,
    "send.all-unsubscribed": plain_email,
    "send.suppressed": plain_email,
    "send.no-consent": plain_email,
    "send.do-not-call": send_sms(),
    "send.reassigned-number": send_sms(merge_tags={**TAGS, "LastContactDate": "2026-10-11"}),
    "send.logid-error-text": plain_email,
    "send.logid-missing": plain_email,
    "send.fanout-accepted": plain_email,
    "send.fanout-rejected": send(merge_tags={**TAGS, "PhoneNumber": PHONE}),
    "send.nudge-id-accepted": send(external_ref=None, nudge_id=42),
    "send.server-error": plain_email,
    "send.not-enough-balance": send_sms(),
    "send.exception-filter": plain_email,
    "send.sms-accepted": send_sms(idempotency_key=placeholder_id(1)),
    "send.sms-number-refused": send_sms(to=Recipient(phone="+1555")),
    "stats.list.window": list_window,
    "stats.details.null-merge-tags": details,
    "stats.details.merge-tags": details,
    "stats.details.unknown-id": details,
    "stats.details.exception": details,
    "preferences.get.found": get,
    "preferences.get.other-channels": get,
    "preferences.history.found": history,
    "preferences.update.accepted": update_first_change("preferences.update.accepted"),
    "preferences.update.refused": update_first_change("preferences.update.refused"),
}


# What a success must return, written from the recorded response body and independent of src/'s
# readers.
def send_result(body: Any, name: str) -> SendResult:
    return SendResult(notification_log_id=body["NotificationLogId"], fan_out=FAN_OUT.get(name, ()))


def log_page(body: Any, name: str) -> NotificationLogPage:
    return NotificationLogPage(
        entries=tuple(
            NotificationLogEntry(
                notification_log_id=entry["guid"],
                recipient_id=entry.get("recipientId"),
                email=entry.get("toEmail"),
                phone=entry.get("mobileNumber"),
                scheduled_on=entry["scheduledOn"],
                sent_on=entry.get("sentOn"),
                status=entry["status"],
                status_text=entry["statusText"],
                failure_description=entry.get("failureDescription"),
                nudge_name=entry.get("nudgeName"),
                clicks_count=entry["clicksCount"],
            )
            for entry in body["data"]["pageData"]
        )
    )


def log_details(body: Any, name: str) -> NotificationDetails:
    data = body["data"]
    return NotificationDetails(
        notification_log_id=data["id"],
        recipient_id=data.get("recipientId"),
        email=data.get("email"),
        phone=data.get("phoneNumber"),
        status=data["status"],
        custom_fields=data.get("customFields") or {},
        payment_url=data.get("paymentUrl"),
        merge_tags=tuple(
            DetailMergeTag(
                name=tag["name"],
                value=tag.get("value") or "",
                is_service_tag=tag.get("isServiceTag") is True,
            )
            for tag in data.get("mergeTags") or []
        ),
    )


def preference_list(body: Any, name: str) -> tuple[RecipientPreference, ...]:
    return tuple(
        RecipientPreference(
            preference_type=item["preferenceType"],
            channel=item["channel"].lower(),
            is_subscribed=item["isSubscribed"],
            last_modified_on=item.get("lastModifiedOn"),
            modified_by=item.get("modifiedBy"),
            unsubscribe_reason=item.get("unsubscribeReason"),
            terms_version=item.get("termsVersion"),
            ip_address=item.get("ipAddress"),
            confirmation_sent_on=item.get("subscribeConfEmailSentTime"),
        )
        for item in body
    )


RESULTS: dict[str, Callable[[Any, str], object]] = {
    "send": send_result,
    "stats.list": log_page,
    "stats.details": log_details,
    "preferences.get": preference_list,
    "preferences.history": preference_list,
    "preferences.update": lambda body, name: None,
}


class Replay:
    """A `MockTransport` handler that answers with the recorded response and keeps each request."""

    def __init__(self, fixture: dict[str, Any]) -> None:
        self._response = fixture["response"]
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = self._response["body"]
        if body is None:
            text = ""
        else:
            text = body if isinstance(body, str) else json.dumps(body)
        return httpx.Response(
            self._response["status"], headers=self._response["headers"], text=text
        )


def assert_sent(replay: Replay, fixture: dict[str, Any]) -> None:
    expected = fixture["request"]
    (request,) = replay.requests
    assert request.method == expected["method"]
    assert str(request.url.copy_with(query=None)) == f"{BASE_URL}/{expected['path']}"
    assert sorted(request.url.params.multi_items()) == sorted(expected.get("query", {}).items())
    if "body" in expected:
        # As text, so that 0 and False, or 1 and 1.0, do not pass for each other.
        sent = json.dumps(json.loads(request.content), sort_keys=True)
        assert sent == json.dumps(expected["body"], sort_keys=True)
    else:
        assert request.content == b""
    assert request.headers["authorization"] == API_KEY


def call_client(kind: str, replay: Replay, call: Call) -> object:
    """Make one call on a new client of this kind, over its real HTTP transport."""
    mock = httpx.MockTransport(replay)
    if kind == "sync":
        client = NudgeClient(
            api_key=API_KEY, base_url=BASE_URL, http_client=httpx.Client(transport=mock)
        )
        return call(client)
    async_client = AsyncNudgeClient(
        api_key=API_KEY, base_url=BASE_URL, http_client=httpx.AsyncClient(transport=mock)
    )

    async def run() -> object:
        result = call(async_client)
        assert inspect.isawaitable(result)
        return await result

    return asyncio.run(run())


def send_directly(kind: str, replay: Replay, request: NudgeRequest) -> NudgeResponse:
    """Put one request on the wire through the HTTP transport, past the client's validation."""
    mock = httpx.MockTransport(replay)
    if kind == "sync":
        return HttpTransport(
            api_key=API_KEY, base_url=BASE_URL, http_client=httpx.Client(transport=mock)
        ).request(request)
    transport = AsyncHttpTransport(
        api_key=API_KEY, base_url=BASE_URL, http_client=httpx.AsyncClient(transport=mock)
    )
    return asyncio.run(transport.request(request))


@pytest.fixture(params=["sync", "async"])
def kind(request: pytest.FixtureRequest) -> str:
    return request.param


def test_the_outcomes_and_the_directory_hold_the_same_39_fixtures() -> None:
    assert sorted(FIXTURE_OUTCOMES) == NAMES
    assert len(NAMES) == 39


def test_every_fixture_is_called_or_classified_directly() -> None:
    assert sorted([*CALLS, *TRANSPORT_ONLY]) == NAMES


def test_every_body_with_results_names_its_fan_out() -> None:
    with_results = [
        name for name in NAMES if "Results" in (load_fixture(name)["response"]["body"] or {})
    ]
    assert with_results == sorted(FAN_OUT)


@pytest.mark.parametrize("name", sorted(CALLS))
def test_sends_the_recorded_request_and_gets_its_outcome(kind: str, name: str) -> None:
    fixture = load_fixture(name)
    replay = Replay(fixture)
    outcome = FIXTURE_OUTCOMES[name]
    if outcome == OK:
        expected = RESULTS[operation_of(name)](fixture["response"]["body"], name)
        assert call_client(kind, replay, CALLS[name]) == expected
    else:
        assert isinstance(outcome, Fails)
        with pytest.raises(NudgeError) as raised:
            call_client(kind, replay, CALLS[name])
        error = raised.value
        assert error.operation == operation_of(name)
        assert error.code == outcome.code
        assert error.status == outcome.status
        assert error.nudge_err_code == outcome.nudge_err_code
        assert error.notification_log_id == outcome.notification_log_id
        assert error.retry_after_seconds == RETRY_AFTER.get(name)
        assert error.fan_out == FAN_OUT.get(name, ())
    assert_sent(replay, fixture)


@pytest.mark.parametrize("name", TRANSPORT_ONLY)
def test_classifies_what_the_client_never_sends(kind: str, name: str) -> None:
    fixture = load_fixture(name)
    replay = Replay(fixture)
    recorded = fixture["request"]
    operation = operation_of(name)
    response = send_directly(
        kind,
        replay,
        NudgeRequest(
            operation=operation,
            method=recorded["method"],
            path=recorded["path"],
            json=recorded["body"],
        ),
    )
    assert_sent(replay, fixture)

    outcome = FIXTURE_OUTCOMES[name]
    assert isinstance(outcome, Fails)
    channel = "push" if name == "send.logid-empty" else "email"
    error = classify_response(operation, response, requested_channel=channel)
    assert error is not None
    assert error.operation == operation
    assert error.code == outcome.code
    assert error.status == outcome.status
    assert error.nudge_err_code == outcome.nudge_err_code
    assert error.notification_log_id == outcome.notification_log_id
    assert error.retry_after_seconds is None
    assert error.fan_out == ()


def _refused_calls() -> dict[str, Call]:
    duplicate = load_fixture("send.duplicate-tag")["request"]["body"]["mergeTags"]
    recipients = load_fixture("send.recipient-failed")["request"]["body"]["toEmailAddress"]
    return {
        "send.duplicate-tag": send(
            merge_tags={tag["tagName"]: tag["tagValue"] for tag in duplicate}
        ),
        "send.logid-empty": send(channel="push", to=Recipient()),
        "send.recipient-failed": send(to=Recipient(email=recipients)),
    }


@pytest.mark.parametrize("name", sorted(_refused_calls()))
def test_refuses_before_any_request(kind: str, name: str) -> None:
    replay = Replay(load_fixture(name))
    with pytest.raises(NudgeError) as raised:
        call_client(kind, replay, _refused_calls()[name])
    assert (raised.value.code, raised.value.status) == ("invalid", None)
    assert replay.requests == []


@pytest.mark.parametrize("keyed", [True, False])
def test_reads_the_retry_rule_of_a_failed_send(kind: str, keyed: bool) -> None:
    call = keyed_email if keyed else plain_email
    # name -> (retryable, transient)
    rules = {
        "send.rate-limited-recipient": (True, True),
        "send.rate-limited-account": (True, True),
        "send.server-error": (keyed, True),
        "send.fanout-rejected": (False, False),  # the added SMS was sent: no repeat, key or not
    }
    for name, expected in rules.items():
        with pytest.raises(NudgeError) as raised:
            call_client(kind, Replay(load_fixture(name)), call)
        assert (raised.value.retryable, raised.value.transient) == expected, name


def test_a_listed_window_returns_a_log_from_nudges_extra_day(kind: str) -> None:
    fixture = load_fixture("stats.list.window")
    page = call_client(kind, Replay(fixture), list_window)
    assert isinstance(page, NotificationLogPage)
    to = fixture["request"]["body"]["toTime"]
    assert any(entry.scheduled_on > to for entry in page.entries)
