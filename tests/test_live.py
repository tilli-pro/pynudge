"""Reads against a real Nudge deployment. Nothing here sends a message.

Run with `uv run pytest -m live`, with `NUDGE_LIVE_API_KEY` and `NUDGE_LIVE_BASE_URL` set.
"""

import os

import pytest

from pynudge import AsyncNudgeClient, NotificationLogPage, NudgeClient

API_KEY = os.environ.get("NUDGE_LIVE_API_KEY", "")
BASE_URL = os.environ.get("NUDGE_LIVE_BASE_URL", "")

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not (API_KEY and BASE_URL),
        reason="NUDGE_LIVE_API_KEY and NUDGE_LIVE_BASE_URL are not both set",
    ),
]


def test_sync_client_reads_the_log_list() -> None:
    with NudgeClient(api_key=API_KEY, base_url=BASE_URL) as nudge:
        page = nudge.stats.list(channel="email", time_zone="UTC", top=1)
    assert isinstance(page, NotificationLogPage)


async def test_async_client_reads_the_log_list() -> None:
    async with AsyncNudgeClient(api_key=API_KEY, base_url=BASE_URL) as nudge:
        page = await nudge.stats.list(channel="email", time_zone="UTC", top=1)
    assert isinstance(page, NotificationLogPage)
