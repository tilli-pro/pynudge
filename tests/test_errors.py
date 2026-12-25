import copy
import pickle

import pytest

from pynudge import NudgeError, NudgeErrorCode, SendLeg


def test_message_has_operation_code_and_status():
    e = NudgeError(code="invalid", operation="send", status=400)
    assert str(e) == "nudge send: invalid (HTTP 400)"
    assert str(NudgeError(code="network", operation="send")) == "nudge send: network"


ACCEPTED = SendLeg(
    channel="sms", accepted=True, notification_log_id="00000000-0000-4000-8000-000000000002"
)
BLOCKED = SendLeg(
    channel="sms",
    accepted=False,
    notification_log_id=None,
    code="rejected",
    nudge_err_code=138,
)


@pytest.mark.parametrize(  # the formula of JS §6.5
    "code,replay_safe,legs,expected",
    [
        ("rate-limited", True, (), True),
        ("rate-limited", False, (), True),
        ("server", True, (), True),
        ("server", False, (), False),
        ("network", True, (), True),
        ("network", False, (), False),
        ("timeout", True, (), True),
        ("timeout", False, (), False),
        ("unauthorized", True, (), False),
        ("not-found", True, (), False),
        ("invalid", True, (), False),
        ("rejected", True, (), False),
        ("conflict", True, (), False),
        ("server", True, (ACCEPTED,), False),
        ("rate-limited", True, (ACCEPTED,), False),
        ("server", True, (BLOCKED,), True),
    ],
)
def test_retryable(
    code: NudgeErrorCode, replay_safe: bool, legs: tuple[SendLeg, ...], expected: bool
):
    e = NudgeError(code=code, operation="send", fan_out=legs, replay_safe=replay_safe)
    assert e.retryable is expected


@pytest.mark.parametrize("replay_safe", [True, False])
@pytest.mark.parametrize("legs", [(), (ACCEPTED,)])
@pytest.mark.parametrize(
    "code,expected",
    [
        ("unauthorized", False),
        ("not-found", False),
        ("invalid", False),
        ("rejected", False),
        ("conflict", False),
        ("rate-limited", True),
        ("server", True),
        ("network", True),
        ("timeout", True),
    ],
)
def test_transient_depends_on_the_code_only(
    code: NudgeErrorCode, expected: bool, legs: tuple[SendLeg, ...], replay_safe: bool
):
    e = NudgeError(code=code, operation="send", fan_out=legs, replay_safe=replay_safe)
    assert e.transient is expected


def test_server_message_is_kept_out_of_text():
    e = NudgeError(code="rejected", operation="send", status=200, server_message="SECRET a@b.c")
    assert e.server_message == "SECRET a@b.c"
    assert "SECRET" not in str(e) and "SECRET" not in repr(e) and "SECRET" not in repr(e.args)


def test_defaults():
    e = NudgeError(code="timeout", operation="stats.list")
    assert (
        e.status,
        e.retry_after_seconds,
        e.nudge_err_code,
        e.notification_log_id,
        e.server_message,
    ) == (None,) * 5
    assert e.fan_out == ()


def test_fan_out_is_stored_as_a_tuple():
    assert NudgeError(code="server", operation="send", fan_out=[BLOCKED]).fan_out == (BLOCKED,)


def test_survives_pickle_and_copy():
    src = NudgeError(
        code="server",
        operation="send",
        status=500,
        retry_after_seconds=3,
        nudge_err_code=138,
        notification_log_id="00000000-0000-4000-8000-000000000002",
        server_message="detail",
        fan_out=(BLOCKED,),
        replay_safe=False,
    )
    e = copy.copy(pickle.loads(pickle.dumps(src)))
    assert (e.code, e.operation, e.status, e.fan_out, e.retryable, e.transient) == (
        "server",
        "send",
        500,
        (BLOCKED,),
        False,
        True,
    )
    assert vars(e) == vars(src)
    assert str(e) == str(src)
