"""Decides what a response means: a success (None) or a NudgeError."""

import re
from dataclasses import dataclass
from typing import Literal

from pynudge._errors import Channel, NudgeError, NudgeErrorCode, SendLeg
from pynudge._transport import NudgeResponse
from pynudge._wire import (
    channel_from_code,
    is_guid,
    is_list,
    is_record,
    read_field,
    read_number,
    read_string,
)

# Nudge accepted the send and then blocked it: unsubscribed, suppressed, no consent, do-not-call,
# reassigned number.
POLICY_CODES: frozenset[int] = frozenset({138, 146, 147, 148, 149})

_ERR_CODES: dict[int, NudgeErrorCode] = {
    101: "unauthorized",
    102: "unauthorized",
    112: "not-found",
    113: "not-found",
    137: "not-found",
    139: "not-found",
    **dict.fromkeys(POLICY_CODES, "rejected"),
}

# Bounded, so that int() cannot refuse a very long run of digits.
_RETRY_AFTER_HEADER = re.compile(r"[0-9]{1,9}")
# The per-recipient limit's wait, .NET TimeSpan text: [d.]hh:mm:ss[.fffffff]. TimeSpan has at most
# 8 digits of days. The digit test after the full stop keeps a longer fraction from being read as
# whole seconds.
_RETRY_AFTER_TEXT = re.compile(
    r"Retry after (?:([0-9]{1,8})\.)?([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,7}))?\.(?![0-9])"
)


@dataclass(frozen=True, slots=True)
class OperationRules:
    body_kind: Literal["record", "list"] = "record"
    send_family: bool = False


OPERATIONS: dict[str, OperationRules] = {
    "send": OperationRules(send_family=True),
    "stats.list": OperationRules(),
    "stats.details": OperationRules(),
    "preferences.get": OperationRules(body_kind="list"),
    "preferences.history": OperationRules(body_kind="list"),
    "preferences.update": OperationRules(),
}
_GENERAL_RULES = OperationRules()


@dataclass(frozen=True, slots=True)
class _Failure:
    code: NudgeErrorCode
    server_message: str | None
    notification_log_id: str | None = None


def classify_response(
    operation: str,
    response: NudgeResponse,
    *,
    replay_safe: bool = True,
    requested_channel: Channel | None = None,
) -> NudgeError | None:
    """The error a response stands for, or None when it may be read as a success."""
    rules = OPERATIONS.get(operation, _GENERAL_RULES)
    fan_out: tuple[SendLeg, ...] = ()
    complete = True
    if rules.send_family:
        fan_out, complete = read_fan_out(response.body, requested_channel)
    if complete:
        failure = _find_failure(rules, response)
    else:  # Nudge sends on the channels we know only, so the body is not what it seems
        failure = _Failure("server", _server_message(response.body))
    if failure is None:
        return None
    return NudgeError(
        code=failure.code,
        operation=operation,
        status=response.status,
        retry_after_seconds=_retry_after(response) if failure.code == "rate-limited" else None,
        nudge_err_code=_err_code(response.body),
        notification_log_id=failure.notification_log_id,
        server_message=failure.server_message,
        fan_out=fan_out,
        replay_safe=replay_safe,
    )


def classify_no_response(
    operation: str, error: BaseException, *, replay_safe: bool = True
) -> NudgeError:
    """The error for a call whose transport raised instead of answering."""
    return NudgeError(
        code="timeout" if isinstance(error, TimeoutError) else "network",
        operation=operation,
        replay_safe=replay_safe,
    )


def read_fan_out(
    body: object, requested_channel: Channel | None
) -> tuple[tuple[SendLeg, ...], bool]:
    """The readable legs in `Results`, and whether that is all of them.

    The requested channel's own leg, which the envelope reports, is left out. Nudge puts it first,
    so a later leg on that channel stays. A leg on no channel we know cannot be read.
    """
    results = read_field(body, "Results")
    if not is_list(results):
        return (), True
    legs: list[SendLeg] = []
    complete = True
    own_leg_seen = False
    for entry in results:
        channel = channel_from_code(read_field(entry, "channel"))
        if channel is None:
            complete = False
        elif channel == requested_channel and not own_leg_seen:
            own_leg_seen = True
        else:
            legs.append(_read_leg(entry, channel))
    return tuple(legs), complete


def _read_leg(entry: object, channel: Channel) -> SendLeg:
    err_code = _err_code(entry)
    errors = read_field(entry, "errors")
    log_id = read_field(entry, "notificationLogId")
    code: NudgeErrorCode | None
    if err_code is not None:
        code = _ERR_CODES.get(err_code, "invalid")
    elif errors is not None and errors != []:  # errCode 0 with errors is a failure too
        first = errors[0] if is_list(errors) else None
        code = _code_from_text(first if isinstance(first, str) else None) or "invalid"
    elif log_id is None:
        code = "rejected"
    else:
        code = _code_from_log_id(log_id)
    return SendLeg(
        channel=channel,
        accepted=code is None,
        notification_log_id=log_id if is_guid(log_id) else None,
        code=code,
        nudge_err_code=err_code,
    )


def _find_failure(rules: OperationRules, response: NudgeResponse) -> _Failure | None:
    status, body = response.status, response.body
    if 200 <= status <= 299:
        return _find_failure_in_2xx(rules, body)
    return _Failure(_code_from_status(status, body), _server_message(body))


def _find_failure_in_2xx(rules: OperationRules, body: object) -> _Failure | None:
    if not (is_list(body) if rules.body_kind == "list" else is_record(body)):
        return _Failure("server", _server_message(body))
    if read_field(body, "hasErrors") is True:
        if _says_500(body):
            return _Failure("server", _server_message(body))
        log_id = read_field(body, "NotificationLogId")
        blocked = rules.send_family and _err_code(body) in POLICY_CODES
        return _Failure(
            _code_from_body(body) or "invalid",
            _server_message(body),
            log_id if blocked and is_guid(log_id) else None,
        )
    return _find_failure_in_send(body) if rules.send_family else None


def _find_failure_in_send(body: object) -> _Failure | None:
    errors = read_field(body, "Errors")
    if is_record(errors) and errors:  # log id to reason
        log_id, reason = next(iter(errors.items()))
        return _Failure("rejected", reason if isinstance(reason, str) and reason else None, log_id)
    log_id = read_field(body, "NotificationLogId")
    code = _code_from_log_id(log_id)
    if code is None:
        return None
    # The email service puts its error text where the log id belongs.
    return _Failure(
        code, log_id if code == "invalid" and isinstance(log_id, str) else _server_message(body)
    )


def _code_from_log_id(log_id: object) -> NudgeErrorCode | None:
    """What a log id says about a send that reported no error; None is an accepted send."""
    if is_guid(log_id):
        return None
    if not isinstance(log_id, str):
        return "server"
    parts = [part.strip() for part in log_id.split(",") if part.strip()]
    if not parts:
        return "rejected"  # nothing was queued
    # Several GUIDs cannot answer for one recipient; anything else is an error text.
    return "server" if all(is_guid(part) for part in parts) else "invalid"


def _code_from_status(status: int, body: object) -> NudgeErrorCode:
    """The code for a response outside 2xx. The order of the tests matters."""
    if status in (401, 403, 498, 499):
        return "unauthorized"
    if status == 409:
        return "conflict"
    if status == 429:
        return "rate-limited"
    if status == 413:
        return "invalid"
    if status >= 500:
        return _code_from_text(_error_text(body)) or "server"
    if _says_500(body):
        return "server"
    code = _code_from_body(body)
    if code is not None:
        return code
    # A 4xx that claims no error is an exception Nudge did not report as one.
    return "server" if read_field(body, "hasErrors") is False else "invalid"


def _says_500(body: object) -> bool:
    code = read_number(body, "code")
    return code is not None and code >= 500


def _code_from_body(body: object) -> NudgeErrorCode | None:
    """The code from Nudge's own errCode, else from its text; None when it gives neither."""
    err_code = _err_code(body)
    if err_code is not None:
        return _ERR_CODES.get(err_code, "invalid")
    text = _error_text(body)
    return None if text is None else _code_from_text(text) or "invalid"


def _code_from_text(text: str | None) -> NudgeErrorCode | None:
    if text is None:
        return None
    if text.startswith("API KEY not found") or "is not whitelisted" in text:
        return "unauthorized"
    if text == "Nudge is not active" or text.startswith(
        ("Nudge not found", "No active template found for TemplateId")
    ):
        return "not-found"
    if text.startswith("Rate limit exceeded"):
        return "rate-limited"
    if text == "Not Enough Balance" or text.startswith(
        (
            "Notification is not allowed for this country code",
            "These merge tags are required",
            "Missing merge tags",
        )
    ):
        return "invalid"
    return None


def _err_code(body: object) -> int | None:
    """Nudge's errCode; None when it is missing, 0 or not an integer."""
    value = read_number(body, "errCode")
    if isinstance(value, float):
        value = int(value) if value.is_integer() else None
    return value or None


def _error_text(body: object) -> str | None:
    """The text the rules read: `Error`, else the `errors` strings, else a problem's `title`."""
    text = read_string(body, "Error")
    if text:
        return text
    errors = read_field(body, "errors")
    if is_list(errors):
        texts = [entry for entry in errors if isinstance(entry, str)]
        joined = ",".join(texts)
        if joined and len(texts) == len(errors):
            return joined
    return read_string(body, "title") or None


def _server_message(body: object) -> str | None:
    return (body or None) if isinstance(body, str) else _error_text(body)


def _retry_after(response: NudgeResponse) -> int | None:
    header = response.headers.get("retry-after")
    if header is not None and _RETRY_AFTER_HEADER.fullmatch(header):
        return int(header)
    match = _RETRY_AFTER_TEXT.search(_error_text(response.body) or "")
    if match is None:
        return None
    days, hours, minutes, seconds, fraction = (int(group or 0) for group in match.groups())
    whole = ((days * 24 + hours) * 60 + minutes) * 60 + seconds
    return whole + 1 if fraction else whole
