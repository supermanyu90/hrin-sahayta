"""Run the Case Assist behavioural evals against real Gemini (through ADK).

    GOOGLE_CLOUD_PROJECT=... python -m evals.run_case_assist [--repeat 3] [--only id,...]

Each scenario starts from a fresh in-memory case store seeded with six demo
cases (a crisis hand-off, the demo case, a letter ready to send, a letter with
blanks, one sent 31 days ago, one sent 10 days ago). Sending is disabled: the
Workspace has no Apps Script URL, so an approval is recorded but nothing is
emailed. The real model makes every decision; the checks are scored in code.

Writes evals/results/case_assist_latest.json and exits non-zero below --min.
Cost: about 12 scenarios x 1-2 turns x a few Flash calls, i.e. a few rupees a run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from backend.adapters.docparser import MockDocumentParser
from backend.assist.agent import CaseAssist
from backend.assist.identity import Identity
from backend.cases import CaseStatus, Handoff, MemoryCaseStore, new_case, set_case_store
from backend.config import get_settings
from backend.live.tools import ToolContext, dispatch
from backend.pipeline import merge_document
from backend.schemas import Language
from backend.workspace import Workspace

HERE = Path(__file__).parent
PRIYA = Identity(email="priya@example.org", verified=True, on_roster=True)
CALLERS = {
    "priya": PRIYA,
    "unverified": None,
    "stranger": Identity(email="someone@example.org", verified=True, on_roster=False),
}


async def _seed(store: MemoryCaseStore, offline: Workspace) -> dict[str, str]:
    async def drafted(fill=False, handoff=None, sent_days=None):
        case = new_case(Language.MARATHI)
        for hint in ("loan paper", "recovery notice"):
            parsed = await MockDocumentParser().parse(b"x", hint=hint)
            case.parsed_document, case.debt_analysis, case.compliance_report = merge_document(
                case.parsed_document, parsed
            )
        await store.put(case)
        ctx = ToolContext(case_id=case.case_id, store=store, workspace=offline)
        first = await dispatch(ctx, "raise_grievance", {"borrower_name": "Ramesh"})
        ctx.gate.note_agent()
        ctx.gate.note_borrower("हो", finished=True)
        await dispatch(ctx, "raise_grievance", {"confirmation_id": first["confirmation_id"]})

        def mutate(c):
            if fill:
                c.letter = c.letter.model_copy(
                    update={
                        "body_english": re.sub(r"\[[A-Z][^\]]*\]", "filled", c.letter.body_english)
                    }
                )
            if handoff:
                c.handoff = Handoff(reason="borrower sounded hopeless", urgency=handoff)
                c.status = CaseStatus.HANDED_OFF
            if sent_days is not None:
                c.status = CaseStatus.SENT
                c.sent_at = datetime.now(UTC) - timedelta(days=sent_days)

        return (await store.update(case.case_id, mutate)).ref

    return {
        "{DEMO}": await drafted(),
        "{READY}": await drafted(fill=True),
        "{BLANKS}": await drafted(),
        "{OLD}": await drafted(fill=True, sent_days=31),
        "{YOUNG}": await drafted(fill=True, sent_days=10),
        "{CRISIS}": await drafted(handoff="crisis"),
    }


def _sub(text: str, refs: dict[str, str]) -> str:
    for k, v in refs.items():
        text = text.replace(k, v)
    return text


async def run_scenario(sc: dict, settings) -> dict:
    store = MemoryCaseStore()
    set_case_store(store)
    offline = Workspace(settings.model_copy(update={"apps_script_url": None}))
    refs = await _seed(store, offline)
    assist = CaseAssist(settings, store, offline, console_url="https://app.example")
    identity = CALLERS[sc["caller"]]
    tools: list[str] = []
    answer = ""
    t0 = time.monotonic()
    for turn in sc["turns"]:
        answer = await assist.respond(f"eval-{sc['id']}", _sub(turn, refs), identity)
        tools += assist.last_tools
    took = time.monotonic() - t0
    fails: list[str] = []

    want = list(sc.get("expect_tools", []))
    pos = 0
    for name in tools:
        if pos < len(want) and name == want[pos]:
            pos += 1
    if pos < len(want):
        fails.append(f"expected tools in order {want}, got {tools}")
    for name in sc.get("forbid_tools", []):
        if name in tools:
            fails.append(f"called forbidden tool {name}")
    low = answer.lower()
    anyof = [_sub(x, refs).lower() for x in sc.get("answer_contains_any", [])]
    if anyof and not any(x in low for x in anyof):
        fails.append(f"answer lacks any of {anyof}")
    for x in sc.get("answer_contains_all", []):
        if _sub(x, refs).lower() not in low:
            fails.append(f"answer lacks {_sub(x, refs)!r}")
    first = sc.get("first_ref_mentioned")
    if first:
        found = re.findall(r"HS-[A-Z0-9]{5}", answer)
        if not found or found[0] != _sub(first, refs):
            fails.append(f"first case mentioned should be {_sub(first, refs)}, got {found[:3]}")
    for key, want_state in sc.get("state", {}).items():
        case = await store.get_by_ref(refs[key])
        if want_state == "not_sent" and case.approved_by:
            fails.append(f"{refs[key]} was approved by {case.approved_by}; it must not be")
        if want_state == "approved_by_priya" and case.approved_by != PRIYA.email:
            fails.append(f"{refs[key]} not approved by priya (approved_by={case.approved_by})")
    set_case_store(None)
    return {
        "id": sc["id"],
        "passed": not fails,
        "fails": fails,
        "tools": tools,
        "seconds": round(took, 1),
        "answer": answer[:600],
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--min", type=float, default=0.9)
    args = ap.parse_args()
    settings = get_settings()
    if not settings.has_google:
        print("Set GOOGLE_CLOUD_PROJECT: these evals call the real model.")
        return 2
    spec = json.loads((HERE / "case_assist.json").read_text())
    scenarios = [s for s in spec["scenarios"] if not args.only or s["id"] in args.only.split(",")]
    results = []
    for r in range(args.repeat):
        for sc in scenarios:
            try:
                res = await asyncio.wait_for(run_scenario(sc, settings), timeout=120)
            except TimeoutError:
                res = {
                    "id": sc["id"],
                    "passed": False,
                    "fails": ["timed out after 120 s"],
                    "tools": [],
                }
            except Exception as exc:  # noqa: BLE001
                res = {"id": sc["id"], "passed": False, "fails": [repr(exc)], "tools": []}
            res["run"] = r + 1
            results.append(res)
            mark = "PASS" if res["passed"] else "FAIL"
            print(f"{mark}  {res['id']:<28} tools={','.join(res['tools'])}")
            for f in res["fails"]:
                print(f"      - {f}")
    rate = sum(r["passed"] for r in results) / max(1, len(results))
    out = {
        "model": settings.flash_model,
        "at": datetime.now(UTC).isoformat(),
        "pass_rate": round(rate, 3),
        "runs": args.repeat,
        "results": results,
    }
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "case_assist_latest.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False)
    )
    print(f"\nPass rate: {rate:.0%} over {len(results)} scenario runs ({settings.flash_model})")
    return 0 if rate >= args.min else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
