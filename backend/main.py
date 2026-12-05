"""Hrin Sahayta — FastAPI app served from Cloud Run.

Routes
  GET  /                                   borrower app (voice-first PWA)
  GET  /counsellor                         paralegal / FLC counsellor console
  GET  /health                             what is live and what is a fallback
  POST /api/cases                          open a case for a new conversation
  GET  /api/cases/{case_id}                the borrower's own case
  POST /api/cases/{case_id}/document       photograph -> facts -> analysis
  WS   /ws/live/{case_id}                  the Gemini Live conversation
  GET  /api/counsellor/cases               (passcode) list
  GET  /api/counsellor/cases/{case_id}     (passcode) full case
  POST /api/counsellor/cases/{case_id}/approve   (passcode) send the letter
  POST /api/counsellor/cases/{case_id}/close     (passcode)
"""

from __future__ import annotations

import contextlib
import hmac
import logging

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend import insights
from backend.adapters.base import AdapterError
from backend.adapters.docparser import MockDocumentParser
from backend.approvals import ApprovalError, approve_and_send
from backend.cases import Case, CaseStatus, get_case_store, new_case
from backend.config import FRONTEND_DIR, VERSION, get_settings
from backend.live.session import LiveRelay, case_view
from backend.live.tools import ToolContext
from backend.pipeline import merge_document
from backend.privacy import install_redacting_logging, strip_image_metadata
from backend.schemas import Language
from backend.workspace import get_workspace

settings = get_settings()
install_redacting_logging(settings.log_level.upper())
log = logging.getLogger("hrin_sahayta")

app = FastAPI(title="Hrin Sahayta", version=VERSION)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"}


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/counsellor", include_in_schema=False)
async def counsellor_page() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "counsellor.html")


@app.get("/health")
async def health() -> dict:
    s = get_settings()
    return {
        "status": "ok",
        "version": VERSION,
        "project": s.google_cloud_project,
        "live": {
            "model": s.live_model,
            "region": s.live_location,
            "state": "live" if s.has_google else "unavailable (GOOGLE_CLOUD_PROJECT not set)",
        },
        "docparser": {
            "model": s.flash_model,
            "state": "live" if s.has_google else "fallback (fixtures)",
        },
        "agent_framework": "Google ADK",
        "case_store": get_case_store().backend,
        "retrieval": f"vertex-ai-search:{s.vertex_search_datastore}"
        if s.use_vertex_search
        else "bm25 (local)",
        "bigquery": s.bq_dataset if s.use_bigquery else "off",
        "redaction": "sensitive-data-protection + regex"
        if (s.has_google and s.use_dlp)
        else "regex",
        "voice_note": "cloud-text-to-speech" if s.has_google else "off",
        "workspace": "apps_script"
        if s.has_workspace
        else "not configured (actions recorded, not performed)",
        "counsellor_console": "enabled"
        if s.counsellor_passcode
        else "disabled (COUNSELLOR_PASSCODE not set)",
    }


# ---------------------------------------------------------------------------
# Borrower
# ---------------------------------------------------------------------------


@app.post("/api/cases")
async def open_case(language: Language = Form(default=Language.HINDI)) -> dict:
    case = new_case(language)
    case.log("opened", language.value)
    await get_case_store().put(case)
    return {"case_id": case.case_id, "ref": case.ref, "language": case.language.value}


async def _load(case_id: str) -> Case:
    case = await get_case_store().get(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found or expired.")
    return case


@app.get("/api/cases/{case_id}")
async def read_case(case_id: str) -> dict:
    return case_view(await _load(case_id))


@app.post("/api/cases/{case_id}/document")
async def upload_document(
    case_id: str,
    file: UploadFile = File(...),
    hint: str | None = Form(default=None),
) -> dict:
    case = await _load(case_id)
    mime = (file.content_type or "image/jpeg").lower()
    if mime not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=415, detail="Please send a photo (JPEG, PNG or WebP).")
    image = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(image) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="That photo is too large (10 MB limit).")
    image = strip_image_metadata(image)

    s = get_settings()
    if s.has_google:
        from backend.adapters.gemini import GeminiDocumentParser

        try:
            parsed = await GeminiDocumentParser(s).parse(image, mime_type=mime, hint=hint)
        except AdapterError as exc:
            # Never fall back to the seeded demo parse here: that would analyse
            # someone else's loan as if it were this borrower's.
            log.warning("Gemini document parse failed: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="Could not read that photo just now. Please take it again in good light and resend.",
            ) from exc
        parser_used = "gemini"
    else:
        # Offline development only: the seeded demo parse, clearly labelled.
        parsed = await MockDocumentParser().parse(image, hint=hint)
        parser_used = "mock"
    del image  # never stored

    combined, debt, report = merge_document(case.parsed_document, parsed)

    def mutate(c: Case) -> None:
        c.parsed_document = combined
        c.debt_analysis = debt
        c.compliance_report = report
        c.log("document_parsed", f"{parsed.kind.value} via {parser_used}")

    updated = await get_case_store().update(case_id, mutate)
    insights.record(updated, "document_parsed")
    view = case_view(updated)
    view["parser"] = parser_used
    return view


@app.get("/api/cases/{case_id}/voice-note")
async def voice_note(case_id: str) -> Response:
    """The borrower's rights as an MP3, in their language (Cloud Text-to-Speech).

    The script is assembled from the hand-written phrasebook sentences for the
    rules that actually fired, never generated, plus the disclaimer.
    """
    case = await _load(case_id)
    if case.compliance_report is None:
        raise HTTPException(
            status_code=409, detail="Send a photo of the loan paper or notice first."
        )
    if not get_settings().has_google:
        raise HTTPException(status_code=503, detail="Text-to-Speech is not configured.")
    from backend.explainer.script import build_script, disclaimer_for
    from backend.gcp import GcpError, synthesize

    script, _ = build_script(case.compliance_report, case.language, case.debt_analysis)
    text = f"{script} {disclaimer_for(case.language)}"
    try:
        audio, voice = await synthesize(text, case.language.value)
    except (GcpError, KeyError) as exc:
        raise HTTPException(status_code=502, detail=f"Voice note unavailable: {exc}") from exc
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={
            "Content-Disposition": f'inline; filename="{case.ref}-rights.mp3"',
            "X-Voice": voice,
            "Cache-Control": "private, max-age=600",
        },
    )


@app.websocket("/ws/live/{case_id}")
async def live(websocket: WebSocket, case_id: str) -> None:
    await websocket.accept()
    case = await get_case_store().get(case_id)
    s = get_settings()
    if case is None:
        await websocket.send_json({"type": "error", "message": "Case not found or expired."})
        await websocket.close()
        return
    if not s.has_google:
        await websocket.send_json(
            {
                "type": "error",
                "message": "Gemini Live is not configured (GOOGLE_CLOUD_PROJECT is not set).",
            }
        )
        await websocket.close()
        return
    proto = websocket.headers.get("x-forwarded-proto", "https")
    base = f"{proto}://{websocket.headers.get('host', '')}"
    ctx = ToolContext(
        case_id=case_id, store=get_case_store(), workspace=get_workspace(), public_base_url=base
    )
    relay = LiveRelay(websocket, case, s, ctx)
    try:
        await relay.run()
    finally:
        with contextlib.suppress(Exception):  # already closed by the client
            await websocket.close()


# ---------------------------------------------------------------------------
# Counsellor
# ---------------------------------------------------------------------------


def _check_passcode(passcode: str | None) -> None:
    expected = get_settings().counsellor_passcode
    if not expected:
        raise HTTPException(status_code=503, detail="Counsellor console is disabled.")
    if not passcode or not hmac.compare_digest(passcode, expected):
        raise HTTPException(status_code=401, detail="Wrong passcode.")


@app.get("/api/counsellor/cases")
async def counsellor_list(x_passcode: str | None = Header(default=None)) -> list[dict]:
    _check_passcode(x_passcode)
    return [c.summary() for c in await get_case_store().list(limit=50)]


@app.get("/api/counsellor/cases/{case_id}")
async def counsellor_case(case_id: str, x_passcode: str | None = Header(default=None)) -> dict:
    _check_passcode(x_passcode)
    case = await _load(case_id)
    data = case.model_dump(mode="json")
    # The schedules are for the chart, not the review; keep the payload small.
    if data.get("debt_analysis"):
        data["debt_analysis"].pop("flat_schedule", None)
        data["debt_analysis"].pop("reducing_schedule", None)
    return data


class ApproveRequest(BaseModel):
    approver: str
    body: str | None = None  # the counsellor's edited letter, if they changed it


@app.post("/api/counsellor/cases/{case_id}/approve")
async def counsellor_approve(
    case_id: str, req: ApproveRequest, x_passcode: str | None = Header(default=None)
) -> dict:
    _check_passcode(x_passcode)
    case = await _load(case_id)
    try:
        return await approve_and_send(
            get_case_store(), get_workspace(), case, req.approver, req.body
        )
    except ApprovalError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.post("/api/counsellor/cases/{case_id}/close")
async def counsellor_close(case_id: str, x_passcode: str | None = Header(default=None)) -> dict:
    _check_passcode(x_passcode)

    def mutate(c: Case) -> None:
        c.status = CaseStatus.CLOSED
        c.log("closed")

    if await get_case_store().update(case_id, mutate) is None:
        raise HTTPException(status_code=404, detail="Case not found.")
    return {"closed": True}


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


def run() -> None:  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "backend.main:app", host=settings.host, port=settings.port, log_level=settings.log_level
    )


if __name__ == "__main__":  # pragma: no cover
    run()
