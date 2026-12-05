"""Tests for the Google layer: tools, cases, routes, the Live relay and Workspace.

Nothing here reaches Google. The Live session is a scripted fake, the case
store is in memory, and Apps Script calls go to an httpx MockTransport.
"""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.adapters.docparser import MockDocumentParser
from backend.cases import CaseStatus, MemoryCaseStore, new_case, set_case_store
from backend.config import Settings
from backend.live import tools
from backend.live.session import LiveRelay, build_agent, build_run_config
from backend.live.tools import ToolContext, dispatch, next_callback_slot
from backend.pipeline import merge_document
from backend.schemas import Language
from backend.workspace import Workspace

IST_OFFSET = 5.5


@pytest.fixture()
def store():
    s = MemoryCaseStore()
    set_case_store(s)
    yield s
    set_case_store(None)


async def _case_with_documents(store):
    case = new_case(Language.MARATHI, Settings())
    parser = MockDocumentParser()
    for hint in ("loan paper", "recovery notice"):
        parsed = await parser.parse(b"x", hint=hint)
        case.parsed_document, case.debt_analysis, case.compliance_report = merge_document(
            case.parsed_document, parsed
        )
    await store.put(case)
    return case


def _ctx(store, case, workspace=None):
    return ToolContext(
        case_id=case.case_id, store=store, workspace=workspace or Workspace(Settings())
    )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


async def test_findings_without_document_asks_for_photo(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    out = await dispatch(_ctx(store, case), "get_document_findings", {})
    assert out["status"] == "no_document_yet"


async def test_findings_carry_money_and_sources(store):
    case = await _case_with_documents(store)
    out = await dispatch(_ctx(store, case), "get_document_findings", {})
    assert out["status"] == "ok"
    assert out["money"]["true_rate_percent_all_in"] == pytest.approx(28.94, abs=0.01)
    assert out["money"]["extra_paid_vs_honest_loan"] == "₹14,169"
    assert out["findings"]["violations"], "the demo case breaks rules"
    for v in out["findings"]["violations"]:
        assert v["sources"], f"violation without a source: {v['title']}"
    # Hand-written sentences in the borrower's language, not English.
    assert out["approved_sentences_in_borrower_language"]
    assert out["disclaimer"]


async def test_true_cost_from_speech_matches_finance_engine(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    out = await dispatch(
        _ctx(store, case),
        "calculate_true_cost",
        {
            "principal": 80000,
            "quoted_rate_percent": 12,
            "tenure_months": 24,
            "rate_type": "flat",
            "processing_fee": 3200,
            "other_fees": 2150,
        },
    )
    assert out["true_rate_percent_all_in"] == pytest.approx(28.94, abs=0.01)
    assert "not from a document" in out["note"]
    saved = await store.get(case.case_id)
    assert saved.debt_analysis is not None


async def test_search_rights_refuses_off_topic(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    ctx = _ctx(store, case)
    ok = await dispatch(
        ctx, "search_rights", {"question": "Can the recovery agent call me at 6 in the morning?"}
    )
    assert ok["grounded"] is True and ok["sources"]
    no = await dispatch(ctx, "search_rights", {"question": "who won the cricket match last night"})
    assert no["grounded"] is False


async def test_grievance_first_call_only_reads_back(store):
    case = await _case_with_documents(store)
    out = await dispatch(_ctx(store, case), "raise_grievance", {})
    assert out["status"] == "needs_confirmation" and out["confirmation_id"]
    assert out["read_back"]["complaints"]
    assert (await store.get(case.case_id)).letter is None


async def test_grievance_drafts_after_a_spoken_yes(store):
    case = await _case_with_documents(store)
    ctx = _ctx(store, case)
    first = await dispatch(ctx, "raise_grievance", {"borrower_name": "Ramesh Kumbhar"})
    ctx.gate.note_agent()  # the agent reads it back
    ctx.gate.note_borrower("हो, करा", finished=True)
    out = await dispatch(
        ctx,
        "raise_grievance",
        {"confirmation_id": first["confirmation_id"], "borrower_name": "Ramesh Kumbhar"},
    )
    assert out["status"] == "drafted"
    assert out["google_doc_created"] is False  # no Apps Script configured: never claimed
    saved = await store.get(case.case_id)
    assert saved.status is CaseStatus.AWAITING_APPROVAL
    assert "Ramesh Kumbhar" in saved.letter.body_english
    assert "NOTHING is sent" in out["instruction"]


async def test_grievance_refused_when_model_answers_itself(store):
    """Read-back and confirm in one breath, with no word from the borrower: refused in code."""
    case = await _case_with_documents(store)
    ctx = _ctx(store, case)
    first = await dispatch(ctx, "raise_grievance", {})
    out = await dispatch(ctx, "raise_grievance", {"confirmation_id": first["confirmation_id"]})
    assert out["status"] == "not_done" and out["reason"] == "borrower_not_heard_yet"
    assert (await store.get(case.case_id)).letter is None


@pytest.mark.parametrize("reply", ["नहीं, अभी नहीं", "nako", "no wait", "रुको"])
async def test_grievance_refused_when_borrower_says_no(store, reply):
    case = await _case_with_documents(store)
    ctx = _ctx(store, case)
    first = await dispatch(ctx, "raise_grievance", {})
    ctx.gate.note_agent()
    ctx.gate.note_borrower(reply, finished=True)
    out = await dispatch(ctx, "raise_grievance", {"confirmation_id": first["confirmation_id"]})
    assert out["reason"] == "borrower_refused"
    assert (await store.get(case.case_id)).letter is None
    # The id is spent: it cannot be replayed after a no.
    ctx.gate.note_borrower("haan", finished=True)
    again = await dispatch(ctx, "raise_grievance", {"confirmation_id": first["confirmation_id"]})
    assert again["reason"] == "no_matching_request"


async def test_grievance_rejects_a_made_up_id(store):
    case = await _case_with_documents(store)
    ctx = _ctx(store, case)
    await dispatch(ctx, "raise_grievance", {})
    ctx.gate.note_borrower("haan", finished=True)
    out = await dispatch(ctx, "raise_grievance", {"confirmation_id": "abc123"})
    assert out["reason"] == "no_matching_request"


async def test_callback_two_steps_keeps_the_offered_slot(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    ctx = _ctx(store, case)
    first = await dispatch(ctx, "book_callback", {"part_of_day": "evening"})
    assert first["status"] == "needs_confirmation"
    assert (await store.get(case.case_id)).callback is None
    ctx.gate.note_agent()
    ctx.gate.note_borrower("ठीक है", finished=True)
    out = await dispatch(ctx, "book_callback", {"confirmation_id": first["confirmation_id"]})
    assert out["status"] == "recorded" and out["when_ist"] == first["proposed_slot_ist"]


async def test_grievance_without_findings_is_refused(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    out = await dispatch(_ctx(store, case), "raise_grievance", {})
    assert out["status"] == "nothing_to_file"


async def test_crisis_handoff_gives_helpline(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    out = await dispatch(
        _ctx(store, case),
        "handoff_to_human",
        {"reason": "borrower in despair", "urgency": "crisis"},
    )
    assert "14416" in out["say_now"]
    saved = await store.get(case.case_id)
    assert saved.status is CaseStatus.HANDED_OFF and saved.handoff.urgency == "crisis"


async def test_tool_errors_become_speakable_results(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    out = await dispatch(_ctx(store, case), "calculate_true_cost", {"principal": 1})
    assert "error" in out
    assert (await dispatch(_ctx(store, case), "no_such_tool", {}))["error"]


def test_tool_schemas_match_handlers():
    names = {s["name"] for s in tools.TOOL_SCHEMAS}
    assert names == set(tools.HANDLERS) == set(tools.LABELS)


@pytest.mark.parametrize(
    "now_ist, part, expect",
    [
        ("2026-12-07 09:00", "morning", "2026-12-07 11:00"),  # Monday, 2h ahead
        ("2026-12-07 10:00", "morning", "2026-12-08 11:00"),  # too close -> tomorrow
        ("2026-12-11 16:00", "evening", "2026-12-14 17:00"),  # Friday 16:00 -> Monday
        ("2026-12-12 09:00", "afternoon", "2026-12-14 15:00"),  # Saturday -> Monday
    ],
)
def test_callback_slot(now_ist, part, expect):
    now = datetime.strptime(now_ist, "%Y-%m-%d %H:%M").replace(tzinfo=tools.IST)
    slot = next_callback_slot(now.astimezone(UTC), part)
    assert slot.strftime("%Y-%m-%d %H:%M") == expect


# ---------------------------------------------------------------------------
# Workspace (Apps Script)
# ---------------------------------------------------------------------------


async def test_workspace_disabled_reports_not_performed():
    out = await Workspace(Settings()).create_letter("HS-ABCDE", "s", "b", "x")
    assert out["performed"] is False


async def test_workspace_sends_secret_and_reads_result(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"ok": True, "docUrl": "https://docs.google.com/document/d/x"}
        )

    real = httpx.AsyncClient
    monkeypatch.setattr(
        "backend.workspace.httpx.AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    ws = Workspace(
        Settings(
            apps_script_url="https://script.google.com/macros/s/x/exec", apps_script_secret="s3"
        )
    )
    out = await ws.create_letter("HS-ABCDE", "subject", "body", "summary")
    assert seen["body"]["secret"] == "s3" and seen["body"]["action"] == "createLetter"
    assert out["performed"] is True and out["docUrl"].startswith("https://docs.google.com")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(store, monkeypatch):
    from backend import main
    from backend.config import get_settings

    monkeypatch.setattr(get_settings(), "counsellor_passcode", "1234")
    return TestClient(main.app)


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["case_store"] == "memory"


def test_borrower_flow_and_counsellor_approval(client):
    case = client.post("/api/cases", data={"language": "mr"}).json()
    cid = case["case_id"]
    assert case["ref"].startswith("HS-")
    r = client.post(
        f"/api/cases/{cid}/document",
        files={"file": ("loan.jpg", b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg")},
        data={"hint": "loan paper"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["money"]["true_rate_percent_all_in"] == pytest.approx(28.94, abs=0.01)

    # Counsellor needs the passcode.
    assert client.get("/api/counsellor/cases").status_code == 401
    h = {"X-Passcode": "1234"}
    listed = client.get("/api/counsellor/cases", headers=h).json()
    assert listed[0]["ref"] == case["ref"]
    # No letter yet -> approval is refused.
    assert (
        client.post(
            f"/api/counsellor/cases/{cid}/approve", json={"approver": "A"}, headers=h
        ).status_code
        == 409
    )


def test_rejects_non_images_and_unknown_cases(client):
    cid = client.post("/api/cases", data={"language": "hi"}).json()["case_id"]
    r = client.post(
        f"/api/cases/{cid}/document", files={"file": ("a.pdf", b"%PDF", "application/pdf")}
    )
    assert r.status_code == 415
    assert client.get("/api/cases/nope").status_code == 404


def test_live_socket_refuses_without_google(client):
    cid = client.post("/api/cases", data={"language": "hi"}).json()["case_id"]
    with client.websocket_connect(f"/ws/live/{cid}") as ws:
        msg = ws.receive_json()
    assert msg["type"] == "error" and "not configured" in msg["message"]


def test_pages_served(client):
    assert "Hrin Sahayta" in client.get("/").text
    assert "Counsellor console" in client.get("/counsellor").text
    for asset in ("app.js", "counsellor.js", "capture-worklet.js", "style.css"):
        assert client.get(f"/static/{asset}").status_code == 200


# ---------------------------------------------------------------------------
# Live relay with a scripted fake session
# ---------------------------------------------------------------------------


class FakeWS:
    def __init__(self, incoming):
        self.incoming = asyncio.Queue()
        for m in incoming:
            self.incoming.put_nowait(m)
        self.sent = []

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def receive_text(self):
        return json.dumps(await self.incoming.get())


def _fake_adk_run_live(seen: dict):
    """Stands in for ADK's Runner.run_live: reads the queue, runs a tool, yields Events."""

    async def run_live(agent, run_config, queue):
        from google.adk.events import Event
        from google.genai import types

        seen["agent"] = agent
        seen["run_config"] = run_config
        # Greeting, then the browser's audio and the document cue arrive on the queue.
        seen["requests"] = [await asyncio.wait_for(queue.get(), 2) for _ in range(3)]
        tools = {t.__name__: t for t in agent.tools}
        yield Event(
            author=agent.name,
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        function_call=types.FunctionCall(name="get_document_findings", args={})
                    )
                ],
            ),
        )
        seen["tool_result"] = await tools["get_document_findings"]()  # ADK would run it here
        yield Event(
            author=agent.name,
            input_transcription=types.Transcription(text="EMI खूप जास्त आहे", finished=True),
        )
        yield Event(
            author=agent.name,
            content=types.Content(
                role="model",
                parts=[
                    types.Part(inline_data=types.Blob(data=b"\x00\x01" * 10, mime_type="audio/pcm"))
                ],
            ),
        )
        yield Event(
            author=agent.name,
            output_transcription=types.Transcription(text="तुम्ही 28.94%", finished=False),
            partial=True,
        )
        yield Event(
            author=agent.name,
            output_transcription=types.Transcription(text="तुम्ही 28.94% भरत आहात", finished=True),
        )
        yield Event(author=agent.name, interrupted=True)
        yield Event(author=agent.name, turn_complete=True)
        await asyncio.sleep(3600)

    return run_live


async def test_adk_relay_runs_tools_streams_audio_and_saves_transcript(store):
    case = await _case_with_documents(store)
    pcm = base64.b64encode(b"\x00\x00" * 1600).decode()
    ws = FakeWS([{"type": "audio", "data": pcm}, {"type": "document_ready"}])
    seen: dict = {}
    ctx = _ctx(store, case)
    relay = LiveRelay(
        ws,
        case,
        Settings(google_cloud_project="p", use_dlp=False),
        ctx,
        run_live=_fake_adk_run_live(seen),
    )
    task = asyncio.create_task(relay.run())
    for _ in range(200):
        await asyncio.sleep(0.01)
        if any(m["type"] == "turn_complete" for m in ws.sent):
            break
    await ws.incoming.put({"type": "end"})
    await asyncio.wait_for(task, 5)

    kinds = [m["type"] for m in ws.sent]
    assert kinds[0] == "ready" and ws.sent[0]["framework"] == "Google ADK"
    for expected in (
        "tool_start",
        "tool",
        "case",
        "audio",
        "transcript",
        "transcript_final",
        "interrupted",
        "turn_complete",
    ):
        assert expected in kinds, expected
    assert seen["tool_result"]["status"] == "ok"
    # The greeting cue went first; the browser's audio was forwarded as a realtime blob.
    assert seen["requests"][0].content is not None
    assert any(r.blob is not None for r in seen["requests"])
    saved = await store.get(case.case_id)
    assert [t.role for t in saved.transcript] == ["borrower", "agent"]
    assert saved.transcript[1].text == "तुम्ही 28.94% भरत आहात"  # the final, not the fragment


def test_adk_agent_and_run_config():
    from google.adk.agents.run_config import StreamingMode

    s = Settings(google_cloud_project="p", live_voice="Aoede")
    case = new_case(Language.TAMIL, s)
    agent = build_agent(
        s,
        Language.TAMIL,
        ToolContext(case_id=case.case_id, store=MemoryCaseStore(), workspace=Workspace(s)),
    )
    assert "Tamil" in agent.instruction and "IN THAT SAME TURN" in agent.instruction
    assert {t.__name__ for t in agent.tools} == set(tools.HANDLERS)
    rich = build_run_config(s)
    assert rich.streaming_mode == StreamingMode.BIDI and rich.enable_affective_dialog is True
    assert rich.proactivity.proactive_audio is True
    plain = build_run_config(s, rich=False)
    assert not plain.enable_affective_dialog and plain.proactivity is None


async def test_verify_lender_without_bigquery_says_so(store):
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    out = await dispatch(_ctx(store, case), "verify_lender", {"lender_name": "Sahyadri Finserv"})
    assert out["status"] == "unavailable"


async def test_verify_lender_banks_nbfcs_and_cancelled(store, monkeypatch):
    from backend import gcp, registers
    from backend.config import get_settings

    rows = [
        {
            "name": "HDFC Bank Limited",
            "kind": "bank",
            "status": "scheduled",
            "category": "Domestic Private Sector Banks",
        },
        {
            "name": "Bajaj Finance Limited",
            "kind": "nbfc",
            "status": "registered",
            "cor_number": "B-13.00243",
            "as_of": "2026-09-30",
        },
        {"name": "Quickrupee Credit Private Limited", "kind": "nbfc", "status": "cancelled"},
    ]
    calls = []

    async def fake_query(sql, params, settings=None, max_results=None):
        calls.append(sql)
        return rows

    monkeypatch.setattr(get_settings(), "google_cloud_project", "p")
    monkeypatch.setattr(get_settings(), "bq_dataset", "hrin_sahayta")
    monkeypatch.setattr(gcp, "bq_query", fake_query)
    monkeypatch.setattr(registers, "_REGISTERS", registers.Registers())
    case = new_case(Language.HINDI, Settings())
    await store.put(case)
    ctx = _ctx(store, case)

    bank = await dispatch(ctx, "verify_lender", {"lender_name": "HDFC bank"})
    assert bank["status"] == "licensed_bank" and "Do NOT suggest it is fake" in bank["instruction"]
    nbfc = await dispatch(ctx, "verify_lender", {"lender_name": "Bajaj Finance Ltd"})
    assert nbfc["status"] == "registered_nbfc" and nbfc["matches"][0]["cor_number"] == "B-13.00243"
    assert "as on 2026-09-30" in nbfc["source"]
    gone = await dispatch(ctx, "verify_lender", {"lender_name": "QuickRupee Credit Pvt Ltd"})
    assert gone["status"] == "registration_cancelled"
    miss = await dispatch(ctx, "verify_lender", {"lender_name": "Sahyadri Finserv Pvt. Ltd."})
    assert miss["status"] == "not_found" and "partner NBFC" in miss["instruction"]
    assert len(calls) == 1  # the register is read once, then matched in memory


def test_normalise_lender():
    assert tools.normalise_lender("Sahyadri Finserv Pvt. Ltd.") == "sahyadri"
    assert tools.normalise_lender("Bajaj Finance Limited") == "bajaj"
    assert tools.normalise_lender("Muthoot Finance") == "muthoot"


def test_vertex_retriever_keeps_gates_and_falls_back():
    from backend.analysis.corpus_store import load_chunks
    from backend.analysis.retriever import VertexSearchRetriever

    chunks = load_chunks()
    first = chunks[0].chunk_id
    r = VertexSearchRetriever(chunks, search_ids=lambda q, k: [first, "not-a-chunk"])
    hits = r.search("recovery agent calling hours", 4)
    assert [h.chunk.chunk_id for h in hits] == [first] and r.last_engine == "vertex-ai-search"

    def down(q, k):
        raise RuntimeError("503")

    r2 = VertexSearchRetriever(chunks, search_ids=down)
    assert r2.search("recovery agent calling hours", 4) and r2.last_engine == "bm25-fallback"


async def test_dlp_falls_back_to_regex_without_google():
    from backend.gcp import redact_texts

    out, engine = await redact_texts(["call me on 9876543210"], Settings())
    assert engine == "regex" and "9876543210" not in out[0]


def test_insight_row_is_anonymous():
    from backend.insights import event_row

    case = new_case(Language.MARATHI, Settings())
    case.borrower_name = "Ramesh Kumbhar"
    row = event_row(case, "handoff")
    assert case.case_id not in json.dumps(row) and "Ramesh" not in json.dumps(row)
    assert row["language"] == "mr" and len(row["case_hash"]) == 16


def test_voice_note_needs_findings(client):
    cid = client.post("/api/cases", data={"language": "hi"}).json()["case_id"]
    assert client.get(f"/api/cases/{cid}/voice-note").status_code == 409


def test_no_third_party_ai_providers_in_code():
    root = Path(__file__).resolve().parent.parent
    banned = ("anthropic", "sarvam", "bhashini", "openai", "vercel")
    for path in list((root / "backend").rglob("*.py")) + [root / "requirements.txt"]:
        text = path.read_text(encoding="utf-8").lower()
        for word in banned:
            assert word not in text, f"{word} found in {path.relative_to(root)}"


def test_failed_gemini_read_never_substitutes_demo_data(client, monkeypatch):
    """Seen live: a slow read fell back to the seeded demo loan and the agent quoted it."""
    from backend.adapters import gemini
    from backend.adapters.base import AdapterError
    from backend.config import get_settings

    async def boom(self, image, **kw):
        raise AdapterError("gemini", "timed out")

    monkeypatch.setattr(get_settings(), "google_cloud_project", "p")
    monkeypatch.setattr(gemini.GeminiDocumentParser, "parse", boom)
    cid = client.post("/api/cases", data={"language": "hi"}).json()["case_id"]
    r = client.post(
        f"/api/cases/{cid}/document", files={"file": ("a.jpg", b"\xff\xd8x", "image/jpeg")}
    )
    assert r.status_code == 503 and "take it again" in r.json()["detail"]
    assert client.get(f"/api/cases/{cid}").json()["money"] is None
