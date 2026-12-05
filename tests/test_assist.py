"""Case Assist (the Gemini Enterprise A2A agent): tools, model loop and A2A server.

Gemini is replaced by a scripted fake that asks for tools, so these tests show
the loop runs tools, feeds results back, and that sending needs a name and an
explicit confirmation.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.adapters.docparser import MockDocumentParser
from backend.assist.agent import TOOLS, CaseAssist
from backend.cases import CaseStatus, Handoff, MemoryCaseStore, new_case, set_case_store
from backend.config import Settings
from backend.live.tools import ToolContext, dispatch
from backend.pipeline import merge_document
from backend.schemas import Language
from backend.workspace import Workspace


@pytest.fixture()
def store():
    s = MemoryCaseStore()
    set_case_store(s)
    yield s
    set_case_store(None)


async def _drafted_case(store, handoff=None):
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
    await dispatch(ctx, "raise_grievance", {"borrower_confirmed": True, "borrower_name": "Ramesh"})
    return await store.get(case.case_id)


def _assist(store):
    return CaseAssist(
        Settings(lender_demo_email="me@example.com"), store, Workspace(Settings()), "https://app"
    )


async def test_list_puts_crisis_first(store):
    calm = await _drafted_case(store)
    crisis = await _drafted_case(store, handoff="crisis")
    out = await _assist(store).list_cases()
    assert out["cases"][0]["ref"] == crisis.ref
    assert {c["ref"] for c in out["cases"]} == {calm.ref, crisis.ref}


async def test_get_case_by_spoken_ref(store):
    case = await _drafted_case(store)
    spoken = case.ref.replace("HS-", "hs ")  # "hs abcde"
    out = await _assist(store).get_case(spoken)
    assert out["ref"] == case.ref
    assert out["money"]["true_rate_percent_all_in"] == pytest.approx(28.94, abs=0.01)
    assert out["letter"]["unfilled_blanks"], "the demo letter has labelled blanks"
    assert out["edit_in_console"].startswith("https://app/counsellor#")


async def test_approval_needs_confirm_and_name(store):
    case = await _drafted_case(store)
    a = _assist(store)
    preview = await a.approve(case.ref, confirm=False)
    assert preview["preview"] and preview["will_be_sent_to"] == "me@example.com"
    assert (await a.approve(case.ref, confirm=True))["error"].startswith("Ask the counsellor")
    done = await a.approve(case.ref, confirm=True, approver_name="Priya")
    assert done["sent"] is False  # Apps Script not configured in tests: recorded, not sent
    saved = await store.get(case.case_id)
    assert saved.approved_by == "Priya"


async def test_unknown_ref(store):
    assert "No case" in (await _assist(store).get_case("HS-ZZZZZ"))["error"]


def test_tool_declarations_cover_dispatch():
    assert {t["name"] for t in TOOLS} == {
        "list_cases",
        "get_case",
        "approve_and_send",
        "close_case",
    }


class _FakeGemini:
    """First turn: ask for list_cases. Second turn: answer in text."""

    def __init__(self):
        self.calls = 0
        self.seen_tool_result = None

    async def __call__(self, contents, cfg):
        from google.genai import types

        self.calls += 1
        if self.calls == 1:
            content = types.Content(
                role="model",
                parts=[
                    types.Part(
                        function_call=types.FunctionCall(name="list_cases", args={"status": "all"})
                    )
                ],
            )
        else:
            self.seen_tool_result = contents[-1].parts[0].function_response.response
            content = types.Content(role="model", parts=[types.Part(text="2 cases need you.")])
        return types.GenerateContentResponse(candidates=[types.Candidate(content=content)])


async def test_model_loop_runs_tools(store):
    await _drafted_case(store)
    await _drafted_case(store)
    fake = _FakeGemini()
    history: list = []
    answer = await _assist(store).respond(history, "What needs my attention?", generate=fake)
    assert answer == "2 cases need you."
    assert fake.seen_tool_result["count"] == 2
    assert len(history) == 4  # user, model(call), user(function response), model(text)


def test_a2a_server_card_and_jsonrpc(store, monkeypatch):
    from backend.assist import server

    async def fake_respond(self, history, text, generate=None):
        history.append(text)
        return f"echo: {text}"

    monkeypatch.setattr(CaseAssist, "respond", fake_respond)
    client = TestClient(server.app)
    card = client.get("/.well-known/agent-card.json").json()
    assert card["protocolVersion"] == "0.3" and card["preferredTransport"] == "JSONRPC"
    assert {s["id"] for s in card["skills"]} == {"triage", "summarise", "approve"}
    for key in (
        "name",
        "description",
        "url",
        "iconUrl",
        "version",
        "capabilities",
        "defaultInputModes",
        "defaultOutputModes",
    ):
        assert key in card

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
    res = client.post("/", json=req).json()
    assert res["id"] == 7 and res["result"]["kind"] == "message"
    assert res["result"]["parts"][0]["text"] == "echo: hello"
    assert res["result"]["contextId"] == "ctx1"
    # Same context keeps history.
    client.post("/", json=req)
    assert server._HISTORY["ctx1"] == ["hello", "hello"]

    stream = client.post("/", json={**req, "method": "message/stream"})
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert '"echo: hello"' in stream.text
    assert client.post("/", json={**req, "method": "nope"}).json()["error"]["code"] == -32601
    rest = client.post("/v1/message:send", json=req["params"]).json()
    assert rest["parts"][0]["text"] == "echo: hello"
