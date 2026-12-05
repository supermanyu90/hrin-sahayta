"""Matching lender names against RBI's registers, deterministically."""

from __future__ import annotations

from backend.registers import Entry, match, normalise

E = [
    Entry("Bank of India", normalise("Bank of India"), "bank", "scheduled"),
    Entry("HDFC Bank Limited", normalise("HDFC Bank Limited"), "bank", "scheduled", "Private"),
    Entry(
        "HDFC Credila Financial Services Limited",
        normalise("HDFC Credila Financial Services Limited"),
        "nbfc",
        "registered",
    ),
    Entry("Bajaj Finance Limited", normalise("Bajaj Finance Limited"), "nbfc", "registered"),
    Entry(
        "Bajaj Housing Finance Limited",
        normalise("Bajaj Housing Finance Limited"),
        "nbfc",
        "registered",
    ),
    Entry(
        "State Bank of India",
        normalise("State Bank of India"),
        "bank",
        "scheduled",
        "SBI & Nationalised",
    ),
    Entry(
        "Au Small Finance Bank Limited",
        normalise("Au Small Finance Bank Limited"),
        "bank",
        "scheduled",
    ),
]


def test_normalise():
    assert normalise("Sahyadri Finserv Pvt. Ltd.") == "sahyadri"
    assert normalise("HDFC Bank Limited") == "hdfc bank"
    assert normalise("State Bank of India") == "state bank india"
    assert normalise("Bank of India") == "bank india"
    assert normalise("SBI") == normalise("State Bank of India")


def test_bank_first_when_asked_for_a_bank():
    assert match(E, "HDFC bank")[0].name == "HDFC Bank Limited"
    assert match(E, "hdfc")[0].kind in {"bank", "nbfc"}
    assert {m.name for m in match(E, "hdfc")} >= {"HDFC Bank Limited"}


def test_exact_beats_longer_names():
    assert match(E, "Bajaj Finance")[0].name == "Bajaj Finance Limited"


def test_sbi_and_small_finance_bank():
    assert match(E, "State Bank of India")[0].kind == "bank"
    assert match(E, "AU Small Finance Bank")[0].name.startswith("Au Small")


def test_generic_words_match_nobody():
    assert match(E, "XYZ bank") == []
    assert match(E, "bank") == []
    assert match(E, "Bank of India")[0].name == "Bank of India"
    assert match(E, "SBI")[0].name == "State Bank of India"


def test_no_match():
    assert match(E, "Sahyadri Finserv") == []
    assert match(E, "") == []
