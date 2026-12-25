import math
from collections.abc import Callable

import pytest

from pynudge import NudgeError
from pynudge._validate import (
    MAX_IMPORT_TIMEOUT,
    MAX_TIMEOUT,
    fail,
    is_filled,
    require_channel,
    require_filled,
    require_idempotency_key,
    require_int_in_range,
    require_merge_tags,
    require_nudge_ref,
    require_positive_id,
    require_timeout,
)

OP = "stats.list"  # any name: the helpers report the one they are given


def assert_invalid(run: Callable[[], object], operation: str = OP) -> None:
    with pytest.raises(NudgeError) as caught:
        run()
    error = caught.value
    assert (error.code, error.operation, error.status, error.retryable) == (
        "invalid",
        operation,
        None,
        False,
    )


@pytest.mark.parametrize("operation", ["send", "stats.list", "batch.import"])
def test_fail_names_the_operation(operation: str):
    assert_invalid(lambda: fail(operation), operation)


def test_is_filled():
    assert is_filled("x") and is_filled(" x ")
    for value in ["", "   ", "\t\n", None, 5, b"x"]:
        assert not is_filled(value)


def test_require_filled():
    require_filled("x", OP)


@pytest.mark.parametrize("value", ["", "  ", None, 5])
def test_require_filled_refuses_a_blank(value: object):
    assert_invalid(lambda: require_filled(value, OP))


def test_require_channel():
    require_channel("sms", ("email", "sms"), OP)


@pytest.mark.parametrize("value", ["whatsapp", "EMAIL", "", 0, None, ["email"]])
def test_require_channel_refuses_the_rest(value: object):
    assert_invalid(lambda: require_channel(value, {"email", "sms"}, OP))


@pytest.mark.parametrize("value", [None, 1, 50, 100])
def test_int_in_range_passes(value: object):
    require_int_in_range(value, 1, 100, OP)


@pytest.mark.parametrize("value", [0, 101, -1, 1.5, 2.0, True, "5", math.nan])
def test_int_out_of_range_is_invalid(value: object):
    assert_invalid(lambda: require_int_in_range(value, 1, 100, OP))


def test_positive_id_passes_up_to_the_largest_safe_integer():
    require_positive_id(1, OP)
    require_positive_id(2**53 - 1, OP)


@pytest.mark.parametrize("value", [None, 0, -1, True, 1.0, "1", 2**53])
def test_bad_positive_id(value: object):
    assert_invalid(lambda: require_positive_id(value, OP))


@pytest.mark.parametrize("tags", [{}, {"fixtureTag": ""}, {"a": "1", "b": "2"}])
def test_good_merge_tags(tags: object):
    require_merge_tags(tags, OP)


@pytest.mark.parametrize(
    "tags",
    [
        None,
        "x",
        [{"tagName": "a", "tagValue": "b"}],
        {" ": "x"},
        {1: "x"},
        {"%fixtureTag%": "x"},
        {"fixtureTag": "a", "FIXTURETAG": "b"},
        {"fixtureTag": 1},
    ],
)
def test_bad_merge_tags(tags: object):
    assert_invalid(lambda: require_merge_tags(tags, OP))


@pytest.mark.parametrize("key", [None, "k", "k" * 200])
def test_good_idempotency_key(key: object):
    require_idempotency_key(key, OP)


@pytest.mark.parametrize("key", ["", "   ", "k" * 201, 7])
def test_bad_idempotency_key(key: object):
    assert_invalid(lambda: require_idempotency_key(key, OP))


def test_one_nudge_reference_passes():
    require_nudge_ref("welcome", None, OP)
    require_nudge_ref(None, 42, OP)


@pytest.mark.parametrize(
    "ref,nudge_id",
    [(None, None), ("welcome", 42), ("", None), (5, None), (None, 0), (None, "42"), ("  ", 42)],
)
def test_bad_nudge_reference(ref: object, nudge_id: object):
    assert_invalid(lambda: require_nudge_ref(ref, nudge_id, OP))


@pytest.mark.parametrize("value", [None, 1, 0.001, 10.0, 600, 600.0])
def test_good_timeout(value: object):
    require_timeout(value, OP)


@pytest.mark.parametrize("value", [0, 0.0, -1, math.nan, math.inf, True, "100", [250]])
def test_bad_timeout(value: object):
    assert_invalid(lambda: require_timeout(value, OP))


@pytest.mark.parametrize("value", [600.0001, 601, 1800.0, pytest.param(10**400, id="huge")])
def test_timeout_above_ten_minutes_is_invalid(value: object):
    assert_invalid(lambda: require_timeout(value, OP))


def test_timeout_ceiling_can_be_raised_to_that_of_an_import():
    assert (MAX_TIMEOUT, MAX_IMPORT_TIMEOUT) == (600.0, 1800.0)
    require_timeout(1800.0, "batch.import", ceiling=MAX_IMPORT_TIMEOUT)
    for value in (1800.5, 10**400):
        assert_invalid(
            lambda value=value: require_timeout(value, "batch.import", ceiling=MAX_IMPORT_TIMEOUT),
            "batch.import",
        )
