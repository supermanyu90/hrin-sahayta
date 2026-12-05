"""Case Assist: the counsellor-facing agent in Gemini Enterprise, built on Google ADK.

A paralegal or financial-literacy counsellor asks, in plain language, things
like "what needs my attention today?", "summarise HS-CKA4Z", "approve
HS-CKA4Z", or "which complaints are due for the Ombudsman?". An ADK agent on
Gemini Flash answers by calling the tools below, which read and act on the
same Firestore cases the borrower-facing voice agent writes.

What is enforced in code, whatever the model does:

* **Who is acting.** Approving, closing and recording a lender's reply need a
  verified Gemini Enterprise user (OAuth token checked with Google) whose email
  is on the counsellor roster. A typed name is never enough here.
* **Two-step approval.** ``preview_approval`` returns an ``approval_id`` bound
  to the exact letter text and to the counsellor who saw it. ``approve_and_send``
  accepts it only in a *later* counsellor message, from the same person, for an
  unchanged letter. The model cannot preview and send in one breath.
* **No blanks leave.** A letter with ``[BLANKS]`` is refused by
  ``backend.approvals``; edits happen in the web console.
* **Audit.** Each approval is written to BigQuery (``approval_audit``) with the
  verified email and a hash of the letter that went out.
* **Follow-ups are dates, not judgement.** Ombudsman eligibility is computed
  from ``sent_at`` and any recorded reply (``backend.assist.ombudsman``).
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from typing import Any

from backend.approvals import ApprovalError, approve_and_send, letter_fingerprint, unfilled_blanks
from backend.assist import ombudsman
from backend.assist.identity import Identity
from backend.assist.sessions import MemoryBackend, PersistentSessionService
from backend.cases import Case, CaseStatus, CaseStore, LenderReply
from backend.config import Settings
from backend.live.tools import debt_summary, report_summary
from backend.workspace import Workspace

log = logging.getLogger(__name__)
APP_NAME = "case_assist"

INSTRUCTION = """\
You are Case Assist, the assistant for paralegals and financial-literacy counsellors who review
cases from Hrin Sahayta, a voice helpline for borrowers harassed over small loans in India.
{who}

- Use the tools for every fact about a case. Never invent case details, figures or laws.
- Lead with what needs a person: hand-offs (crisis first, then urgent), then letters awaiting
  approval, then complaints due for the RBI Ombudsman (due_followups).
- When summarising a case: language, lender, the true cost, rules broken with their sources,
  what the borrower asked for, callback time, and what is left to do.
- To approve a letter: call preview_approval first and show the counsellor what will be sent and
  any blanks. Then STOP. Only when the counsellor replies in a NEW message that they want it sent,
  call approve_and_send with the approval_id. The server refuses anything else.
- You cannot edit a letter. For edits or blanks, point to the web console link the tools return.
- For questions about RBI rules or a borrower's rights, call lookup_rule and give its sources.
- A crisis hand-off: remind the counsellor to call the borrower now; Tele-MANAS is 14416.
- If a tool says the user is not verified or not on the roster, explain that plainly; do not
  retry or work around it.
- Be concise. Use short bullet lists. Case references look like HS-ABCDE.
"""


@dataclass
class Caller:
    identity: Identity | None
    turn: int


class CaseAssistTools:
    """The tools, as plain methods: deterministic and testable without a model."""

    def __init__(
        self,
        settings: Settings,
        store: CaseStore,
        workspace: Workspace,
        console_url: str = "",
        caller: Caller | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.workspace = workspace
        self.console_url = console_url
        self.caller = caller or Caller(identity=None, turn=0)

    # ------------------------------------------------------------------ helpers
    def _who_blocks(self) -> str | None:
        ident = self.caller.identity
        if ident is None:
            return (
                "Case Assist could not verify who you are. Open the agent in Gemini Enterprise and "
                "authorise it when asked, then try again."
            )
        if not ident.verified:
            return f"The Google account {ident.email} has no verified email, so it cannot act."
        if not ident.on_roster:
            return (
                f"{ident.email} is not on the counsellor roster, so it can read cases but not "
                "approve, close or record replies. Ask the administrator to add you."
            )
        return None

    def _console(self, c: Case) -> str | None:
        return f"{self.console_url}/counsellor#{c.case_id}" if self.console_url else None

    async def _find(self, ref: str) -> Case | None:
        return await self.store.get_by_ref(ref)

    # ------------------------------------------------------------------ read
    async def list_cases(self, status: str = "all", limit: int = 20) -> dict[str, Any]:
        cases = await self.store.list(limit=200)
        if status and status != "all":
            cases = [c for c in cases if c.status.value == status]
        urgency = {"crisis": 0, "urgent": 1, "routine": 2}
        cases.sort(
            key=lambda c: (
                urgency.get(c.handoff.urgency, 3) if c.handoff else 3,
                -c.created_at.timestamp(),
            )
        )
        brief = []
        for c in cases[: max(1, min(limit or 20, 50))]:
            s = c.summary()
            s.pop("case_id", None)
            brief.append(s)
        return {"count": len(cases), "cases": brief}

    async def get_case(self, ref: str) -> dict[str, Any]:
        c = await self._find(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}
        loan = c.parsed_document.loan_facts if c.parsed_document else None
        return {
            "ref": c.ref,
            "status": c.status.value,
            "language": c.language.value,
            "opened": c.created_at.isoformat(),
            "borrower_name": c.borrower_name,
            "lender": loan.lender_name if loan else None,
            "money": debt_summary(c.debt_analysis),
            "findings": report_summary(c.compliance_report),
            "letter": (
                {
                    "subject": c.letter.subject,
                    "google_doc": c.letter_doc_url,
                    "unfilled_blanks": unfilled_blanks(c.letter.body_english),
                }
                if c.letter
                else None
            ),
            "approved_by": c.approved_by,
            "sent_at": c.sent_at.isoformat() if c.sent_at else None,
            "lender_reply": c.lender_reply.model_dump(mode="json") if c.lender_reply else None,
            "callback": c.callback.model_dump(mode="json") if c.callback else None,
            "handoff": c.handoff.model_dump(mode="json") if c.handoff else None,
            "recent_conversation": [f"{t.role}: {t.text}" for t in c.transcript[-12:]],
            "edit_in_console": self._console(c),
        }

    async def lookup_rule(self, question: str) -> dict[str, Any]:
        from backend.analysis.rag import answer_question

        ans = await answer_question(question)
        return {
            "grounded": ans.grounded,
            "answer": ans.answer,
            "sources": [f"{c.source} — {c.citation}" for c in ans.citations],
        }

    async def due_followups(self) -> dict[str, Any]:
        cases = await self.store.list(limit=500)
        return {"followups": ombudsman.due_followups(cases), "wait_days": ombudsman.WAIT_DAYS}

    async def draft_ombudsman_complaint(self, ref: str) -> dict[str, Any]:
        c = await self._find(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}
        return ombudsman.draft(c)

    # ------------------------------------------------------------------ act
    async def preview_approval(self, ref: str, state: dict[str, Any]) -> dict[str, Any]:
        c = await self._find(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}
        if c.letter is None:
            return {"error": "No letter has been drafted for this case yet."}
        if c.status is CaseStatus.SENT:
            return {"error": "This letter has already been approved and sent."}
        blanks = unfilled_blanks(c.letter.body_english)
        blocked = self._who_blocks()
        out: dict[str, Any] = {
            "subject": c.letter.subject,
            "will_be_sent_to": self.settings.lender_demo_email or "(LENDER_DEMO_EMAIL not set)",
            "google_doc": c.letter_doc_url,
            "unfilled_blanks": blanks,
            "edit_in_console": self._console(c),
        }
        if blanks:
            out["can_send"] = False
            out["instruction"] = (
                "It cannot be sent until every blank is filled in the web console. Say so."
            )
            return out
        if blocked:
            out["can_send"] = False
            out["instruction"] = blocked
            return out
        approval_id = secrets.token_hex(4)
        pending = dict(state.get("pending_approvals") or {})
        pending[c.ref] = {
            "id": approval_id,
            "letter": letter_fingerprint(c),
            "turn": self.caller.turn,
            "by": self.caller.identity.email,
        }
        state["pending_approvals"] = pending
        out.update(
            can_send=True,
            approval_id=approval_id,
            approver=self.caller.identity.email,
            instruction=(
                "Show this to the counsellor and ask whether to send it. Stop here. Call "
                "approve_and_send only after they say yes in their next message."
            ),
        )
        return out

    async def approve(self, ref: str, approval_id: str, state: dict[str, Any]) -> dict[str, Any]:
        blocked = self._who_blocks()
        if blocked:
            return {"sent": False, "error": blocked}
        c = await self._find(ref)
        if c is None:
            return {"sent": False, "error": f"No case with reference {ref}."}
        pending = dict(state.get("pending_approvals") or {})
        p = pending.get(c.ref)
        if not p or not approval_id or approval_id.strip() != p["id"]:
            return {
                "sent": False,
                "error": "No matching preview. Call preview_approval first and show it.",
            }
        if p["by"] != self.caller.identity.email:
            return {"sent": False, "error": "Only the counsellor who saw the preview can send it."}
        if self.caller.turn <= p["turn"]:
            return {
                "sent": False,
                "error": (
                    "The counsellor has not answered the preview yet. Ask them, and wait for their "
                    "next message."
                ),
            }
        if c.letter is None or letter_fingerprint(c) != p["letter"]:
            pending.pop(c.ref, None)
            state["pending_approvals"] = pending
            return {"sent": False, "error": "The letter changed since the preview. Preview again."}
        pending.pop(c.ref, None)
        state["pending_approvals"] = pending
        try:
            res = await approve_and_send(
                self.store,
                self.workspace,
                c,
                self.caller.identity.email,
                channel="gemini_enterprise",
                verified=True,
            )
        except ApprovalError as exc:
            return {"sent": False, "error": str(exc)}
        return {**res, "approved_by": self.caller.identity.email, "audited": True}

    async def close_case(self, ref: str, note: str = "") -> dict[str, Any]:
        blocked = self._who_blocks()
        if blocked:
            return {"error": blocked}
        c = await self._find(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}
        who = self.caller.identity.email

        def mutate(x: Case) -> None:
            x.status = CaseStatus.CLOSED
            x.log("closed", f"by {who} via Case Assist. {note}".strip())

        await self.store.update(c.case_id, mutate)
        return {"closed": c.ref, "by": who}

    async def record_lender_reply(
        self, ref: str, summary: str, satisfactory: bool
    ) -> dict[str, Any]:
        blocked = self._who_blocks()
        if blocked:
            return {"error": blocked}
        c = await self._find(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}
        if c.status is not CaseStatus.SENT:
            return {"error": "A reply can be recorded only after the complaint has been sent."}
        who = self.caller.identity.email

        def mutate(x: Case) -> None:
            x.lender_reply = LenderReply(
                summary=summary, satisfactory=satisfactory, recorded_by=who
            )
            x.log("lender_reply", f"satisfactory={satisfactory}; by {who}")

        saved = await self.store.update(c.case_id, mutate)
        return {"recorded": c.ref, "next": ombudsman.eligibility(saved)}


# ---------------------------------------------------------------------------
# The ADK agent
# ---------------------------------------------------------------------------


def adk_tools(tools: CaseAssistTools) -> list:
    """Plain async functions; ADK builds the schemas from signatures and docstrings."""
    from google.adk.tools import ToolContext

    async def list_cases(status: str = "all", limit: int = 20) -> dict:
        """List cases, most urgent first (crisis hand-offs, then urgent, then newest). status is
        one of: all, open, awaiting_approval, handed_off, sent, closed."""
        return await tools.list_cases(status, limit)

    async def get_case(ref: str) -> dict:
        """Full details of one case by its reference, e.g. HS-CKA4Z (spoken forms like
        'hs cka4z' work too)."""
        return await tools.get_case(ref)

    async def lookup_rule(question: str) -> dict:
        """Answer a question about RBI rules or a borrower's rights from the legal corpus (Fair
        Practices Code, Digital Lending Directions, Integrated Ombudsman Scheme, NI Act s.138,
        Consumer Protection Act), with sources. Ask in English."""
        return await tools.lookup_rule(question)

    async def preview_approval(ref: str, tool_context: ToolContext) -> dict:
        """Step 1 of approving a grievance letter: shows what will be sent, to whom, and any
        unfilled blanks, and returns an approval_id. Sends nothing."""
        state = {"pending_approvals": tool_context.state.get("pending_approvals") or {}}
        out = await tools.preview_approval(ref, state)
        tool_context.state["pending_approvals"] = state["pending_approvals"]
        return out

    async def approve_and_send(ref: str, approval_id: str, tool_context: ToolContext) -> dict:
        """Step 2: send the approved letter. Only after the counsellor said yes in a NEW message
        following the preview. Needs the approval_id from preview_approval."""
        state = {"pending_approvals": tool_context.state.get("pending_approvals") or {}}
        out = await tools.approve(ref, approval_id, state)
        tool_context.state["pending_approvals"] = state["pending_approvals"]
        return out

    async def close_case(ref: str, note: str = "") -> dict:
        """Close a case that needs no more work."""
        return await tools.close_case(ref, note)

    async def due_followups() -> dict:
        """Complaints sent to lenders that are due (or coming due) for the RBI Ombudsman: no
        reply within 30 days, or an unsatisfactory reply."""
        return await tools.due_followups()

    async def record_lender_reply(ref: str, summary: str, satisfactory: bool) -> dict:
        """Record the lender's reply to a sent complaint, and whether it resolves the matter."""
        return await tools.record_lender_reply(ref, summary, satisfactory)

    async def draft_ombudsman_complaint(ref: str) -> dict:
        """Draft the RBI Integrated Ombudsman complaint for a case that is eligible (30 days
        without a reply, or an unsatisfactory reply). Files nothing; the borrower files it at
        cms.rbi.org.in."""
        return await tools.draft_ombudsman_complaint(ref)

    return [
        list_cases,
        get_case,
        lookup_rule,
        preview_approval,
        approve_and_send,
        close_case,
        due_followups,
        record_lender_reply,
        draft_ombudsman_complaint,
    ]


TOOL_NAMES = [
    "list_cases",
    "get_case",
    "lookup_rule",
    "preview_approval",
    "approve_and_send",
    "close_case",
    "due_followups",
    "record_lender_reply",
    "draft_ombudsman_complaint",
]


def _who_line(identity: Identity | None) -> str:
    if identity is None:
        return "The user is NOT verified: you may read cases but cannot approve, close or record."
    role = "a rostered counsellor" if identity.on_roster else "NOT on the counsellor roster"
    return f"You are speaking with {identity.email} ({role})."


def build_agent(settings: Settings, tools: CaseAssistTools, model=None):
    from google.adk.agents import Agent
    from google.genai import types

    if model is None:
        from google.adk.models import Gemini

        model = Gemini(
            model=settings.flash_model,
            client_kwargs={
                "vertexai": True,
                "project": settings.google_cloud_project,
                "location": settings.flash_location,
            },
        )
    return Agent(
        name="case_assist",
        description="Helps counsellors triage, summarise and approve Hrin Sahayta cases.",
        model=model,
        instruction=INSTRUCTION.format(who=_who_line(tools.caller.identity)),
        tools=adk_tools(tools),
        generate_content_config=types.GenerateContentConfig(
            temperature=0.2,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        ),
    )


class CaseAssist:
    """One counsellor turn at a time, on an ADK Runner with persistent sessions."""

    def __init__(
        self,
        settings: Settings,
        store: CaseStore,
        workspace: Workspace,
        console_url: str = "",
        sessions: PersistentSessionService | None = None,
        model=None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.workspace = workspace
        self.console_url = console_url
        self.sessions = sessions or PersistentSessionService(MemoryBackend())
        self.model = model
        #: Tool names called in the last turn, in order (for evals and logs).
        self.last_tools: list[str] = []

    async def respond(self, context_id: str, text: str, identity: Identity | None = None) -> str:
        from google.adk.runners import Runner
        from google.genai import types

        user_id = identity.email if identity else "unverified"
        session = await self.sessions.get_session(
            app_name=APP_NAME, user_id=user_id, session_id=context_id
        )
        if session is None:
            session = await self.sessions.create_session(
                app_name=APP_NAME, user_id=user_id, session_id=context_id, state={"turn": 0}
            )
        turn = int(session.state.get("turn", 0)) + 1
        tools = CaseAssistTools(
            self.settings,
            self.store,
            self.workspace,
            self.console_url,
            Caller(identity=identity, turn=turn),
        )
        runner = Runner(
            app_name=APP_NAME,
            agent=build_agent(self.settings, tools, self.model),
            session_service=self.sessions,
        )
        self.last_tools = []
        answer: list[str] = []
        async for event in runner.run_async(
            user_id=user_id,
            session_id=context_id,
            new_message=types.Content(role="user", parts=[types.Part(text=text)]),
            state_delta={"turn": turn},
        ):
            for fc in event.get_function_calls() or []:
                self.last_tools.append(fc.name)
            if event.is_final_response() and event.content and event.content.parts:
                answer.extend(p.text for p in event.content.parts if p.text)
        await self.sessions.persist(app_name=APP_NAME, user_id=user_id, session_id=context_id)
        return "".join(answer).strip() or "Sorry, I could not complete that. Please try again."
