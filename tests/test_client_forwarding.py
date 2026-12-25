"""No keyword is dropped between a client method and the builder of its operation."""

import inspect
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from pynudge._client import AsyncNudgeClient, NudgeClient
from pynudge._preferences import (
    PreferenceChange,
    preferences_lookup_operation,
    preferences_update_operation,
)
from pynudge._send import Recipient, send_operation
from pynudge._stats import stats_details_operation, stats_list_operation
from pynudge._transport import NudgeRequest, NudgeResponse, Operation

LOG_ID = "00000000-0000-4000-8000-000000000001"
TIMEOUT = 3.5  # not the client's default

SEND: dict[str, Any] = {
    "channel": "sms",
    "to": Recipient(phone="+15550100001"),
    "merge_tags": {"fixtureTag": "fixture value"},
    "idempotency_key": "fixture-key",
    "recipient_id": "fixture-recipient",
    "timeout": TIMEOUT,
}
LOOKUP: dict[str, Any] = {
    "recipient_id": "fixture-recipient",
    "custom_fields": {"fixtureField": "fixture value"},
    "timeout": TIMEOUT,
}

# method path -> (builder, the keyword sets that together use every keyword, an accepting body)
CASES: dict[str, tuple[Callable[..., Operation[Any]], list[dict[str, Any]], object]] = {
    "send": (
        send_operation,
        # external_ref and nudge_id cannot go together.
        [{**SEND, "external_ref": "fixture-ref"}, {**SEND, "nudge_id": 42}],
        {"NotificationLogId": LOG_ID},
    ),
    "stats.list": (
        stats_list_operation,
        [
            {
                "channel": "sms",
                "time_zone": "Europe/Paris",
                "notification_log_id": LOG_ID,
                "recipient_id": "fixture-recipient",
                "email": "recipient-1@example.com",
                "phone": "+15550100001",
                "status": 4,
                "from_": datetime(2026, 10, 11, 1, 2, 3),
                "to": datetime(2026, 10, 12, 4, 5, 6),
                "skip": 5,
                "top": 7,
                "timeout": TIMEOUT,
            }
        ],
        {"data": {"pageData": []}},
    ),
    "stats.details": (
        stats_details_operation,
        [{"channel": "sms", "notification_log_id": LOG_ID, "timeout": TIMEOUT}],
        {"data": {"id": LOG_ID, "status": "Delivered"}},
    ),
    "preferences.get": (
        lambda **kwargs: preferences_lookup_operation("preferences.get", **kwargs),
        [LOOKUP],
        [],
    ),
    "preferences.history": (
        lambda **kwargs: preferences_lookup_operation("preferences.history", **kwargs),
        [LOOKUP],
        [],
    ),
    "preferences.update": (
        preferences_update_operation,
        [
            {
                "changes": [PreferenceChange(preference_type="Fixture category", sms=False)],
                "recipient_id": "fixture-recipient",
                "email": "recipient-1@example.com",
                "phone": "+15550100001",
                "custom_fields": {"fixtureField": "fixture value"},
                "consent_date": datetime(2026, 10, 11, 1, 2, 3, tzinfo=UTC),
                "ip_address": "192.0.2.10",
                "terms_version": "1.0",
                "timeout": TIMEOUT,
            }
        ],
        {"data": {"success": True}},
    ),
}


def _method(client: object, path: str) -> Any:
    for name in path.split("."):
        client = getattr(client, name)
    return client


@pytest.mark.parametrize("path", CASES)
def test_the_cases_use_every_keyword_of_both_clients(path: str) -> None:
    used = {name for kwargs in CASES[path][1] for name in kwargs}
    for cls in (NudgeClient, AsyncNudgeClient):
        client = cls(api_key="test-api-key")
        assert set(inspect.signature(_method(client, path)).parameters) == used


@pytest.mark.parametrize(
    ("path", "kwargs"),
    [(path, kwargs) for path, (_, cases, _) in CASES.items() for kwargs in cases],
)
def test_the_transport_gets_the_request_the_builder_makes(
    make_client: Callable[..., Any], path: str, kwargs: dict[str, Any]
) -> None:
    build, _, accepted = CASES[path]
    requests: list[NudgeRequest] = []

    def handler(request: NudgeRequest) -> NudgeResponse:
        requests.append(request)
        return NudgeResponse(200, {}, accepted)

    _method(make_client(handler), path)(**kwargs)

    assert requests == [build(**kwargs).request]
