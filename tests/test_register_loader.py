"""The RBI register loader parses spreadsheets by their headings and the bank page by group."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))
import load_rbi_registers as L  # noqa: E402


def _xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_parsed_by_headings():
    blob = _xlsx(
        [
            ["List of NBFCs registered with RBI as on September 30, 2026"],
            [],
            [
                "Sr. No.",
                "Regional Office",
                "NBFC Name",
                "Address",
                "Regn. No.",
                "Classification",
                "Layer",
            ],
            [
                1,
                "Mumbai",
                "Bajaj Finance Limited",
                "Pune",
                "B-13.00243",
                "Investment and Credit Company",
                "Upper",
            ],
            [2, "Chennai", "Muthoot  Finance   Ltd", "Kochi", "N-16.00167", "ICC", "Upper"],
        ]
    )
    rows = L.parse_xlsx(blob, "registered", None, "RBI test")
    assert [r["name"] for r in rows] == ["Bajaj Finance Limited", "Muthoot Finance Ltd"]
    assert rows[0]["cor_number"] == "B-13.00243" and rows[0]["regional_office"] == "Mumbai"
    assert rows[0]["category"] == "Investment and Credit Company / Upper"
    assert rows[0]["as_of"] == "2026-09-30" and rows[0]["norm_name"] == "bajaj"


def test_bank_page_parsed_by_group():
    html = """<h3>SBI &amp; Nationalised Banks</h3><table><tr><td>Sr.No.</td><td>Name of the Bank</td></tr>
    <tr><td>1.</td><td>State Bank of India</td></tr></table>
    <h3>Domestic Private Sector Banks</h3><table><tr><td>1.</td><td>Axis Bank Limited</td></tr>
    <tr><td>2.</td><td>HDFC Bank Limited</td></tr></table>"""
    banks = L.parse_banks(html, "RBI test")
    assert [(b["category"], b["name"]) for b in banks] == [
        ("SBI & Nationalised Banks", "State Bank of India"),
        ("Domestic Private Sector Banks", "Axis Bank Limited"),
        ("Domestic Private Sector Banks", "HDFC Bank Limited"),
    ]
    assert all(b["kind"] == "bank" for b in banks)


def test_date_from_text():
    assert L.as_of_from("Non Banking Financial Companies September 30, 2026") == "2026-09-30"
