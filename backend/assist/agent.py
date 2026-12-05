"""Case Assist: the counsellor-facing agent, used from Gemini Enterprise.

A paralegal or financial-literacy counsellor asks, in plain language, things
like "what needs my attention today?", "summarise HS-CKA4Z", or "approve
HS-CKA4Z, I'm Priya". Gemini Flash answers by calling the tools below, which
read the same Firestore cases the borrower-facing voice agent writes.

The safety rules match the web console: approving needs the counsellor's
name and an explicit confirmation, letters go only to LENDER_DEMO_EMAIL, and
the agent never edits what a letter says.
"""

from __future__ import annotations

import logging
from typing import Any

from backend.approvals import ApprovalError, approve_and_send, unfilled_blanks
from backend.cases import Case, CaseStatus, CaseStore
from backend.config import Settings
from backend.live.tools import debt_summary, report_summary
from backend.workspace import Workspace

log = logging.getLogger(__name__)

SYSTEM = """\
You are Case Assist, the assistant for paralegals and financial-literacy counsellors who review
cases from Hrin Sahayta, a voice helpline for borrowers harassed over small loans in India.

- Use the tools for every fact about a case. Never invent case details, figures or laws.
- Lead with what needs a person: hand-offs (crisis first, then urgent), then letters awaiting approval.
- When summarising a case: who/where (language), lender, the true cost, rules broken with their
  sources, what the borrower asked for, callback time, and what is left to do.
- Approving sends the letter. Only call approve_and_send with confirm=true after the counsellor has
  given their name AND explicitly said to send it in this conversation. First call it with
  confirm=false to show what will be sent and any unfilled [BRACKETED] blanks.
- You cannot edit a letter. For edits, point to the web console link the tools return.
- Any crisis hand-off: remind the counsellor to call the borrower now; Tele-MANAS is 14416.
- Be concise. Use short bullet lists. Case references look like HS-ABCDE.
"""

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_cases",
        "description": "List recent cases, newest first. Filter by status to find work.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["all", "open", "awaiting_approval", "handed_off", "sent", "closed"],
                },
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_case",
        "description": "Full details of one case by its reference, e.g. HS-CKA4Z.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"ref": {"type": "string"}},
            "required": ["ref"],
        },
    },
    {
        "name": "approve_and_send",
        "description": (
            "Approve a drafted letter and email it (demo: to the configured demo lender address). "
            "confirm=false previews; confirm=true sends and needs the approver's name."
        ),
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string"},
                "approver_name": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            "required": ["ref", "confirm"],
        },
    },
    {
        "name": "close_case",
        "description": "Close a case once it needs no more work.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"ref": {"type": "string"}, "note": {"type": "string"}},
            "required": ["ref"],
        },
    },
]


class CaseAssist:
    def __init__(
        self, settings: Settings, store: CaseStore, workspace: Workspace, console_url: str = ""
    ) -> None:
        self.settings = settings
        self.store = store
        self.workspace = workspace
        self.console_url = console_url

    # ---------------------------------------------------------------- tools
    def _brief(self, c: Case) -> dict[str, Any]:
        s = c.summary()
        s.pop("case_id", None)
        return s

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
        return {
            "count": len(cases),
            "cases": [self._brief(c) for c in cases[: max(1, min(limit or 20, 50))]],
        }

    async def get_case(self, ref: str) -> dict[str, Any]:
        c = await self.store.get_by_ref(ref)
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
            "callback": c.callback.model_dump(mode="json") if c.callback else None,
            "handoff": c.handoff.model_dump(mode="json") if c.handoff else None,
            "recent_conversation": [f"{t.role}: {t.text}" for t in c.transcript[-12:]],
            "edit_in_console": f"{self.console_url}/counsellor#{c.case_id}"
            if self.console_url
            else None,
        }

    async def approve(
        self, ref: str, confirm: bool, approver_name: str | None = None
    ) -> dict[str, Any]:
        c = await self.store.get_by_ref(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}
        if c.letter is None:
            return {"error": "No letter has been drafted for this case yet."}
        blanks = unfilled_blanks(c.letter.body_english)
        if not confirm:
            return {
                "preview": True,
                "subject": c.letter.subject,
                "will_be_sent_to": self.settings.lender_demo_email or "(LENDER_DEMO_EMAIL not set)",
                "google_doc": c.letter_doc_url,
                "unfilled_blanks": blanks,
                "instruction": "Ask the counsellor for their name and an explicit 'send it' before confirming.",
            }
        if not approver_name:
            return {
                "error": "Ask the counsellor for their name first; a named person must approve."
            }
        try:
            return await approve_and_send(self.store, self.workspace, c, approver_name)
        except ApprovalError as exc:
            return {"error": str(exc)}

    async def close(self, ref: str, note: str = "") -> dict[str, Any]:
        c = await self.store.get_by_ref(ref)
        if c is None:
            return {"error": f"No case with reference {ref}."}

        def mutate(x: Case) -> None:
            x.status = CaseStatus.CLOSED
            x.log("closed", f"via Case Assist. {note}".strip())

        await self.store.update(c.case_id, mutate)
        return {"closed": c.ref}

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "list_cases":
                return await self.list_cases(
                    args.get("status", "all"), int(args.get("limit") or 20)
                )
            if name == "get_case":
                return await self.get_case(args["ref"])
            if name == "approve_and_send":
                return await self.approve(
                    args["ref"], bool(args.get("confirm")), args.get("approver_name")
                )
            if name == "close_case":
                return await self.close(args["ref"], args.get("note", ""))
        except Exception as exc:
            log.exception("Case Assist tool %s failed", name)
            return {"error": f"{name} failed: {exc.__class__.__name__}"}
        return {"error": f"unknown tool {name}"}

    # ---------------------------------------------------------------- model loop
    async def respond(self, history: list, user_text: str, generate=None) -> str:
        """Run one counsellor turn. `history` (list of Content) is extended in place."""
        from google.genai import types

        history.append(types.Content(role="user", parts=[types.Part(text=user_text)]))
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM,
            tools=[
                types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in TOOLS])
            ],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        )
        if generate is None:
            from backend.adapters.gemini import vertex_client

            client = vertex_client(
                self.settings.google_cloud_project,
                self.settings.flash_location,
                self.settings.provider_timeout_seconds,
            )

            async def generate(contents, cfg):
                return await client.aio.models.generate_content(
                    model=self.settings.flash_model, contents=contents, config=cfg
                )

        for _ in range(6):
            response = await generate(history, config)
            content = response.candidates[0].content if response.candidates else None
            if content is None:
                break
            history.append(content)
            calls = [p.function_call for p in (content.parts or []) if p.function_call]
            if not calls:
                return "".join(p.text or "" for p in content.parts or []).strip() or "(no answer)"
            parts = []
            for fc in calls:
                result = await self.call_tool(fc.name, dict(fc.args or {}))
                parts.append(types.Part.from_function_response(name=fc.name, response=result))
            history.append(types.Content(role="user", parts=parts))
        return "Sorry, I could not complete that. Please try again or use the web console."
