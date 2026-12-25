from collections.abc import Mapping

import pytest

from pynudge import Channel, NudgeError, NudgeErrorCode, SendLeg
from pynudge._classify import (
    POLICY_CODES,
    classify_no_response,
    classify_response,
    read_fan_out,
)
from pynudge._transport import NudgeResponse

G1 = "00000000-0000-4000-8000-000000000001"
G2 = "00000000-0000-4000-8000-000000000002"

OK_BODY: dict[str, object] = {"HasErrors": False, "Code": 200, "NotificationLogId": G1}


def r(status: int, body: object, headers: Mapping[str, str] | None = None) -> NudgeResponse:
    return NudgeResponse(status, headers or {}, body)


def failure(
    operation: str,
    response: NudgeResponse,
    *,
    replay_safe: bool = True,
    requested_channel: Channel | None = None,
) -> NudgeError:
    error = classify_response(
        operation, response, replay_safe=replay_safe, requested_channel=requested_channel
    )
    assert error is not None, f"expected a failure for {operation} (HTTP {response.status})"
    return error


def flattened(code: int, text: str) -> dict[str, object]:
    return {"HasErrors": True, "Code": code, "Error": text}


def envelope(err_code: int, text: str) -> dict[str, object]:
    return {
        "code": 400,
        "errCode": err_code,
        "errors": [text],
        "hasErrors": True,
        "errorGuid": G1,
    }


# Any body

ANY_BODY: list[object] = [
    None,
    0,
    "",
    "text",
    [],
    [1],
    {},
    {"errors": 5},
    {"errors": []},
    {"errors": {"a": 1}},
    {"errCode": "x"},
    {"errCode": 1.5},
    {"errCode": float("inf")},
    {"code": float("nan"), "hasErrors": True},
    {"hasErrors": "true"},
    {"hasErrors": True, "code": "500"},
    {"Results": 5},
    {"Results": [None, 1, {}]},
    {"Results": [{"channel": 1, "errCode": "x", "errors": [5]}]},
]


@pytest.mark.parametrize("operation", ["send", "preferences.get", "stats.list"])
@pytest.mark.parametrize("status", [100, 200, 302, 400, 429, 500])
@pytest.mark.parametrize("body", ANY_BODY)
def test_never_raises(operation: str, status: int, body: object):
    classify_response(operation, r(status, body, {"retry-after": "9" * 5000}))


# 2xx


def test_an_envelope_without_errors_is_a_success():
    body = {
        "data": {"pageData": [], "totalCount": 0, "errors": 0},
        "code": 200,
        "errCode": 0,
        "errors": [],
        "hasErrors": False,
        "errorGuid": None,
    }
    assert classify_response("stats.list", r(200, body)) is None


@pytest.mark.parametrize("operation", ["preferences.get", "preferences.history"])
def test_lookup_operations_expect_a_list(operation: str):
    assert classify_response(operation, r(200, [])) is None
    assert classify_response(operation, r(200, [{}])) is None
    assert failure(operation, r(200, {})).code == "server"


@pytest.mark.parametrize(
    "operation", ["send", "stats.list", "stats.details", "preferences.update", "custom.op"]
)
@pytest.mark.parametrize("body", ["<html>502 Bad Gateway</html>", None, [], 7])
def test_2xx_wrong_body_kind_is_server(operation: str, body: object):
    e = failure(operation, r(200, body))
    assert (e.code, e.status, e.retryable) == ("server", 200, True)


def test_unknown_operation_gets_the_general_rules():
    assert classify_response("custom.op", r(200, {})) is None
    assert classify_response("custom.op", r(200, {"NotificationLogId": ""})) is None


def test_2xx_has_errors_with_body_code_500_is_server():
    assert failure("send", r(200, {"hasErrors": True, "code": 500})).code == "server"
    e = failure(
        "send",
        r(
            200,
            {
                "code": 500,
                "errCode": 0,
                "errors": ["Server error. Please try again later."],
                "hasErrors": True,
                "errorGuid": G1,
            },
        ),
    )
    assert (e.code, e.status, e.nudge_err_code, e.retryable) == ("server", 200, None, True)
    assert e.server_message == "Server error. Please try again later."
    flat = failure("send", r(200, {"HasErrors": True, "Code": 503}))
    assert (flat.code, flat.server_message) == ("server", None)


def test_2xx_body_code_500_comes_before_the_err_code():
    e = failure("send", r(200, {"HasErrors": True, "Code": 500, "ErrCode": 138}))
    assert (e.code, e.nudge_err_code) == ("server", 138)


def test_2xx_has_errors_below_500_goes_to_the_tables():
    by_code = failure("send", r(200, envelope(138, "unsubscribed")))
    assert (by_code.code, by_code.status, by_code.nudge_err_code) == ("rejected", 200, 138)
    assert failure("send", r(200, flattened(400, "Nudge is not active"))).code == "not-found"
    by_list = {"hasErrors": True, "errors": ["Nudge not found"]}
    assert failure("stats.list", r(200, by_list)).code == "not-found"
    neither = failure("send", r(200, {"HasErrors": True, "Code": 400}))
    assert (neither.code, neither.status) == ("invalid", 200)


def test_policy_codes():
    assert POLICY_CODES == {138, 146, 147, 148, 149}


@pytest.mark.parametrize("err_code", [138, 146, 147, 148, 149])
def test_policy_outcome_on_200_is_rejected_with_the_log_id(err_code: int):
    body = {
        "HasErrors": True,
        "Code": 200,
        "ErrCode": err_code,
        "Error": "Failed due to Suppression",
        "NotificationLogId": G1,
    }
    e = failure("send", r(200, body))
    assert (e.code, e.status, e.nudge_err_code, e.notification_log_id) == (
        "rejected",
        200,
        err_code,
        G1,
    )
    assert e.server_message == "Failed due to Suppression" and e.retryable is False


@pytest.mark.parametrize("log_id", ["", None, "text", f"{G1},{G2}"])
def test_policy_outcome_with_a_non_guid_id_has_no_log_id(log_id: object):
    body = {"HasErrors": True, "Code": 200, "ErrCode": 138, "NotificationLogId": log_id}
    e = failure("send", r(200, body))
    assert (e.code, e.notification_log_id) == ("rejected", None)


def test_only_a_policy_code_of_the_send_family_carries_the_log_id():
    body = {"HasErrors": True, "Code": 400, "ErrCode": 112, "NotificationLogId": G1}
    assert failure("send", r(200, body)).notification_log_id is None
    body = {"HasErrors": True, "Code": 200, "ErrCode": 138, "NotificationLogId": G1}
    assert failure("stats.list", r(200, body)).notification_log_id is None


# JS §6.3, single send, HTTP 200 and HasErrors false


@pytest.mark.parametrize(
    "log_id,code",
    [
        ("", "rejected"),
        ("Email address is not valid", "invalid"),
        (f"{G1},{G1}", "server"),
        (None, "server"),
        (5, "server"),
    ],
)
def test_send_success_needs_exactly_one_guid(log_id: object, code: NudgeErrorCode):
    e = failure("send", r(200, {"HasErrors": False, "Code": 200, "NotificationLogId": log_id}))
    assert (e.code, e.status, e.notification_log_id) == (code, 200, None)


def test_send_error_text_in_the_id_becomes_the_server_message():
    body = {"HasErrors": False, "Code": 200, "NotificationLogId": "Email address is not valid"}
    e = failure("send", r(200, body))
    assert e.server_message == "Email address is not valid" and e.notification_log_id is None


# The same reading of a log id that is not one GUID, on the envelope and on a leg.
NOT_ONE_GUID: list[tuple[str, NudgeErrorCode]] = [
    ("", "rejected"),
    (" ", "rejected"),
    (",", "rejected"),
    (" , ", "rejected"),
    (f"{G1},{G2}", "server"),
    (f"{G1}, {G2}", "server"),
    (f"{G1},", "server"),
    (f"{G1},oops", "invalid"),
    ("Bad address, try again", "invalid"),
]


@pytest.mark.parametrize("log_id,code", NOT_ONE_GUID)
def test_send_reads_a_log_id_that_is_not_one_guid(log_id: str, code: NudgeErrorCode):
    e = failure("send", r(200, {**OK_BODY, "NotificationLogId": log_id}))
    assert (e.code, e.status, e.notification_log_id) == (code, 200, None)
    assert e.server_message == (log_id if code == "invalid" else None)


@pytest.mark.parametrize("log_id,code", NOT_ONE_GUID)
def test_a_leg_reads_a_log_id_that_is_not_one_guid(log_id: str, code: NudgeErrorCode):
    leg = {"channel": 1, "errCode": 0, "notificationLogId": log_id}
    expected = SendLeg("sms", False, None, code)
    assert read_fan_out({"Results": [leg]}, "email") == ((expected,), True)


def test_send_with_one_guid_is_not_an_error():
    assert classify_response("send", r(200, OK_BODY)) is None


def test_send_missing_id_key_is_server():
    assert failure("send", r(200, {"HasErrors": False, "Code": 200})).code == "server"


def test_send_errors_map_is_rejected_with_the_first_key():
    e = failure("send", r(200, {**OK_BODY, "Errors": {G1: "bounced", G2: "Other"}}))
    assert (e.code, e.status, e.notification_log_id, e.server_message) == (
        "rejected",
        200,
        G1,
        "bounced",
    )
    assert e.nudge_err_code is None and e.retryable is False


@pytest.mark.parametrize("entry", [3, "", None])
def test_send_errors_map_without_text_has_no_server_message(entry: object):
    e = failure("send", r(200, {**OK_BODY, "Errors": {G1: entry}}))
    assert (e.notification_log_id, e.server_message) == (G1, None)


@pytest.mark.parametrize("errors", [{}, None, []])
def test_send_ignores_an_empty_errors_map(errors: object):
    assert classify_response("send", r(200, {**OK_BODY, "Errors": errors})) is None


def test_errors_map_is_read_for_send_only():
    body = {"data": {"id": G1}, "code": 200, "errors": {G1: "not a send"}, "hasErrors": False}
    assert classify_response("stats.details", r(200, body)) is None


# JS §6.2, non-2xx


@pytest.mark.parametrize("status", [401, 403, 498, 499])
def test_unauthorized_whatever_the_body(status: int):
    e = failure("send", r(status, envelope(137, "x")))
    assert (e.code, e.status, e.nudge_err_code, e.retryable) == ("unauthorized", status, 137, False)


def test_401_with_body_code_400_and_err_code_101_is_unauthorized():
    e = failure("send", r(401, {"HasErrors": True, "Code": 400, "ErrCode": 101}))
    assert e.code == "unauthorized"


def test_409_is_conflict():
    e = failure("send", r(409, None))
    assert (e.code, e.status, e.retryable) == ("conflict", 409, False)


def test_text_is_read_from_errors_list_and_title():
    by_list = r(400, {"hasErrors": True, "errors": ["Nudge not found"]})
    assert failure("stats.list", by_list).code == "not-found"
    by_title = r(400, {"title": "API KEY not found or Invalid API KEY"})
    assert failure("stats.list", by_title).code == "unauthorized"


@pytest.mark.parametrize("body", [None, {"code": 500, "ErrCode": 101}])
def test_413_is_invalid(body: object):
    assert failure("send", r(413, body)).code == "invalid"


def test_5xx_is_server():
    e = failure("send", r(502, "Bad Gateway"))
    assert (e.code, e.status, e.server_message, e.retryable) == ("server", 502, "Bad Gateway", True)


def test_5xx_ignores_the_err_code():
    e = failure("send", r(500, {"HasErrors": True, "ErrCode": 101}))
    assert (e.code, e.nudge_err_code) == ("server", 101)


@pytest.mark.parametrize("operation", ["send", "stats.list", "preferences.get", "custom.op"])
def test_5xx_text_table_applies_to_every_operation(operation: str):
    e = failure(operation, r(500, {"HasErrors": True, "Error": "Not Enough Balance"}))
    assert (e.code, e.status, e.retryable) == ("invalid", 500, False)
    listed = flattened(500, "Email: recipient-1@example.com is not whitelisted.")
    assert failure(operation, r(500, listed)).code == "unauthorized"


def test_4xx_with_body_code_500_is_server():
    assert failure("stats.details", r(400, {"hasErrors": True, "code": 500})).code == "server"
    before_the_tables = {"code": 500, "errCode": 112, "errors": ["Nudge not found"]}
    assert failure("stats.details", r(400, before_the_tables)).code == "server"


def test_4xx_record_that_looks_successful_is_server():
    assert failure("stats.details", r(400, {"hasErrors": False, "data": None})).code == "server"


@pytest.mark.parametrize("extra", [{"errCode": 1006}, {"errors": ["Bad input"]}, {"title": "Bad"}])
def test_4xx_without_has_errors_but_with_a_reason_is_invalid(extra: dict[str, object]):
    assert failure("stats.details", r(400, {"hasErrors": False, **extra})).code == "invalid"


@pytest.mark.parametrize("status", [400, 404, 420])
@pytest.mark.parametrize("body", [None, "text", {}, [], {"HasErrors": True, "Code": 400}])
def test_other_4xx_is_invalid(status: int, body: object):
    assert failure("send", r(status, body)).code == "invalid"


def test_problem_details_are_invalid():
    body = {
        "type": "https://tools.ietf.org/html/rfc9110#section-15.5.1",
        "title": "One or more validation errors occurred.",
        "status": 400,
        "errors": {"requestV2": ["The requestV2 field is required."]},
    }
    e = failure("send", r(400, body))
    assert (e.code, e.nudge_err_code, e.server_message) == ("invalid", None, body["title"])


# Nudge's codes and texts


@pytest.mark.parametrize(
    "err_code,code",
    [
        (101, "unauthorized"),
        (102, "unauthorized"),
        (112, "not-found"),
        (113, "not-found"),
        (137, "not-found"),
        (139, "not-found"),
        (138, "rejected"),
        (146, "rejected"),
        (147, "rejected"),
        (148, "rejected"),
        (149, "rejected"),
        (143, "invalid"),
        (1006, "invalid"),
        (-1, "invalid"),
    ],
)
def test_err_code_table(err_code: int, code: NudgeErrorCode):
    e = failure("stats.details", r(400, envelope(err_code, "x")))
    assert (e.code, e.status, e.nudge_err_code) == (code, 400, err_code)


def test_the_err_code_comes_before_the_text():
    unauthorized = {**flattened(400, "Nudge is not active"), "ErrCode": 102}
    assert failure("send", r(400, unauthorized)).code == "unauthorized"
    other = {**flattened(400, "Nudge is not active"), "ErrCode": 1006}
    assert failure("send", r(400, other)).code == "invalid"


@pytest.mark.parametrize("err_code", [0, "102", 1.5, None, True])
def test_an_err_code_that_is_zero_or_no_integer_is_ignored(err_code: object):
    e = failure("send", r(400, {**flattened(400, "Nudge not found for x"), "errCode": err_code}))
    assert (e.code, e.nudge_err_code) == ("not-found", None)


@pytest.mark.parametrize(
    "text,code",
    [
        ("API KEY not found or Invalid API KEY", "unauthorized"),
        ("Ip address 192.0.2.10 is not whitelisted", "unauthorized"),
        ("Nudge not found for the given nudgeExternalRef and channel.", "not-found"),
        ("Nudge is not active", "not-found"),
        ("No active template found for TemplateId 7", "not-found"),
        ("Rate limit exceeded (1 per 60 min). Retry after 00:01:00.", "rate-limited"),
        ("Not Enough Balance", "invalid"),
        ("Notification is not allowed for this country code +1555", "invalid"),
        ("These merge tags are required: a", "invalid"),
        ("Missing merge tags: a,b", "invalid"),
    ],
)
def test_text_table(text: str, code: NudgeErrorCode):
    e = failure("send", r(400, flattened(400, text)))
    assert (e.code, e.nudge_err_code, e.server_message) == (code, None, text)
    assert failure("send", r(500, flattened(500, text))).code == code


@pytest.mark.parametrize(
    "text",
    [
        "nudge not found",
        "Nudge is not active.",
        "Nudge is not active now",
        "Not Enough Balance now",
        "rate limit exceeded",
        "api key not found",
        "x No active template found for TemplateId 7",
    ],
)
def test_texts_match_exactly_and_by_case(text: str):
    assert failure("send", r(400, flattened(400, text))).code == "invalid"
    assert failure("send", r(500, flattened(500, text))).code == "server"


# server_message


@pytest.mark.parametrize(
    "body,message",
    [
        ({"errCode": 1006, "errors": ["first", "second"]}, "first,second"),
        ({"Error": "the text", "errors": ["ignored"]}, "the text"),
        ({"title": "The title"}, "The title"),
        ({"errors": ["a", 1], "title": "The title"}, "The title"),
        ({"errors": [""], "title": "Bad Request"}, "Bad Request"),
        ("plain text", "plain text"),
        (None, None),
        ("", None),
        ({}, None),
        ([], None),
        ({"Error": ""}, None),
        ({"errors": []}, None),
        ({"errors": [""]}, None),
    ],
)
def test_server_message(body: object, message: str | None):
    assert failure("send", r(400, body)).server_message == message


# retry-after, JS §6.2


def test_retry_after_header_digits_only_and_only_on_rate_limited():
    e = failure("send", r(429, None, {"retry-after": "30"}))
    assert (e.code, e.status, e.retry_after_seconds, e.retryable) == ("rate-limited", 429, 30, True)
    assert failure("send", r(429, None)).retry_after_seconds is None
    for value in ["soon", "Wed, 21 Oct 2026 07:28:00 GMT", "", "-1", "1.5", "٣", "30\n"]:
        assert failure("send", r(429, None, {"retry-after": value})).retry_after_seconds is None
    server = failure("send", r(500, None, {"retry-after": "30"}))
    assert (server.code, server.retry_after_seconds) == ("server", None)


@pytest.mark.parametrize(
    "span,seconds",
    [
        ("00:41:07.1234567", 2468),
        ("00:41:07.0000000", 2467),
        ("00:00:30", 30),
        ("1.02:00:00", 93600),
        ("", None),
        ("2026-10-11T10:00:00Z", None),
        ("-00:00:30", None),
        ("00:00:30.12345678", None),
    ],
)
def test_retry_after_from_the_per_recipient_text(span: str, seconds: int | None):
    text = f"Rate limit exceeded (5 per 60 min). Retry after {span}."
    e = failure("send", r(429, flattened(429, text)))
    assert (e.code, e.retry_after_seconds) == ("rate-limited", seconds)


@pytest.mark.parametrize(
    "text,seconds",
    [
        ("Rate limit exceeded. Retry after 00:00:30.", 30),
        ("Rate limit exceeded for this recipient (5 per 1 h). Retry after 00:00:30.5.", 31),
        ("Rate limit exceeded (5 per 60 min). Retry after 1.00:00:00. Contact support.", 86400),
        ("Rate limit exceeded (5 per 60 min). Retry after 00:00:30", None),
        ("Rate limit exceeded (5 per 60 min). retry after 00:00:30.", None),
        ("Rate limit exceeded (5 per 60 min). Retry after 00:00:30.12345678.", None),
        ("Rate limit exceeded (5 per 60 min).", None),
    ],
)
def test_retry_after_is_found_anywhere_in_the_text(text: str, seconds: int | None):
    e = failure("send", r(429, flattened(429, text)))
    assert (e.code, e.retry_after_seconds) == ("rate-limited", seconds)


def test_retry_after_header_comes_before_the_text():
    body = flattened(400, "Rate limit exceeded (5 per 60 min). Retry after 00:00:30.")
    assert failure("send", r(400, body, {"retry-after": "5"})).retry_after_seconds == 5
    assert failure("send", r(400, body, {"retry-after": "soon"})).retry_after_seconds == 30
    assert failure("send", r(400, body)).retry_after_seconds == 30


# replay_safe, JS §6.5


def test_replay_safe_reaches_the_error():
    assert failure("send", r(500, None), replay_safe=False).retryable is False
    assert failure("send", r(200, None), replay_safe=False).retryable is False
    assert failure("send", r(429, None), replay_safe=False).retryable is True


# fan-out, JS §6.3

RESULTS: list[object] = [
    {"channel": 0, "notificationLogId": G1, "errCode": 0},
    {"channel": 1, "errCode": 115, "errors": ["PhoneNumber merge tag is required for SMS."]},
]
FAILED_SMS = SendLeg(
    channel="sms", accepted=False, notification_log_id=None, code="invalid", nudge_err_code=115
)


def test_fan_out_drops_the_requested_channels_own_leg():
    assert read_fan_out({"Results": RESULTS}, "email") == ((FAILED_SMS,), True)


def test_fan_out_drops_only_the_first_leg_on_the_requested_channel():
    second = {"channel": 0, "notificationLogId": G2, "errCode": 0}
    third = {"channel": 0, "errCode": 146}
    legs, complete = read_fan_out({"Results": [*RESULTS, second, third]}, "email")
    assert legs == (
        FAILED_SMS,
        SendLeg("email", True, G2),
        SendLeg("email", False, None, "rejected", 146),
    )
    assert complete is True


def test_a_second_accepted_leg_on_the_requested_channel_stops_retry():
    results = [{"channel": 0, "errCode": 143}, {"channel": 0, "notificationLogId": G1}]
    e = failure("send", r(500, {"Results": results}), requested_channel="email")
    assert (e.code, e.fan_out, e.retryable) == ("server", (SendLeg("email", True, G1),), False)


def test_fan_out_without_a_requested_channel_keeps_every_leg():
    legs = (SendLeg("email", True, G1), FAILED_SMS)
    assert read_fan_out({"Results": RESULTS}, None) == (legs, True)


@pytest.mark.parametrize("body", [{}, {"Results": None}, {"Results": []}, None, "text", []])
def test_fan_out_without_results_is_empty(body: object):
    assert read_fan_out(body, "email") == ((), True)


@pytest.mark.parametrize(
    "leg,expected",
    [
        ({"channel": 1, "errCode": 0, "notificationLogId": G1}, SendLeg("sms", True, G1)),
        (
            {"channel": 1, "errCode": 0, "notificationLogId": G1, "errors": []},
            SendLeg("sms", True, G1),
        ),
        (
            {"channel": 1, "errCode": 146, "notificationLogId": G1},
            SendLeg("sms", False, G1, "rejected", 146),
        ),
        (
            {"channel": 1, "errCode": 146, "notificationLogId": "", "errors": ["Nudge not found"]},
            SendLeg("sms", False, None, "rejected", 146),
        ),
        (
            {"channel": 1, "errCode": 0, "notificationLogId": ""},
            SendLeg("sms", False, None, "rejected", None),
        ),
        ({"channel": 1, "errCode": 0}, SendLeg("sms", False, None, "rejected", None)),
        (
            {"channel": 1, "errCode": 0, "errors": ["Nudge not found"]},
            SendLeg("sms", False, None, "not-found", None),
        ),
        (
            {"channel": 1, "errCode": 0, "errors": ["Something else"], "notificationLogId": G1},
            SendLeg("sms", False, G1, "invalid", None),
        ),
        (
            {"channel": 1, "errCode": 0, "errors": [5]},
            SendLeg("sms", False, None, "invalid", None),
        ),
        (
            {"channel": 1, "errCode": 139, "errors": ["x"]},
            SendLeg("sms", False, None, "not-found", 139),
        ),
        # Not in the leg table: read as the same id on the envelope is.
        (
            {"channel": 1, "errCode": 0, "notificationLogId": "Email address is not valid"},
            SendLeg("sms", False, None, "invalid", None),
        ),
        (
            {"channel": 1, "errCode": 0, "notificationLogId": f"{G1},{G2}"},
            SendLeg("sms", False, None, "server", None),
        ),
    ],
)
def test_leg_rules(leg: dict[str, object], expected: SendLeg):
    assert read_fan_out({"results": [leg]}, "email") == ((expected,), True)


@pytest.mark.parametrize("leg", [{"channel": 9}, {"channel": "sms"}, {"errCode": 0}, None])
def test_an_unreadable_leg_is_left_out_and_the_list_is_not_complete(leg: object):
    assert read_fan_out({"Results": [leg, *RESULTS]}, "email") == ((FAILED_SMS,), False)
    assert read_fan_out({"Results": [*RESULTS, leg]}, "email") == ((FAILED_SMS,), False)


@pytest.mark.parametrize("status", [200, 400, 429])
def test_leg_on_an_unknown_channel_makes_the_response_server(status: int):
    body = {
        "HasErrors": False,
        "NotificationLogId": G1,
        "Results": [{"channel": 9, "errCode": 0}],
    }
    e = failure("send", r(status, body), requested_channel="email")
    assert (e.code, e.status, e.fan_out) == ("server", status, ())


@pytest.mark.parametrize("status", [200, 400, 429, 500])
def test_an_unreadable_leg_does_not_hide_an_accepted_one(status: int):
    body = {
        **OK_BODY,
        "Results": [
            {"channel": 0, "errCode": 143, "errors": ["x"]},
            {"channel": 1, "errCode": 0, "notificationLogId": G2},
            {"channel": 9, "errCode": 0},
        ],
    }
    e = failure("send", r(status, body), replay_safe=True, requested_channel="email")
    assert (e.code, e.status) == ("server", status)
    assert e.fan_out == (SendLeg("sms", True, G2),)
    assert e.retryable is False


def test_results_are_read_for_the_send_family_only():
    body = {"hasErrors": False, "Results": [{"channel": 9, "errCode": 0}]}
    assert classify_response("stats.list", r(200, body)) is None
    assert failure("stats.list", r(500, {"Results": RESULTS})).fan_out == ()


def test_error_carries_fan_out_and_an_accepted_leg_stops_retry():
    body = {
        "HasErrors": True,
        "Code": 500,
        "Results": [
            {"channel": 0, "errCode": 143, "errors": ["x"]},
            {"channel": 1, "errCode": 0, "notificationLogId": G1},
        ],
    }
    e = failure("send", r(500, body), requested_channel="email")
    assert e.fan_out == (SendLeg("sms", True, G1),) and e.retryable is False


@pytest.mark.parametrize(
    "status,body",
    [
        (200, {"HasErrors": True, "ErrCode": 138}),
        (200, {"HasErrors": False, "NotificationLogId": ""}),
        (200, {"HasErrors": False, "NotificationLogId": G1, "Errors": {G1: "bounced"}}),
        (400, {"HasErrors": True, "ErrCode": 139}),
        (429, {"HasErrors": True}),
    ],
)
def test_every_kind_of_send_failure_carries_fan_out(status: int, body: dict[str, object]):
    results = [{"channel": 1, "errCode": 0, "notificationLogId": G2}]
    e = failure("send", r(status, {**body, "Results": results}), requested_channel="email")
    assert e.fan_out == (SendLeg("sms", True, G2),) and e.retryable is False


def test_send_with_fan_out_and_one_guid_is_not_an_error():
    body = {**OK_BODY, "Results": RESULTS}
    assert classify_response("send", r(200, body), requested_channel="email") is None


# no response


def test_no_response():
    timeout = classify_no_response("stats.list", TimeoutError())
    assert (timeout.code, timeout.operation, timeout.status) == ("timeout", "stats.list", None)
    assert timeout.retryable is True
    assert classify_no_response("send", OSError("refused")).code == "network"
    assert classify_no_response("send", KeyError("x")).status is None
    assert classify_no_response("send", TimeoutError(), replay_safe=False).retryable is False
    assert classify_no_response("send", OSError(), replay_safe=False).retryable is False
