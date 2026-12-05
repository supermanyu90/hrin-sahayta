"""The functions the Gemini Live agent may call.

Each tool is a thin, typed wrapper over deterministic code or a Google API, and
returns a small JSON object the model reads aloud from. Three rules hold:

1. Legal claims come only from tool results. Every finding carries its
   `source` (e.g. "RBI Fair Practices Code"), and the system instruction tells
   the agent to name it and to say nothing the tools did not return.
2. Nothing leaves the building without two yeses. `raise_grievance` needs the
   borrower's explicit spoken confirmation, and it only *drafts*: the letter is
   sent by a person, from the counsellor console.
3. Every tool reports what it actually did. `performed: false` means a
   Workspace action was recorded but not carried out, and the agent must not
   claim otherwise.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from backend import insights
from backend.analysis.rag import answer_question
from backend.cases import Callback, Case, CaseStatus, CaseStore, Handoff
from backend.config import get_settings
from backend.explainer.script import build_script, disclaimer_for
from backend.finance import analyse_debt
from backend.gates import REFUSAL_INSTRUCTIONS, Gate
from backend.grievance.drafter import draft_grievance
from backend.schemas import Language, RateType
from backend.workspace import Workspace, WorkspaceError

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
CRISIS_LINES = (
    "Tele-MANAS, India's free 24x7 mental health helpline: 14416 (or 1-800-891-4416). "
    "In immediate danger, call 112."
)


def _money(x: float | None) -> str | None:
    return None if x is None else f"₹{x:,.0f}"


def _sources(citations) -> list[str]:
    seen: list[str] = []
    for c in citations:
        label = c.source if c.citation in ("", None) else f"{c.source} — {c.citation}"
        if label not in seen:
            seen.append(label)
    return seen


def debt_summary(debt) -> dict[str, Any] | None:
    if debt is None:
        return None
    return {
        "quoted_rate_percent": round(debt.quoted_rate, 2),
        "rate_type": debt.rate_type.value,
        "emi": _money(debt.emi),
        "true_rate_percent_before_fees": round(debt.effective_apr, 2),
        "true_rate_percent_all_in": round(debt.all_in_apr, 2),
        "extra_paid_vs_honest_loan": _money(debt.hidden_cost_gap),
        "fees_total": _money(debt.processing_fee + debt.other_fees_total),
    }


def report_summary(report) -> dict[str, Any] | None:
    if report is None:
        return None
    return {
        "violations": [
            {
                "title": v.title,
                "what_happened": v.offending_fact,
                "why_it_matters": v.explanation,
                "sources": _sources(v.citations),
            }
            for v in report.violations
        ],
        "things_to_check": [
            {
                "title": f.title,
                "detail": f.detail,
                "what_to_do": f.action,
                "sources": _sources(f.citations),
            }
            for f in report.flags
        ],
        "not_asserted": report.unconfirmed,
    }


def next_callback_slot(now: datetime, part: str | None) -> datetime:
    """Next weekday slot in IST: 11:00 (morning), 15:00 (afternoon) or 17:00 (evening).

    A slot less than two hours away is skipped so a paralegal can prepare.
    """
    hour = {"afternoon": 15, "evening": 17}.get((part or "").lower(), 11)
    local = now.astimezone(IST)
    candidate = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    while candidate < local + timedelta(hours=2) or candidate.weekday() >= 5:
        candidate += timedelta(days=1)
        candidate = candidate.replace(hour=hour)
    return candidate


@dataclass
class ToolContext:
    case_id: str
    store: CaseStore
    workspace: Workspace
    public_base_url: str = ""
    #: Called after every tool with (tool name, result, case) so the UI updates.
    on_event: Callable[[str, dict[str, Any], Case | None], Awaitable[None]] | None = None
    calls: list[str] = field(default_factory=list)
    #: Code-enforced confirmation gates for actions taken on the borrower's behalf.
    gate: Gate = field(default_factory=Gate)


async def _case(ctx: ToolContext) -> Case:
    case = await ctx.store.get(ctx.case_id)
    if case is None:
        raise LookupError("This conversation's case has expired. Ask the borrower to start again.")
    return case


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


async def get_document_findings(ctx: ToolContext) -> dict[str, Any]:
    case = await _case(ctx)
    if case.parsed_document is None:
        return {
            "status": "no_document_yet",
            "instruction": (
                "Ask the borrower to tap the camera button and photograph the loan paper "
                "or the notice. Do not guess what it says."
            ),
        }
    script, points = (None, [])
    if case.compliance_report is not None:
        script, points = build_script(case.compliance_report, case.language, case.debt_analysis)
    loan = case.parsed_document.loan_facts
    notice = case.parsed_document.notice_facts
    return {
        "status": "ok",
        "lender": loan.lender_name if loan else None,
        "documents_read": [k for k, v in (("loan paper", loan), ("recovery notice", notice)) if v],
        "money": debt_summary(case.debt_analysis),
        "findings": report_summary(case.compliance_report),
        "approved_sentences_in_borrower_language": points,
        "disclaimer": disclaimer_for(case.language),
    }


async def calculate_true_cost(
    ctx: ToolContext,
    principal: float,
    quoted_rate_percent: float,
    tenure_months: int,
    rate_type: str = "unknown",
    processing_fee: float = 0.0,
    other_fees: float = 0.0,
) -> dict[str, Any]:
    try:
        rtype = RateType(rate_type)
    except ValueError:
        rtype = RateType.UNKNOWN
    debt = analyse_debt(
        principal=float(principal),
        quoted_rate=float(quoted_rate_percent),
        tenure_months=int(tenure_months),
        rate_type=rtype,
        processing_fee=float(processing_fee or 0),
        other_fees_total=float(other_fees or 0),
    )
    case = await _case(ctx)
    if case.debt_analysis is None:
        # Spoken numbers fill the gap only when no document has; a photo wins.
        def mutate(c: Case) -> None:
            c.debt_analysis = debt
            c.log(
                "true_cost_from_speech",
                f"{principal} at {quoted_rate_percent}% for {tenure_months}m",
            )

        await ctx.store.update(ctx.case_id, mutate)
    out = debt_summary(debt) or {}
    out["note"] = (
        "Computed from the numbers the borrower said, not from a document. "
        "Say so, and ask for a photo of the loan paper to confirm."
    )
    if rtype is RateType.UNKNOWN:
        out["note"] += " The rate type was unknown, so it was treated as a flat rate."
    return out


async def search_rights(ctx: ToolContext, question: str) -> dict[str, Any]:
    answer = await answer_question(question, llm=None, language=Language.ENGLISH)
    if not answer.grounded:
        return {
            "grounded": False,
            "instruction": (
                "The legal corpus does not cover this. Say you could not confirm it and "
                "offer a callback with a paralegal. Do not answer from general knowledge."
            ),
        }
    return {
        "grounded": True,
        "answer_english": answer.answer,
        "sources": _sources(answer.citations),
        "instruction": "Explain this in the borrower's language and name the source.",
    }


def normalise_lender(name: str) -> str:
    """Kept for callers of the old name; see backend.registers.normalise."""
    from backend.registers import normalise

    return normalise(name)


async def verify_lender(ctx: ToolContext, lender_name: str) -> dict[str, Any]:
    settings = get_settings()
    if not lender_name.strip():
        return {"error": "No lender name given."}
    if not settings.use_bigquery:
        return {
            "status": "unavailable",
            "instruction": "The register is not connected. Ask the borrower to check the lender on rbi.org.in.",
        }
    from backend.registers import get_registers, match

    try:
        entries = await get_registers().ensure(settings)
    except Exception as exc:  # noqa: BLE001 - a lookup failure must not end the call
        log.warning("Lender register unavailable (%s)", exc.__class__.__name__)
        return {
            "status": "unavailable",
            "instruction": "Say you could not check the RBI list just now; they can check rbi.org.in.",
        }
    found = match(entries, lender_name)
    as_of = next((e.as_of for e in entries if e.kind == "nbfc" and e.as_of), None)
    source = (
        "RBI's published lists: NBFCs registered with RBI"
        + (f" (as on {as_of})" if as_of else "")
        + ", NBFCs whose registration RBI cancelled, and scheduled commercial banks"
    )
    best = found[0] if found else None
    status = (
        "not_found"
        if best is None
        else {"bank": "licensed_bank"}.get(best.kind)
        or ("registration_cancelled" if best.status == "cancelled" else "registered_nbfc")
    )

    def mutate(c: Case) -> None:
        c.log("verify_lender", f"{lender_name}: {status}")

    await ctx.store.update(ctx.case_id, mutate)
    out: dict[str, Any] = {
        "status": status,
        "matches": [e.view() for e in found],
        "source": source,
    }
    if status == "licensed_bank":
        out["instruction"] = (
            f"Say {best.name} is a bank licensed and regulated by RBI ({best.category or 'scheduled commercial bank'}). "
            "Do NOT suggest it is fake. RBI's fair practices and recovery-agent rules apply to banks too: "
            "complain first to the bank's grievance officer, then the RBI Ombudsman after 30 days."
        )
    elif status == "registered_nbfc":
        out["instruction"] = (
            f"Say {best.name} appears in RBI's list of registered NBFCs. Being registered does not allow "
            "harassment: RBI's recovery rules apply. If more than one match, read the closest and ask which one."
        )
    elif status == "registration_cancelled":
        out["instruction"] = (
            f"Say RBI's list shows {best.name}'s registration as CANCELLED. That is a serious warning sign "
            "worth putting in the complaint and showing a paralegal. Do not tell them to stop paying; "
            "offer a paralegal callback."
        )
    else:
        out["instruction"] = (
            "Say you could not find this exact name in RBI's lists. That is not proof of anything: apps and "
            "brands often lend through a partner NBFC or bank with a different company name. Ask for the "
            "lender's name exactly as printed on the loan paper or Key Fact Statement, and try again."
        )
    return out


def _not_confirmed(reason: str) -> dict[str, Any]:
    return {"status": "not_done", "reason": reason, "instruction": REFUSAL_INSTRUCTIONS[reason]}


async def raise_grievance(
    ctx: ToolContext,
    confirmation_id: str | None = None,
    borrower_name: str | None = None,
    borrower_confirmed: bool | None = None,  # accepted from old clients; ignored
) -> dict[str, Any]:
    case = await _case(ctx)
    if case.compliance_report is None or not (
        case.compliance_report.violations or case.compliance_report.flags
    ):
        return {
            "status": "nothing_to_file",
            "instruction": (
                "There are no findings from a document yet. Ask for a photo of the loan paper "
                "or notice first, or offer a paralegal callback."
            ),
        }
    if not confirmation_id:
        loan = case.parsed_document.loan_facts if case.parsed_document else None
        p = ctx.gate.issue("raise_grievance", borrower_name=borrower_name, ref=case.ref)
        return {
            "status": "needs_confirmation",
            "confirmation_id": p.confirmation_id,
            "read_back": {
                "to": "the Nodal / Grievance Redressal Officer of "
                + (loan.lender_name if loan and loan.lender_name else "the lender"),
                "complaints": [v.title for v in case.compliance_report.violations][:4],
                "points_to_check": len(case.compliance_report.flags),
                "nothing_sent_until": "a paralegal approves it",
            },
            "instruction": (
                "In ONE sentence, read back who the complaint goes to and its main points, then ask "
                "'Shall I prepare it?'. STOP and wait for the borrower's answer. Only after they say "
                f"yes, call raise_grievance again with confirmation_id='{p.confirmation_id}'."
            ),
        }
    ok, reason = ctx.gate.check("raise_grievance", confirmation_id)
    if not ok:
        return _not_confirmed(reason)
    loan = case.parsed_document.loan_facts if case.parsed_document else None
    notice = case.parsed_document.notice_facts if case.parsed_document else None
    letter = await draft_grievance(
        case.compliance_report,
        loan=loan,
        notice=notice,
        debt=case.debt_analysis,
        language=case.language,
        borrower_name=borrower_name,
        llm=None,  # deterministic draft during the call; nothing to verify
    )
    doc_url = None
    performed = False
    error = None
    try:
        res = await ctx.workspace.create_letter(
            case.ref, letter.subject, letter.body_english, letter.summary_native
        )
        performed = bool(res.get("performed"))
        doc_url = res.get("docUrl")
    except WorkspaceError as exc:
        error = str(exc)

    def mutate(c: Case) -> None:
        c.letter = letter
        c.letter_doc_url = doc_url
        c.borrower_name = borrower_name or c.borrower_name
        if c.status in (CaseStatus.OPEN,):
            c.status = CaseStatus.AWAITING_APPROVAL
        c.log("grievance_drafted", f"doc={'yes' if doc_url else 'no'}")

    insights.record(await ctx.store.update(ctx.case_id, mutate), "grievance_drafted")
    return {
        "status": "drafted",
        "case_reference": case.ref,
        "addressed_to": f"{letter.addressees[0].role}, {letter.addressees[0].organisation}",
        "google_doc_created": performed and bool(doc_url),
        "error": error,
        "blanks_to_fill": len(letter.placeholders),
        "instruction": (
            "Tell the borrower the complaint is drafted with reference "
            f"{case.ref}, and that NOTHING is sent until a paralegal reviews and approves it. "
            "Offer to book a callback."
        ),
    }


async def book_callback(
    ctx: ToolContext,
    part_of_day: str = "morning",
    note: str = "",
    confirmation_id: str | None = None,
) -> dict[str, Any]:
    case = await _case(ctx)
    if not confirmation_id:
        start = next_callback_slot(datetime.now(UTC), part_of_day)
        p = ctx.gate.issue("book_callback", part_of_day=part_of_day, start=start.isoformat())
        return {
            "status": "needs_confirmation",
            "confirmation_id": p.confirmation_id,
            "proposed_slot_ist": start.strftime("%A %d %B, %I:%M %p"),
            "instruction": (
                "Offer this time to the borrower and ask if it suits them. STOP and wait. Only after "
                f"they agree, call book_callback again with confirmation_id='{p.confirmation_id}'."
            ),
        }
    pending = ctx.gate.pending.get("book_callback")
    ok, reason = ctx.gate.check("book_callback", confirmation_id)
    if not ok:
        return _not_confirmed(reason)
    start = (
        datetime.fromisoformat(pending.detail["start"])
        if pending
        else next_callback_slot(datetime.now(UTC), part_of_day)
    )
    performed, event_id, error = False, None, None
    try:
        res = await ctx.workspace.book_callback(case.ref, start.isoformat(), 20, note)
        performed = bool(res.get("performed"))
        event_id = res.get("eventId")
    except WorkspaceError as exc:
        error = str(exc)

    def mutate(c: Case) -> None:
        c.callback = Callback(start=start, note=note, event_id=event_id, performed=performed)
        c.log("callback_booked", start.isoformat())

    insights.record(await ctx.store.update(ctx.case_id, mutate), "callback_booked")
    return {
        "status": "booked" if performed else "recorded",
        "when_ist": start.strftime("%A %d %B, %I:%M %p"),
        "calendar_event_created": performed,
        "error": error,
    }


async def handoff_to_human(
    ctx: ToolContext, reason: str, urgency: str = "routine"
) -> dict[str, Any]:
    urgency = urgency if urgency in ("routine", "urgent", "crisis") else "urgent"
    case = await _case(ctx)
    notified, error = False, None
    try:
        res = await ctx.workspace.notify_handoff(
            case.ref, reason, urgency, f"{ctx.public_base_url}/counsellor#{case.case_id}"
        )
        notified = bool(res.get("performed"))
    except WorkspaceError as exc:
        error = str(exc)

    def mutate(c: Case) -> None:
        c.handoff = Handoff(reason=reason, urgency=urgency, notified=notified)
        c.status = CaseStatus.HANDED_OFF
        c.log("handoff", f"{urgency}: {reason}")

    insights.record(await ctx.store.update(ctx.case_id, mutate), "handoff")
    out: dict[str, Any] = {
        "status": "handed_off",
        "counsellor_notified": notified,
        "error": error,
        "instruction": "Tell the borrower a person will take over, and stay with them kindly until then.",
    }
    if urgency == "crisis":
        out["say_now"] = CRISIS_LINES
    return out


# ---------------------------------------------------------------------------
# Declarations for Gemini Live
# ---------------------------------------------------------------------------

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "get_document_findings",
        "description": (
            "Read what the borrower's photographed loan paper / recovery notice shows: the true "
            "cost of the loan and every rule broken, each with its source. Call after the borrower "
            "uploads a photo, and whenever you need the facts of their case."
        ),
        "parameters_json_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "calculate_true_cost",
        "description": (
            "Work out the real interest rate when the borrower SAYS the loan numbers but has no "
            "photo. Use the numbers exactly as spoken."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "principal": {"type": "number", "description": "Loan amount in rupees."},
                "quoted_rate_percent": {
                    "type": "number",
                    "description": "Interest rate they were told, % per year.",
                },
                "tenure_months": {"type": "integer"},
                "rate_type": {"type": "string", "enum": ["flat", "reducing", "unknown"]},
                "processing_fee": {"type": "number", "description": "Rupees, 0 if none mentioned."},
                "other_fees": {"type": "number", "description": "Rupees, 0 if none mentioned."},
            },
            "required": ["principal", "quoted_rate_percent", "tenure_months"],
        },
    },
    {
        "name": "search_rights",
        "description": (
            "Look up the borrower's rights in the legal corpus (RBI Fair Practices Code, Digital "
            "Lending Directions, Integrated Ombudsman Scheme, NI Act s.138, Consumer Protection Act). "
            "Use for ANY question about what lenders or recovery agents may or may not do."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "The question, in English."}
            },
            "required": ["question"],
        },
    },
    {
        "name": "verify_lender",
        "description": "Check whether a lender appears in the RBI register of NBFCs (BigQuery).",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"lender_name": {"type": "string"}},
            "required": ["lender_name"],
        },
    },
    {
        "name": "raise_grievance",
        "description": (
            "Draft the formal complaint to the lender's Nodal Officer (with the RBI Ombudsman route) "
            "as a Google Doc and open a case for paralegal approval. Two steps: the first call returns a "
            "read-back and confirmation_id; call again with the id after the borrower says yes."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "confirmation_id": {
                    "type": "string",
                    "description": (
                        "Leave empty on the first call (you get a read-back and an id). Pass the id "
                        "only after the borrower has answered yes to the read-back."
                    ),
                },
                "borrower_name": {"type": "string"},
            },
        },
    },
    {
        "name": "book_callback",
        "description": (
            "Book a callback with a paralegal / financial literacy counsellor in Google Calendar. "
            "Two steps: the first call proposes a slot and returns confirmation_id; call again with "
            "the id after the borrower agrees."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "part_of_day": {"type": "string", "enum": ["morning", "afternoon", "evening"]},
                "note": {"type": "string", "description": "One line on what the borrower needs."},
                "confirmation_id": {"type": "string"},
            },
        },
    },
    {
        "name": "handoff_to_human",
        "description": (
            "Bring in a person now. Use for: distress or any hint of self-harm (urgency=crisis); a "
            "genuine court summons, police or FIR; amounts over ₹2 lakh or several lenders; when you "
            "cannot confirm something twice; or when the borrower asks for a person."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string"},
                "urgency": {"type": "string", "enum": ["routine", "urgent", "crisis"]},
            },
            "required": ["reason", "urgency"],
        },
    },
]

HANDLERS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "get_document_findings": get_document_findings,
    "calculate_true_cost": calculate_true_cost,
    "search_rights": search_rights,
    "verify_lender": verify_lender,
    "raise_grievance": raise_grievance,
    "book_callback": book_callback,
    "handoff_to_human": handoff_to_human,
}

#: Short labels for the on-screen activity feed.
LABELS = {
    "get_document_findings": "Reading your documents",
    "calculate_true_cost": "Working out the true cost",
    "search_rights": "Checking the RBI rules",
    "verify_lender": "Checking the RBI register",
    "raise_grievance": "Drafting your complaint",
    "book_callback": "Booking a paralegal callback",
    "handoff_to_human": "Bringing in a person",
}


async def dispatch(ctx: ToolContext, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Run one tool call. Errors become a result the model can speak about."""
    handler = HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown tool {name}"}
    ctx.calls.append(name)
    try:
        result = await handler(ctx, **(args or {}))
    except TypeError as exc:
        result = {"error": f"bad arguments: {exc}"}
    except LookupError as exc:
        result = {"error": str(exc)}
    except Exception as exc:
        log.exception("Tool %s failed", name)
        result = {"error": f"{name} failed: {exc.__class__.__name__}"}
    if ctx.on_event is not None:
        try:
            case = await ctx.store.get(ctx.case_id)
        except Exception:  # noqa: BLE001
            case = None
        await ctx.on_event(name, result, case)
    return result
