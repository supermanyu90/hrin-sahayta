"""RBI's registers of lenders, for verify_lender: banks and NBFCs, held in memory.

Source data (loaded into BigQuery table ``lender_register`` by
``deploy/load_rbi_registers.py`` from RBI's own downloads):

* List of NBFCs and ARCs registered with the RBI (XLSX)        -> kind=nbfc, status=registered
* List of NBFCs and ARCs whose CoR has been cancelled (XLSX)   -> kind=nbfc, status=cancelled
* List of Scheduled Commercial Banks (rbi.org.in page)         -> kind=bank, status=scheduled

The app reads the whole table once (about ten thousand short rows) and matches
names in memory, so a lookup during a call takes milliseconds instead of a
BigQuery round trip. The copy refreshes every few hours.

Matching is deterministic. Names are normalised (case, punctuation, corporate
suffixes such as "Pvt Ltd" or "Finance" removed), then ranked: exact match, then
every word of the query found in the name, then the name found in the query.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from backend.config import Settings, get_settings

log = logging.getLogger(__name__)
TABLE = "lender_register"
REFRESH_SECONDS = 6 * 3600

_SUFFIXES = re.compile(
    r"\b(private|pvt|limited|ltd|llp|india|co|company|the|finance|finserv|financial|services"
    r"|fincorp|capital|corporation|corp|plc|ag|sa|nbfc|and|of)\b"
)


#: Words that never identify a lender on their own.
GENERIC = {
    "bank",
    "small",
    "credit",
    "housing",
    "gramin",
    "grameena",
    "rural",
    "national",
    "state",
    "cooperative",
    "co",
    "operative",
    "urban",
    "payments",
    "loan",
    "loans",
}
_CORPORATE = re.compile(r"\b(private|pvt|limited|ltd|llp|plc)\b")
#: Short forms people say aloud.
ALIASES = {
    "sbi": "state bank of india",
    "pnb": "punjab national bank",
    "bob": "bank of baroda",
    "boi": "bank of india",
    "ubi": "union bank of india",
    "idbi": "idbi bank",
}


def normalise(name: str) -> str:
    """'Sahyadri Finserv Pvt. Ltd.' -> 'sahyadri'; 'HDFC Bank Limited' -> 'hdfc bank';
    'Bank of India' -> 'bank india' (never just the generic 'bank')."""
    s = " ".join(re.sub(r"[^a-z0-9 ]+", " ", (name or "").lower()).split())
    s = ALIASES.get(s, s)
    core = " ".join(_SUFFIXES.sub(" ", s).split())
    if core and set(core.split()) - GENERIC:
        return core
    # Stripping left only generic words: keep everything but the corporate suffixes.
    light = " ".join(w for w in _CORPORATE.sub(" ", s).split() if w not in {"of", "the", "and"})
    return light or s


@dataclass(frozen=True)
class Entry:
    name: str
    norm: str
    kind: str  # bank | nbfc
    status: str  # scheduled | registered | cancelled
    category: str | None = None
    cor_number: str | None = None
    as_of: str | None = None
    source: str | None = None

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "category": self.category,
            "cor_number": self.cor_number,
            "as_of": self.as_of,
        }


def match(entries: list[Entry], query: str, limit: int = 4) -> list[Entry]:
    q = normalise(query)
    if not q:
        return []
    qw = set(q.split())
    if not qw - GENERIC:
        return []  # "bank" or "small finance" alone identifies nobody
    wants_bank = "bank" in qw
    scored: list[tuple[int, int, Entry]] = []
    for e in entries:
        ew = set(e.norm.split())
        if e.norm == q:
            score = 100
        elif qw and qw <= ew:
            score = 70 - (len(ew) - len(qw))  # fewer extra words = closer
        elif ew and ew <= qw and (ew - GENERIC) and len(e.norm) >= 4:
            score = 50
        else:
            continue
        if wants_bank and e.kind == "bank":
            score += 5
        if e.status == "cancelled":
            score -= 1  # a live registration of the same name ranks first
        scored.append((score, -len(e.name), e))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    seen, out = set(), []
    for _, _, e in scored:
        key = (e.name.lower(), e.status)
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
        if len(out) >= limit:
            break
    return out


class Registers:
    def __init__(self) -> None:
        self.entries: list[Entry] = []
        self.loaded_at = 0.0
        self._lock = asyncio.Lock()

    async def ensure(self, settings: Settings | None = None) -> list[Entry]:
        settings = settings or get_settings()
        if self.entries and time.monotonic() - self.loaded_at < REFRESH_SECONDS:
            return self.entries
        async with self._lock:
            if self.entries and time.monotonic() - self.loaded_at < REFRESH_SECONDS:
                return self.entries
            from backend.gcp import bq_query

            sql = (
                "SELECT name, norm_name, kind, status, category, cor_number, "
                "CAST(as_of AS STRING) AS as_of, source "
                f"FROM `{settings.google_cloud_project}.{settings.bq_dataset}.{TABLE}`"
            )
            rows = await bq_query(sql, [], settings, max_results=50000)
            self.entries = [
                Entry(
                    name=r["name"],
                    norm=r.get("norm_name") or normalise(r["name"]),
                    kind=r.get("kind") or "nbfc",
                    status=r.get("status") or "registered",
                    category=r.get("category"),
                    cor_number=r.get("cor_number"),
                    as_of=r.get("as_of"),
                    source=r.get("source"),
                )
                for r in rows
                if r.get("name")
            ]
            self.loaded_at = time.monotonic()
            log.info("Lender register loaded: %d entries", len(self.entries))
            return self.entries


_REGISTERS = Registers()


def get_registers() -> Registers:
    return _REGISTERS
