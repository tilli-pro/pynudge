"""Checks on a caller's input, made before a request is built.

A failure names the operation and nothing else, so that no input ends up on the error.
"""

from collections.abc import Collection
from datetime import UTC, datetime
from typing import NoReturn, TypeGuard

from pynudge._errors import NudgeError
from pynudge._wire import is_record

_MAX_SAFE_INTEGER = 2**53 - 1  # above this a JSON number is not read back exactly
_MAX_IDEMPOTENCY_KEY_LENGTH = 200

# Seconds. The most a call may wait; an import, which uploads a file, may wait longer.
MAX_TIMEOUT = 600.0
MAX_IMPORT_TIMEOUT = 1800.0


def fail(operation: str) -> NoReturn:
    raise NudgeError(code="invalid", operation=operation)


def is_filled(value: object) -> TypeGuard[str]:
    """True for a string that is not blank."""
    return isinstance(value, str) and value.strip() != ""


def require_filled(value: object, operation: str) -> None:
    if not is_filled(value):
        fail(operation)


def require_channel(value: object, allowed: Collection[str], operation: str) -> None:
    if not isinstance(value, str) or value not in allowed:
        fail(operation)


def require_int_in_range(value: object, lo: int, hi: int, operation: str) -> None:
    """None passes: the field is optional."""
    if value is None:
        return
    # bool is an int, but never a number a caller means.
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        fail(operation)


def require_non_negative(value: object, operation: str) -> None:
    """None passes: the field is optional."""
    require_int_in_range(value, 0, _MAX_SAFE_INTEGER, operation)


def require_naive_datetime(value: object, operation: str) -> None:
    """None passes. An aware one is refused: Nudge reads the wall time in the request's zone."""
    if value is None:
        return
    if not isinstance(value, datetime) or value.tzinfo is not None:
        fail(operation)


def require_aware_datetime(value: object, operation: str) -> None:
    """None passes. A naive one is refused: it does not say which instant it is.

    So is one that falls outside the years 1 to 9999 in UTC, where it cannot be written.
    """
    if value is None:
        return
    if not isinstance(value, datetime) or value.utcoffset() is None:
        fail(operation)
    try:
        value.astimezone(UTC)
        return
    except OverflowError:
        pass  # refused outside the block, so that the error chains nothing
    fail(operation)


def is_positive_id(value: object) -> TypeGuard[int]:
    # bool is an int, but never an id.
    return (
        isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _MAX_SAFE_INTEGER
    )


def require_positive_id(value: object, operation: str) -> None:
    if not is_positive_id(value):
        fail(operation)


def require_merge_tags(value: object, operation: str) -> None:
    if not is_record(value):
        fail(operation)
    seen: set[str] = set()
    for name, tag_value in value.items():
        if not is_filled(name) or "%" in name or not isinstance(tag_value, str):
            fail(operation)
        # Nudge matches tag names ignoring case.
        lowered = name.lower()
        if lowered in seen:
            fail(operation)
        seen.add(lowered)


def require_idempotency_key(value: object, operation: str) -> None:
    """None passes: the key is optional."""
    if value is None:
        return
    if not is_filled(value) or len(value) > _MAX_IDEMPOTENCY_KEY_LENGTH:
        fail(operation)


def require_nudge_ref(external_ref: object, nudge_id: object, operation: str) -> None:
    """Exactly one of the two: with neither or both, Nudge does not say what it did."""
    if (external_ref is None) == (nudge_id is None):
        fail(operation)
    if external_ref is None:
        require_positive_id(nudge_id, operation)
    else:
        require_filled(external_ref, operation)


def require_timeout(value: object, operation: str, *, ceiling: float = MAX_TIMEOUT) -> None:
    """Seconds, at most `ceiling`. None passes: the client's own timeout applies."""
    if value is None:
        return
    # The comparison is False for NaN too, and unlike float() it takes an int of any size.
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value <= ceiling:
        fail(operation)
