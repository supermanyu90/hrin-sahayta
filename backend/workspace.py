"""Google Workspace actions, performed by an Apps Script web app.

Why Apps Script: on a personal Gmail account a Cloud Run service account cannot
own Google Docs (service accounts have no Drive storage) and cannot use Google
Chat webhooks. An Apps Script web app deployed "execute as me" runs as the
account owner, so the letter lands in their own Drive, the callback in their own
Calendar, and mail goes out from their own Gmail — still entirely Google.

The web app is in apps_script/Code.gs. Every call carries a shared secret.
Without APPS_SCRIPT_URL / APPS_SCRIPT_SECRET the actions are recorded on the
case but not performed, and the response says `performed: false` so the UI and
the agent never claim otherwise.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from backend.config import Settings, get_settings

log = logging.getLogger(__name__)


class WorkspaceError(RuntimeError):
    pass


class Workspace:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def enabled(self) -> bool:
        return self.settings.has_workspace

    async def _call(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": True, "performed": False, "reason": "Apps Script not configured"}
        body = {"secret": self.settings.apps_script_secret, "action": action, "payload": payload}
        try:
            # Apps Script answers a POST with a 302 to the result; following it
            # (as a GET) is the documented way to read the response.
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                resp = await client.post(self.settings.apps_script_url, json=body)
            data = resp.json()
        except Exception as exc:
            log.warning("Apps Script %s failed: %s", action, exc)
            raise WorkspaceError(f"{action} failed: {exc}") from exc
        if not data.get("ok"):
            raise WorkspaceError(f"{action} refused: {data.get('error', 'unknown error')}")
        data["performed"] = True
        return data

    async def create_letter(
        self, ref: str, subject: str, body: str, summary: str
    ) -> dict[str, Any]:
        return await self._call(
            "createLetter", {"ref": ref, "subject": subject, "body": body, "summary": summary}
        )

    async def book_callback(
        self, ref: str, start_iso: str, minutes: int, note: str
    ) -> dict[str, Any]:
        return await self._call(
            "bookCallback", {"ref": ref, "start": start_iso, "minutes": minutes, "note": note}
        )

    async def send_letter(
        self, ref: str, subject: str, body: str, doc_url: str | None
    ) -> dict[str, Any]:
        return await self._call(
            "sendLetter",
            {
                "ref": ref,
                "to": self.settings.lender_demo_email,
                "subject": subject,
                "body": body,
                "docUrl": doc_url,
            },
        )

    async def notify_handoff(
        self, ref: str, reason: str, urgency: str, link: str
    ) -> dict[str, Any]:
        return await self._call(
            "notifyHandoff",
            {
                "ref": ref,
                "to": self.settings.counsellor_email,
                "reason": reason,
                "urgency": urgency,
                "link": link,
            },
        )


def get_workspace() -> Workspace:
    return Workspace()
