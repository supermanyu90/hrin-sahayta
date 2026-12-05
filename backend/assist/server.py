"""Case Assist as an A2A (Agent2Agent, protocol v0.3) server for Gemini Enterprise.

Deployed as its own Cloud Run service, hrin-sahayta-assist, with
--no-allow-unauthenticated. Gemini Enterprise calls it with a Google-signed ID
token for the Discovery Engine service agent (in X-Serverless-Authorization),
which holds roles/run.invoker, so nothing else on the internet can reach it.

When registered with an OAuth authorization resource (deploy/setup_ge_oauth.sh),
Gemini Enterprise also sends the signed-in user's access token in the standard
Authorization header. `backend.assist.identity` verifies it with Google, and
the agent's tools use the verified email to decide who may act.

Endpoints
  GET  /.well-known/agent-card.json   the agent card (also pasted at registration)
  POST /                              JSON-RPC 2.0: message/send, message/stream
  POST /v1/message:send               HTTP+JSON transport, same behaviour
  GET  /healthz
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend.assist.agent import CaseAssist
from backend.assist.identity import bearer, verify
from backend.assist.sessions import FirestoreBackend, MemoryBackend, PersistentSessionService
from backend.cases import get_case_store
from backend.config import VERSION, get_settings
from backend.privacy import install_redacting_logging
from backend.workspace import get_workspace

settings = get_settings()
install_redacting_logging(settings.log_level.upper())
log = logging.getLogger("case_assist")
app = FastAPI(title="Hrin Sahayta — Case Assist (A2A)", version=VERSION)

#: ADK sessions, one per Gemini Enterprise conversation (A2A contextId), kept
#: in memory and saved to Firestore after each turn, so a restart or a second
#: instance picks the conversation up where it was.
_SESSIONS = PersistentSessionService(
    FirestoreBackend(settings.google_cloud_project) if settings.use_firestore else MemoryBackend()
)

ICON = "data:image/svg+xml;base64," + (
    "PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCA2NCA2NCI+PHJlY3Qgd2lkdGg9IjY0IiBoZWlnaHQ9IjY0IiByeD0iMTQiIGZpbGw9IiMwMDIzNTEiLz48dGV4dCB4PSIzMiIgeT0iNDMiIGZvbnQtc2l6ZT0iMzAiIHRleHQtYW5jaG9yPSJtaWRkbGUiIGZpbGw9IiNmZmZmZmYiIGZvbnQtZmFtaWx5PSJzYW5zLXNlcmlmIj4mIzgzNzc7PC90ZXh0Pjwvc3ZnPg=="
)


def agent_card(base_url: str) -> dict[str, Any]:
    return {
        "protocolVersion": "0.3",
        "name": "Hrin Sahayta Case Assist",
        "description": (
            "Helps paralegals and financial-literacy counsellors review borrower cases from the "
            "Hrin Sahayta voice helpline: hand-offs, true loan cost, RBI rules broken with sources, "
            "and approving grievance letters."
        ),
        "url": base_url.rstrip("/") + "/",
        "preferredTransport": "JSONRPC",
        "additionalInterfaces": [
            {"url": base_url.rstrip("/") + "/", "transport": "JSONRPC"},
            {"url": base_url.rstrip("/"), "transport": "HTTP+JSON"},
        ],
        "iconUrl": ICON,
        "version": VERSION,
        "capabilities": {"streaming": True, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {
                "id": "triage",
                "name": "Triage the queue",
                "description": "Lists hand-offs and letters awaiting approval, most urgent first.",
                "tags": ["cases", "triage", "hand-off"],
                "examples": ["What needs my attention today?", "Show crisis hand-offs"],
            },
            {
                "id": "summarise",
                "name": "Summarise a case",
                "description": "True cost, rules broken with sources, conversation and next steps for one case.",
                "tags": ["case", "summary", "RBI"],
                "examples": ["Summarise HS-CKA4Z", "What did the borrower in HS-VZTUQ ask for?"],
            },
            {
                "id": "approve",
                "name": "Approve a grievance letter",
                "description": (
                    "Two steps: preview, then send on the counsellor's next message. Only a "
                    "verified, rostered Gemini Enterprise user can send; every approval is audited."
                ),
                "tags": ["approve", "letter", "human-in-the-loop"],
                "examples": ["Preview the letter for HS-CKA4Z", "Yes, send it"],
            },
            {
                "id": "followups",
                "name": "30-day follow-ups",
                "description": (
                    "Finds complaints with no lender reply in 30 days (or an unsatisfactory one) and "
                    "drafts the RBI Integrated Ombudsman complaint for the borrower to file."
                ),
                "tags": ["ombudsman", "follow-up", "RBI"],
                "examples": ["Which complaints are due for the Ombudsman?"],
            },
            {
                "id": "rules",
                "name": "Look up an RBI rule",
                "description": "Answers from the legal corpus with sources, or says it cannot confirm.",
                "tags": ["RBI", "rights", "citations"],
                "examples": ["Can a recovery agent call a borrower's employer?"],
            },
        ],
    }


def _base_url(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return f"{proto}://{request.headers.get('host', request.url.netloc)}"


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "agent": "case-assist", "version": VERSION}


@app.get("/.well-known/agent-card.json")
@app.get("/.well-known/agent.json")
async def card(request: Request) -> dict:
    return agent_card(_base_url(request))


def _text_of(message: dict[str, Any]) -> str:
    out = []
    for part in message.get("parts") or []:
        if isinstance(part.get("text"), str) and part["text"]:
            out.append(part["text"])
    return "\n".join(out).strip()


def _agent_message(text: str, context_id: str, task_id: str | None = None) -> dict[str, Any]:
    msg = {
        "kind": "message",
        "messageId": str(uuid.uuid4()),
        "role": "agent",
        "parts": [{"kind": "text", "text": text}],
        "contextId": context_id,
    }
    if task_id:
        msg["taskId"] = task_id
    return msg


async def _handle(
    params: dict[str, Any], console_url: str, authorization: str | None = None
) -> dict[str, Any]:
    message = params.get("message") or {}
    context_id = message.get("contextId") or params.get("contextId") or str(uuid.uuid4())
    user_text = _text_of(message)
    if not user_text:
        return _agent_message("Please send your question as text.", context_id)
    identity = await verify(bearer(authorization), get_settings())
    log.info(
        "Case Assist turn: user %s",
        "verified" if identity and identity.verified else "unverified",
    )
    agent = CaseAssist(
        get_settings(),
        get_case_store(),
        get_workspace(),
        console_url=console_url,
        sessions=_SESSIONS,
    )
    try:
        answer = await agent.respond(context_id, user_text, identity)
        log.info("Case Assist tools: %s", ",".join(agent.last_tools) or "-")
    except Exception:
        log.exception("Case Assist failed")
        answer = "Something went wrong while reading the cases. Please try again."
    return _agent_message(answer, context_id, message.get("taskId"))


def _console_url() -> str:
    return (get_settings().public_app_url or "").rstrip("/")


@app.post("/")
async def jsonrpc(request: Request):
    try:
        req = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        )
    rid = req.get("id")
    method = req.get("method")
    log.info("A2A JSON-RPC %s", method)
    if method in ("message/send", "message/stream"):
        result = await _handle(
            req.get("params") or {}, _console_url(), request.headers.get("authorization")
        )
        envelope = {"jsonrpc": "2.0", "id": rid, "result": result}
        if method == "message/send":
            return JSONResponse(envelope)

        async def events():
            yield f"data: {json.dumps(envelope, ensure_ascii=False)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")
    if method == "tasks/get":
        return JSONResponse(
            {"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": "Task not found"}}
        )
    return JSONResponse(
        {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}
    )


@app.post("/v1/message:send")
async def rest_send(request: Request):
    body = await request.json()
    log.info("A2A HTTP+JSON message:send")
    return JSONResponse(await _handle(body, _console_url(), request.headers.get("authorization")))


@app.post("/v1/message:stream")
async def rest_stream(request: Request):
    body = await request.json()
    result = await _handle(body, _console_url(), request.headers.get("authorization"))

    async def events():
        yield f"data: {json.dumps(result, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
