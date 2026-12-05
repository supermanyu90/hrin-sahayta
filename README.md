# Hrin Sahayta · ऋण सहायता

**A real-time voice agent for borrowers in India, built only on Google Cloud.**

A borrower who took a small loan (from a microfinance lender, an NBFC, a loan app or a BNPL service)
and is being pressured by recovery agents opens the app and **talks**, in Hindi, Marathi, Tamil,
Telugu, Bhojpuri or English, or any mix of them. **Gemini Live** listens and answers in their language.
They can interrupt at any time. The agent asks for a photo of the loan paper and works out the true
cost of the loan. It explains which RBI rules were broken, naming the source each time, and drafts
a complaint to the lender's Nodal Officer as a **Google Doc**. It books a paralegal callback in
**Google Calendar**. **Nothing is sent until a person approves it** in the counsellor console.

> Information and drafts, not legal advice. Every answer says so.

**Live demo:** <https://hrin-sahayta-635650859046.asia-south1.run.app>. It runs Gemini 3.8 Live
in asia-south1 (Mumbai). Use Chrome on a phone or laptop, and allow the microphone.

Hrin Sahayta is the Google Cloud successor to
[Hrin Vidhi](https://github.com/supermanyu90/hrin-vidhi). It reuses Hrin Vidhi's tested,
deterministic core unchanged:

- the finance engine (flat-rate quote → true APR)
- the 10 compliance rules
- the corpus of 31 cited legal summaries
- the six-language phrasebook

What changed is everything around that core. It now runs on Google services alone.

## How it works

```
Borrower's phone (PWA)                 Cloud Run · asia-south1 (Mumbai)                Google
─────────────────────                  ─────────────────────────────────                ──────
mic 16 kHz PCM  ── WebSocket ──▶  LiveRelay ──── bidi stream ─────────────▶  Gemini Live (native audio)
speaker 24 kHz  ◀───────────────          ◀── audio, transcripts, tool calls ──
photo ── POST /document ──────▶  Gemini Flash (vision → typed LoanFacts)  ──▶  Gemini on Vertex AI
                                 finance engine · rules · citation gates   (deterministic, tested)
                                 tools ─┬─ Firestore (case record, TTL)
                                        └─ Apps Script web app ─▶ Docs · Calendar · Gmail
Counsellor console ── passcode ─▶ review · edit · approve ─────────────────▶ email with PDF letter
```

**The voice agent** is built on Google's **Agent Development Kit (ADK)**: an ADK `Agent` with seven
function tools, run in bidirectional streaming mode against Gemini Live (`backend/live/session.py`).

**The voice agent's tools** (`backend/live/tools.py`):

| Tool | What it does |
|---|---|
| `get_document_findings` | Returns the true cost and every rule broken, each with its source, plus hand-written sentences in the borrower's language |
| `calculate_true_cost` | Runs the same finance engine on loan numbers the borrower says out loud |
| `search_rights` | Grounded answers from the legal corpus, retrieved by **Vertex AI Search** and gated by the same citation checks. It declines anything the corpus does not cover |
| `verify_lender` | Checks the lender against an NBFC register table in **BigQuery** (a labelled sample; it tells the borrower to confirm on rbi.org.in) |
| `raise_grievance` | Drafts the letter as a Google Doc. It needs the borrower's spoken yes, and it only drafts |
| `book_callback` | Books the next weekday slot in Google Calendar (IST) |
| `handoff_to_human` | Hands the case to a person and emails the counsellor. Crisis cases also get the Tele-MANAS helpline (14416) |

**Guardrails.** These are enforced in code, not only in the prompt:

- Every legal claim comes from a tool result that carries its source.
- The letter is drafted from the rules engine's findings only.
- Every action reports `performed: false` when it was recorded but not carried out, and the agent is told not to claim otherwise.
- A person approves before anything is sent.
- Photos and audio are never stored, and cases expire automatically via a Firestore time-to-live (TTL) policy.
- Transcripts pass through **Sensitive Data Protection** (Aadhaar, PAN, phone, email, card and
  account numbers, addresses) before they are saved, with a local regex redaction as the floor.

**Around the agent:**

- **Voice note:** a rights voice note in the borrower's language from **Cloud Text-to-Speech**
  (`/api/cases/{id}/voice-note`). It is spoken from the hand-written phrasebook, never generated.
- **Insights:** anonymised case events (rules fired, money figures, hand-off urgency; no names or ids)
  stream to **BigQuery** for a **Data Studio** (formerly Looker Studio) dashboard:
  [Hrin Sahayta insights](https://datastudio.google.com/reporting/293b46cf-8830-4b9b-820c-cc43a849f70b)
  (private to the owner; it reads BigQuery with the owner's credentials, so share it with care).
- **Checks:** `bash deploy/check.sh` (read-only) reports BigQuery rows, Vertex AI Search fallbacks,
  latency samples and prints the Data Studio link.
- **Latency:** each turn's reply latency is logged and becomes a **Cloud Monitoring**
  distribution (p50/p95) through the log-based metric `turn_latency_ms`.

## Case Assist in Gemini Enterprise

Counsellors and paralegals don't need a separate tool. **Case Assist** (`backend/assist/`) is an
**ADK** agent (Gemini 3.8 Flash) published in **Gemini Enterprise** over A2A (v0.3). It reads and
acts on the same Firestore cases the voice agent writes. A counsellor can ask:

- "What needs my attention today?" Crisis hand-offs first, then letters awaiting approval, then
  complaints due for the RBI Ombudsman.
- "Summarise HS-CKA4Z". True cost, rules broken with sources, what the borrower asked for.
- "Can an agent call the borrower's employer?" Answered from the legal corpus with sources.
- "Preview the letter for HS-CKA4Z" → "Yes, send it" (in the next message).
- "Which complaints are due for the Ombudsman?" / "Draft the Ombudsman complaint for HS-…".

**Enforced in code, not in the prompt**

| Rule | Where |
|---|---|
| Acting needs the signed-in Gemini Enterprise user: OAuth token verified with Google, issued to our client, email on the counsellor roster | `assist/identity.py`, `assist/agent.py` |
| Approval is two-step: `preview_approval` returns an id bound to the person, the exact letter text and the turn; `approve_and_send` accepts it only in a *later* message | `assist/agent.py` |
| A letter with `[BLANKS]` never leaves | `approvals.py` |
| Every approval is audited (BigQuery `approval_audit` + structured log) | `audit.py` |
| Ombudsman eligibility is date arithmetic (30 days, or an unsatisfactory reply) | `assist/ombudsman.py` |
| Voice agent: drafting a complaint or booking a callback is two-step; the second call is refused unless the borrower spoke since and did not say no | `gates.py`, `live/tools.py` |

Conversations are ADK sessions stored in Firestore (`assist_sessions`, TTL 7 days), so a restart
or a second instance continues the same conversation. The RBI corpus data store is also connected
to the Gemini Enterprise app, so counsellors can search it natively.

**Evals.** `python -m evals.run_case_assist --repeat 2` runs 12 scripted multi-turn scenarios
against real Gemini (triage order, two-turn approval, refusing to send in one breath, blanks,
unverified and unrostered users, prompt injection, rule lookup with sources, Ombudsman timing) and
scores them in code. Sending is disabled during evals.

```bash
bash deploy/deploy_assist.sh                                       # private service + agent card
APP_ID=<app-id> bash deploy/register_agent.sh                      # agents.create (A2A)
CLIENT_ID=<oauth-client-id> APP_ID=<app-id> bash deploy/setup_ge_oauth.sh   # user identity
```

## Google services used

Gemini Live API (native audio), Agent Development Kit (ADK), Gemini Flash, Gemini Enterprise
(custom A2A agent with OAuth, connected data store), Vertex AI / Gemini Enterprise Agent Platform, Vertex AI Search, BigQuery,
Looker Studio, Sensitive Data Protection, Cloud Text-to-Speech, Cloud Monitoring,
Cloud Run, Cloud Build, Artifact Registry, Firestore, Secret Manager, Cloud Logging,
Cloud Billing budgets, and Google Apps Script (Docs, Calendar, Drive and Gmail via MailApp).

There are no API keys anywhere in the code. Everything authenticates with the Cloud Run service account.

## Deploy (Cloud Shell, about 10 minutes)

```bash
git clone https://github.com/supermanyu90/hrin-sahayta && cd hrin-sahayta
gcloud config set project YOUR_PROJECT_ID
bash deploy/deploy.sh
```

The script:

- enables the APIs it needs
- creates Firestore in Mumbai with a TTL policy
- creates a least-privilege service account
- generates the counsellor passcode and the Apps Script secret in Secret Manager
- sets a **US$100 budget alert at 25/50/90%**, counting spend before credits
- **probes which Gemini models your project can reach**
- deploys to Cloud Run with `min-instances 0`, so there is no idle charge

### Workspace actions (Apps Script, about 5 minutes, once)

1. Open <https://script.google.com>, create a project, and paste `apps_script/Code.gs`.
   In Project Settings, tick "Show appsscript.json" and paste `apps_script/appsscript.json`.
2. Set `GCP_PROJECT` at the top of `Code.gs` to your project ID, then run `setup` once from the
   editor and authorise it. It reads the shared secret straight from Secret Manager, so you never
   copy it by hand.
3. Deploy → New deployment → Web app → Execute as **Me**, access **Anyone** → authorise.
4. Re-run the deploy with the web app URL:
   `APPS_SCRIPT_URL=https://script.google.com/macros/s/…/exec bash deploy/deploy.sh`

Letters are emailed to `LENDER_DEMO_EMAIL`, which defaults to your own address, **never a real lender**.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q                                    # 404 tests, no network
gcloud auth application-default login        # for real Gemini
GOOGLE_CLOUD_PROJECT=your-project uvicorn backend.main:app --port 8080
```

Without `GOOGLE_CLOUD_PROJECT` the app still starts. The voice agent is unavailable, documents fall
back to the seeded demo parse, and cases are kept in memory. `/health` says which of these is in effect.

## Cost

These figures are list-price estimates; check the Google Cloud pricing page before relying on them.

| Item | Estimate |
|---|---|
| Gemini Live, about 7 minutes of audio per conversation | ≈ US$0.15–0.25 |
| Document read with Gemini Flash | < US$0.03 |
| Cloud Run with `min-instances 0` | Pennies while idle |
| Firestore and Secret Manager at demo scale | Within free tiers |

A full day of rehearsals (about 30 conversations) is roughly US$5–8.
