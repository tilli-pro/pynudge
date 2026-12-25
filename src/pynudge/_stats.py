"""The stats operations: the notification log list and one log's details."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from pynudge._errors import Channel
from pynudge._transport import NudgeRequest, NudgeResponse, Operation
from pynudge._validate import (
    fail,
    require_channel,
    require_filled,
    require_int_in_range,
    require_naive_datetime,
    require_non_negative,
    require_timeout,
)
from pynudge._wire import (
    CHANNEL_CODE,
    CHANNEL_QUERY_NAME,
    SendChannel,
    digits_only,
    is_list,
    is_record,
    read_field,
    read_number,
    read_string,
    to_wall_time,
)

_ALLOWED_CHANNELS: tuple[SendChannel, ...] = ("email", "sms")
_MAX_TOP = 100


@dataclass(frozen=True, slots=True)
class NotificationLogEntry:
    """One log of a list. The two times are wall time in the query's `time_zone`."""

    notification_log_id: str
    recipient_id: str | None
    email: str | None
    phone: str | None
    scheduled_on: str
    sent_on: str | None
    status: int
    status_text: str
    failure_description: str | None
    nudge_name: str | None
    clicks_count: int


@dataclass(frozen=True, slots=True)
class NotificationLogPage:
    entries: tuple[NotificationLogEntry, ...]


@dataclass(frozen=True, slots=True)
class DetailMergeTag:
    name: str
    value: str
    is_service_tag: bool


@dataclass(frozen=True, slots=True)
class NotificationDetails:
    notification_log_id: str
    recipient_id: str | None
    email: str | None
    phone: str | None
    status: str
    custom_fields: Mapping[str, object]
    payment_url: str | None
    merge_tags: tuple[DetailMergeTag, ...]  # empty for archived logs, where Nudge sends null


def stats_list_operation(
    *,
    channel: Channel,
    time_zone: str,
    notification_log_id: str | None = None,
    recipient_id: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    status: int | None = None,
    from_: datetime | None = None,
    to: datetime | None = None,
    skip: int | None = None,
    top: int | None = None,
    timeout: float,
) -> Operation[NotificationLogPage]:
    """Validate a log query and build it. Raises `NudgeError("invalid")` and sends nothing.

    `time_zone` is an IANA id: Nudge reads `from_` and `to` and writes the times in it. It returns
    logs scheduled in [`from_`, `to` + 24 h), by default from 7 days ago until 24 h from now.
    """
    operation = "stats.list"
    require_channel(channel, _ALLOWED_CHANNELS, operation)
    require_filled(time_zone, operation)
    # A blank one, from an unset variable, would list every recipient's logs.
    for value in (notification_log_id, recipient_id, email):
        if value is not None:
            require_filled(value, operation)
    require_int_in_range(top, 1, _MAX_TOP, operation)
    require_non_negative(skip, operation)
    require_non_negative(status, operation)
    require_naive_datetime(from_, operation)
    require_naive_datetime(to, operation)
    if phone is not None:
        _require_digit(phone, operation)
    require_timeout(timeout, operation)

    optional: dict[str, object] = {
        "notificationLogId": notification_log_id,
        "recipientId": recipient_id,
        "email": email,
        "mobileNumber": None if phone is None else digits_only(phone),
        "status": status,
        "fromTime": None if from_ is None else to_wall_time(from_),
        "toTime": None if to is None else to_wall_time(to),
        "skip": skip,
        "top": top,
    }
    body: dict[str, object] = {"channel": CHANNEL_CODE[channel], "ianaTimeZoneId": time_zone}
    body.update((name, value) for name, value in optional.items() if value is not None)

    return Operation(
        request=NudgeRequest(
            operation=operation,
            method="POST",
            path="v1/NotificationStats",
            json=body,
            timeout=timeout,
        ),
        read=_read_page,
        replay_safe=True,
    )


def stats_details_operation(
    *,
    channel: SendChannel,
    notification_log_id: str,
    timeout: float,
) -> Operation[NotificationDetails]:
    """Validate a details lookup and build it. Raises `NudgeError("invalid")` and sends nothing."""
    operation = "stats.details"
    require_channel(channel, _ALLOWED_CHANNELS, operation)
    require_filled(notification_log_id, operation)
    require_timeout(timeout, operation)

    return Operation(
        request=NudgeRequest(
            operation=operation,
            method="GET",
            path="v1/NotificationStats/GetNotificationDetails",
            query={
                "channel": CHANNEL_QUERY_NAME[channel],
                "notificationLogId": notification_log_id,
            },
            timeout=timeout,
        ),
        read=_read_details,
        replay_safe=True,
    )


def _require_digit(phone: object, operation: str) -> None:
    """Only the digits are sent, so there has to be one."""
    if not isinstance(phone, str) or not digits_only(phone):
        fail(operation)


def _read_page(response: NudgeResponse) -> NotificationLogPage | None:
    page_data = read_field(read_field(response.body, "data"), "pageData")
    if not is_list(page_data):
        return None
    entries: list[NotificationLogEntry] = []
    for item in page_data:
        entry = _read_entry(item)
        if entry is None:
            return None
        entries.append(entry)
    return NotificationLogPage(entries=tuple(entries))


def _read_entry(item: object) -> NotificationLogEntry | None:
    log_id = read_string(item, "guid")
    scheduled_on = read_string(item, "scheduledOn")
    status_text = read_string(item, "statusText")
    status = _read_int(item, "status")
    clicks_count = _read_int(item, "clicksCount")
    if (
        log_id is None
        or scheduled_on is None
        or status_text is None
        or status is None
        or clicks_count is None
    ):
        return None
    return NotificationLogEntry(
        notification_log_id=log_id,
        recipient_id=read_string(item, "recipientId"),
        email=read_string(item, "toEmail"),
        phone=read_string(item, "mobileNumber"),
        scheduled_on=scheduled_on,
        sent_on=read_string(item, "sentOn"),
        status=status,
        status_text=status_text,
        failure_description=read_string(item, "failureDescription"),
        nudge_name=read_string(item, "nudgeName"),
        clicks_count=clicks_count,
    )


def _read_int(body: object, name: str) -> int | None:
    value = read_number(body, name)
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    return value


def _read_details(response: NudgeResponse) -> NotificationDetails | None:
    data = read_field(response.body, "data")
    log_id = read_string(data, "id")
    status = read_string(data, "status")
    merge_tags = _read_merge_tags(read_field(data, "mergeTags"))
    if log_id is None or status is None or merge_tags is None:
        return None
    custom_fields = read_field(data, "customFields")
    return NotificationDetails(
        notification_log_id=log_id,
        recipient_id=read_string(data, "recipientId"),
        email=read_string(data, "email"),
        phone=read_string(data, "phoneNumber"),
        status=status,
        custom_fields=custom_fields if is_record(custom_fields) else {},
        payment_url=read_string(data, "paymentUrl"),
        merge_tags=merge_tags,
    )


def _read_merge_tags(value: object) -> tuple[DetailMergeTag, ...] | None:
    if value is None:
        return ()
    if not is_list(value):
        return None
    tags: list[DetailMergeTag] = []
    for item in value:
        name = read_string(item, "name")
        if name is None:
            return None
        tags.append(
            DetailMergeTag(
                name=name,
                value=read_string(item, "value") or "",
                is_service_tag=read_field(item, "isServiceTag") is True,
            )
        )
    return tuple(tags)
