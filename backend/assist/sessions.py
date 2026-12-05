"""ADK sessions for Case Assist that survive restarts: Firestore behind memory.

ADK's ``InMemorySessionService`` does the session logic; this subclass loads a
session from Firestore when the instance has not seen it (a cold start or a
second instance), and saves it after each counsellor turn. A Gemini Enterprise
conversation (its A2A ``contextId``) is one ADK session.

Stored in the Firestore collection ``assist_sessions`` with an ``expire_at``
field, so the same TTL policy that erases cases erases these after
``SESSION_TTL_DAYS``. Only the most recent events are kept, which bounds the
document size and how much case data a conversation retains.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from google.adk.sessions import InMemorySessionService, Session

log = logging.getLogger(__name__)
COLLECTION = "assist_sessions"
SESSION_TTL_DAYS = 7
KEEP_EVENTS = 60


class SessionBackend(Protocol):
    async def load(self, key: str) -> str | None: ...
    async def save(self, key: str, data: str) -> None: ...


class MemoryBackend:
    def __init__(self) -> None:
        self.docs: dict[str, str] = {}

    async def load(self, key: str) -> str | None:
        return self.docs.get(key)

    async def save(self, key: str, data: str) -> None:
        self.docs[key] = data


class FirestoreBackend:
    def __init__(self, project: str) -> None:
        from google.cloud import firestore

        self._col = firestore.Client(project=project).collection(COLLECTION)

    async def load(self, key: str) -> str | None:
        snap = await asyncio.to_thread(self._col.document(key).get)
        return snap.to_dict().get("session") if snap.exists else None

    async def save(self, key: str, data: str) -> None:
        doc: dict[str, Any] = {
            "session": data,
            "updated_at": datetime.now(UTC),
            "expire_at": datetime.now(UTC) + timedelta(days=SESSION_TTL_DAYS),
        }
        await asyncio.to_thread(self._col.document(key).set, doc)


def _key(app_name: str, user_id: str, session_id: str) -> str:
    # Firestore ids may not contain "/"; context ids are opaque strings.
    return f"{app_name}~{user_id}~{session_id}".replace("/", "_")[:1400]


class PersistentSessionService(InMemorySessionService):
    def __init__(self, backend: SessionBackend) -> None:
        super().__init__()
        self.backend = backend

    async def get_session(self, *, app_name: str, user_id: str, session_id: str, config=None):
        found = await super().get_session(
            app_name=app_name, user_id=user_id, session_id=session_id, config=config
        )
        if found is not None:
            return found
        try:
            raw = await self.backend.load(_key(app_name, user_id, session_id))
        except Exception as exc:  # noqa: BLE001 - a lost history must not stop the answer
            log.warning("Session load failed (%s); starting fresh", exc.__class__.__name__)
            return None
        if not raw:
            return None
        session = Session.model_validate_json(raw)
        self.sessions.setdefault(app_name, {}).setdefault(user_id, {})[session_id] = session
        return await super().get_session(
            app_name=app_name, user_id=user_id, session_id=session_id, config=config
        )

    async def persist(self, *, app_name: str, user_id: str, session_id: str) -> None:
        session = self.sessions.get(app_name, {}).get(user_id, {}).get(session_id)
        if session is None:
            return
        events = session.events[-KEEP_EVENTS:]
        # Start on a counsellor message, never on an orphaned tool result.
        while events and events[0].author != "user":
            events = events[1:]
        trimmed = session.model_copy(update={"events": events})
        try:
            await self.backend.save(_key(app_name, user_id, session_id), trimmed.model_dump_json())
        except Exception as exc:  # noqa: BLE001
            log.warning("Session save failed (%s)", exc.__class__.__name__)
