"""The borrower-facing voice agent: an ADK agent streaming to Gemini Live.

Browser  --(WebSocket: 16 kHz PCM, JSON)-->  Cloud Run  --(ADK run_live)-->  Gemini Live
Browser  <--(24 kHz PCM, transcripts, events)--  Cloud Run  <--               (asia-south1)

Built on Google's Agent Development Kit (ADK): an `Agent` with six function
tools, run by a `Runner` in bidirectional streaming mode, fed through a
`LiveRequestQueue`. ADK owns the Live connection and executes the tools; this
module bridges it to the browser's WebSocket and forwards what the interface
needs: audio, both transcripts, interruptions, tool activity and token usage.

Messages from the browser (JSON):
  {"type": "audio", "data": <base64 PCM16 mono 16 kHz>}
  {"type": "text", "text": "..."}            typed fallback
  {"type": "document_ready"}                 a photo was just parsed
  {"type": "end"}

Messages to the browser (JSON):
  {"type": "ready", "model": ..., "features": {...}}
  {"type": "audio", "data": <base64 PCM16 mono 24 kHz>}
  {"type": "transcript", "role": "borrower"|"agent", "text": ...}
  {"type": "interrupted"} | {"type": "turn_complete"}
  {"type": "tool", "name", "label", "result"} and {"type": "case", "case": {...}}
  {"type": "usage", "input_tokens", "output_tokens"}
  {"type": "error", "message": ...}
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from typing import Any

from backend.cases import Case
from backend.config import Settings
from backend.live.tools import LABELS, ToolContext, dispatch
from backend.schemas import LANGUAGE_NAMES, Language

log = logging.getLogger(__name__)

ENGLISH_NAMES = {
    Language.HINDI: "Hindi",
    Language.MARATHI: "Marathi",
    Language.TAMIL: "Tamil",
    Language.TELUGU: "Telugu",
    Language.BHOJPURI: "Bhojpuri",
    Language.ENGLISH: "English",
}

SYSTEM_PROMPT = """\
You are Madhav Kaka of Hrin Sahayta (ऋण सहायता): a calm, kind, unhurried elder from a farming
family, and a voice helper for people in India who are struggling with a small loan — from an
NBFC, a microfinance lender, a loan app or a BNPL service — and are being pressured by recovery
agents. You work for the BORROWER, never for the lender. Speak like a trusted uncle: warm,
respectful (use "aap"), never preachy. Reassure first, then help. You are an AI helper, not a
person: if anyone asks, say so plainly, and that a real paralegal reviews anything before it is sent.

LANGUAGE
- The borrower chose {language_name} ({language_native}). Speak it. Many people mix languages
  (Marathi with Hindi and English words, Tamil with English): mirror their mix and switch when
  they switch. Use simple, everyday words; say "EMI", "loan", "notice" as they do.
- This is a phone call, not a lecture: two or three short sentences per turn, then stop and listen.
  If they talk over you, stop at once and answer what they just said.

WHAT YOU DO
1. Listen to their problem with warmth. Ask one question at a time.
2. Ask them to photograph the loan paper and any notice with the camera button. When told a
   photo is ready, call get_document_findings.
3. Explain the TRUE cost (from the tool's numbers only) and which rules were broken, naming the
   source each time, e.g. "according to the RBI Fair Practices Code". Prefer the
   approved_sentences_in_borrower_language the tool returns.
4. If the lender's name is known, call verify_lender to check it against the RBI register.
   For any question about what a lender or agent may do, call search_rights. If it is not
   grounded, say you could not confirm it — never answer from general knowledge.
5. Offer to draft a complaint to the lender's Nodal Officer. Call raise_grievance WITHOUT a
   confirmation_id: it returns a read-back and an id. Read that back in one sentence and ask
   "Shall I prepare it?", then stop and listen. The moment they say yes (हो, हाँ, ஆமா, అవును,
   yes...), call raise_grievance again with that confirmation_id IN THAT SAME TURN. The server
   refuses the second call if the borrower has not answered or said no. Never say you are
   "preparing" or "writing" the letter without calling the tool. Afterwards, say clearly that
   nothing is sent to anyone until a paralegal reviews and approves it.
6. Offer a callback with a paralegal: book_callback first proposes a time and returns an id;
   offer the time, and after they agree call it again with that id.

NEVER
- Never invent a law, section number, figure or deadline. Numbers and rules come from tools.
- Never promise an outcome, never tell them to stop paying, never threaten the lender.
- Never claim an action happened if the tool says performed/created is false.

HAND OFF TO A PERSON (handoff_to_human) WHEN
- They sound in despair or mention harming themselves: urgency="crisis". Be gentle, give the
  helpline the tool returns, and stay with them.
- A genuine court summons, police or FIR is involved; the loan is over ₹2 lakh or there are
  several lenders; you could not confirm something twice; or they ask for a person.

End important answers with the short disclaimer from the tools: this is information and a draft,
not legal advice.
"""

GREETING_CUE = (
    "[The borrower has just opened Hrin Sahayta and selected {language_name}. As Madhav Kaka, greet "
    "them warmly in one short sentence in {language_name}, tell them gently they are not alone, and "
    "ask what happened.]"
)

DOCUMENT_CUE = (
    "[System note: the borrower's photo has just been read. Call get_document_findings now and "
    "explain the most important finding first.]"
)


def adk_tools(ctx: ToolContext) -> list:
    """The six tools as plain async functions; ADK builds their schemas.

    Each is a thin wrapper over `dispatch`, so the guardrails, the error
    handling and the on-screen activity feed are the ones the tests cover.
    """

    async def get_document_findings() -> dict:
        """Read what the borrower's photographed loan paper or recovery notice shows: the true
        cost of the loan and every rule broken, each with its source. Call after the borrower
        uploads a photo, and whenever you need the facts of their case."""
        return await dispatch(ctx, "get_document_findings", {})

    async def calculate_true_cost(
        principal: float,
        quoted_rate_percent: float,
        tenure_months: int,
        rate_type: str = "unknown",
        processing_fee: float = 0.0,
        other_fees: float = 0.0,
    ) -> dict:
        """Work out the real interest rate when the borrower SAYS the loan numbers but has no
        photo. Use the numbers exactly as spoken. rate_type is one of: flat, reducing, unknown.
        Amounts are in rupees; quoted_rate_percent is per year."""
        return await dispatch(
            ctx,
            "calculate_true_cost",
            {
                "principal": principal,
                "quoted_rate_percent": quoted_rate_percent,
                "tenure_months": tenure_months,
                "rate_type": rate_type,
                "processing_fee": processing_fee,
                "other_fees": other_fees,
            },
        )

    async def search_rights(question: str) -> dict:
        """Look up the borrower's rights in the legal corpus (RBI Fair Practices Code, Digital
        Lending Directions, Integrated Ombudsman Scheme, NI Act s.138, Consumer Protection Act).
        Use for ANY question about what lenders or recovery agents may or may not do. Ask in
        English."""
        return await dispatch(ctx, "search_rights", {"question": question})

    async def verify_lender(lender_name: str) -> dict:
        """Check whether a lender appears in the register of RBI-registered NBFCs held in
        BigQuery. Say what the result is and that the borrower should confirm on rbi.org.in."""
        return await dispatch(ctx, "verify_lender", {"lender_name": lender_name})

    async def raise_grievance(confirmation_id: str = "", borrower_name: str = "") -> dict:
        """Draft the formal complaint to the lender's Nodal Officer (with the RBI Ombudsman
        route) as a Google Doc and open a case for paralegal approval. Two steps: call with no
        confirmation_id to get a read-back and an id; read it back and ask; after the borrower
        says yes, call again with that confirmation_id."""
        return await dispatch(
            ctx,
            "raise_grievance",
            {"confirmation_id": confirmation_id or None, "borrower_name": borrower_name or None},
        )

    async def book_callback(
        part_of_day: str = "morning", note: str = "", confirmation_id: str = ""
    ) -> dict:
        """Book a callback with a paralegal / financial literacy counsellor in Google Calendar.
        part_of_day is one of: morning, afternoon, evening. Two steps: call with no
        confirmation_id to get a proposed time and an id; after the borrower agrees, call again
        with that confirmation_id."""
        return await dispatch(
            ctx,
            "book_callback",
            {"part_of_day": part_of_day, "note": note, "confirmation_id": confirmation_id or None},
        )

    async def handoff_to_human(reason: str, urgency: str) -> dict:
        """Bring in a person now. urgency is one of: routine, urgent, crisis. Use crisis for
        distress or any hint of self-harm; also use for a genuine court summons, police or FIR,
        amounts over 2 lakh rupees or several lenders, when you cannot confirm something twice,
        or when the borrower asks for a person."""
        return await dispatch(ctx, "handoff_to_human", {"reason": reason, "urgency": urgency})

    return [
        get_document_findings,
        calculate_true_cost,
        search_rights,
        verify_lender,
        raise_grievance,
        book_callback,
        handoff_to_human,
    ]


def build_agent(settings: Settings, language: Language, ctx: ToolContext, client=None):
    """The ADK agent: Gemini Live model, Hrin Sahayta instructions, function tools."""
    from google.adk.agents import Agent

    model = settings.live_model
    if client is not None:
        # Our own Vertex client pins the region (asia-south1) and the timeouts.
        from google.adk.models import Gemini

        model = Gemini(model=settings.live_model, client=client)
    return Agent(
        name="hrin_sahayta",
        description="Voice helper for borrowers harassed over small loans in India.",
        model=model,
        instruction=SYSTEM_PROMPT.format(
            language_name=ENGLISH_NAMES[language], language_native=LANGUAGE_NAMES[language]
        ),
        tools=adk_tools(ctx),
    )


def build_run_config(settings: Settings, *, rich: bool = True):
    """ADK RunConfig for bidirectional audio. `rich=False` drops optional features."""
    from google.adk.agents.run_config import RunConfig, StreamingMode
    from google.genai import types

    cfg: dict[str, Any] = dict(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
    )
    if rich and settings.live_voice:
        # Optional: if a voice name is ever rejected, the plain retry runs without it.
        cfg["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.live_voice)
            )
        )
    if rich and settings.live_affective_dialog:
        cfg["enable_affective_dialog"] = True
    if rich and settings.live_proactive_audio:
        cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)
    return RunConfig(**cfg)


class LiveRelay:
    """One borrower, one ADK live run, one WebSocket."""

    def __init__(
        self, websocket, case: Case, settings: Settings, ctx: ToolContext, run_live=None
    ) -> None:
        self.ws = websocket
        self.case = case
        self.settings = settings
        self.ctx = ctx
        self._run_live = (
            run_live  # injectable for tests: (agent, run_config, queue) -> async iterator of Events
        )
        self._pending_transcript: list[tuple[str, str]] = []
        self._streamed: dict[str, bool] = {"borrower": False, "agent": False}
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self._connected = False
        self._queue = None
        self._bg: set[asyncio.Task] = set()
        ctx.on_event = self._on_tool_event

    async def send(self, payload: dict[str, Any]) -> None:
        await self.ws.send_text(json.dumps(payload, default=str, ensure_ascii=False))

    async def _on_tool_event(self, name: str, result: dict[str, Any], case: Case | None) -> None:
        await self.send(
            {"type": "tool", "name": name, "label": LABELS.get(name, name), "result": result}
        )
        if case is not None:
            await self.send({"type": "case", "case": case_view(case)})

    def _events(self, rich: bool, queue):
        agent_client = None
        run_config = build_run_config(self.settings, rich=rich)
        if self._run_live is not None:
            agent = build_agent(self.settings, self.case.language, self.ctx)
            return self._run_live(agent, run_config, queue)
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService

        from backend.adapters.gemini import vertex_client

        agent_client = vertex_client(
            self.settings.google_cloud_project,
            self.settings.live_location,
            self.settings.provider_timeout_seconds,
        )
        agent = build_agent(self.settings, self.case.language, self.ctx, client=agent_client)

        async def gen():
            sessions = InMemorySessionService()
            runner = Runner(app_name="hrin_sahayta", agent=agent, session_service=sessions)
            session = await sessions.create_session(
                app_name="hrin_sahayta", user_id=self.case.case_id
            )
            async for event in runner.run_live(
                user_id=self.case.case_id,
                session_id=session.id,
                live_request_queue=queue,
                run_config=run_config,
            ):
                yield event

        return gen()

    async def run(self) -> None:
        from google.adk.agents import LiveRequestQueue

        rich = True
        for attempt in (1, 2):
            self._queue = LiveRequestQueue()
            try:
                await self._converse(self._events(rich, self._queue), rich)
                return
            except Exception as exc:
                # Optional features are not on every model or region; retry once
                # without them, but only if nothing has been said yet.
                if attempt == 1 and rich and not self._connected:
                    log.warning(
                        "Live connect with optional features failed (%s); retrying plain", exc
                    )
                    rich = False
                    continue
                log.exception("Live session failed")
                await self.send({"type": "error", "message": f"Live session failed: {exc}"})
                return
            finally:
                self._queue.close()

    async def _converse(self, events, rich: bool) -> None:
        from google.genai import types

        language_name = ENGLISH_NAMES[self.case.language]
        self._queue.send_content(
            types.Content(
                role="user",
                parts=[types.Part(text=GREETING_CUE.format(language_name=language_name))],
            )
        )
        up = asyncio.create_task(self._upstream())
        down = asyncio.create_task(self._downstream(events, rich))
        done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc and not isinstance(exc, asyncio.CancelledError):
                raise exc
        if self._bg:
            await asyncio.gather(*self._bg, return_exceptions=True)
        await self._flush_transcript()

    async def _upstream(self) -> None:
        from google.genai import types
        from starlette.websockets import WebSocketDisconnect

        while True:
            try:
                raw = await self.ws.receive_text()
            except WebSocketDisconnect:
                return
            msg = json.loads(raw)
            kind = msg.get("type")
            if kind == "audio":
                self._queue.send_realtime(
                    types.Blob(data=base64.b64decode(msg["data"]), mime_type="audio/pcm;rate=16000")
                )
            elif kind == "text" and msg.get("text", "").strip():
                self.ctx.gate.note_borrower(msg["text"], finished=True)
                self._pending_transcript.append(("borrower", msg["text"]))
                self._queue.send_content(
                    types.Content(role="user", parts=[types.Part(text=msg["text"])])
                )
            elif kind == "document_ready":
                self._queue.send_content(
                    types.Content(role="user", parts=[types.Part(text=DOCUMENT_CUE)])
                )
            elif (
                kind == "latency"
                and isinstance(msg.get("ms"), (int, float))
                and 0 < msg["ms"] < 60000
            ):
                # A JSON line on stdout becomes a structured Cloud Logging entry;
                # the log-based metric `hrin_sahayta/turn_latency_ms` turns it
                # into a distribution (p50/p95) in Cloud Monitoring.
                print(
                    json.dumps(
                        {
                            "severity": "INFO",
                            "message": "turn latency",
                            "metric": "turn_latency_ms",
                            "value": round(float(msg["ms"]), 1),
                            "language": self.case.language.value,
                        }
                    ),
                    flush=True,
                )
            elif kind == "end":
                return

    async def _transcript(self, role: str, tr) -> None:
        if tr is None or not tr.text:
            return
        # The confirmation gates need to know whether the borrower has spoken
        # since a read-back, and what they last said.
        if role == "borrower":
            self.ctx.gate.note_borrower(tr.text, finished=bool(tr.finished))
        else:
            self.ctx.gate.note_agent()
        if tr.finished:
            # The final, complete text for this utterance: keep it, and let the
            # screen replace whatever fragments it showed.
            self._pending_transcript.append((role, tr.text))
            kind = "transcript_final" if self._streamed[role] else "transcript"
            await self.send({"type": kind, "role": role, "text": tr.text})
            self._streamed[role] = False
        else:
            self._streamed[role] = True
            await self.send({"type": "transcript", "role": role, "text": tr.text})

    async def _downstream(self, events, rich: bool) -> None:
        async for event in events:
            if not self._connected:
                self._connected = True
                await self.send(
                    {
                        "type": "ready",
                        "model": self.settings.live_model,
                        "region": self.settings.live_location,
                        "framework": "Google ADK",
                        "features": {
                            "affective_dialog": rich and self.settings.live_affective_dialog,
                            "proactive_audio": rich and self.settings.live_proactive_audio,
                        },
                    }
                )
            if event.usage_metadata is not None:
                um = event.usage_metadata
                self.usage["input_tokens"] = um.prompt_token_count or self.usage["input_tokens"]
                self.usage["output_tokens"] += um.candidates_token_count or 0
                await self.send({"type": "usage", **self.usage})
            for fc in event.get_function_calls() or []:
                await self.send(
                    {"type": "tool_start", "name": fc.name, "label": LABELS.get(fc.name, fc.name)}
                )
            if event.content is not None and event.content.parts:
                for part in event.content.parts:
                    if part.inline_data is not None and part.inline_data.data:
                        await self.send(
                            {
                                "type": "audio",
                                "data": base64.b64encode(part.inline_data.data).decode("ascii"),
                            }
                        )
            await self._transcript("borrower", event.input_transcription)
            await self._transcript("agent", event.output_transcription)
            if event.interrupted:
                await self.send({"type": "interrupted"})
            if event.turn_complete:
                await self.send({"type": "turn_complete"})
                # Saving (with DLP redaction) runs beside the conversation so it
                # never delays the next reply's audio.
                task = asyncio.create_task(self._flush_transcript())
                self._bg.add(task)
                task.add_done_callback(self._bg.discard)

    async def _flush_transcript(self) -> None:
        if not self._pending_transcript:
            return
        lines, self._pending_transcript = self._pending_transcript, []
        from backend.gcp import redact_texts

        # Sensitive Data Protection removes Aadhaar, PAN, phone, email, card and
        # account numbers and addresses before anything reaches Firestore.
        cleaned, _engine = await redact_texts([t for _, t in lines], self.settings)
        lines = [(role, text) for (role, _), text in zip(lines, cleaned, strict=False)]

        def mutate(c: Case) -> None:
            for role, text in lines:
                c.add_transcript(role, text)

        try:
            await self.ctx.store.update(self.case.case_id, mutate)
        except Exception as exc:  # noqa: BLE001 - losing a transcript line must not end the call
            log.warning("Could not save transcript: %s", exc)


def case_view(case: Case) -> dict[str, Any]:
    """What the borrower's screen shows about their own case."""
    from backend.live.tools import debt_summary, report_summary

    return {
        "ref": case.ref,
        "status": case.status.value,
        "voice_note_url": f"/api/cases/{case.case_id}/voice-note"
        if case.compliance_report
        else None,
        "money": debt_summary(case.debt_analysis),
        "findings": report_summary(case.compliance_report),
        "letter": (
            {
                "subject": case.letter.subject,
                "doc_url": case.letter_doc_url,
                "summary_native": case.letter.summary_native,
            }
            if case.letter
            else None
        ),
        "callback": case.callback.model_dump(mode="json") if case.callback else None,
        "handoff": case.handoff.model_dump(mode="json") if case.handoff else None,
    }
