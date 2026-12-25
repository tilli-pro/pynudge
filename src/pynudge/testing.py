"""A fake transport, for testing code that uses this SDK without a network.

The fake answers in Nudge's own shapes, so the client reads and classifies its responses as it
would the server's. It is stricter than Nudge, and it uses no timer and no randomness.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeGuard

from pynudge._errors import Channel
from pynudge._send import Recipient
from pynudge._transport import NudgeRequest, NudgeResponse
from pynudge._validate import is_positive_id
from pynudge._wire import SendChannel, channel_from_code, from_wire_tags, read_field

__all__ = ["AsyncFakeTransport", "FakeTemplate", "FakeTransport", "Intercept", "SentMessage"]

# A response answers the request in the fake's place; None leaves it to the fake.
Intercept = Callable[[NudgeRequest], NudgeResponse | None]

_UNKNOWN_REF = "Nudge not found for the given nudgeExternalRef and channel."
_UNKNOWN_ID = "Nudge not found"
_UNKNOWN_ID_ERR_CODE = 112
_UNREADABLE = "fake transport: unreadable send body"
_LOG_ID_PREFIX = "00000000-0000-4000-8000-"
_REPLAYING_CHANNELS: tuple[SendChannel, ...] = ("email", "sms")  # Nudge replays no other by key


@dataclass(frozen=True, slots=True)
class FakeTemplate:
    """A Nudge the fake knows: what it is found by, and the merge tags a send must give."""

    external_ref: str
    channel: Channel
    merge_tags: Sequence[str]
    nudge_id: int | None = None


@dataclass(frozen=True, slots=True)
class SentMessage:
    """A send the fake accepted, read back from the body on the wire."""

    channel: SendChannel
    to: Recipient
    merge_tags: Mapping[str, str]
    external_ref: str | None
    nudge_id: int | None
    idempotency_key: str | None
    recipient_id: str | None


class FakeTransport:
    """A `Transport` that accepts the sends matching its templates.

    Every other operation is refused until `intercept` answers it. `sent` holds the accepted
    sends and `requests` every request, both in order.
    """

    def __init__(
        self, *, templates: Sequence[FakeTemplate], intercept: Intercept | None = None
    ) -> None:
        self._templates = tuple(templates)
        _check_templates(self._templates)
        self._intercept = intercept
        self._log_ids_by_key: dict[str, str] = {}
        self.sent: list[SentMessage] = []
        self.requests: list[NudgeRequest] = []

    def request(self, request: NudgeRequest) -> NudgeResponse:
        return self._answer(request)

    def _answer(self, request: NudgeRequest) -> NudgeResponse:
        self.requests.append(request)
        if self._intercept is not None:
            scripted = self._intercept(request)
            if scripted is not None:
                return scripted
        if request.operation != "send":
            return _refused(f"fake transport: no response scripted for {request.operation}")
        return self._answer_send(request.json)

    def _answer_send(self, body: object) -> NudgeResponse:
        message = _read_send_body(body)
        if message is None:
            return _refused(_UNREADABLE)
        template = self._find_template(message)
        if template is None:
            if message.external_ref is None:
                return _refused(_UNKNOWN_ID, err_code=_UNKNOWN_ID_ERR_CODE)
            return _refused(_UNKNOWN_REF)
        missing = [tag for tag in template.merge_tags if tag not in message.merge_tags]
        unexpected = [tag for tag in message.merge_tags if tag not in template.merge_tags]
        if missing or unexpected:
            return _refused(
                "fake transport: merge tags differ from "
                f"{template.external_ref}/{template.channel}: "
                f"missing {_describe(missing)}; unexpected {_describe(unexpected)}"
            )
        key = message.idempotency_key if message.channel in _REPLAYING_CHANNELS else None
        if key is not None and key in self._log_ids_by_key:
            return _accepted(self._log_ids_by_key[key])
        self.sent.append(message)
        log_id = f"{_LOG_ID_PREFIX}{len(self.sent):012d}"
        if key is not None:
            self._log_ids_by_key[key] = log_id
        return _accepted(log_id)

    def _find_template(self, message: SentMessage) -> FakeTemplate | None:
        for template in self._templates:
            if template.channel != message.channel:
                continue
            # A message has exactly one of the two references.
            if message.external_ref is None:
                if template.nudge_id == message.nudge_id:
                    return template
            elif template.external_ref == message.external_ref:
                return template
        return None


class AsyncFakeTransport(FakeTransport):
    """`FakeTransport` for the async client. `intercept` is still a plain function."""

    # An `AsyncTransport`, so not a `Transport`, although it shares everything else with one.
    async def request(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, request: NudgeRequest
    ) -> NudgeResponse:
        return self._answer(request)


def _check_templates(templates: tuple[FakeTemplate, ...]) -> None:
    """Raises `ValueError` for a bad `nudge_id`, or when a send could not name one template."""
    refs: set[tuple[str, Channel]] = set()
    ids: set[tuple[int, Channel]] = set()
    for template in templates:
        name = f"{template.external_ref}/{template.channel}"
        if (template.external_ref, template.channel) in refs:
            raise ValueError(f"fake transport: duplicate template {name}")
        refs.add((template.external_ref, template.channel))
        if template.nudge_id is not None:
            if not is_positive_id(template.nudge_id):
                raise ValueError(f"fake transport: template {name} has an unusable nudge_id")
            if (template.nudge_id, template.channel) in ids:
                raise ValueError(
                    "fake transport: duplicate template "
                    f"nudge {template.nudge_id}/{template.channel}"
                )
            ids.add((template.nudge_id, template.channel))
        seen: set[str] = set()
        for tag in template.merge_tags:
            if tag in seen:
                raise ValueError(f"fake transport: template {name} lists {tag} twice")
            seen.add(tag)


def _read_send_body(body: object) -> SentMessage | None:
    """None for a body the SDK would not build."""
    external_ref = read_field(body, "nudgeExternalRef")
    nudge_id = read_field(body, "nudgeId")
    channel = channel_from_code(read_field(body, "channel"))
    merge_tags = from_wire_tags(read_field(body, "mergeTags"))
    idempotency_key = read_field(body, "idempotencyKey")
    recipient_id = read_field(body, "recipientId")
    if (
        channel is None
        or channel == "push"  # not a send channel
        or (external_ref is None) == (nudge_id is None)
        or not _is_optional_string(external_ref)
        or not (nudge_id is None or type(nudge_id) is int)
        or merge_tags is None
        or not _is_optional_string(idempotency_key)
        or not _is_optional_string(recipient_id)
    ):
        return None
    address = read_field(body, "toEmailAddress" if channel == "email" else "toPhoneNumber")
    if not isinstance(address, str):
        return None
    return SentMessage(
        channel=channel,
        to=Recipient(email=address) if channel == "email" else Recipient(phone=address),
        merge_tags=merge_tags,
        external_ref=external_ref,
        nudge_id=nudge_id,
        idempotency_key=idempotency_key,
        recipient_id=recipient_id,
    )


def _is_optional_string(value: object) -> TypeGuard[str | None]:
    return value is None or isinstance(value, str)


def _describe(tags: list[str]) -> str:
    return ", ".join(tags) if tags else "none"


def _accepted(log_id: str) -> NudgeResponse:
    return NudgeResponse(200, {}, {"HasErrors": False, "Code": 200, "NotificationLogId": log_id})


def _refused(error: str, *, err_code: int | None = None) -> NudgeResponse:
    body: dict[str, object] = {"HasErrors": True, "Code": 400}
    if err_code is not None:
        body["ErrCode"] = err_code
    body["Error"] = error
    return NudgeResponse(400, {}, body)
