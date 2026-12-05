"""Gemini on Google Cloud (Gemini Enterprise Agent Platform / Vertex AI).

Two jobs, both carried over from Hrin Vidhi with the same contracts:

* `GeminiDocumentParser` — vision extraction of a loan paper or a recovery
  notice into the typed `DocumentExtraction`, held to the same
  `VISION_SYSTEM_PROMPT` as before (extract only what is present, never guess).
* `GeminiLLM` — prose tightening over a deterministic draft. Its output is
  still verified by `grievance/drafter._verify`, whichever model wrote it.

Authentication is Application Default Credentials: the Cloud Run service
account in production. There is no API key anywhere in Hrin Sahayta.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Literal

from backend.adapters.base import LLM, AdapterError, DocumentParser, with_timeout
from backend.adapters.docparser import VISION_SYSTEM_PROMPT
from backend.config import Settings
from backend.schemas import DocumentExtraction, ParsedDocument

log = logging.getLogger(__name__)


@lru_cache(maxsize=4)
def vertex_client(project: str, location: str, timeout_s: float = 50.0):
    """One client per (project, location); the SDK client is reusable."""
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise AdapterError("gemini", "google-genai is not installed", recoverable=False) from exc
    return genai.Client(
        vertexai=True,
        project=project,
        location=location,
        http_options=types.HttpOptions(
            # One attempt gets most of the budget: a vision read on a Gemini 3
            # model can take 20-30 s, and a 25 s per-attempt cap turned slow
            # successes into timeouts in the first live test.
            timeout=int(timeout_s * 1000),
            retry_options=types.HttpRetryOptions(
                attempts=2, initial_delay=0.5, max_delay=2.0, http_status_codes=[500, 502, 503, 504]
            ),
        ),
    )


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    body = stripped[3:]
    if "\n" in body:
        first, _, rest = body.partition("\n")
        if first.strip().lower() in ("", "json"):
            body = rest
    if body.rstrip().endswith("```"):
        body = body.rstrip()[:-3]
    return body.strip()


class GeminiDocumentParser(DocumentParser):
    provider = "gemini"

    def __init__(self, settings: Settings) -> None:
        if not settings.google_cloud_project:
            raise AdapterError(self.provider, "GOOGLE_CLOUD_PROJECT is not set", recoverable=False)
        self._project = settings.google_cloud_project
        self._location = settings.flash_location
        self._model = settings.flash_model
        self._timeout = settings.provider_timeout_seconds

    async def parse(
        self, image: bytes, *, mime_type: str = "image/jpeg", hint: str | None = None
    ) -> ParsedDocument:
        from google.genai import types

        client = vertex_client(self._project, self._location, self._timeout - 5)
        prompt = (
            "Extract every fact this document actually shows. Leave anything you "
            "cannot read as null.\n"
            f"Document hint from the user: {hint or 'none given'}."
        )
        try:
            response = await with_timeout(
                client.aio.models.generate_content(
                    model=self._model,
                    contents=[types.Part.from_bytes(data=image, mime_type=mime_type), prompt],
                    config=types.GenerateContentConfig(
                        system_instruction=VISION_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_json_schema=DocumentExtraction.model_json_schema(),
                        temperature=0,
                        # Reading printed fields off a page needs little reasoning;
                        # the default thinking level made reads take over 40 s.
                        thinking_config=types.ThinkingConfig(
                            thinking_level=types.ThinkingLevel.LOW
                        ),
                    ),
                ),
                self._timeout,
                self.provider,
                "vision extraction",
            )
            raw = _strip_code_fence(response.text or "")
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterError(self.provider, f"vision extraction failed: {exc}") from exc
        try:
            extraction = DocumentExtraction.model_validate_json(raw)
        except Exception as exc:
            raise AdapterError(self.provider, f"model returned off-schema JSON: {exc}") from exc
        return ParsedDocument.from_extraction(extraction, provider=self.provider)


class GeminiLLM(LLM):
    provider = "gemini"

    def __init__(self, settings: Settings) -> None:
        if not settings.google_cloud_project:
            raise AdapterError(self.provider, "GOOGLE_CLOUD_PROJECT is not set", recoverable=False)
        self._project = settings.google_cloud_project
        self._location = settings.flash_location
        self._model = settings.flash_model
        self._timeout = settings.provider_timeout_seconds

    async def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 2048,
        effort: Literal["low", "medium", "high"] = "medium",
    ) -> str:
        from google.genai import types

        client = vertex_client(self._project, self._location)
        try:
            response = await with_timeout(
                client.aio.models.generate_content(
                    model=self._model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system or None, max_output_tokens=max_tokens
                    ),
                ),
                self._timeout,
                self.provider,
                "completion",
            )
            text = (response.text or "").strip()
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterError(self.provider, f"completion failed: {exc}") from exc
        if not text:
            raise AdapterError(self.provider, "model returned empty text")
        return text
