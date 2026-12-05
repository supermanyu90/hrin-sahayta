"""Thin REST clients for the Google Cloud services around the agent.

Sensitive Data Protection (DLP), Cloud Text-to-Speech, BigQuery and Vertex AI
Search, all called over REST with Application Default Credentials (the Cloud
Run service account). REST rather than four more client libraries keeps the
image small and every call visible in one file.

Every function degrades instead of failing the conversation: DLP falls back to
the local regex redaction, BigQuery writes are best-effort, search falls back
to the local BM25 index, and a missing voice note is reported, not invented.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import threading
import time
from typing import Any

import httpx

from backend.config import Settings, get_settings
from backend.privacy import redact

log = logging.getLogger(__name__)

_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
_lock = threading.Lock()
_creds = None


class GcpError(RuntimeError):
    pass


def _token_sync() -> str:
    global _creds
    import google.auth
    from google.auth.transport.requests import Request

    with _lock:
        if _creds is None:
            _creds, _ = google.auth.default(scopes=_SCOPES)
        if not _creds.valid or (_creds.expiry and _creds.expiry.timestamp() - time.time() < 120):
            _creds.refresh(Request())
        return _creds.token


async def _token() -> str:
    return await asyncio.to_thread(_token_sync)


def _headers(token: str, project: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Goog-User-Project": project,
        "Content-Type": "application/json",
    }


async def _post(
    url: str, body: dict[str, Any], settings: Settings, timeout: float = 15.0
) -> dict[str, Any]:
    token = await _token()
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(
            url, json=body, headers=_headers(token, settings.google_cloud_project)
        )
    if r.status_code >= 400:
        raise GcpError(f"{url.split('/')[2]} {r.status_code}: {r.text[:300]}")
    return r.json()


# ---------------------------------------------------------------------------
# Sensitive Data Protection
# ---------------------------------------------------------------------------

DLP_INFO_TYPES = [
    "PHONE_NUMBER",
    "EMAIL_ADDRESS",
    "INDIA_AADHAAR_INDIVIDUAL",
    "INDIA_PAN_INDIVIDUAL",
    "INDIA_GST_INDIVIDUAL",
    "CREDIT_CARD_NUMBER",
    "IBAN_CODE",
    "STREET_ADDRESS",
]


async def redact_texts(texts: list[str], settings: Settings | None = None) -> tuple[list[str], str]:
    """De-identify transcript lines before they are stored. Returns (texts, engine).

    One DLP request per batch (a table with one column), so a whole turn costs
    one call. Any failure falls back to the local regex redaction, which is
    always applied as well: DLP adds coverage, it never removes the floor.
    """
    settings = settings or get_settings()
    local = [redact(t) for t in texts]
    if not settings.has_google or not settings.use_dlp or not texts:
        return local, "regex"
    body = {
        "inspectConfig": {
            "infoTypes": [{"name": n} for n in DLP_INFO_TYPES],
            "minLikelihood": "LIKELY",
        },
        "deidentifyConfig": {
            "infoTypeTransformations": {
                "transformations": [{"primitiveTransformation": {"replaceWithInfoTypeConfig": {}}}]
            }
        },
        "item": {
            "table": {
                "headers": [{"name": "text"}],
                "rows": [{"values": [{"stringValue": t}]} for t in local],
            }
        },
    }
    url = f"https://dlp.googleapis.com/v2/projects/{settings.google_cloud_project}/locations/{settings.dlp_location}/content:deidentify"
    try:
        res = await _post(url, body, settings)
        rows = res["item"]["table"]["rows"]
        return [r["values"][0].get("stringValue", "") for r in rows], "dlp"
    except Exception as exc:  # noqa: BLE001
        log.warning("DLP de-identification failed (%s); regex redaction only", exc)
        return local, "regex"


# ---------------------------------------------------------------------------
# Cloud Text-to-Speech
# ---------------------------------------------------------------------------

#: Bhojpuri has no Google voice; it is written in Devanagari, so a Hindi voice reads it.
TTS_LANGUAGE = {
    "hi": "hi-IN",
    "mr": "mr-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "bho": "hi-IN",
    "en": "en-IN",
}
_voice_cache: dict[str, str] = {}


async def _pick_voice(language_code: str, settings: Settings) -> str | None:
    if language_code in _voice_cache:
        return _voice_cache[language_code]
    token = await _token()
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.get(
            "https://texttospeech.googleapis.com/v1/voices",
            params={"languageCode": language_code},
            headers=_headers(token, settings.google_cloud_project),
        )
    voices = [v["name"] for v in r.json().get("voices", [])] if r.status_code == 200 else []
    preferred = (
        [v for v in voices if "Chirp3-HD" in v] or [v for v in voices if "Chirp" in v] or voices
    )
    name = sorted(preferred)[0] if preferred else None
    if name:
        _voice_cache[language_code] = name
    return name


async def synthesize(
    text: str, language: str, settings: Settings | None = None
) -> tuple[bytes, str]:
    """MP3 bytes and the voice used. Raises GcpError if no voice is available."""
    settings = settings or get_settings()
    code = TTS_LANGUAGE.get(language, "hi-IN")
    voice = await _pick_voice(code, settings)
    if not voice:
        raise GcpError(f"no Text-to-Speech voice for {code}")
    res = await _post(
        "https://texttospeech.googleapis.com/v1/text:synthesize",
        {
            "input": {"text": text[:4800]},
            "voice": {"languageCode": code, "name": voice},
            "audioConfig": {"audioEncoding": "MP3", "speakingRate": 0.95},
        },
        settings,
        timeout=30.0,
    )
    return base64.b64decode(res["audioContent"]), voice


# ---------------------------------------------------------------------------
# BigQuery
# ---------------------------------------------------------------------------


async def bq_query(
    sql: str,
    params: list[dict[str, Any]],
    settings: Settings | None = None,
    max_results: int | None = None,
) -> list[dict[str, Any]]:
    settings = settings or get_settings()
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{settings.google_cloud_project}/queries"
    res = await _post(
        url,
        {
            "query": sql,
            "useLegacySql": False,
            "parameterMode": "NAMED",
            "queryParameters": params,
            "location": settings.bq_location,
            "timeoutMs": 10000,
            **({"maxResults": max_results} if max_results else {}),
        },
        settings,
    )
    fields = [f["name"] for f in res.get("schema", {}).get("fields", [])]
    return [
        {k: c.get("v") for k, c in zip(fields, row["f"], strict=False)}
        for row in res.get("rows", [])
    ]


async def bq_insert(
    table: str, rows: list[dict[str, Any]], settings: Settings | None = None
) -> None:
    settings = settings or get_settings()
    url = (
        f"https://bigquery.googleapis.com/bigquery/v2/projects/{settings.google_cloud_project}"
        f"/datasets/{settings.bq_dataset}/tables/{table}/insertAll"
    )
    res = await _post(url, {"rows": [{"json": r} for r in rows]}, settings)
    if res.get("insertErrors"):
        raise GcpError(f"BigQuery insert errors: {str(res['insertErrors'])[:300]}")


# ---------------------------------------------------------------------------
# Vertex AI Search
# ---------------------------------------------------------------------------


def vertex_search_ids(query: str, top_k: int, settings: Settings | None = None) -> list[str]:
    """Chunk ids from the Vertex AI Search data store, best first. Synchronous."""
    settings = settings or get_settings()
    url = (
        f"https://discoveryengine.googleapis.com/v1/projects/{settings.google_cloud_project}/locations/global"
        f"/collections/default_collection/dataStores/{settings.vertex_search_datastore}"
        "/servingConfigs/default_search:search"
    )
    token = _token_sync()
    r = httpx.post(
        url,
        json={"query": query, "pageSize": top_k},
        headers=_headers(token, settings.google_cloud_project),
        timeout=8.0,
    )
    if r.status_code >= 400:
        raise GcpError(f"Vertex AI Search {r.status_code}: {r.text[:300]}")
    out = []
    for res in r.json().get("results", []):
        doc = res.get("document", {})
        cid = (doc.get("structData") or {}).get("chunk_id") or doc.get("id")
        if cid:
            out.append(cid)
    return out
