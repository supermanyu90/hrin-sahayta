"""Confirmation gates enforced in code, not in the prompt.

An action that changes the outside world on the borrower's behalf (drafting
the complaint, booking a callback) takes two tool calls:

1. The first call returns a read-back and a one-time ``confirmation_id``.
   Nothing is done.
2. The second call must carry that id, and it is honoured only if

   * the id was issued for this action in this conversation and is unused,
   * it was issued less than ``TTL_SECONDS`` ago,
   * the borrower has actually spoken since it was issued (so the model cannot
     ask and answer its own question in one turn), and
   * what the borrower last said is not a refusal.

The model still judges whether the reply was a yes; these checks make sure it
cannot skip asking, and that a clear "no" stops the action whatever the model
does. Typed text from the fallback box counts as speech.
"""

from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

TTL_SECONDS = 600

# Words that mean "no / wait / stop" in the helpline's languages, in Devanagari
# and in the romanised spellings that speech recognition produces.
REFUSALS = {
    # English
    "no",
    "not",
    "don't",
    "dont",
    "wait",
    "stop",
    "cancel",
    "later",
    "nope",
    # Hindi / Bhojpuri
    "नहीं",
    "नही",
    "नहि",
    "मत",
    "रुको",
    "रुकिए",
    "ना",
    "नाहीं",
    "बाद",
    "nahi",
    "nahin",
    "nai",
    "mat",
    "ruko",
    "rukiye",
    "na",
    "baad",
    # Marathi
    "नको",
    "नाही",
    "थांबा",
    "नंतर",
    "nako",
    "thamba",
    "nantar",
}
AFFIRMATIONS = {
    "yes",
    "yeah",
    "yep",
    "ok",
    "okay",
    "sure",
    "please",
    "go",
    "हाँ",
    "हां",
    "हा",
    "जी",
    "ठीक",
    "करो",
    "करिए",
    "कर",
    "चलेगा",
    "बिल्कुल",
    "haan",
    "han",
    "ha",
    "ji",
    "theek",
    "thik",
    "karo",
    "kariye",
    "kar",
    "chalega",
    "bilkul",
    "होय",
    "हो",
    "बरोबर",
    "चालेल",
    "hoy",
    "ho",
    "barobar",
    "chalel",
}
_WORD = re.compile(r"[\wऀ-ॿ']+", re.UNICODE)


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text or "")]


def is_refusal(text: str) -> bool:
    """A refusal word with no affirmation alongside it.

    "nahi" alone is a no; "koi problem nahi, kar do" has both and is left to
    the model, which heard the whole sentence.
    """
    ws = set(words(text))
    return bool(ws & REFUSALS) and not (ws & AFFIRMATIONS)


@dataclass
class Pending:
    action: str
    confirmation_id: str
    heard_at: int
    issued: float
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class Gate:
    """Per-conversation record of what the borrower said and what awaits a yes."""

    heard: int = 0
    last_borrower_text: str = ""
    _agent_spoke: bool = True
    pending: dict[str, Pending] = field(default_factory=dict)

    # The relay feeds these as transcription arrives.
    def note_borrower(self, text: str, finished: bool = False) -> None:
        if not text or not text.strip():
            return
        if self._agent_spoke:
            self.last_borrower_text = ""
            self._agent_spoke = False
        if finished:
            self.last_borrower_text = text.strip()
        else:
            self.last_borrower_text = (self.last_borrower_text + " " + text.strip()).strip()
        self.heard += 1

    def note_agent(self) -> None:
        self._agent_spoke = True

    def issue(self, action: str, **detail: Any) -> Pending:
        p = Pending(
            action=action,
            confirmation_id=secrets.token_hex(3),
            heard_at=self.heard,
            issued=time.monotonic(),
            detail=detail,
        )
        self.pending[action] = p
        return p

    def check(self, action: str, confirmation_id: str | None) -> tuple[bool, str]:
        p = self.pending.get(action)
        if p is None or not confirmation_id or confirmation_id.strip() != p.confirmation_id:
            return False, "no_matching_request"
        if time.monotonic() - p.issued > TTL_SECONDS:
            self.pending.pop(action, None)
            return False, "expired"
        if self.heard <= p.heard_at:
            return False, "borrower_not_heard_yet"
        if is_refusal(self.last_borrower_text):
            self.pending.pop(action, None)
            return False, "borrower_refused"
        self.pending.pop(action, None)
        return True, "confirmed"


REFUSAL_INSTRUCTIONS = {
    "no_matching_request": (
        "Call this tool first WITHOUT confirmation_id to get a read-back and an id, read it back, "
        "ask the borrower, and call again with that id only after they answer."
    ),
    "expired": "The read-back is too old. Read it back again and ask again.",
    "borrower_not_heard_yet": (
        "You have not heard the borrower answer since the read-back. Ask the question and wait "
        "for their reply before calling again."
    ),
    "borrower_refused": (
        "The borrower said no or asked to wait. Do NOT do it. Acknowledge, and ask what they "
        "would like instead."
    ),
}
