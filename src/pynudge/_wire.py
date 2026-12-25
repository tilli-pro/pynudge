"""Readers for wire values. They return None for a value of the wrong kind and never raise."""

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Literal, TypeGuard, cast

from pynudge._errors import Channel

_GUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")

_NON_DIGITS = re.compile(r"[^0-9]")

_CHANNELS: tuple[Channel, ...] = ("email", "sms", "whatsapp", "push", "ivr")  # index is the code

# The channels this SDK can send on and that have a log the other routes can address.
SendChannel = Literal["email", "sms", "whatsapp", "ivr"]
# The channels a stored preference row can carry.
PreferenceChannel = Literal["email", "sms", "whatsapp", "push", "ivr", "webform", "print", "wallet"]

CHANNEL_CODE: Mapping[str, int] = MappingProxyType(
    {name: code for code, name in enumerate(_CHANNELS)}
)
CHANNEL_QUERY_NAME: Mapping[str, str] = MappingProxyType(
    {"email": "Email", "sms": "SMS", "whatsapp": "WhatsApp", "ivr": "IVR"}
)
# The index is the code, and the first five are _CHANNELS.
PREFERENCE_CHANNELS: tuple[str, ...] = (*_CHANNELS, "webform", "print", "wallet")


def is_record(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, Mapping)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def read_field(body: object, name: str) -> object | None:
    """The first field with this name, ignoring case: Nudge mixes PascalCase and camelCase."""
    if not is_record(body):
        return None
    wanted = name.lower()
    # A transport of the caller's own may answer a mapping that did not come from JSON.
    fields = cast(Mapping[object, object], body).items()
    return next(
        (value for key, value in fields if isinstance(key, str) and key.lower() == wanted), None
    )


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


def to_wire_tags(tags: Mapping[str, str]) -> list[dict[str, str]]:
    return [{"tagName": name, "tagValue": value} for name, value in tags.items()]


def from_wire_tags(value: object) -> dict[str, str] | None:
    """None for anything but a list of name and value pairs."""
    if not is_list(value):
        return None
    tags: dict[str, str] = {}
    for item in value:
        name = read_string(item, "tagName")
        tag_value = read_string(item, "tagValue")
        if name is None or tag_value is None:
            return None
        tags[name] = tag_value
    return tags


def to_wall_time(value: datetime) -> str:
    """`YYYY-MM-DDTHH:mm:ss` for a naive datetime. The fraction of a second is dropped."""
    return value.isoformat(timespec="seconds")


def to_utc_time(value: datetime) -> str:
    """`YYYY-MM-DDTHH:mm:ssZ` for an aware datetime. The fraction of a second is dropped."""
    return to_wall_time(value.astimezone(UTC).replace(tzinfo=None)) + "Z"


def digits_only(value: str) -> str:
    return _NON_DIGITS.sub("", value)
