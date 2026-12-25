"""The preference operations: read a recipient's preferences and their history, and change them."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from pynudge._transport import NudgeRequest, NudgeResponse, Operation
from pynudge._validate import (
    fail,
    is_filled,
    require_aware_datetime,
    require_filled,
    require_timeout,
)
from pynudge._wire import (
    PREFERENCE_CHANNELS,
    PreferenceChannel,
    is_list,
    is_record,
    read_field,
    read_string,
    to_utc_time,
    to_wire_tags,
)

_LOOKUP_PATH = {
    "preferences.get": "v1/CustomerPreference/Get",
    "preferences.history": "v1/CustomerPreference/GetHistory",
}
_MAX_REASON_LENGTH = 100


@dataclass(frozen=True, slots=True)
class RecipientPreference:
    preference_type: str
    channel: PreferenceChannel
    is_subscribed: bool
    last_modified_on: str | None
    modified_by: str | None
    unsubscribe_reason: str | None
    terms_version: str | None
    ip_address: str | None
    confirmation_sent_on: str | None


@dataclass(frozen=True, slots=True)
class PreferenceChange:
    """One category to change. A flag left as None is not sent."""

    preference_type: str  # a category's external preference ref, or its name
    email: bool | None = None
    sms: bool | None = None
    unsubscribe_reason: str | None = None  # at most 100 characters


def preferences_lookup_operation(
    operation: Literal["preferences.get", "preferences.history"],
    *,
    recipient_id: str,
    custom_fields: Mapping[str, str] | None = None,
    timeout: float,
) -> Operation[tuple[RecipientPreference, ...]]:
    """Validate a lookup and build it. Raises `NudgeError("invalid")` and sends nothing."""
    require_filled(recipient_id, operation)
    _require_custom_fields(custom_fields, operation)
    require_timeout(timeout, operation)

    return Operation(
        request=NudgeRequest(
            operation=operation,
            method="POST",
            path=_LOOKUP_PATH[operation],
            json={
                "recipientId": recipient_id,
                "customFields": to_wire_tags(custom_fields or {}),
            },
            timeout=timeout,
        ),
        read=_read_preferences,
        replay_safe=True,
    )


def preferences_update_operation(
    *,
    changes: Sequence[PreferenceChange],
    recipient_id: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    custom_fields: Mapping[str, str] | None = None,
    consent_date: datetime | None = None,
    ip_address: str | None = None,
    terms_version: str | None = None,
    timeout: float,
) -> Operation[Literal[True]]:
    """Validate an update and build it. Raises `NudgeError("invalid")` and sends nothing.

    At least one of `recipient_id`, `email` and `phone` says whose preferences change.
    """
    operation = "preferences.update"
    identifiers = (recipient_id, email, phone)
    if all(value is None for value in identifiers):
        fail(operation)
    # A blank id is never what the caller means, so it is refused even beside an email.
    for value in identifiers:
        if value is not None:
            require_filled(value, operation)
    _require_changes(changes, operation)
    _require_custom_fields(custom_fields, operation)
    require_aware_datetime(consent_date, operation)
    require_timeout(timeout, operation)

    body: dict[str, object] = {
        "recipientId": recipient_id,
        "emailAddress": email,
        "phoneNumber": phone,
        "customFields": to_wire_tags(custom_fields or {}),
        "preferences": [_change_body(change) for change in changes],
        "consentDate": None if consent_date is None else to_utc_time(consent_date),
        "ipAddress": ip_address,
        "termsVersion": terms_version,
    }

    return Operation(
        request=NudgeRequest(
            operation=operation,
            method="POST",
            path="v1/CustomerPreference/Update",
            json={name: value for name, value in body.items() if value is not None},
            timeout=timeout,
        ),
        read=_read_accepted,
        replay_safe=True,
    )


def _require_custom_fields(value: object, operation: str) -> None:
    """None passes: the field is optional."""
    if value is None:
        return
    if not is_record(value):
        fail(operation)
    for name, field_value in value.items():
        if not is_filled(name) or not isinstance(field_value, str):
            fail(operation)


def _require_changes(value: object, operation: str) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        fail(operation)
    for change in cast(Sequence[object], value):
        if not isinstance(change, PreferenceChange):
            fail(operation)
        reason = cast(object, change.unsubscribe_reason)
        if reason is not None and (not isinstance(reason, str) or len(reason) > _MAX_REASON_LENGTH):
            fail(operation)


def _change_body(change: PreferenceChange) -> dict[str, object]:
    body: dict[str, object] = {
        "preferenceType": change.preference_type,
        "emailSubscribed": change.email,
        "smsSubscribed": change.sms,
        "unsubscribeReason": change.unsubscribe_reason,
    }
    return {name: value for name, value in body.items() if value is not None}


def _read_preferences(response: NudgeResponse) -> tuple[RecipientPreference, ...] | None:
    if not is_list(response.body):
        return None
    preferences: list[RecipientPreference] = []
    for item in response.body:
        preference_type = read_string(item, "preferenceType")
        is_subscribed = read_field(item, "isSubscribed")
        if preference_type is None or not isinstance(is_subscribed, bool):
            return None
        channel = (read_string(item, "channel") or "").lower()
        if channel not in PREFERENCE_CHANNELS:
            continue  # a row on a channel we cannot name
        preferences.append(
            RecipientPreference(
                preference_type=preference_type,
                channel=cast(PreferenceChannel, channel),
                is_subscribed=is_subscribed,
                last_modified_on=read_string(item, "lastModifiedOn"),
                modified_by=read_string(item, "modifiedBy"),
                unsubscribe_reason=read_string(item, "unsubscribeReason"),
                terms_version=read_string(item, "termsVersion"),
                ip_address=read_string(item, "ipAddress"),
                confirmation_sent_on=read_string(item, "subscribeConfEmailSentTime"),
            )
        )
    return tuple(preferences)


def _read_accepted(response: NudgeResponse) -> Literal[True] | None:
    success = read_field(read_field(response.body, "data"), "success")
    return True if success is True else None
