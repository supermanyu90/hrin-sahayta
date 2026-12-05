"""Who is talking to Case Assist: the signed-in Gemini Enterprise user, verified.

When Case Assist is registered with an OAuth authorization resource, Gemini
Enterprise asks each user to authorise it once, then sends that user's access
token in the standard ``Authorization: Bearer`` header on every A2A call. (Cloud
Run's own invoker check travels separately in ``X-Serverless-Authorization``,
so the two never collide.)

We verify the token with Google's tokeninfo endpoint and accept it only if

* Google says it is valid and unexpired,
* it was issued to *our* OAuth client (so a token minted for some other app
  cannot be replayed here), and
* the email is verified.

The result is an :class:`Identity`. Whether that person may approve letters is
a separate question answered by the counsellor roster.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass

import httpx

from backend.config import Settings

log = logging.getLogger(__name__)
TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"

_cache: dict[str, tuple[float, Identity | None]] = {}


@dataclass(frozen=True)
class Identity:
    email: str
    verified: bool
    on_roster: bool

    @property
    def can_act(self) -> bool:
        return self.verified and self.on_roster


def bearer(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


async def verify(token: str | None, settings: Settings, fetch=None) -> Identity | None:
    """Return the verified identity behind a user access token, or None."""
    if not token:
        return None
    key = hashlib.sha256(token.encode()).hexdigest()
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        if fetch is None:
            async with httpx.AsyncClient(timeout=8) as client:
                r = await client.get(TOKENINFO, params={"access_token": token})
            info = r.json() if r.status_code == 200 else {}
        else:
            info = await fetch(token)
    except Exception as exc:  # noqa: BLE001
        log.warning("tokeninfo failed (%s)", exc.__class__.__name__)
        return None
    ident = _identity_from(info, settings)
    ttl = min(int(info.get("expires_in", 0) or 0), 600) if ident else 60
    _cache[key] = (time.time() + max(ttl, 30), ident)
    return ident


def _identity_from(info: dict, settings: Settings) -> Identity | None:
    email = (info.get("email") or "").strip().lower()
    if not email or int(info.get("expires_in", 0) or 0) <= 0:
        return None
    client = settings.ge_oauth_client_id
    if client and client not in (info.get("azp"), info.get("aud")):
        log.warning("Rejected a token issued to another OAuth client")
        return None
    verified = str(info.get("email_verified", "")).lower() == "true"
    return Identity(email=email, verified=verified, on_roster=email in settings.counsellor_roster)
