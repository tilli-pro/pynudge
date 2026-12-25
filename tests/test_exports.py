"""The names `pynudge` publishes."""

from pathlib import Path

import pynudge

EXPECTED = [
    "AsyncHttpTransport",
    "AsyncNudgeClient",
    "AsyncTransport",
    "Channel",
    "DEFAULT_BASE_URL",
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


def test_all_is_exactly_the_public_names() -> None:
    assert sorted(pynudge.__all__) == EXPECTED


def test_every_name_in_all_is_importable() -> None:
    namespace: dict[str, object] = {}
    exec("from pynudge import *", namespace)
    for name in EXPECTED:
        assert namespace[name] is getattr(pynudge, name), name


def test_package_is_typed() -> None:
    assert (Path(pynudge.__file__).parent / "py.typed").exists()
