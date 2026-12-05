"""The 30-day follow-up: when a lender has not answered, draft the RBI Ombudsman complaint.

Under the Reserve Bank - Integrated Ombudsman Scheme, 2021, a borrower may go to
the Ombudsman if the lender rejects the complaint, replies unsatisfactorily, or
does not reply within thirty days (corpus chunk ``rbios-when-eligible``). The
complaint is filed by the borrower, free, at cms.rbi.org.in (``rbios-how-to-file``).

Everything here is deterministic: eligibility is a date comparison and the
draft is assembled from the case's own findings, each with its source. Nothing
is filed; the counsellor helps the borrower file it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from backend.cases import Case, CaseStatus

WAIT_DAYS = 30
CMS_PORTAL = "https://cms.rbi.org.in"
SOURCES = [
    "Reserve Bank – Integrated Ombudsman Scheme, 2021: complain to the lender first; escalate if "
    "rejected, unsatisfactory, or no reply within 30 days",
    "Reserve Bank – Integrated Ombudsman Scheme, 2021: file online at cms.rbi.org.in, free, no "
    "lawyer needed",
]


def eligibility(case: Case, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    if case.status is not CaseStatus.SENT or case.sent_at is None:
        return {"eligible": False, "why": "The complaint has not been sent to the lender yet."}
    if case.lender_reply is not None and case.lender_reply.satisfactory:
        return {"eligible": False, "why": "The lender's reply was recorded as satisfactory."}
    if case.lender_reply is not None and not case.lender_reply.satisfactory:
        return {"eligible": True, "why": "The lender replied, and the reply was unsatisfactory."}
    due = case.sent_at + timedelta(days=WAIT_DAYS)
    if now < due:
        return {
            "eligible": False,
            "why": f"No reply yet, but the 30 days run until {due.date().isoformat()}.",
            "eligible_from": due.date().isoformat(),
        }
    return {
        "eligible": True,
        "why": f"No reply recorded within {WAIT_DAYS} days of sending on {case.sent_at.date()}.",
    }


def due_followups(cases: list[Case], now: datetime | None = None) -> list[dict[str, Any]]:
    out = []
    for c in cases:
        e = eligibility(c, now)
        if e["eligible"] or "eligible_from" in e:
            out.append({"ref": c.ref, "sent_on": c.sent_at.date().isoformat(), **e})
    out.sort(key=lambda x: (not x["eligible"], x["sent_on"]))
    return out


def draft(case: Case, now: datetime | None = None) -> dict[str, Any]:
    e = eligibility(case, now)
    if not e["eligible"]:
        return {"drafted": False, **e}
    loan = case.parsed_document.loan_facts if case.parsed_document else None
    lender = loan.lender_name if loan and loan.lender_name else "[NAME OF THE LENDER]"
    report = case.compliance_report
    points = []
    for v in (report.violations if report else [])[:6]:
        src = "; ".join(c.source for c in v.citations[:2]) if v.citations else ""
        points.append(f"- {v.title}. {v.offending_fact}" + (f" (Source: {src})" if src else ""))
    reply = (
        f"The lender replied on {case.lender_reply.at.date()}, and the reply does not resolve "
        f"the matter: {case.lender_reply.summary}"
        if case.lender_reply
        else f"The lender has not replied within {WAIT_DAYS} days."
    )
    sent = case.sent_at.date().isoformat() if case.sent_at else "[DATE]"
    text = "\n".join(
        [
            "Complaint under the Reserve Bank - Integrated Ombudsman Scheme, 2021",
            "",
            f"Regulated entity: {lender}",
            f"Complaint first made to the lender on: {sent} (reference {case.ref})",
            reply,
            "",
            "What happened:",
            *(points or ["- [DESCRIBE WHAT HAPPENED, WITH DATES]"]),
            "",
            "Relief sought: that the lender corrects the charges and the recovery conduct "
            "described above, as set out in the complaint already sent to it.",
            "",
            "Attached: the complaint sent to the lender, and any reply received.",
            "",
            "Complainant: [BORROWER'S FULL NAME], [ADDRESS], [MOBILE NUMBER]",
        ]
    )
    return {
        "drafted": True,
        "why": e["why"],
        "file_at": CMS_PORTAL,
        "filed_by": "the borrower (free; the counsellor can help them file)",
        "draft_text": text,
        "sources": SOURCES,
        "note": "This is a draft for the borrower to file. Nothing has been filed.",
    }
