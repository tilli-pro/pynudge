from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest

from pynudge import NudgeError
from pynudge._stats import (
    DetailMergeTag,
    NotificationDetails,
    NotificationLogEntry,
    NotificationLogPage,
    stats_details_operation,
    stats_list_operation,
)
from pynudge._transport import NudgeRequest, NudgeResponse, Operation

EMAIL = "recipient-1@example.com"
PHONE = "+15550100001"
G1 = "00000000-0000-4000-8000-000000000001"
G2 = "00000000-0000-4000-8000-000000000002"

OTHER_CHANNELS = ["whatsapp", "push", "ivr", "fax", "", None, ["email"]]

ENTRY: dict[str, object] = {
    "guid": G1,
    "recipientId": "fixture-recipient",
    "toEmail": EMAIL,
    "mobileNumber": None,
    "scheduledOn": "2026-10-11T09:30:00",
    "status": 4,
    "statusText": "Delivered",
    "failureDescription": None,
    "nudgeName": "Fixture nudge",
    "nudgeRunId": None,
    "clicksCount": 0,
    "sentOn": "2026-10-11T09:30:02",
}

DETAILS: dict[str, object] = {
    "id": G1,
    "recipientId": "fixture-recipient",
    "email": EMAIL,
    "phoneNumber": None,
    "status": "Delivered",
    "paymentUrl": None,
    "customFields": {},
    "mergeTags": [
        {"name": "fixtureTag", "value": "fixture value", "isServiceTag": False},
        {"name": "Unsubscribe", "value": None, "isServiceTag": True},
    ],
}


def lst(**kw: Any) -> Operation[NotificationLogPage]:
    base: dict[str, Any] = dict(channel="email", time_zone="UTC", timeout=10.0)
    return stats_list_operation(**{**base, **kw})


def det(**kw: Any) -> Operation[NotificationDetails]:
    base: dict[str, Any] = dict(channel="email", notification_log_id=G1, timeout=10.0)
    return stats_details_operation(**{**base, **kw})


def body_of(operation: Operation[NotificationLogPage]) -> dict[str, Any]:
    body = operation.request.json
    assert isinstance(body, dict)
    return body


def envelope(data: object) -> dict[str, object]:
    return {
        "data": data,
        "code": 200,
        "errCode": 0,
        "errors": [],
        "hasErrors": False,
        "errorGuid": None,
    }


def read_page(body: object) -> NotificationLogPage | None:
    return lst().read(NudgeResponse(200, {}, body))


def read_details(body: object) -> NotificationDetails | None:
    return det().read(NudgeResponse(200, {}, body))


def page(*entries: object) -> dict[str, object]:
    return envelope({"pageData": list(entries), "totalCount": len(entries), "errors": 0})


def without(record: dict[str, object], key: str) -> dict[str, object]:
    return {name: value for name, value in record.items() if name != key}


def assert_invalid(operation: str, call: Any, **kw: Any) -> None:
    with pytest.raises(NudgeError) as e:
        call(**kw)
    assert (e.value.code, e.value.operation, e.value.status) == ("invalid", operation, None)


def test_list_posts_the_channel_as_a_number_with_the_time_zone():
    operation = lst()
    assert operation.request == NudgeRequest(
        operation="stats.list",
        method="POST",
        path="v1/NotificationStats",
        json={"channel": 0, "ianaTimeZoneId": "UTC"},
        timeout=10.0,
    )
    assert list(body_of(operation)) == ["channel", "ianaTimeZoneId"]
    assert body_of(lst(channel="sms")) == {"channel": 1, "ianaTimeZoneId": "UTC"}


def test_list_adds_every_filter_under_its_wire_name():
    body = body_of(
        lst(
            channel="sms",
            time_zone="Europe/Berlin",
            notification_log_id=G1,
            recipient_id="fixture-recipient",
            email=EMAIL,
            phone=PHONE,
            status=3,
            from_=datetime(2026, 10, 11),
            to=datetime(2026, 10, 12),
            skip=20,
            top=10,
        )
    )
    assert list(body.items()) == [
        ("channel", 1),
        ("ianaTimeZoneId", "Europe/Berlin"),
        ("notificationLogId", G1),
        ("recipientId", "fixture-recipient"),
        ("email", EMAIL),
        ("mobileNumber", "15550100001"),
        ("status", 3),
        ("fromTime", "2026-10-11T00:00:00"),
        ("toTime", "2026-10-12T00:00:00"),
        ("skip", 20),
        ("top", 10),
    ]


_TEXT_FILTERS = {
    "notification_log_id": "notificationLogId",
    "recipient_id": "recipientId",
    "email": "email",
}


@pytest.mark.parametrize("field", _TEXT_FILTERS)
@pytest.mark.parametrize("bad", ["", "   ", UUID(int=1), 5])
def test_list_refuses_a_blank_or_non_string_filter(field: str, bad: object):
    assert_invalid("stats.list", lst, **{field: bad})


@pytest.mark.parametrize(("field", "wire_name"), _TEXT_FILTERS.items())
def test_list_omits_a_none_filter_and_sends_a_filled_one_unchanged(field: str, wire_name: str):
    assert wire_name not in body_of(lst(**{field: None}))
    assert body_of(lst(**{field: " x "}))[wire_name] == " x "


def test_list_keeps_zero_filters():
    assert list(body_of(lst(skip=0, status=0))) == ["channel", "ianaTimeZoneId", "status", "skip"]


def test_from_and_to_are_naive_datetimes_sent_as_wall_time():
    body = body_of(
        lst(
            time_zone="America/New_York",
            from_=datetime(2026, 10, 11),
            to=datetime(2026, 10, 11, 23, 59, 59, 999999),
        )
    )
    assert body["fromTime"] == "2026-10-11T00:00:00"
    assert body["toTime"] == "2026-10-11T23:59:59"


@pytest.mark.parametrize("field", ["from_", "to"])
@pytest.mark.parametrize(
    "bad",
    [datetime(2026, 10, 11, tzinfo=UTC), "2026-10-11T00:00:00", date(2026, 10, 11)],
)
def test_aware_or_non_datetime_time_is_invalid(field: str, bad: object):
    assert_invalid("stats.list", lst, **{field: bad})


def test_list_accepts_the_bounds_of_top():
    assert body_of(lst(top=1))["top"] == 1
    assert body_of(lst(top=100))["top"] == 100


@pytest.mark.parametrize("top", [0, 101, True, 1.5])
def test_top_out_of_range_is_invalid(top: object):
    assert_invalid("stats.list", lst, top=top)


@pytest.mark.parametrize("field", ["skip", "status"])
@pytest.mark.parametrize("bad", [-1, 1.5, True, "1", 2**53])
def test_skip_and_status_are_whole_numbers_from_zero(field: str, bad: object):
    assert_invalid("stats.list", lst, **{field: bad})


@pytest.mark.parametrize("time_zone", ["  ", "", None, 1])
def test_list_needs_a_time_zone(time_zone: object):
    assert_invalid("stats.list", lst, time_zone=time_zone)


def test_phone_is_sent_as_digits_and_needs_a_digit():
    body = body_of(lst(channel="sms", phone="+1 (555) 010-0001"))
    assert body["mobileNumber"] == "15550100001"
    assert "phone" not in body
    for phone in ["+()", "+", "", 15550100001]:
        assert_invalid("stats.list", lst, channel="sms", phone=phone)


@pytest.mark.parametrize("channel", OTHER_CHANNELS)
def test_this_step_reads_email_and_sms_only(channel: object):
    assert_invalid("stats.list", lst, channel=channel)
    assert_invalid("stats.details", det, channel=channel)


@pytest.mark.parametrize("timeout", [0, -1, float("nan")])
def test_bad_timeout_is_invalid(timeout: float):
    assert_invalid("stats.list", lst, timeout=timeout)
    assert_invalid("stats.details", det, timeout=timeout)


def test_both_operations_are_safe_to_repeat():
    assert lst().replay_safe
    assert det().replay_safe


def test_page_maps_every_field_of_an_entry():
    failed = {
        **ENTRY,
        "guid": G2,
        "recipientId": None,
        "toEmail": None,
        "mobileNumber": "15550100001",
        "status": 3,
        "statusText": "Failed",
        "failureDescription": "Mailbox unavailable",
        "clicksCount": 2,
    }
    assert read_page(page(ENTRY, failed)) == NotificationLogPage(
        entries=(
            NotificationLogEntry(
                notification_log_id=G1,
                recipient_id="fixture-recipient",
                email=EMAIL,
                phone=None,
                scheduled_on="2026-10-11T09:30:00",
                sent_on="2026-10-11T09:30:02",
                status=4,
                status_text="Delivered",
                failure_description=None,
                nudge_name="Fixture nudge",
                clicks_count=0,
            ),
            NotificationLogEntry(
                notification_log_id=G2,
                recipient_id=None,
                email=None,
                phone="15550100001",
                scheduled_on="2026-10-11T09:30:00",
                sent_on="2026-10-11T09:30:02",
                status=3,
                status_text="Failed",
                failure_description="Mailbox unavailable",
                nudge_name="Fixture nudge",
                clicks_count=2,
            ),
        )
    )
    assert read_page(page()) == NotificationLogPage(entries=())


def test_page_reads_absent_strings_as_none():
    minimal = {
        "guid": G1,
        "scheduledOn": "2026-10-11T09:31:00",
        "status": 0,
        "statusText": "Created",
        "clicksCount": 0,
    }
    assert read_page(page(minimal)) == NotificationLogPage(
        entries=(
            NotificationLogEntry(
                notification_log_id=G1,
                recipient_id=None,
                email=None,
                phone=None,
                scheduled_on="2026-10-11T09:31:00",
                sent_on=None,
                status=0,
                status_text="Created",
                failure_description=None,
                nudge_name=None,
                clicks_count=0,
            ),
        )
    )


@pytest.mark.parametrize(
    "body",
    [
        None,
        "x",
        [],
        {},
        {"data": None},
        {"data": {}},
        {"data": {"pageData": {}}},
        page(None),
        page({"guid": "x"}),
    ],
)
def test_page_without_readable_page_data_cannot_prove_success(body: object):
    assert read_page(body) is None


@pytest.mark.parametrize("key", ["guid", "scheduledOn", "statusText", "status", "clicksCount"])
def test_page_with_an_entry_missing_a_required_field_cannot_prove_success(key: str):
    assert read_page(page(ENTRY, without(ENTRY, key))) is None


@pytest.mark.parametrize("key", ["status", "clicksCount"])
@pytest.mark.parametrize("bad", ["4", True, 4.5, float("nan")])
def test_page_with_a_count_that_is_not_a_whole_number_cannot_prove_success(key: str, bad: object):
    assert read_page(page({**ENTRY, key: bad})) is None


def test_details_gets_the_channel_name_and_the_id_in_the_query():
    assert det().request == NudgeRequest(
        operation="stats.details",
        method="GET",
        path="v1/NotificationStats/GetNotificationDetails",
        query={"channel": "Email", "notificationLogId": G1},
        timeout=10.0,
    )
    sms = det(channel="sms", notification_log_id=G2)
    assert sms.request.query == {"channel": "SMS", "notificationLogId": G2}


@pytest.mark.parametrize("log_id", [" ", "", None, 1])
def test_details_needs_a_log_id(log_id: object):
    assert_invalid("stats.details", det, notification_log_id=log_id)


def test_details_maps_every_field():
    assert read_details(envelope(DETAILS)) == NotificationDetails(
        notification_log_id=G1,
        recipient_id="fixture-recipient",
        email=EMAIL,
        phone=None,
        status="Delivered",
        custom_fields={},
        payment_url=None,
        merge_tags=(
            DetailMergeTag(name="fixtureTag", value="fixture value", is_service_tag=False),
            DetailMergeTag(name="Unsubscribe", value="", is_service_tag=True),
        ),
    )
    sms = read_details(
        envelope(
            {
                **DETAILS,
                "email": None,
                "phoneNumber": "15550100001",
                "paymentUrl": "https://example.com/pay",
                "customFields": {"account": 7},
            }
        )
    )
    assert sms is not None
    assert (sms.email, sms.phone) == (None, "15550100001")
    assert sms.payment_url == "https://example.com/pay"
    assert sms.custom_fields == {"account": 7}


def test_details_null_merge_tags_read_as_empty_tuple():
    d = read_details({"data": {"id": "x", "status": "Sent", "mergeTags": None}})
    assert d is not None
    assert d.merge_tags == () and d.custom_fields == {}
    absent = read_details(envelope(without(DETAILS, "mergeTags")))
    assert absent is not None
    assert absent.merge_tags == ()


def test_details_reads_null_custom_fields_as_an_empty_mapping():
    d = read_details(envelope({**DETAILS, "customFields": None}))
    assert d is not None
    assert d.custom_fields == {}


@pytest.mark.parametrize(
    "body",
    [
        None,
        "x",
        [],
        {},
        {"data": None},
        envelope(without(DETAILS, "id")),
        envelope(without(DETAILS, "status")),
        envelope({**DETAILS, "id": 5}),
        envelope({**DETAILS, "status": 4}),
        envelope({**DETAILS, "mergeTags": "x"}),
        envelope({**DETAILS, "mergeTags": [{"value": "v", "isServiceTag": False}]}),
        envelope({**DETAILS, "mergeTags": [None]}),
    ],
)
def test_details_without_the_required_fields_cannot_prove_success(body: object):
    assert read_details(body) is None
