"""Find which Gemini models this project can reach, before deploying.

Run in Cloud Shell (Application Default Credentials are already there):
    python3 deploy/probe_models.py PROJECT_ID
Prints `LIVE_MODEL=...` and `FLASH_MODEL=...` for the first model in each list
that answers, so deploy.sh never ships a model name the project cannot use.
Each probe costs a few hundred tokens (well under one US cent).
"""

from __future__ import annotations

import asyncio
import sys

from google import genai
from google.genai import types

LIVE_CANDIDATES = [
    ("gemini-3.8-live", "asia-south1"),
    ("gemini-live-2.5-flash-native-audio", "asia-south1"),
    ("gemini-3.8-live", "us-central1"),
]
FLASH_CANDIDATES = [
    ("gemini-3.8-flash", "global"),
    ("gemini-3.5-flash", "global"),
    ("gemini-2.5-flash", "global"),
]


async def probe_live(project: str, model: str, location: str) -> bool:
    client = genai.Client(vertexai=True, project=project, location=location)
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"], output_audio_transcription=types.AudioTranscriptionConfig()
    )

    async def once() -> None:
        async with client.aio.live.connect(model=model, config=cfg) as s:
            await s.send_realtime_input(text="Say OK.")
            async for msg in s.receive():
                if msg.server_content and msg.server_content.turn_complete:
                    break

    try:
        await asyncio.wait_for(once(), timeout=40)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  live {model} @ {location}: {str(exc)[:160]}", file=sys.stderr)
        return False


def probe_flash(project: str, model: str, location: str) -> bool:
    client = genai.Client(vertexai=True, project=project, location=location)
    try:
        r = client.models.generate_content(
            model=model,
            contents='Reply with the JSON {"ok": true}',
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_json_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            ),
        )
        return '"ok"' in (r.text or "")
    except Exception as exc:  # noqa: BLE001
        print(f"  flash {model} @ {location}: {str(exc)[:160]}", file=sys.stderr)
        return False


async def main(project: str) -> int:
    live = None
    for m, loc in LIVE_CANDIDATES:
        if await probe_live(project, m, loc):
            live = (m, loc)
            break
    flash = next(((m, loc) for m, loc in FLASH_CANDIDATES if probe_flash(project, m, loc)), None)
    if not live or not flash:
        print("NO_MODEL", file=sys.stderr)
        return 1
    print(
        f"LIVE_MODEL={live[0]}\nLIVE_LOCATION={live[1]}\nFLASH_MODEL={flash[0]}\nFLASH_LOCATION={flash[1]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1])))
