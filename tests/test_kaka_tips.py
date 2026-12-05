"""Kaka's rights tips must restate real corpus chunks: cited or silent, in the UI too."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _corpus_ids() -> set[str]:
    ids = set()
    for f in (ROOT / "backend" / "corpus").glob("*.json"):
        data = json.loads(f.read_text(encoding="utf-8"))
        for c in data.get("chunks", data if isinstance(data, list) else []):
            ids.add(c["chunk_id"])
    return ids


def test_every_tip_points_at_a_corpus_chunk():
    js = (ROOT / "frontend" / "kaka.js").read_text(encoding="utf-8")
    chunks = re.findall(r'chunk: "([^"]+)"', js)
    assert len(chunks) >= 8
    missing = set(chunks) - _corpus_ids()
    assert not missing, f"tips cite chunks that are not in the corpus: {missing}"


def test_every_tip_has_hindi_marathi_and_english():
    js = (ROOT / "frontend" / "kaka.js").read_text(encoding="utf-8")
    block = js[js.index("const TIPS") : js.index("const UI")]
    n = block.count("chunk:")
    for key in ("en:", "hi:", "mr:"):
        assert block.count(key) == n, key


def test_crisis_line_is_tele_manas():
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert 'href="tel:14416"' in html
