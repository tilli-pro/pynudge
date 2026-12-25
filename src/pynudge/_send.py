"""The send operation."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pynudge._classify import read_fan_out
from pynudge._errors import SendLeg
from pynudge._transport import NudgeRequest, NudgeResponse, Operation
from pynudge._validate import (
    fail,
    is_filled,
    require_channel,
    require_filled,
    require_idempotency_key,
    require_merge_tags,
    require_nudge_ref,
    require_timeout,
)
from pynudge._wire import CHANNEL_CODE, SendChannel, is_guid, read_field, to_wire_tags

_ALLOWED_CHANNELS: tuple[SendChannel, ...] = ("email", "sms")


@dataclass(frozen=True, slots=True)
class Recipient:
    """Who a send goes to: `email` for the email channel, `phone` for the others."""

    email: str | None = None
    phone: str | None = None


@dataclass(frozen=True, slots=True)
class SendResult:
    """A send Nudge accepted."""

    notification_log_id: str
    fan_out: tuple[SendLeg, ...] = ()  # legs on channels an account rule added
    accepted: Literal[True] = True


def send_operation(
    *,
    channel: SendChannel,
    to: Recipient,
    merge_tags: Mapping[str, str],
    external_ref: str | None = None,
    nudge_id: int | None = None,
    idempotency_key: str | None = None,
    recipient_id: str | None = None,
    timeout: float,
) -> Operation[SendResult]:
    """Validate a send and build it. Raises `NudgeError("invalid")` and sends nothing."""
    operation = "send"
    require_nudge_ref(external_ref, nudge_id, operation)
    require_channel(channel, _ALLOWED_CHANNELS, operation)
    _require_recipient(to, channel, operation)
    require_merge_tags(merge_tags, operation)
    require_idempotency_key(idempotency_key, operation)
    if recipient_id is not None:
        require_filled(recipient_id, operation)
    require_timeout(timeout, operation)

    body: dict[str, object] = (
        {"nudgeId": nudge_id} if external_ref is None else {"nudgeExternalRef": external_ref}
    )
    body["channel"] = CHANNEL_CODE[channel]
    body.update(_shared_fields(to, merge_tags, idempotency_key, recipient_id))

    def read(response: NudgeResponse) -> SendResult | None:
        log_id = read_field(response.body, "NotificationLogId")
        fan_out, complete = read_fan_out(response.body, channel)
        if not is_guid(log_id) or not complete:
            return None
        return SendResult(notification_log_id=log_id, fan_out=fan_out)

    return Operation(
        request=NudgeRequest(
            operation=operation,
            method="POST",
            path="v2/Nudge/Send",
            json=body,
            timeout=timeout,
        ),
        read=read,
        replay_safe=idempotency_key is not None,  # without a key a repeat sends again
        requested_channel=channel,
    )


def _require_recipient(to: object, channel: SendChannel, operation: str) -> None:
    """The channel's own address and no other: one filled value with no comma."""
    if not isinstance(to, Recipient):
        fail(operation)
    address, other = (to.email, to.phone) if channel == "email" else (to.phone, to.email)
    # A comma would name more than one recipient.
    if other is not None or not is_filled(address) or "," in address:
        fail(operation)


def _shared_fields(
    to: Recipient,
    merge_tags: Mapping[str, str],
    idempotency_key: str | None,
    recipient_id: str | None,
) -> dict[str, object]:
    """The body fields every send-family request has in common. The input is already checked."""
    fields: dict[str, object] = {}
    if to.email is not None:
        fields["toEmailAddress"] = to.email
    if to.phone is not None:
        fields["toPhoneNumber"] = to.phone
    fields["mergeTags"] = to_wire_tags(merge_tags)
    if idempotency_key is not None:
        fields["idempotencyKey"] = idempotency_key
    if recipient_id is not None:
        fields["recipientId"] = recipient_id
    return fields
