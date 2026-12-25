"""The one error type the SDK raises, and the codes it carries."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

NudgeErrorCode = Literal[
    "unauthorized",
    "not-found",
    "invalid",
    "rejected",
    "conflict",
    "rate-limited",
    "server",
    "network",
    "timeout",
]

Channel = Literal["email", "sms", "whatsapp", "push", "ivr"]


@dataclass(frozen=True, slots=True)
class SendLeg:
    """What happened on one channel of a send."""

    channel: Channel
    accepted: bool
    notification_log_id: str | None  # always set when accepted
    code: NudgeErrorCode | None = None  # None when accepted
    nudge_err_code: int | None = None


class NudgeError(Exception):
    """A failed Nudge call. Branch on `code` and `retryable`."""

    code: NudgeErrorCode
    operation: str
    status: int | None
    retryable: bool  # True only when repeating this exact call is safe and can help
    retry_after_seconds: int | None
    nudge_err_code: int | None
    notification_log_id: str | None
    fan_out: tuple[SendLeg, ...]
    server_message: str | None  # may hold addresses or file content, so never in str or repr

    def __init__(
        self,
        *,
        code: NudgeErrorCode,
        operation: str,
        status: int | None = None,
        retry_after_seconds: int | None = None,
        nudge_err_code: int | None = None,
        notification_log_id: str | None = None,
        server_message: str | None = None,
        fan_out: Sequence[SendLeg] = (),
        replay_safe: bool = True,
    ) -> None:
        suffix = "" if status is None else f" (HTTP {status})"
        super().__init__(f"nudge {operation}: {code}{suffix}")
        self.code = code
        self.operation = operation
        self.status = status
        self.retry_after_seconds = retry_after_seconds
        self.nudge_err_code = nudge_err_code
        self.notification_log_id = notification_log_id
        self.server_message = server_message
        self.fan_out = tuple(fan_out)
        # A retry would send again on any channel that already accepted.
        self.retryable = (
            code == "rate-limited" or (replay_safe and code in ("server", "network", "timeout"))
        ) and not any(leg.accepted for leg in self.fan_out)

    def __reduce__(self):
        # The default calls __init__ with `args`, which cannot fill keyword-only parameters.
        return (_restore, (type(self), str(self)), self.__dict__)


def _restore(cls: type[NudgeError], message: str) -> NudgeError:
    """Rebuild a pickled or copied error without running __init__; state is applied after."""
    return cls.__new__(cls, message)
