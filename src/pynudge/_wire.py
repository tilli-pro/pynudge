"""Readers for wire values. They return None for a value of the wrong kind and never raise."""

import re
from collections.abc import Mapping
from typing import TypeGuard

from pynudge._errors import Channel

_GUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")

_CHANNELS: tuple[Channel, ...] = ("email", "sms", "whatsapp", "push", "ivr")  # index is the code


def is_record(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, Mapping)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def read_field(body: object, name: str) -> object | None:
    """The first field with this name, ignoring case: Nudge mixes PascalCase and camelCase."""
    if not is_record(body):
        return None
    wanted = name.lower()
    return next((value for key, value in body.items() if key.lower() == wanted), None)


def read_string(body: object, name: str) -> str | None:
    value = read_field(body, name)
    return value if isinstance(value, str) else None


def read_number(body: object, name: str) -> int | float | None:
    value = read_field(body, name)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def is_guid(value: object) -> TypeGuard[str]:
    """True for exactly one GUID, which is what a log id is."""
    return isinstance(value, str) and _GUID.fullmatch(value) is not None


def channel_from_code(code: object) -> Channel | None:
    if not isinstance(code, (int, float)) or isinstance(code, bool):
        return None
    return _CHANNELS[int(code)] if code in range(len(_CHANNELS)) else None
