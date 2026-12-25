from typing import Any

import pytest

from pynudge import NudgeError, SendLeg
from pynudge._send import Recipient, SendResult, send_operation
from pynudge._transport import NudgeRequest, NudgeResponse, Operation

EMAIL = "recipient-1@example.com"
PHONE = "+15550100001"
REF = "fixture-ref"
TAGS = {"fixtureTag": "fixture value"}
TAG_LIST = [{"tagName": "fixtureTag", "tagValue": "fixture value"}]
G1 = "00000000-0000-4000-8000-000000000001"


def op(**kw: Any) -> Operation[SendResult]:
    base: dict[str, Any] = dict(
        external_ref="welcome",
        channel="email",
        to=Recipient(email="a@example.com"),
        merge_tags={"firstName": "Sam"},
        timeout=10.0,
    )
    return send_operation(**{**base, **kw})


def body_of(operation: Operation[SendResult]) -> dict[str, Any]:
    body = operation.request.json
    assert isinstance(body, dict)
    return body


def resp(body: object) -> NudgeResponse:
    return NudgeResponse(200, {}, body)


def assert_invalid(**kw: Any) -> None:
    with pytest.raises(NudgeError) as e:
        op(**kw)
    assert (e.value.code, e.value.operation, e.value.status) == ("invalid", "send", None)


def test_posts_an_email_send_to_v2_nudge_send():
    operation = op(external_ref=REF, to=Recipient(email=EMAIL), merge_tags=TAGS)
    assert operation.request == NudgeRequest(
        operation="send",
        method="POST",
        path="v2/Nudge/Send",
        json={
            "nudgeExternalRef": REF,
            "channel": 0,
            "toEmailAddress": EMAIL,
            "mergeTags": TAG_LIST,
        },
        timeout=10.0,
    )
    assert list(body_of(operation)) == [
        "nudgeExternalRef",
        "channel",
        "toEmailAddress",
        "mergeTags",
    ]
    assert operation.requested_channel == "email"


def test_posts_an_sms_send_with_to_phone_number():
    operation = op(external_ref=REF, channel="sms", to=Recipient(phone=PHONE), merge_tags=TAGS)
    assert list(body_of(operation).items()) == [
        ("nudgeExternalRef", REF),
        ("channel", 1),
        ("toPhoneNumber", PHONE),
        ("mergeTags", TAG_LIST),
    ]
    assert operation.requested_channel == "sms"


def test_adds_the_key_and_recipient_id_only_when_given():
    base = ["nudgeExternalRef", "channel", "toEmailAddress", "mergeTags"]
    assert list(body_of(op(idempotency_key="k"))) == [*base, "idempotencyKey"]
    assert list(body_of(op(recipient_id="fixture-recipient"))) == [*base, "recipientId"]
    both = body_of(op(recipient_id="fixture-recipient", idempotency_key="k"))
    assert list(both) == [*base, "idempotencyKey", "recipientId"]
    assert both["idempotencyKey"] == "k" and both["recipientId"] == "fixture-recipient"


def test_keeps_the_merge_tags_in_order():
    tags = body_of(op(merge_tags={"zeta": "1", "alpha": "2", "mid": ""}))["mergeTags"]
    assert [tag["tagName"] for tag in tags] == ["zeta", "alpha", "mid"]


def test_by_nudge_id_sends_the_id_and_no_ref():
    body = body_of(op(external_ref=None, nudge_id=42))
    assert body["nudgeId"] == 42 and "nudgeExternalRef" not in body
    assert list(body)[0] == "nudgeId"


def test_by_ref_sends_no_nudge_id():
    assert "nudgeId" not in body_of(op())


@pytest.mark.parametrize(
    "ref,nid",
    [
        (None, None),
        ("welcome", 42),
        ("  ", None),
        ("", None),
        (5, None),
        (None, 0),
        (None, -1),
        (None, True),
        (None, 1.5),
        (None, 2**53),
    ],
)
def test_exactly_one_nudge_reference(ref: object, nid: object):
    assert_invalid(external_ref=ref, nudge_id=nid)


@pytest.mark.parametrize(
    "tags", [{"amount": 12}, {"x": None}, {"": "v"}, {"a%": "v"}, {"A": "1", "a": "2"}, ["x"], None]
)
def test_bad_merge_tags_are_invalid(tags: object):
    assert_invalid(merge_tags=tags)


def test_empty_merge_tags_are_sent_as_an_empty_array():
    assert body_of(op(merge_tags={}))["mergeTags"] == []


@pytest.mark.parametrize("phone", ["", "   ", "\t", None, "+1555,+1556", 15550100001])
def test_blank_or_comma_phone_is_invalid(phone: object):
    assert_invalid(channel="sms", to=Recipient(phone=phone))  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("email", ["", "  ", None, "a@example.com,b@example.com"])
def test_blank_or_comma_email_is_invalid(email: str | None):
    assert_invalid(to=Recipient(email=email))


def test_to_must_match_the_channel_exactly():
    assert_invalid(to=Recipient(email="a@example.com", phone=PHONE))
    assert_invalid(channel="sms", to=Recipient(email="a@example.com", phone=PHONE))
    assert_invalid(channel="sms", to=Recipient(email="a@example.com"))
    assert_invalid(to=Recipient(phone=PHONE))
    assert_invalid(to={"email": "a@example.com"})
    assert_invalid(to="x")
    assert_invalid(to=None)


@pytest.mark.parametrize("recipient_id", ["", " ", 5])
def test_blank_recipient_id_is_invalid(recipient_id: object):
    assert_invalid(recipient_id=recipient_id)


@pytest.mark.parametrize("key", ["", "   ", "k" * 201, 7])
def test_bad_idempotency_key_is_invalid(key: object):
    assert_invalid(idempotency_key=key)


def test_key_of_200_characters_is_sent():
    assert body_of(op(idempotency_key="k" * 200))["idempotencyKey"] == "k" * 200


def test_replay_safe_only_with_a_key():
    assert op().replay_safe is False and op(idempotency_key="k").replay_safe is True


@pytest.mark.parametrize("channel", ["whatsapp", "ivr", "push", "EMAIL", "webform", 0, None])
def test_this_step_sends_email_and_sms_only(channel: object):
    assert_invalid(channel=channel)
    assert_invalid(channel=channel, to=Recipient(phone=PHONE))


@pytest.mark.parametrize("key", ["NotificationLogId", "notificationLogId"])
def test_read_takes_the_id_ignoring_key_case(key: str):
    assert op().read(resp({key: G1})) == SendResult(notification_log_id=G1)


def test_read_returns_the_id_and_fan_out():
    out = op().read(
        resp(
            {
                "NotificationLogId": G1,
                "Results": [
                    {"channel": 0, "notificationLogId": G1, "errCode": 0},
                    {"channel": 1, "notificationLogId": G1, "errCode": 0},
                ],
            }
        )
    )
    assert out == SendResult(notification_log_id=G1, fan_out=(SendLeg("sms", True, G1),))
    assert out is not None and out.accepted is True


def test_read_with_a_leg_on_an_unknown_channel_cannot_prove_success():
    body = {"NotificationLogId": G1, "Results": [{"channel": 9, "notificationLogId": G1}]}
    assert op().read(resp(body)) is None


@pytest.mark.parametrize("log_id", ["", None, "not-a-guid", f"{G1},{G1}", 5])
def test_read_without_one_guid_cannot_prove_success(log_id: object):
    assert op().read(resp({"NotificationLogId": log_id})) is None


@pytest.mark.parametrize("body", [{}, None, "ok", []])
def test_read_of_a_body_without_an_id_cannot_prove_success(body: object):
    assert op().read(resp(body)) is None


def test_timeout_is_carried_on_the_request():
    assert op(timeout=3.5).request.timeout == 3.5


@pytest.mark.parametrize("timeout", [0, -1.0, float("inf"), float("nan"), True])
def test_bad_timeout_is_invalid(timeout: object):
    assert_invalid(timeout=timeout)
