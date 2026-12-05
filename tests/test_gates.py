"""The confirmation gate on its own: refusal words, expiry, single use."""

from __future__ import annotations

import pytest

from backend import gates
from backend.gates import Gate, is_refusal


@pytest.mark.parametrize(
    "text, refused",
    [
        ("नहीं", True),
        ("abhi nahi", True),
        ("nako", True),
        ("no, wait", True),
        ("हाँ, कर दो", False),
        ("haan ji", False),
        ("होय", False),
        ("koi problem nahi, kar do", False),  # both: the model, which heard it all, decides
        ("", False),
    ],
)
def test_refusal_words(text, refused):
    assert is_refusal(text) is refused


def test_fragments_join_into_one_utterance():
    g = Gate()
    g.note_agent()
    g.note_borrower("abhi")
    g.note_borrower("nahi")
    assert g.last_borrower_text == "abhi nahi" and is_refusal(g.last_borrower_text)
    g.note_agent()
    g.note_borrower("haan", finished=True)
    assert g.last_borrower_text == "haan"


def test_expired_and_single_use(monkeypatch):
    g = Gate()
    p = g.issue("x")
    g.note_borrower("haan", finished=True)
    t = [0.0]
    monkeypatch.setattr(gates.time, "monotonic", lambda: p.issued + t[0])
    t[0] = gates.TTL_SECONDS + 1
    assert g.check("x", p.confirmation_id) == (False, "expired")
    p = g.issue("x")
    t[0] = 0.0
    monkeypatch.setattr(gates.time, "monotonic", lambda: p.issued + t[0])
    g.note_borrower("haan", finished=True)
    assert g.check("x", p.confirmation_id) == (True, "confirmed")
    assert g.check("x", p.confirmation_id) == (False, "no_matching_request")
