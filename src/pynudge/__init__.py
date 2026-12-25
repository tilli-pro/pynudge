"""Python client for the Nudge API.

The fake transport for tests is in `pynudge.testing`.
"""

from pynudge._client import AsyncNudgeClient, NudgeClient
from pynudge._errors import Channel, NudgeError, NudgeErrorCode, SendLeg
from pynudge._http import DEFAULT_BASE_URL, AsyncHttpTransport, HttpTransport
from pynudge._preferences import PreferenceChange, RecipientPreference
from pynudge._send import Recipient, SendResult
from pynudge._stats import (
    DetailMergeTag,
    NotificationDetails,
    NotificationLogEntry,
    NotificationLogPage,
)
from pynudge._transport import (
    AsyncTransport,
    NudgeFormPart,
    NudgeRequest,
    NudgeResponse,
    Transport,
)
from pynudge._wire import PreferenceChannel, SendChannel

__all__ = [
    "DEFAULT_BASE_URL",
    "AsyncHttpTransport",
    "AsyncNudgeClient",
    "AsyncTransport",
    "Channel",
    "DetailMergeTag",
    "HttpTransport",
    "NotificationDetails",
    "NotificationLogEntry",
    "NotificationLogPage",
    "NudgeClient",
    "NudgeError",
    "NudgeErrorCode",
    "NudgeFormPart",
    "NudgeRequest",
    "NudgeResponse",
    "PreferenceChange",
    "PreferenceChannel",
    "Recipient",
    "RecipientPreference",
    "SendChannel",
    "SendLeg",
    "SendResult",
    "Transport",
]
