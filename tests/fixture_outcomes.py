"""What each fixture in `tests/fixtures/` must come to."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from pynudge._errors import NudgeErrorCode


@dataclass(frozen=True, slots=True)
class Fails:
    code: NudgeErrorCode
    status: int
    nudge_err_code: int | None = None
    notification_log_id: str | None = None


OK: Final = "ok"

Outcome = Literal["ok"] | Fails


def placeholder_id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


FIXTURE_OUTCOMES: Mapping[str, Outcome] = {
    "preferences.get.found": OK,
    "preferences.get.other-channels": OK,
    "preferences.history.found": OK,
    "preferences.update.accepted": OK,
    "preferences.update.refused": Fails("invalid", 400, 1006),
    "send.accepted": OK,
    "send.all-unsubscribed": Fails("rejected", 200, 138, placeholder_id(1)),
    "send.do-not-call": Fails("rejected", 200, 148, placeholder_id(1)),
    "send.duplicate-tag": Fails("invalid", 400),
    "send.exception-filter": Fails("server", 200),
    "send.fanout-accepted": OK,
    "send.fanout-rejected": Fails("rejected", 200, 138, placeholder_id(1)),
    "send.inactive-nudge": Fails("not-found", 400),
    "send.ip-not-allowed": Fails("unauthorized", 400, 102),
    "send.link-tag-refused": Fails("invalid", 400),
    "send.logid-empty": Fails("rejected", 200),
    "send.logid-error-text": Fails("invalid", 200),
    "send.logid-missing": Fails("server", 200),
    "send.missing-merge-tag": Fails("invalid", 400),
    "send.no-consent": Fails("rejected", 200, 147, placeholder_id(1)),
    "send.not-enough-balance": Fails("invalid", 500),
    "send.nudge-id-accepted": OK,
    "send.problem-details": Fails("invalid", 400),
    "send.rate-limited-account": Fails("rate-limited", 429),
    "send.rate-limited-recipient": Fails("rate-limited", 429),
    "send.reassigned-number": Fails("rejected", 200, 149, placeholder_id(1)),
    "send.recipient-failed": Fails("rejected", 200, None, placeholder_id(2)),
    "send.replay": OK,
    "send.server-error": Fails("server", 500),
    "send.sms-accepted": OK,
    "send.sms-number-refused": Fails("invalid", 400),
    "send.suppressed": Fails("rejected", 200, 146, placeholder_id(1)),
    "send.unauthorized-key": Fails("unauthorized", 401, 101),
    "send.unknown-ref": Fails("not-found", 400),
    "stats.details.exception": Fails("server", 400),
    "stats.details.merge-tags": OK,
    "stats.details.null-merge-tags": OK,
    "stats.details.unknown-id": Fails("not-found", 400, 137),
    "stats.list.window": OK,
}
