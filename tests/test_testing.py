import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from pynudge import NudgeError, NudgeErrorCode
from pynudge._classify import classify_response
from pynudge._preferences import PreferenceChange
from pynudge._send import Recipient, SendResult
from pynudge._transport import NudgeRequest, NudgeResponse
from pynudge.testing import (
    AsyncFakeTransport,
    FakeTemplate,
    FakeTransport,
    Intercept,
    SentMessage,
)

EMAIL = "recipient-1@example.com"
PHONE = "+15550100001"
NOT_FOUND = "Nudge not found for the given nudgeExternalRef and channel."
UNREADABLE = "fake transport: unreadable send body"

TEMPLATES = (
    FakeTemplate("welcome", "email", ("firstName", "link"), nudge_id=7),
    FakeTemplate("welcome", "sms", ("firstName",), nudge_id=7),
    FakeTemplate("receipt", "email", ()),
)

WELCOME_TAGS = {"firstName": "Ada", "link": "https://example.com/welcome"}
WELCOME_EMAIL: dict[str, Any] = {
    "external_ref": "welcome",
    "channel": "email",
    "to": Recipient(email=EMAIL),
    "merge_tags": WELCOME_TAGS,
}
WELCOME_SMS: dict[str, Any] = {
    "external_ref": "welcome",
    "channel": "sms",
    "to": Recipient(phone=PHONE),
    "merge_tags": {"firstName": "Ada"},
}
RECEIPT_EMAIL: dict[str, Any] = {
    "external_ref": "receipt",
    "channel": "email",
    "to": Recipient(email=EMAIL),
    "merge_tags": {},
}
BY_ID_EMAIL: dict[str, Any] = {
    "nudge_id": 7,
    "channel": "email",
    "to": Recipient(email=EMAIL),
    "merge_tags": WELCOME_TAGS,
}
WIRE_RECEIPT: dict[str, object] = {
    "nudgeExternalRef": "receipt",
    "channel": 0,
    "toEmailAddress": EMAIL,
    "mergeTags": [],
}

MakeFake = Callable[..., Any]


def log_id(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def setup(make_fake_client: MakeFake, intercept: Intercept | None = None) -> Any:
    return make_fake_client(templates=TEMPLATES, intercept=intercept)


def failure(call: Callable[..., object], **kwargs: Any) -> NudgeError:
    with pytest.raises(NudgeError) as caught:
        call(**kwargs)
    return caught.value


def assert_failure(
    error: NudgeError, code: NudgeErrorCode, status: int | None, operation: str = "send"
) -> None:
    assert (error.code, error.operation, error.status) == (code, operation, status)


def direct_send(body: object) -> NudgeRequest:
    return NudgeRequest(operation="send", method="POST", path="v2/Nudge/Send", json=body)


def without(name: str) -> dict[str, object]:
    return {key: value for key, value in WIRE_RECEIPT.items() if key != name}


# Construction


@pytest.mark.parametrize(
    ("templates", "message"),
    [
        (
            [
                FakeTemplate("welcome", "email", ()),
                FakeTemplate("receipt", "email", ()),
                FakeTemplate("welcome", "email", ("other",)),
            ],
            "fake transport: duplicate template welcome/email",
        ),
        (
            [
                FakeTemplate("welcome", "sms", (), nudge_id=3),
                FakeTemplate("receipt", "sms", (), nudge_id=3),
            ],
            "fake transport: duplicate template nudge 3/sms",
        ),
        (
            [FakeTemplate("welcome", "sms", ("a", "b", "b", "a"))],
            "fake transport: template welcome/sms lists b twice",
        ),
    ],
)
@pytest.mark.parametrize("fake_type", [FakeTransport, AsyncFakeTransport])
def test_refuses_a_bad_catalogue(
    fake_type: type[FakeTransport], templates: list[FakeTemplate], message: str
):
    with pytest.raises(ValueError) as caught:
        fake_type(templates=templates)
    assert str(caught.value) == message


@pytest.mark.parametrize("nudge_id", [0, -1, True, 1.0, "7", 2**53])
@pytest.mark.parametrize("fake_type", [FakeTransport, AsyncFakeTransport])
def test_refuses_a_template_with_an_unusable_nudge_id(
    fake_type: type[FakeTransport], nudge_id: Any
):
    with pytest.raises(ValueError) as caught:
        fake_type(templates=[FakeTemplate("welcome", "sms", (), nudge_id=nudge_id)])
    assert str(caught.value) == "fake transport: template welcome/sms has an unusable nudge_id"


@pytest.mark.parametrize("nudge_id", [None, 1, 2**53 - 1])
def test_accepts_a_template_with_a_usable_nudge_id(nudge_id: int | None):
    FakeTransport(templates=[FakeTemplate("welcome", "sms", (), nudge_id=nudge_id)])


def test_accepts_a_catalogue_that_only_looks_repeated():
    FakeTransport(
        templates=[
            FakeTemplate("welcome", "email", ("a", "A"), nudge_id=3),
            FakeTemplate("welcome", "sms", ("a",), nudge_id=3),
            FakeTemplate("Welcome", "sms", ("a",)),
            FakeTemplate("receipt", "sms", ("a",)),  # two without an id on one channel
        ]
    )


# Catalogue


def test_accepts_a_send_that_matches_its_template_and_records_it(make_fake_client: MakeFake):
    client, fake = setup(make_fake_client)

    assert client.send(**WELCOME_EMAIL) == SendResult(notification_log_id=log_id(1))
    assert client.send(**RECEIPT_EMAIL) == SendResult(notification_log_id=log_id(2))
    assert fake.sent == [
        SentMessage(
            channel="email",
            to=Recipient(email=EMAIL),
            merge_tags=WELCOME_TAGS,
            external_ref="welcome",
            nudge_id=None,
            idempotency_key=None,
            recipient_id=None,
        ),
        SentMessage(
            channel="email",
            to=Recipient(email=EMAIL),
            merge_tags={},
            external_ref="receipt",
            nudge_id=None,
            idempotency_key=None,
            recipient_id=None,
        ),
    ]


def test_finds_a_template_by_nudge_id_and_channel(make_fake_client: MakeFake):
    client, fake = setup(make_fake_client)

    assert client.send(**BY_ID_EMAIL).notification_log_id == log_id(1)
    assert fake.sent == [
        SentMessage(
            channel="email",
            to=Recipient(email=EMAIL),
            merge_tags=WELCOME_TAGS,
            external_ref=None,
            nudge_id=7,
            idempotency_key=None,
            recipient_id=None,
        )
    ]


@pytest.mark.parametrize(
    "send",
    [
        {**WELCOME_EMAIL, "external_ref": "missing"},
        {**WELCOME_EMAIL, "external_ref": "Welcome"},
        {**WELCOME_EMAIL, "external_ref": "welcome "},
        {**RECEIPT_EMAIL, "channel": "sms", "to": Recipient(phone=PHONE)},
    ],
)
def test_answers_not_found_for_an_unknown_ref_and_channel(
    make_fake_client: MakeFake, send: dict[str, Any]
):
    client, fake = setup(make_fake_client)

    error = failure(client.send, **send)

    assert_failure(error, "not-found", 400)
    assert error.server_message == NOT_FOUND
    assert error.nudge_err_code is None
    assert fake.sent == []
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    "send",
    [
        {**BY_ID_EMAIL, "nudge_id": 8},
        {**BY_ID_EMAIL, "channel": "sms", "nudge_id": 8, "to": Recipient(phone=PHONE)},
    ],
)
def test_answers_not_found_for_an_unknown_id_and_channel(
    make_fake_client: MakeFake, send: dict[str, Any]
):
    client, fake = setup(make_fake_client)

    error = failure(client.send, **send)

    assert_failure(error, "not-found", 400)
    assert error.nudge_err_code == 112
    assert error.server_message == "Nudge not found"
    assert fake.sent == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            {**WIRE_RECEIPT, "nudgeExternalRef": "missing"},
            {"HasErrors": True, "Code": 400, "Error": NOT_FOUND},
        ),
        (
            {**without("nudgeExternalRef"), "nudgeId": 99},
            {"HasErrors": True, "Code": 400, "ErrCode": 112, "Error": "Nudge not found"},
        ),
    ],
)
def test_refuses_an_unknown_nudge_in_the_servers_shape(
    body: dict[str, object], expected: dict[str, object]
):
    response = FakeTransport(templates=TEMPLATES).request(direct_send(body))

    assert response == NudgeResponse(400, {}, expected)


@pytest.mark.parametrize(
    ("send", "difference"),
    [
        (
            {**WELCOME_EMAIL, "merge_tags": {"firstName": "Ada"}},
            "welcome/email: missing link; unexpected none",
        ),
        (
            {**WELCOME_EMAIL, "merge_tags": {**WELCOME_TAGS, "promo": "10%"}},
            "welcome/email: missing none; unexpected promo",
        ),
        (
            {**RECEIPT_EMAIL, "merge_tags": {"total": "5"}},
            "receipt/email: missing none; unexpected total",
        ),
        (
            {**WELCOME_EMAIL, "merge_tags": {"pear": "1", "apple": "3"}},
            "welcome/email: missing firstName, link; unexpected pear, apple",
        ),
        (
            {**WELCOME_EMAIL, "merge_tags": {"firstname": "Ada", "link": "x"}},
            "welcome/email: missing firstName; unexpected firstname",
        ),
        (
            {**BY_ID_EMAIL, "merge_tags": {}},
            "welcome/email: missing firstName, link; unexpected none",
        ),
    ],
)
def test_answers_invalid_when_the_tag_set_differs(
    make_fake_client: MakeFake, send: dict[str, Any], difference: str
):
    client, fake = setup(make_fake_client)

    error = failure(client.send, **send)

    assert_failure(error, "invalid", 400)
    assert error.server_message == f"fake transport: merge tags differ from {difference}"
    assert fake.sent == []


# Sent


def test_reads_an_sms_send_back_with_the_phone(make_fake_client: MakeFake):
    client, fake = setup(make_fake_client)

    client.send(**WELCOME_SMS, idempotency_key="key-1", recipient_id="recipient-7")

    assert fake.sent == [
        SentMessage(
            channel="sms",
            to=Recipient(phone=PHONE),
            merge_tags={"firstName": "Ada"},
            external_ref="welcome",
            nudge_id=None,
            idempotency_key="key-1",
            recipient_id="recipient-7",
        )
    ]


def test_sent_is_read_from_the_wire_body_not_the_callers_objects(make_fake_client: MakeFake):
    client, fake = setup(make_fake_client)
    tags = dict(WELCOME_TAGS)

    client.send(**{**WELCOME_EMAIL, "merge_tags": tags})
    tags["firstName"] = "Grace"

    assert fake.sent[0].merge_tags == WELCOME_TAGS


def test_keeps_sends_with_different_keys_in_order(make_fake_client: MakeFake):
    client, fake = setup(make_fake_client)
    sent, requests = fake.sent, fake.requests

    client.send(**WELCOME_SMS, idempotency_key="42:op-grace:sms")
    client.send(**WELCOME_EMAIL, idempotency_key="42:op-grace:email")

    assert fake.sent is sent and fake.requests is requests
    assert [entry.idempotency_key for entry in sent] == ["42:op-grace:sms", "42:op-grace:email"]
    assert [entry.channel for entry in sent] == ["sms", "email"]
    assert [request.operation for request in requests] == ["send", "send"]


# Idempotency


def test_answers_a_repeated_key_with_the_first_log_id_and_records_it_once(
    make_fake_client: MakeFake,
):
    client, fake = setup(make_fake_client)
    send = {**WELCOME_EMAIL, "idempotency_key": "key-1"}

    first = client.send(**send)
    assert first.notification_log_id == log_id(1)
    assert client.send(**send) == first
    assert client.send(**{**send, "to": Recipient(email="recipient-2@example.com")}) == first
    assert [entry.to for entry in fake.sent] == [Recipient(email=EMAIL)]
    assert len(fake.requests) == 3

    other_key = client.send(**{**send, "idempotency_key": "key-2"})
    assert other_key.notification_log_id == log_id(2)
    assert len(fake.sent) == 2

    # A known key does not excuse a send the catalogue refuses.
    error = failure(client.send, **{**send, "external_ref": "missing"})
    assert_failure(error, "not-found", 400)


def test_remembers_only_keys_of_accepted_sends(make_fake_client: MakeFake):
    client, fake = setup(make_fake_client)
    send = {**WELCOME_EMAIL, "idempotency_key": "key-1"}

    assert_failure(failure(client.send, **{**send, "external_ref": "missing"}), "not-found", 400)
    assert_failure(failure(client.send, **{**send, "merge_tags": {}}), "invalid", 400)
    assert fake.sent == []

    assert client.send(**send).notification_log_id == log_id(1)
    assert len(fake.sent) == 1


@pytest.mark.parametrize(("code", "replays"), [(0, True), (1, True), (2, False), (4, False)])
def test_replays_by_key_on_email_and_sms_only(code: int, replays: bool):
    fake = FakeTransport(
        templates=[
            FakeTemplate("receipt", "email", ()),
            FakeTemplate("receipt", "sms", ()),
            FakeTemplate("receipt", "whatsapp", ()),
            FakeTemplate("receipt", "ivr", ()),
        ]
    )
    body = {**WIRE_RECEIPT, "channel": code, "toPhoneNumber": PHONE, "idempotencyKey": "key-1"}

    first = fake.request(direct_send(body))
    second = fake.request(direct_send(body))

    assert first.status == second.status == 200
    assert (first.body == second.body) is replays
    assert len(fake.sent) == (1 if replays else 2)


# Ids and the accepted body


def test_answers_the_flattened_success_body_and_nothing_else():
    response = FakeTransport(templates=TEMPLATES).request(direct_send(WIRE_RECEIPT))

    assert response == NudgeResponse(
        200, {}, {"HasErrors": False, "Code": 200, "NotificationLogId": log_id(1)}
    )
    assert classify_response("send", response, requested_channel="email") is None


def test_numbers_log_ids_from_1_per_fake(make_fake_client: MakeFake):
    first, _ = setup(make_fake_client)
    second, _ = setup(make_fake_client)

    assert first.send(**WELCOME_EMAIL).notification_log_id == (
        "00000000-0000-4000-8000-000000000001"
    )
    assert first.send(**WELCOME_SMS).notification_log_id == log_id(2)
    assert second.send(**RECEIPT_EMAIL).notification_log_id == log_id(1)


# Intercept and unmodelled operations


def test_records_every_request_and_passes_it_to_intercept():
    seen: list[NudgeRequest] = []
    scripted = NudgeResponse(200, {}, {"data": []})

    def intercept(request: NudgeRequest) -> NudgeResponse | None:
        seen.append(request)
        return scripted if request.operation == "lists.list" else None

    fake = FakeTransport(templates=TEMPLATES, intercept=intercept)
    listing = NudgeRequest(operation="lists.list", method="GET", path="v1/Lists")

    assert fake.request(listing) is scripted
    fake.request(direct_send(WIRE_RECEIPT))

    assert fake.requests == seen
    assert fake.requests[0] is listing
    assert len(fake.sent) == 1


def test_an_intercepted_response_replaces_the_fakes_own(make_fake_client: MakeFake):
    answers = [NudgeResponse(429, {}, None), NudgeResponse(500, {}, None)]
    client, fake = setup(make_fake_client, lambda _: answers.pop(0) if answers else None)

    assert_failure(failure(client.send, **WELCOME_EMAIL), "rate-limited", 429)
    assert_failure(failure(client.send, **WELCOME_EMAIL), "server", 500)
    assert fake.sent == []

    assert client.send(**WELCOME_EMAIL).notification_log_id == log_id(1)
    assert len(fake.sent) == 1
    assert len(fake.requests) == 3


def test_a_raise_from_intercept_is_network(make_fake_client: MakeFake):
    boom = RuntimeError("socket hang up")

    def intercept(request: NudgeRequest) -> NudgeResponse | None:
        raise boom

    client, fake = setup(make_fake_client, intercept)

    error = failure(client.send, **WELCOME_EMAIL)

    assert_failure(error, "network", None)
    assert error.__cause__ is boom
    assert len(fake.requests) == 1
    assert fake.sent == []
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(AsyncFakeTransport(templates=(), intercept=intercept).request(direct_send({})))
    assert caught.value is boom


@pytest.mark.parametrize(
    ("namespace", "method", "kwargs"),
    [
        ("stats", "list", {"channel": "email", "time_zone": "UTC"}),
        ("stats", "details", {"channel": "email", "notification_log_id": log_id(1)}),
        ("preferences", "get", {"recipient_id": "recipient-7"}),
        ("preferences", "history", {"recipient_id": "recipient-7"}),
        (
            "preferences",
            "update",
            {
                "recipient_id": "recipient-7",
                "changes": [PreferenceChange(preference_type="news", email=False)],
            },
        ),
    ],
)
def test_answers_invalid_for_an_operation_with_no_scripted_response(
    make_fake_client: MakeFake, namespace: str, method: str, kwargs: dict[str, Any]
):
    client, fake = setup(make_fake_client)
    operation = f"{namespace}.{method}"

    error = failure(getattr(getattr(client, namespace), method), **kwargs)

    assert_failure(error, "invalid", 400, operation)
    assert error.server_message == f"fake transport: no response scripted for {operation}"
    assert len(fake.requests) == 1
    assert fake.sent == []


# Unreadable send bodies, which the client never builds


@pytest.mark.parametrize(
    "body",
    [
        None,
        "not json",
        [],
        {},
        {**WIRE_RECEIPT, "channel": "email"},
        {**WIRE_RECEIPT, "channel": 3, "toPhoneNumber": PHONE},  # push is not a send channel
        {**WIRE_RECEIPT, "channel": 5, "toPhoneNumber": PHONE},
        without("nudgeExternalRef"),
        {**WIRE_RECEIPT, "nudgeExternalRef": 7},
        {**WIRE_RECEIPT, "nudgeId": 7},  # both references
        {**without("nudgeExternalRef"), "nudgeId": "7"},
        {**without("nudgeExternalRef"), "nudgeId": True},
        {**without("toEmailAddress"), "toPhoneNumber": PHONE},
        {**WIRE_RECEIPT, "channel": 1},  # SMS with only an e-mail address
        {**WIRE_RECEIPT, "toEmailAddress": 5},
        {**WIRE_RECEIPT, "mergeTags": {"firstName": "Ada"}},
        {**WIRE_RECEIPT, "mergeTags": [{"tagName": "firstName"}]},
        {**WIRE_RECEIPT, "idempotencyKey": 5},
        {**WIRE_RECEIPT, "recipientId": 5},
    ],
)
def test_answers_400_for_an_unreadable_send_body(body: object):
    fake = FakeTransport(templates=TEMPLATES)

    response = fake.request(direct_send(body))

    assert response == NudgeResponse(400, {}, {"HasErrors": True, "Code": 400, "Error": UNREADABLE})
    error = classify_response("send", response)
    assert error is not None and error.code == "invalid"
    assert fake.sent == []
    assert len(fake.requests) == 1


def test_reads_a_null_optional_field_as_absent():
    fake = FakeTransport(templates=TEMPLATES)

    response = fake.request(
        direct_send({**WIRE_RECEIPT, "idempotencyKey": None, "recipientId": None})
    )

    assert response.status == 200
    assert (fake.sent[0].idempotency_key, fake.sent[0].recipient_id) == (None, None)
