from dataclasses import fields
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, Literal

import pytest

from pynudge import NudgeError
from pynudge._preferences import (
    PreferenceChange,
    RecipientPreference,
    preferences_lookup_operation,
    preferences_update_operation,
)
from pynudge._transport import NudgeRequest, NudgeResponse, Operation

EMAIL = "recipient-1@example.com"
PHONE = "+15550100001"

LOOKUPS: list[Literal["preferences.get", "preferences.history"]] = [
    "preferences.get",
    "preferences.history",
]
LOOKUP_PATHS = ["v1/CustomerPreference/Get", "v1/CustomerPreference/GetHistory"]

PREFERENCE: dict[str, object] = {
    "preferenceType": "Fixture category",
    "channel": "Email",
    "isSubscribed": True,
    "ipAddress": None,
    "termsVersion": None,
    "modifiedBy": None,
    "lastModifiedOn": "2026-10-11T09:00:00",
    "subscribeConfEmailSentTime": None,
    "unsubscribeReason": None,
}


def look(**kw: Any) -> Operation[tuple[RecipientPreference, ...]]:
    base: dict[str, Any] = dict(operation="preferences.get", recipient_id="user-42", timeout=10.0)
    return preferences_lookup_operation(**{**base, **kw})


def upd(**kw: Any) -> Operation[Literal[True]]:
    base: dict[str, Any] = dict(
        changes=[PreferenceChange(preference_type="newsletter", email=True)],
        recipient_id="user-42",
        timeout=10.0,
    )
    return preferences_update_operation(**{**base, **kw})


def read_list(body: object) -> tuple[RecipientPreference, ...] | None:
    return look().read(NudgeResponse(200, {}, body))


def body_of(operation: Operation[Any]) -> dict[str, Any]:
    body: Any = operation.request.json
    return body


def assert_invalid(build: Any, operation: str) -> None:
    with pytest.raises(NudgeError) as caught:
        build()
    assert (caught.value.code, caught.value.operation) == ("invalid", operation)


@pytest.mark.parametrize(("operation", "path"), list(zip(LOOKUPS, LOOKUP_PATHS, strict=True)))
def test_lookup_posts_custom_fields_as_a_tag_list(operation: str, path: str):
    built = look(operation=operation, custom_fields={"segment": "a", "region": "b"}, timeout=3.0)
    assert built.request == NudgeRequest(
        operation=operation,
        method="POST",
        path=path,
        json={
            "recipientId": "user-42",
            "customFields": [
                {"tagName": "segment", "tagValue": "a"},
                {"tagName": "region", "tagValue": "b"},
            ],
        },
        timeout=3.0,
    )
    assert built.replay_safe is True


def test_lookup_sends_an_empty_tag_list_without_custom_fields():
    assert body_of(look()) == {"recipientId": "user-42", "customFields": []}


@pytest.mark.parametrize("operation", LOOKUPS)
@pytest.mark.parametrize("rid", ["", "  ", "\n", None, 42])
def test_lookup_needs_a_filled_recipient_id(operation: str, rid: object):
    assert_invalid(lambda: look(operation=operation, recipient_id=rid), operation)


BAD_CUSTOM_FIELDS: list[object] = [
    [("a", "b")],
    "a=b",
    {"": "b"},
    {"  ": "b"},
    {1: "b"},
    {"a": 1},
    {"a": None},
]


@pytest.mark.parametrize("custom_fields", BAD_CUSTOM_FIELDS)
def test_custom_fields_need_filled_names_and_string_values(custom_fields: object):
    assert_invalid(lambda: look(custom_fields=custom_fields), "preferences.get")
    assert_invalid(lambda: upd(custom_fields=custom_fields), "preferences.update")


def test_custom_field_value_may_be_empty():
    assert body_of(look(custom_fields={"a": ""}))["customFields"] == [
        {"tagName": "a", "tagValue": ""}
    ]


@pytest.mark.parametrize("timeout", [0, -1.0, float("nan")])
def test_bad_timeout_is_invalid(timeout: float):
    assert_invalid(lambda: look(timeout=timeout), "preferences.get")
    assert_invalid(lambda: upd(timeout=timeout), "preferences.update")


def test_lookup_maps_a_preference_and_lower_cases_its_channel():
    full = {
        **PREFERENCE,
        "modifiedBy": "api",
        "termsVersion": "1.0",
        "ipAddress": "192.0.2.10",
        "unsubscribeReason": "fixture reason",
        "subscribeConfEmailSentTime": "2026-10-11T09:05:00",
    }
    assert read_list([full]) == (
        RecipientPreference(
            preference_type="Fixture category",
            channel="email",
            is_subscribed=True,
            last_modified_on="2026-10-11T09:00:00",
            modified_by="api",
            unsubscribe_reason="fixture reason",
            terms_version="1.0",
            ip_address="192.0.2.10",
            confirmation_sent_on="2026-10-11T09:05:00",
        ),
    )
    assert [f.name for f in fields(RecipientPreference)] == [
        "preference_type",
        "channel",
        "is_subscribed",
        "last_modified_on",
        "modified_by",
        "unsubscribe_reason",
        "terms_version",
        "ip_address",
        "confirmation_sent_on",
    ]
    assert read_list([]) == ()


def test_lookup_keeps_the_eight_channels_and_skips_an_unknown_one():
    names = ["Email", "SMS", "WhatsApp", "Push", "IVR", "WebForm", "Print", "Wallet", "Telegram"]
    rows: list[object] = [
        {"preferenceType": "n", "channel": c, "isSubscribed": True} for c in [*names, "", None]
    ]
    rows.append({"preferenceType": "n", "isSubscribed": True})
    result = read_list(rows)
    assert result is not None
    assert [p.channel for p in result] == [
        "email",
        "sms",
        "whatsapp",
        "push",
        "ivr",
        "webform",
        "print",
        "wallet",
    ]


UNREADABLE: list[object] = [
    None,
    "x",
    {},
    {"data": [PREFERENCE]},
    {"not": "a list"},
    [None],
    ["x"],
    [{**PREFERENCE, "preferenceType": 1}],
    [{**PREFERENCE, "preferenceType": None}],
    [{**PREFERENCE, "isSubscribed": "true"}],
    [{k: v for k, v in PREFERENCE.items() if k != "isSubscribed"}],
    [PREFERENCE, None],
]


@pytest.mark.parametrize("body", UNREADABLE)
def test_lookup_refuses_a_body_that_is_not_a_list_of_preferences(body: object):
    assert read_list(body) is None


def test_update_maps_identifiers_changes_and_consent_fields():
    built = upd(
        email=EMAIL,
        phone=PHONE,
        custom_fields={"segment": "a"},
        changes=[
            PreferenceChange(
                preference_type="Fixture category",
                email=True,
                sms=False,
                unsubscribe_reason="fixture reason",
            ),
            PreferenceChange(preference_type="Other category", sms=True),
        ],
        consent_date=datetime(2026, 10, 11, 9, 0, tzinfo=UTC),
        ip_address="192.0.2.10",
        terms_version="1.0",
    )
    assert built.request == NudgeRequest(
        operation="preferences.update",
        method="POST",
        path="v1/CustomerPreference/Update",
        json={
            "recipientId": "user-42",
            "emailAddress": EMAIL,
            "phoneNumber": PHONE,
            "customFields": [{"tagName": "segment", "tagValue": "a"}],
            "preferences": [
                {
                    "preferenceType": "Fixture category",
                    "emailSubscribed": True,
                    "smsSubscribed": False,
                    "unsubscribeReason": "fixture reason",
                },
                {"preferenceType": "Other category", "smsSubscribed": True},
            ],
            "consentDate": "2026-10-11T09:00:00Z",
            "ipAddress": "192.0.2.10",
            "termsVersion": "1.0",
        },
        timeout=10.0,
    )
    assert built.replay_safe is True


def test_update_always_sends_custom_fields_and_only_the_given_optional_keys():
    body = body_of(upd(recipient_id=None, phone=PHONE))
    assert body == {
        "phoneNumber": PHONE,
        "customFields": [],
        "preferences": [{"preferenceType": "newsletter", "emailSubscribed": True}],
    }


@pytest.mark.parametrize("name", ["recipient_id", "email", "phone"])
def test_any_one_identifier_is_enough(name: str):
    upd(**{"recipient_id": None, name: "x"})


@pytest.mark.parametrize("name", ["recipient_id", "email", "phone"])
@pytest.mark.parametrize("value", ["", "   ", "\n", 42])
def test_a_supplied_identifier_that_is_not_filled_is_invalid(name: str, value: object):
    # A blank id is never what the caller means, so it is refused even beside an email.
    others: dict[str, Any] = {"recipient_id": "user-42", "email": EMAIL, "phone": PHONE}
    assert_invalid(lambda: upd(**{**others, name: value}), "preferences.update")


def test_needs_one_identifier_and_one_change():
    assert_invalid(lambda: upd(recipient_id=None), "preferences.update")
    assert_invalid(lambda: upd(changes=[]), "preferences.update")


ONE_CHANGE = PreferenceChange(preference_type="n", email=True)


@pytest.mark.parametrize("changes", [None, ONE_CHANGE, "n", [None], [{"preference_type": "n"}]])
def test_changes_must_be_a_sequence_of_changes(changes: object):
    assert_invalid(lambda: upd(changes=changes), "preferences.update")


def test_changes_may_be_a_tuple():
    assert len(body_of(upd(changes=(ONE_CHANGE, ONE_CHANGE)))["preferences"]) == 2


def test_reason_of_100_characters_is_accepted():
    upd(changes=[PreferenceChange(preference_type="n", unsubscribe_reason="x" * 100)])


@pytest.mark.parametrize("reason", ["x" * 101, 1])
def test_reason_longer_than_100_or_not_a_string_is_invalid(reason: Any):
    change = PreferenceChange(preference_type="n", unsubscribe_reason=reason)
    assert_invalid(lambda: upd(changes=[change]), "preferences.update")


@pytest.mark.parametrize(
    ("consent_date", "sent"),
    [
        (datetime(2026, 10, 11, 5, 0, tzinfo=timezone(timedelta(hours=-4))), "09:00:00Z"),
        (datetime(2026, 10, 11, 9, 0, 0, 999999, tzinfo=UTC), "09:00:00Z"),
    ],
)
def test_consent_date_is_sent_as_utc_with_z(consent_date: datetime, sent: str):
    assert body_of(upd(consent_date=consent_date))["consentDate"] == f"2026-10-11T{sent}"


@pytest.mark.parametrize(
    "consent_date",
    [datetime(2026, 10, 11, 9, 0), date(2026, 10, 11), "2026-10-11T09:00:00Z"],
)
def test_consent_date_must_be_an_aware_datetime(consent_date: object):
    assert_invalid(lambda: upd(consent_date=consent_date), "preferences.update")


@pytest.mark.parametrize(
    "consent_date",
    [
        datetime.min.replace(tzinfo=timezone(timedelta(hours=1))),
        datetime.max.replace(tzinfo=timezone(timedelta(hours=-1))),
    ],
    ids=["before-year-1", "after-year-9999"],
)
def test_consent_date_outside_the_years_of_utc_is_invalid(consent_date: datetime):
    with pytest.raises(NudgeError) as caught:
        upd(consent_date=consent_date)
    assert (caught.value.code, caught.value.operation) == ("invalid", "preferences.update")
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


@pytest.mark.parametrize(
    ("extreme", "sent"),
    [(datetime.min, "0001-01-01T00:00:00Z"), (datetime.max, "9999-12-31T23:59:59Z")],
)
def test_the_first_and_last_instants_of_utc_are_accepted(extreme: datetime, sent: str):
    assert body_of(upd(consent_date=extreme.replace(tzinfo=UTC)))["consentDate"] == sent


def test_update_read_needs_success_true():
    read = upd().read
    assert read(NudgeResponse(200, {}, {"data": {"success": True}})) is True
    assert read(NudgeResponse(200, {}, {"Data": {"Success": True}})) is True
    refused: list[object] = [
        {"data": {"success": False}},
        {"data": {"success": "true"}},
        {"data": {}},
        {"data": None},
        {"success": True},
        [],
        "x",
        None,
    ]
    for body in refused:
        assert read(NudgeResponse(200, {}, body)) is None
