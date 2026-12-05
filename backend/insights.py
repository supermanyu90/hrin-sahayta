"""Anonymised case events in BigQuery, for the Looker Studio insights dashboard.

What is written: the event, the language, the lender's business name, which
rules fired, the money figures, and the hand-off urgency. What is never
written: names, phone numbers, transcripts, addresses or the case id itself
(only a salted hash, so events from one case can be grouped without being
traced back). Writes are fire-and-forget: a BigQuery outage never touches the
borrower's conversation.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from backend.cases import Case
from backend.config import get_settings

log = logging.getLogger(__name__)
TABLE = "case_events"
_tasks: set[asyncio.Task] = set()


def event_row(case: Case, event: str) -> dict[str, Any]:
    report = case.compliance_report
    debt = case.debt_analysis
    loan = case.parsed_document.loan_facts if case.parsed_document else None
    salt = (get_settings().google_cloud_project or "local").encode()
    return {
        "event_time": datetime.now(UTC).isoformat(),
        "event": event,
        "case_hash": hashlib.sha256(salt + case.case_id.encode()).hexdigest()[:16],
        "language": case.language.value,
        "lender": loan.lender_name if loan else None,
        "violation_rules": ",".join(v.rule_id for v in report.violations) if report else "",
        "flag_rules": ",".join(f.flag_id for f in report.flags) if report else "",
        "violations": len(report.violations) if report else 0,
        "flags": len(report.flags) if report else 0,
        "quoted_rate": debt.quoted_rate if debt else None,
        "all_in_apr": round(debt.all_in_apr, 2) if debt else None,
        "hidden_cost_gap": round(debt.hidden_cost_gap, 2) if debt else None,
        "handoff_urgency": case.handoff.urgency if case.handoff else None,
        "status": case.status.value,
    }


async def _write(row: dict[str, Any]) -> None:
    from backend.gcp import bq_insert

    try:
        await bq_insert(TABLE, [row])
    except Exception as exc:  # noqa: BLE001
        log.warning("Insight not recorded (%s)", exc)


def record(case: Case | None, event: str) -> None:
    """Queue one anonymised event. No-op without BigQuery configured."""
    if case is None or not get_settings().use_bigquery:
        return
    try:
        task = asyncio.get_running_loop().create_task(_write(event_row(case, event)))
    except RuntimeError:
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
