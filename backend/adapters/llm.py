"""LLM completion.

The LLM is the *least* load-bearing adapter in this system, by design. Every
borrower-facing artefact — the rights script, the grievance letter — is built
from a deterministic template populated by the rules engine, and the LLM only
smooths the prose. That is why `MockLLM` returning templated text is an honest
mock rather than a fake: in DEMO_MODE the pipeline produces the same factual
content it would with a key set, just less fluently worded.
"""

from __future__ import annotations

import logging
import re
from typing import Literal

from backend.adapters.base import LLM

log = logging.getLogger(__name__)

#: Callers tag prompts with `TASK: <name>` on the first line so the mock can
#: dispatch. Real adapters ignore the tag — it reads as ordinary instruction.
_TASK_RE = re.compile(r"^\s*TASK:\s*([a-z_]+)\s*$", re.MULTILINE)


def extract_task(prompt: str) -> str | None:
    match = _TASK_RE.search(prompt)
    return match.group(1) if match else None


class MockLLM(LLM):
    """Deterministic, offline stand-in.

    For every task the pipeline defines, the caller passes a pre-rendered
    deterministic draft under a `DRAFT:` marker. The mock returns that draft
    unchanged — the LLM's only job in the real path is to tighten it, so
    returning it verbatim is a faithful no-op rather than invented content.
    """

    provider = "mock"

    DRAFT_MARKER = "DRAFT:"

    async def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 2048,
        effort: Literal["low", "medium", "high"] = "medium",
    ) -> str:
        task = extract_task(prompt)
        draft = self._extract_draft(prompt)
        if draft is not None:
            log.debug("MockLLM returning caller draft verbatim (task=%s)", task)
            return draft
        log.warning(
            "MockLLM got no DRAFT block (task=%s); returning an explicit placeholder "
            "rather than inventing text",
            task,
        )
        return (
            "[This section could not be drafted offline. Run with GOOGLE_CLOUD_PROJECT set, "
            "or fill it in by hand before sending.]"
        )

    def _extract_draft(self, prompt: str) -> str | None:
        index = prompt.find(self.DRAFT_MARKER)
        if index == -1:
            return None
        return prompt[index + len(self.DRAFT_MARKER) :].strip() or None
