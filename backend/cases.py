"""Cases: the record that ties the borrower's call to the counsellor's review.

Stored in Cloud Firestore (collection `cases`) in production, or in memory
when no Google project is configured. What is stored, and what is not:

* Stored: the facts extracted from the documents, the money analysis, the
  compliance report, the drafted letter, the callback, the hand-off, and a
  redacted transcript the counsellor needs to review the case.
* Never stored: the photographs and the audio. Both are parsed in the request
  that carried them and dropped.
* `expire_at` drives a Firestore TTL policy (set up by deploy/deploy.sh), so a
  case is erased automatically after CASE_TTL_DAYS.

The case id is a random bearer token (it is effectively the key to someone's
loan documents); `ref` is the short, human-readable reference read aloud.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from backend.config import Settings, get_settings
from backend.privacy import redact
from backend.schemas import (
    ComplianceReport,
    DebtAnalysis,
    GrievanceLetter,
    Language,
    ParsedDocument,
)

log = logging.getLogger(__name__)

_REF_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L: read aloud safely
MAX_TRANSCRIPT_LINES = 300


def _now() -> datetime:
    return datetime.now(UTC)


class CaseStatus(str, Enum):
    OPEN = "open"
    AWAITING_APPROVAL = "awaiting_approval"
    SENT = "sent"
    HANDED_OFF = "handed_off"
    CLOSED = "closed"


class TranscriptLine(BaseModel):
    role: str  # "borrower" | "agent" | "system"
    text: str
    at: datetime = Field(default_factory=_now)


class CaseEvent(BaseModel):
    kind: str
    detail: str = ""
    at: datetime = Field(default_factory=_now)


class Callback(BaseModel):
    start: datetime
    note: str = ""
    event_id: str | None = None
    performed: bool = False


class Handoff(BaseModel):
    reason: str
    urgency: str = "routine"  # routine | urgent | crisis
    at: datetime = Field(default_factory=_now)
    notified: bool = False


class LenderReply(BaseModel):
    summary: str
    satisfactory: bool
    recorded_by: str
    at: datetime = Field(default_factory=_now)


class Case(BaseModel):
    case_id: str
    ref: str
    language: Language = Language.HINDI
    status: CaseStatus = CaseStatus.OPEN
    created_at: datetime = Field(default_factory=_now)
    expire_at: datetime
    borrower_name: str | None = None
    parsed_document: ParsedDocument | None = None
    debt_analysis: DebtAnalysis | None = None
    compliance_report: ComplianceReport | None = None
    letter: GrievanceLetter | None = None
    letter_doc_url: str | None = None
    callback: Callback | None = None
    handoff: Handoff | None = None
    transcript: list[TranscriptLine] = Field(default_factory=list)
    events: list[CaseEvent] = Field(default_factory=list)
    approved_by: str | None = None
    #: When the approved letter went to the lender; starts the 30-day Ombudsman clock.
    sent_at: datetime | None = None
    lender_reply: LenderReply | None = None

    def log(self, kind: str, detail: str = "") -> None:
        self.events.append(CaseEvent(kind=kind, detail=redact(detail)))

    def add_transcript(self, role: str, text: str, merge: bool = True) -> None:
        text = redact(text.strip())
        if not text:
            return
        # Live transcription can arrive in fragments; join consecutive ones.
        if merge and self.transcript and self.transcript[-1].role == role:
            last = self.transcript[-1]
            joiner = "" if last.text.endswith(" ") or text.startswith(" ") else " "
            last.text = (last.text + joiner + text).strip()
        else:
            self.transcript.append(TranscriptLine(role=role, text=text))
        del self.transcript[:-MAX_TRANSCRIPT_LINES]

    def summary(self) -> dict[str, Any]:
        """What the counsellor list shows."""
        report = self.compliance_report
        return {
            "case_id": self.case_id,
            "ref": self.ref,
            "status": self.status.value,
            "language": self.language.value,
            "created_at": self.created_at.isoformat(),
            "lender": (
                self.parsed_document.loan_facts.lender_name
                if self.parsed_document and self.parsed_document.loan_facts
                else None
            ),
            "violations": len(report.violations) if report else 0,
            "flags": len(report.flags) if report else 0,
            "handoff": self.handoff.model_dump(mode="json") if self.handoff else None,
            "has_letter": self.letter is not None,
        }


def new_case(language: Language, settings: Settings | None = None) -> Case:
    settings = settings or get_settings()
    ref = "HS-" + "".join(secrets.choice(_REF_ALPHABET) for _ in range(5))
    return Case(
        case_id=secrets.token_urlsafe(16),
        ref=ref,
        language=language,
        expire_at=_now() + timedelta(days=settings.case_ttl_days),
    )


class CaseStore:
    async def get(self, case_id: str) -> Case | None: ...
    async def put(self, case: Case) -> None: ...
    async def list(self, limit: int = 50) -> list[Case]: ...

    backend = "unknown"

    async def get_by_ref(self, ref: str) -> Case | None:
        """Look a case up by its spoken reference, e.g. "HS-CKA4Z"."""
        ref = ref.strip().upper().replace(" ", "-")
        if not ref.startswith("HS-"):
            ref = "HS-" + ref.removeprefix("HS")
        for case in await self.list(limit=500):
            if case.ref == ref:
                return case
        return None

    async def update(self, case_id: str, mutate: Callable[[Case], None]) -> Case | None:
        """Read-modify-write. Last writer wins; one borrower owns one case."""
        case = await self.get(case_id)
        if case is None:
            return None
        mutate(case)
        await self.put(case)
        return case


class MemoryCaseStore(CaseStore):
    backend = "memory"

    def __init__(self) -> None:
        self._cases: dict[str, Case] = {}
        self._lock = asyncio.Lock()

    async def get(self, case_id: str) -> Case | None:
        case = self._cases.get(case_id)
        if case and case.expire_at < _now():
            self._cases.pop(case_id, None)
            return None
        return case.model_copy(deep=True) if case else None

    async def put(self, case: Case) -> None:
        async with self._lock:
            self._cases[case.case_id] = case.model_copy(deep=True)

    async def list(self, limit: int = 50) -> list[Case]:
        cases = sorted(self._cases.values(), key=lambda c: c.created_at, reverse=True)
        return [c.model_copy(deep=True) for c in cases[:limit]]


class FirestoreCaseStore(CaseStore):
    backend = "firestore"
    COLLECTION = "cases"

    def __init__(self, settings: Settings) -> None:
        from google.cloud import firestore  # imported lazily: tests never need it

        self._db = firestore.AsyncClient(
            project=settings.google_cloud_project, database=settings.firestore_database
        )
        self._firestore = firestore

    def _doc(self, case_id: str):
        return self._db.collection(self.COLLECTION).document(case_id)

    async def get(self, case_id: str) -> Case | None:
        snap = await self._doc(case_id).get()
        if not snap.exists:
            return None
        case = Case.model_validate(snap.to_dict())
        # TTL deletion can lag by up to a day; never serve an expired case.
        return None if case.expire_at < _now() else case

    async def put(self, case: Case) -> None:
        data = case.model_dump(mode="json")
        # Firestore needs real timestamps for ordering and for the TTL policy.
        data["created_at"] = case.created_at
        data["expire_at"] = case.expire_at
        await self._doc(case.case_id).set(data)

    async def list(self, limit: int = 50) -> list[Case]:
        query = (
            self._db.collection(self.COLLECTION)
            .order_by("created_at", direction=self._firestore.Query.DESCENDING)
            .limit(limit)
        )
        out: list[Case] = []
        async for snap in query.stream():
            try:
                case = Case.model_validate(snap.to_dict())
            except Exception as exc:  # noqa: BLE001 - one bad record must not hide the rest
                log.warning("Skipping unreadable case %s: %s", snap.id, exc)
                continue
            if case.expire_at >= _now():
                out.append(case)
        return out


_store: CaseStore | None = None


def get_case_store() -> CaseStore:
    global _store
    if _store is None:
        settings = get_settings()
        if settings.use_firestore:
            try:
                _store = FirestoreCaseStore(settings)
            except Exception as exc:  # noqa: BLE001
                log.warning("Firestore unavailable (%s); keeping cases in memory", exc)
                _store = MemoryCaseStore()
        else:
            _store = MemoryCaseStore()
    return _store


def set_case_store(store: CaseStore | None) -> None:
    global _store
    _store = store
