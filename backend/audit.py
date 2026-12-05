"""Approval audit trail in BigQuery (table `approval_audit`).

Unlike `case_events`, which is anonymised for analytics, this table answers
"who approved what, when, and how sure are we it was them": the approver's
identity (a verified Google account email when approval came through Case
Assist in Gemini Enterprise, or a typed name from the passcode console), the
case reference, a hash of the exact letter text that went out, and the channel.
It holds staff identities, never borrower details. Writes are fire-and-forget,
and every approval is also logged as a structured line in Cloud Logging, so the
trail exists even if BigQuery is unavailable.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from backend.cases import Case
from backend.config import get_settings

log = logging.getLogger(__name__)
TABLE = "approval_audit"
_tasks: set[asyncio.Task] = set()


def approval_row(
    case: Case,
    *,
    approver: str,
    verified: bool,
    channel: str,
    letter_hash: str,
    sent: bool,
    action: str = "letter_approved",
) -> dict[str, Any]:
    return {
        "event_time": datetime.now(UTC).isoformat(),
        "action": action,
        "case_ref": case.ref,
        "approver": approver,
        "approver_verified": verified,
        "channel": channel,
        "letter_hash": letter_hash,
        "sent": sent,
    }


async def _write(row: dict[str, Any]) -> None:
    from backend.gcp import bq_insert

    try:
        await bq_insert(TABLE, [row])
    except Exception as exc:  # noqa: BLE001
        log.warning("Approval audit row not written to BigQuery (%s)", exc)


def record(row: dict[str, Any]) -> None:
    # Always a structured log line (Cloud Logging keeps it even without BigQuery).
    print(json.dumps({"severity": "NOTICE", "message": "approval audit", **row}), flush=True)
    if not get_settings().use_bigquery:
        return
    try:
        task = asyncio.get_running_loop().create_task(_write(row))
    except RuntimeError:
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def record_approval(case: Case, **kw: Any) -> None:
    record(approval_row(case, **kw))
