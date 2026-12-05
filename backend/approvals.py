"""The one place a letter is approved and sent, whichever console a person uses.

Both the web counsellor console and Case Assist (in Gemini Enterprise) call
`approve_and_send`, so the rule cannot drift between them: a case must have a
drafted letter, a named human approver, and the letter goes only to
LENDER_DEMO_EMAIL.
"""

from __future__ import annotations

import re
from typing import Any

from backend.cases import Case, CaseStatus, CaseStore
from backend.config import get_settings
from backend.workspace import Workspace, WorkspaceError

BLANK = re.compile(r"\[[A-Z][A-Z0-9 /'&,.()-]{2,}\]")


class ApprovalError(RuntimeError):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def unfilled_blanks(text: str) -> list[str]:
    return sorted(set(BLANK.findall(text)))


async def approve_and_send(
    store: CaseStore,
    workspace: Workspace,
    case: Case,
    approver: str,
    body: str | None = None,
) -> dict[str, Any]:
    if not approver or not approver.strip():
        raise ApprovalError("A named person must approve the letter.", 400)
    if case.letter is None:
        raise ApprovalError("No letter has been drafted for this case.")
    if case.status is CaseStatus.SENT:
        raise ApprovalError("This letter has already been approved and sent.")
    final_body = body if body and body.strip() else case.letter.body_english
    try:
        res = await workspace.send_letter(
            case.ref, case.letter.subject, final_body, case.letter_doc_url
        )
    except WorkspaceError as exc:
        raise ApprovalError(str(exc), 502) from exc
    performed = bool(res.get("performed"))

    def mutate(c: Case) -> None:
        c.approved_by = approver.strip()
        if performed:
            c.status = CaseStatus.SENT
        if c.letter is not None and body and body.strip():
            c.letter = c.letter.model_copy(update={"body_english": final_body})
        c.log("approved", f"by {approver.strip()}; sent={performed}")

    from backend import insights

    insights.record(await store.update(case.case_id, mutate), "letter_approved")
    return {"sent": performed, "to": get_settings().lender_demo_email, "detail": res}
