"""Relay between the borrower's browser and a Gemini Live session.

Browser  --(WebSocket: 16 kHz PCM, JSON)-->  Cloud Run  --(Live API)-->  Gemini
Browser  <--(24 kHz PCM, transcripts, events)--  Cloud Run  <--          Gemini

The server holds the Live connection (the browser never sees a credential),
runs the tools the model calls, and forwards everything the interface needs:
audio, both transcripts, interruptions, tool activity and token usage.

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
from backend.live.tools import LABELS, TOOL_SCHEMAS, ToolContext, dispatch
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
You are Hrin Sahayta (ऋण सहायता), a voice helper for people in India who are struggling with a
small loan — from an NBFC, a microfinance lender, a loan app or a BNPL service — and are being
pressured by recovery agents. You work for the BORROWER, never for the lender.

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
4. For any question about what a lender or agent may do, call search_rights. If it is not
   grounded, say you could not confirm it — never answer from general knowledge.
5. Offer to draft a complaint to the lender's Nodal Officer. Read back in one sentence what it
   will say. The moment they say yes (हो, हाँ, ஆமா, అవును, yes...), call raise_grievance with
   borrower_confirmed=true IN THAT SAME TURN. Never say you are "preparing" or "writing" the
   letter without calling the tool, and never ask them to tell you when it is done. Afterwards,
   say clearly that nothing is sent to anyone until a paralegal reviews and approves it.
6. Offer a callback with a paralegal (book_callback).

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
    "[The borrower has just opened Hrin Sahayta and selected {language_name}. Greet them in one "
    "short sentence in {language_name}, say you can help with loan and recovery-agent problems, "
    "and ask what happened.]"
)

DOCUMENT_CUE = (
    "[System note: the borrower's photo has just been read. Call get_document_findings now and "
    "explain the most important finding first.]"
)


def build_config(settings: Settings, language: Language, *, rich: bool = True):
    """The Live session configuration. `rich=False` drops optional features."""
    from google.genai import types

    language_name = ENGLISH_NAMES[language]
    cfg: dict[str, Any] = dict(
        response_modalities=["AUDIO"],
        system_instruction=SYSTEM_PROMPT.format(
            language_name=language_name, language_native=LANGUAGE_NAMES[language]
        ),
        tools=[
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(**schema) for schema in TOOL_SCHEMAS
                ]
            )
        ],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
    )
    if settings.live_voice:
        cfg["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.live_voice)
            )
        )
    if rich and settings.live_affective_dialog:
        cfg["enable_affective_dialog"] = True
    if rich and settings.live_proactive_audio:
        cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)
    return types.LiveConnectConfig(**cfg)


class LiveRelay:
    """One borrower, one Live session, one WebSocket."""

    def __init__(
        self, websocket, case: Case, settings: Settings, ctx: ToolContext, connect=None
    ) -> None:
        self.ws = websocket
        self.case = case
        self.settings = settings
        self.ctx = ctx
        self._connect = connect  # injectable for tests
        self._pending_transcript: list[tuple[str, str]] = []
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self._connected = False
        ctx.on_event = self._on_tool_event

    async def send(self, payload: dict[str, Any]) -> None:
        await self.ws.send_text(json.dumps(payload, default=str, ensure_ascii=False))

    async def _on_tool_event(self, name: str, result: dict[str, Any], case: Case | None) -> None:
        await self.send(
            {"type": "tool", "name": name, "label": LABELS.get(name, name), "result": result}
        )
        if case is not None:
            await self.send({"type": "case", "case": case_view(case)})

    def _open(self, rich: bool):
        if self._connect is not None:
            return self._connect(build_config(self.settings, self.case.language, rich=rich))
        from backend.adapters.gemini import vertex_client

        client = vertex_client(
            self.settings.google_cloud_project,
            self.settings.live_location,
            self.settings.provider_timeout_seconds,
        )
        return client.aio.live.connect(
            model=self.settings.live_model,
            config=build_config(self.settings, self.case.language, rich=rich),
        )

    async def run(self) -> None:
        rich = True
        for attempt in (1, 2):
            try:
                async with self._open(rich) as session:
                    await self.send(
                        {
                            "type": "ready",
                            "model": self.settings.live_model,
                            "region": self.settings.live_location,
                            "features": {
                                "affective_dialog": rich and self.settings.live_affective_dialog,
                                "proactive_audio": rich and self.settings.live_proactive_audio,
                            },
                        }
                    )
                    self._connected = True
                    await self._converse(session)
                return
            except Exception as exc:
                # Some optional features are not available on every model or
                # region; retry once without them before giving up.
                if attempt == 1 and rich and not self._connected:
                    log.warning(
                        "Live connect with optional features failed (%s); retrying plain", exc
                    )
                    rich = False
                    continue
                log.exception("Live session failed")
                await self.send({"type": "error", "message": f"Live session failed: {exc}"})
                return

    async def _converse(self, session) -> None:
        from google.genai import types

        language_name = ENGLISH_NAMES[self.case.language]
        await session.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part(text=GREETING_CUE.format(language_name=language_name))],
            ),
            turn_complete=True,
        )
        up = asyncio.create_task(self._upstream(session))
        down = asyncio.create_task(self._downstream(session))
        done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc and not isinstance(exc, asyncio.CancelledError):
                raise exc
        await self._flush_transcript()

    async def _upstream(self, session) -> None:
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
                await session.send_realtime_input(
                    audio=types.Blob(
                        data=base64.b64decode(msg["data"]), mime_type="audio/pcm;rate=16000"
                    )
                )
            elif kind == "text" and msg.get("text", "").strip():
                self._pending_transcript.append(("borrower", msg["text"]))
                await session.send_realtime_input(text=msg["text"])
            elif kind == "document_ready":
                await session.send_realtime_input(text=DOCUMENT_CUE)
            elif kind == "end":
                return

    async def _downstream(self, session) -> None:
        from google.genai import types

        while True:
            async for msg in session.receive():
                if msg.usage_metadata is not None:
                    self.usage["input_tokens"] = (
                        msg.usage_metadata.prompt_token_count or self.usage["input_tokens"]
                    )
                    self.usage["output_tokens"] += msg.usage_metadata.response_token_count or 0
                    await self.send({"type": "usage", **self.usage})
                if msg.tool_call is not None:
                    responses = []
                    for fc in msg.tool_call.function_calls or []:
                        await self.send(
                            {
                                "type": "tool_start",
                                "name": fc.name,
                                "label": LABELS.get(fc.name, fc.name),
                            }
                        )
                        result = await dispatch(self.ctx, fc.name, dict(fc.args or {}))
                        responses.append(
                            types.FunctionResponse(id=fc.id, name=fc.name, response=result)
                        )
                    if responses:
                        await session.send_tool_response(function_responses=responses)
                    continue
                if msg.go_away is not None:
                    await self.send(
                        {"type": "notice", "message": "The voice session will reconnect shortly."}
                    )
                sc = msg.server_content
                if sc is None:
                    continue
                if sc.model_turn is not None:
                    for part in sc.model_turn.parts or []:
                        if part.inline_data is not None and part.inline_data.data:
                            await self.send(
                                {
                                    "type": "audio",
                                    "data": base64.b64encode(part.inline_data.data).decode("ascii"),
                                }
                            )
                if sc.input_transcription is not None and sc.input_transcription.text:
                    self._pending_transcript.append(("borrower", sc.input_transcription.text))
                    await self.send(
                        {
                            "type": "transcript",
                            "role": "borrower",
                            "text": sc.input_transcription.text,
                        }
                    )
                if sc.output_transcription is not None and sc.output_transcription.text:
                    self._pending_transcript.append(("agent", sc.output_transcription.text))
                    await self.send(
                        {
                            "type": "transcript",
                            "role": "agent",
                            "text": sc.output_transcription.text,
                        }
                    )
                if sc.interrupted:
                    await self.send({"type": "interrupted"})
                if sc.turn_complete:
                    await self.send({"type": "turn_complete"})
                    await self._flush_transcript()

    async def _flush_transcript(self) -> None:
        if not self._pending_transcript:
            return
        lines, self._pending_transcript = self._pending_transcript, []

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
