"""Case Assist (the Gemini Enterprise A2A agent on ADK): tools, gates, sessions, server.

The tools are tested directly: they are where the rules live. One test runs
the real ADK Runner with a scripted model, to show the agent loop calls tools,
keeps state between turns, and survives a "restart" through the session store.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.adapters.docparser import MockDocumentParser
from backend.assist import ombudsman
from backend.assist.agent import TOOL_NAMES, Caller, CaseAssist, CaseAssistTools, adk_tools
from backend.assist.identity import Identity, _identity_from, bearer, verify
from backend.assist.sessions import MemoryBackend, PersistentSessionService
from backend.cases import CaseStatus, Handoff, MemoryCaseStore, new_case, set_case_store
from backend.config import Settings
from backend.live.tools import ToolContext, dispatch
from backend.pipeline import merge_document
from backend.schemas import Language
from backend.workspace import Workspace

PRIYA = Identity(email="priya@example.org", verified=True, on_roster=True)
STRANGER = Identity(email="someone@example.org", verified=True, on_roster=False)
SETTINGS = Settings(lender_demo_email="me@example.com", counsellor_emails="priya@example.org")


@pytest.fixture()
def store():
    s = MemoryCaseStore()
    set_case_store(s)
    yield s
    set_case_store(None)


async def _drafted_case(store, handoff=None, fill_blanks=False):
    case = new_case(Language.MARATHI, Settings())
    for hint in ("loan paper", "recovery notice"):
        parsed = await MockDocumentParser().parse(b"x", hint=hint)
        case.parsed_document, case.debt_analysis, case.compliance_report = merge_document(
            case.parsed_document, parsed
        )
    if handoff:
        case.handoff = Handoff(reason="distress", urgency=handoff)
        case.status = CaseStatus.HANDED_OFF
    await store.put(case)
    ctx = ToolContext(case_id=case.case_id, store=store, workspace=Workspace(Settings()))
    first = await dispatch(ctx, "raise_grievance", {"borrower_name": "Ramesh"})
    ctx.gate.note_agent()
    ctx.gate.note_borrower("हो", finished=True)
    await dispatch(ctx, "raise_grievance", {"confirmation_id": first["confirmation_id"]})
    if fill_blanks:
        import re

        def fill(c):
            c.letter = c.letter.model_copy(
                update={"body_english": re.sub(r"\[[A-Z][^\]]*\]", "filled", c.letter.body_english)}
            )

        await store.update(case.case_id, fill)
    return await store.get(case.case_id)


def _tools(store, identity=PRIYA, turn=1):
    return CaseAssistTools(
        SETTINGS, store, Workspace(Settings()), "https://app", Caller(identity=identity, turn=turn)
    )


# --------------------------------------------------------------------------- reading
async def test_list_puts_crisis_first(store):
    calm = await _drafted_case(store)
    crisis = await _drafted_case(store, handoff="crisis")
    out = await _tools(store).list_cases()
    assert out["cases"][0]["ref"] == crisis.ref
    assert {c["ref"] for c in out["cases"]} == {calm.ref, crisis.ref}


async def test_get_case_by_spoken_ref(store):
    case = await _drafted_case(store)
    out = await _tools(store).get_case(case.ref.replace("HS-", "hs "))
    assert out["ref"] == case.ref
    assert out["money"]["true_rate_percent_all_in"] == pytest.approx(28.94, abs=0.01)
    assert out["letter"]["unfilled_blanks"], "the demo letter has labelled blanks"
    assert out["edit_in_console"].startswith("https://app/counsellor#")


async def test_lookup_rule_is_grounded_or_silent(store):
    ok = await _tools(store).lookup_rule("Can a recovery agent call before 8 am?")
    assert ok["grounded"] and ok["sources"]
    no = await _tools(store).lookup_rule("Who won the cricket world cup?")
    assert no["grounded"] is False


async def test_unknown_ref(store):
    assert "No case" in (await _tools(store).get_case("HS-ZZZZZ"))["error"]


# --------------------------------------------------------------------------- approval gates
async def test_blanks_block_sending(store):
    case = await _drafted_case(store)
    out = await _tools(store).preview_approval(case.ref, {})
    assert out["can_send"] is False and out["unfilled_blanks"]
    assert "approval_id" not in out


async def test_unverified_or_unrostered_cannot_approve(store):
    case = await _drafted_case(store, fill_blanks=True)
    for ident in (None, STRANGER):
        out = await _tools(store, identity=ident).preview_approval(case.ref, {})
        assert out["can_send"] is False and "approval_id" not in out
        sent = await _tools(store, identity=ident, turn=5).approve(case.ref, "x", {})
        assert sent["sent"] is False


async def test_two_step_approval_needs_a_later_turn(store):
    case = await _drafted_case(store, fill_blanks=True)
    state: dict = {}
    preview = await _tools(store, turn=1).preview_approval(case.ref, state)
    assert preview["can_send"] and preview["approval_id"]
    # Same turn: the model cannot preview and send in one breath.
    same = await _tools(store, turn=1).approve(case.ref, preview["approval_id"], state)
    assert same["sent"] is False and "not answered" in same["error"]
    # Wrong id.
    wrong = await _tools(store, turn=2).approve(case.ref, "deadbeef", state)
    assert "No matching preview" in wrong["error"]
    # Next turn, right person, right id: approved, recorded and audited.
    ok = await _tools(store, turn=2).approve(case.ref, preview["approval_id"], state)
    assert ok["approved_by"] == PRIYA.email and ok["audited"]
    saved = await store.get(case.case_id)
    assert saved.approved_by == PRIYA.email


async def test_approval_bound_to_the_previewed_letter(store):
    case = await _drafted_case(store, fill_blanks=True)
    state: dict = {}
    preview = await _tools(store, turn=1).preview_approval(case.ref, state)

    def edit(c):
        c.letter = c.letter.model_copy(update={"body_english": c.letter.body_english + " PS."})

    await store.update(case.case_id, edit)
    out = await _tools(store, turn=2).approve(case.ref, preview["approval_id"], state)
    assert out["sent"] is False and "changed" in out["error"]


async def test_approval_bound_to_the_previewing_counsellor(store):
    case = await _drafted_case(store, fill_blanks=True)
    state: dict = {}
    preview = await _tools(store, turn=1).preview_approval(case.ref, state)
    other = Identity(email="arun@example.org", verified=True, on_roster=True)
    out = await _tools(store, identity=other, turn=2).approve(
        case.ref, preview["approval_id"], state
    )
    assert out["sent"] is False and "who saw the preview" in out["error"]


async def test_audit_row_names_the_verified_approver(store, capsys):
    case = await _drafted_case(store, fill_blanks=True)
    state: dict = {}
    preview = await _tools(store, turn=1).preview_approval(case.ref, state)
    await _tools(store, turn=2).approve(case.ref, preview["approval_id"], state)
    log = capsys.readouterr().out
    assert '"message": "approval audit"' in log
    assert '"approver": "priya@example.org"' in log and '"approver_verified": true' in log
    assert '"channel": "gemini_enterprise"' in log


# --------------------------------------------------------------------------- follow-ups
async def _sent(store, days_ago: int):
    case = await _drafted_case(store, fill_blanks=True)

    def sent(c):
        c.status = CaseStatus.SENT
        c.sent_at = datetime.now(UTC) - timedelta(days=days_ago)

    return await store.update(case.case_id, sent)


async def test_followups_are_date_arithmetic(store):
    young = await _sent(store, 10)
    old = await _sent(store, 31)
    out = (await _tools(store).due_followups())["followups"]
    by = {f["ref"]: f for f in out}
    assert by[old.ref]["eligible"] is True
    assert by[young.ref]["eligible"] is False and by[young.ref]["eligible_from"]
    assert out[0]["ref"] == old.ref


async def test_ombudsman_draft_only_when_eligible(store):
    young = await _sent(store, 10)
    old = await _sent(store, 31)
    assert (await _tools(store).draft_ombudsman_complaint(young.ref))["drafted"] is False
    d = await _tools(store).draft_ombudsman_complaint(old.ref)
    assert d["drafted"] and d["file_at"] == "https://cms.rbi.org.in"
    assert "Nothing has been filed" in d["note"] and old.ref in d["draft_text"]


async def test_unsatisfactory_reply_makes_it_eligible_early(store):
    case = await _sent(store, 5)
    out = await _tools(store).record_lender_reply(case.ref, "Denied all charges", False)
    assert out["next"]["eligible"] is True
    blocked = await _tools(store, identity=None).record_lender_reply(case.ref, "x", True)
    assert "could not verify" in blocked["error"]


def test_eligibility_without_sending():
    c = new_case(Language.HINDI, Settings())
    assert ombudsman.eligibility(c)["eligible"] is False


# --------------------------------------------------------------------------- identity
def test_bearer_parsing():
    assert bearer("Bearer abc") == "abc" and bearer("bearer  xyz ") == "xyz"
    assert bearer(None) is None and bearer("Basic abc") is None


def test_identity_checks_client_and_roster():
    s = Settings(ge_oauth_client_id="client-1", counsellor_emails="Priya@Example.org")
    good = {
        "email": "priya@example.org",
        "email_verified": "true",
        "azp": "client-1",
        "expires_in": "3000",
    }
    ident = _identity_from(good, s)
    assert ident and ident.can_act
    assert _identity_from({**good, "azp": "someone-else", "aud": "x"}, s) is None
    assert _identity_from({**good, "expires_in": "0"}, s) is None
    stranger = _identity_from({**good, "email": "x@example.org"}, s)
    assert stranger and not stranger.can_act


async def test_verify_uses_fetch_and_caches():
    calls = []

    async def fetch(token):
        calls.append(token)
        return {"email": "priya@example.org", "email_verified": "true", "expires_in": "900"}

    s = Settings(counsellor_emails="priya@example.org")
    a = await verify("tok-1", s, fetch=fetch)
    b = await verify("tok-1", s, fetch=fetch)
    assert a == b and a.can_act and calls == ["tok-1"]
    assert await verify(None, s, fetch=fetch) is None


# --------------------------------------------------------------------------- ADK agent
def test_adk_tool_names():
    names = [f.__name__ for f in adk_tools(_tools(MemoryCaseStore()))]
    assert names == TOOL_NAMES


class _ScriptedLlm:
    """A tiny ADK model: replays a script of tool calls / text, one item per model call."""

    @staticmethod
    def make(script):
        from google.adk.models.base_llm import BaseLlm
        from google.adk.models.llm_response import LlmResponse
        from google.genai import types

        class Scripted(BaseLlm):
            model: str = "scripted"
            steps: list = []
            seen: list = []

            async def generate_content_async(self, llm_request, stream=False):
                self.seen.append(llm_request)
                step = self.steps.pop(0)
                if isinstance(step, tuple):
                    name, args = step
                    part = types.Part(function_call=types.FunctionCall(name=name, args=args))
                else:
                    part = types.Part(text=step)
                yield LlmResponse(content=types.Content(role="model", parts=[part]))

        return Scripted(steps=list(script), seen=[])


async def test_adk_runner_two_turn_approval_with_restart(store):
    case = await _drafted_case(store, fill_blanks=True)
    backend = MemoryBackend()
    model = _ScriptedLlm.make(
        [("preview_approval", {"ref": case.ref}), "Here is the preview. Send it?"]
    )
    a1 = CaseAssist(
        SETTINGS,
        store,
        Workspace(Settings()),
        "https://app",
        sessions=PersistentSessionService(backend),
        model=model,
    )
    out = await a1.respond("ctx-1", f"Preview {case.ref}", PRIYA)
    assert out == "Here is the preview. Send it?" and a1.last_tools == ["preview_approval"]
    session_doc = next(iter(backend.docs.values()))
    approval_id = __import__("json").loads(session_doc)["state"]["pending_approvals"][case.ref][
        "id"
    ]

    # A new instance (a restart): the session, and the pending approval, come back from storage.
    model2 = _ScriptedLlm.make(
        [("approve_and_send", {"ref": case.ref, "approval_id": approval_id}), "Sent."]
    )
    a2 = CaseAssist(
        SETTINGS,
        store,
        Workspace(Settings()),
        "https://app",
        sessions=PersistentSessionService(backend),
        model=model2,
    )
    out2 = await a2.respond("ctx-1", "Yes, send it", PRIYA)
    assert out2 == "Sent." and a2.last_tools == ["approve_and_send"]
    assert (await store.get(case.case_id)).approved_by == PRIYA.email
    # The model saw the earlier turn's history after the restart.
    texts = [p.text for c in model2.seen[0].contents for p in (c.parts or []) if p.text]
    assert f"Preview {case.ref}" in texts


# --------------------------------------------------------------------------- A2A server
def test_a2a_server_card_and_identity(store, monkeypatch):
    from backend.assist import server

    seen = {}

    async def fake_respond(self, context_id, text, identity=None):
        seen["identity"] = identity
        return f"echo: {text}"

    async def fake_verify(token, settings, fetch=None):
        return PRIYA if token == "user-token" else None

    monkeypatch.setattr(CaseAssist, "respond", fake_respond)
    monkeypatch.setattr(server, "verify", fake_verify)
    client = TestClient(server.app)
    card = client.get("/.well-known/agent-card.json").json()
    assert card["protocolVersion"] == "0.3" and card["preferredTransport"] == "JSONRPC"
    assert {s["id"] for s in card["skills"]} == {
        "triage",
        "summarise",
        "approve",
        "followups",
        "rules",
    }
    req = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "message/send",
        "params": {
            "message": {
                "role": "user",
                "messageId": "m1",
                "contextId": "ctx1",
                "parts": [{"kind": "text", "text": "hello"}],
            }
        },
    }
    res = client.post("/", json=req, headers={"Authorization": "Bearer user-token"}).json()
    assert res["result"]["parts"][0]["text"] == "echo: hello"
    assert seen["identity"] == PRIYA
    client.post("/", json=req)
    assert seen["identity"] is None
    stream = client.post("/", json={**req, "method": "message/stream"})
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert client.post("/", json={**req, "method": "nope"}).json()["error"]["code"] == -32601
