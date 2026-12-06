# Hrin Sahayta · ऋण सहायता

**कर्ज़ की परेशानी, अपनी भाषा में बात।** Loan trouble, talked through in your own language.

![Hrin Sahayta: Madhav Kaka, an AI helper for Indian borrowers](docs/images/hero.jpg)

Hrin Sahayta is a voice helper for Indian borrowers who are being harassed over a loan. It is
built only on Google Cloud and runs in Mumbai.

The loan might be from a microfinance lender, an NBFC, a loan app or a BNPL service. The borrower
opens the app and talks to **Madhav Kaka (माधव काका)**, an elderly guide in a white kurta, a
haldi-yellow pagdi and a red-checked gamchha. They can speak Hindi, Marathi, Tamil, Telugu,
Bhojpuri or English, or mix them the way people really talk. Kaka:

- tells them, from RBI's own rules, what a recovery agent may and may not do
- checks the lender against RBI's registers
- reads a photo of the loan paper or the agent's notice and names every rule broken, with its source
- drafts a complaint to the lender's grievance officer
- books a call with a paralegal

**Nothing is sent until the borrower says yes and a paralegal approves it.**

> Information and drafts, not legal advice. Every answer says so.

**Try it:** <https://hrin-sahayta-635650859046.asia-south1.run.app>. Use Chrome on a phone or a
laptop and allow the microphone. Calls run on Gemini 3.8 Live in asia-south1 (Mumbai).

![A call with Madhav Kaka, from a rights question to a drafted complaint and a crisis hand-off](docs/images/demo.gif)

## The problem it solves · समस्या

The phone rings at 6:30 in the morning. A recovery agent says the police will come today. A
letter on an agency's letterhead says "legal action in 24 hours", and the agent says he will tell
the village sarpanch. Most borrowers in this position don't know that:

- recovery calls are allowed only between 8 am and 7 pm, and agents may not threaten, abuse or shame anyone (RBI Fair Practices Code and the directions on recovery agents)
- not repaying a loan is a civil matter; arrest and court process come from a court, not a collection agency
- they can complain to the lender, and if the lender does not reply within 30 days, to the RBI Ombudsman, for free

The help that exists is hard to reach. RBI's Ombudsman offices received **13.34 lakh complaints in
2024-25, up 13.55% in a year**. Of these, **7.76 lakh were closed at RBI's central receipt centre**
as non-complaints or not maintainable: the grievance was often real, but it was filed the wrong
way. *(RBI Ombudsman Scheme Annual Report 2024-25.)* Hrin Sahayta gets the borrower to the right
door, in their own language, with the right paper in hand.

## What the borrower sees · बोरोअर का अनुभव

| | | |
|:-:|:-:|:-:|
| <img src="docs/images/start-screen.jpg" width="230" alt="Start screen with Madhav Kaka and a sourced tip"> | <img src="docs/images/marathi.jpg" width="230" alt="The start screen in Marathi"> | <img src="docs/images/breathe.jpg" width="230" alt="Breathe with Kaka"> |
| **A calm start.** One tip at a time, each with its source. Kaka says plainly that he is an AI helper. | **Six languages.** Here in Marathi. Switching changes the tips, the buttons and the voice of the call. | **Breathe with Kaka.** One minute of paced breathing, 4 seconds in and 6 out, before talking. |
| <img src="docs/images/rights-answer.jpg" width="230" alt="Kaka answers the 6:30 am call question"> | <img src="docs/images/lender-check.jpg" width="230" alt="HDFC Bank checked against RBI's register"> | <img src="docs/images/notice-findings.jpg" width="230" alt="Findings from a photographed notice"> |
| **“Can he call at 6:30 am?”** “No. Only between 8 am and 7 pm,” in Hindi, from the RBI Fair Practices Code, in about 2 seconds. | **Is the lender real?** Checked live against RBI's lists of banks and registered and cancelled NBFCs. | **Photo of the notice.** Gemini reads it; the rules engine lists each breach with the line it came from. |
| <img src="docs/images/complaint-readback.jpg" width="230" alt="Kaka reads the complaint back before drafting"> | <img src="docs/images/case-card.jpg" width="230" alt="Case card with complaint and callback"> | <img src="docs/images/crisis-card.jpg" width="230" alt="Crisis card with Tele-MANAS 14416"> |
| **Complaint, in two steps.** Kaka reads it back and drafts only after a clear “हाँ”. | **Everything in one place.** Findings, a voice note, the draft waiting for approval, a callback in IST. | **When someone is in despair.** A person is asked to take over, and Tele-MANAS 14416 is one tap away. |

*Screenshots from the deployed app, 6 December 2026. Ramesh Patil, Shakti Recovery Services and
Sunrise Fincap are fictional; HDFC Bank appears only to show a real register lookup.*

## Languages · भाषाएँ

| Language | Where it helps most | Voice call | Start-screen tips |
|---|---|---|---|
| हिन्दी Hindi | North and central India | ✓ | ✓ |
| मराठी Marathi | Maharashtra | ✓ | ✓ |
| தமிழ் Tamil | Tamil Nadu | ✓ | English for now |
| తెలుగు Telugu | Andhra Pradesh, Telangana | ✓ | English for now |
| भोजपुरी Bhojpuri | Eastern Uttar Pradesh, Bihar | ✓ | In Hindi |
| English | Everywhere | ✓ | ✓ |

People switch languages mid-sentence (“EMI खूप जास्त आहे, but they told me 12%”). Gemini Live
follows them.

## The Indian rules it knows · कौन से नियम

Every legal sentence Kaka says comes from a short, cited corpus of Indian law and RBI directions.
If the corpus doesn't cover a question, he says so instead of guessing.

- **RBI Fair Practices Code** and the directions on engaging recovery agents: calling hours, no threats, no contacting relatives or employers to shame the borrower
- **RBI Digital Lending Directions**: the Key Fact Statement, the all-in cost, loan apps and their recovery partners
- **Reserve Bank – Integrated Ombudsman Scheme**: complain to the lender first; go to the Ombudsman at [cms.rbi.org.in](https://cms.rbi.org.in) after 30 days or an unsatisfactory reply
- **Negotiable Instruments Act, 1881, Section 138**: what a cheque-bounce notice actually requires
- **Consumer Protection Act, 2019**
- **RBI's registers**: 120 scheduled commercial banks, 8,526 registered NBFCs and ARCs, 4,177 cancelled registrations, loaded from rbi.org.in

Money is shown the Indian way: ₹14,169, ₹2 lakh. Times are IST.

## Help, right now · तुरंत मदद

| | |
|---|---|
| **Tele-MANAS 14416** | Free mental health support, at any hour, in many Indian languages |
| **112** | Emergency |
| **RBI 14448** | RBI's complaint helpline: recorded information 24×7; staff 8 am to 10 pm, Monday to Saturday |
| **NALSA 15100** | Free legal aid from the National Legal Services Authority |
| **cms.rbi.org.in** | File a complaint with the RBI Ombudsman, free |

## For paralegals and counsellors · पैरालीगल के लिए

Counsellors and paralegals at a legal aid clinic or a financial literacy centre work inside
**Gemini Enterprise**. The RBI corpus is connected there, so they can search the same rules
Kaka uses. **Case Assist** is an ADK agent in the same app that reads and acts on the cases the voice
agent writes.

| | |
|:-:|:-:|
| <img src="docs/images/gemini-enterprise-corpus.jpg" width="420" alt="Gemini Enterprise answering from the RBI corpus"> | <img src="docs/images/case-assist-signin.jpg" width="420" alt="Case Assist asking the paralegal to sign in"> |
| The 30-day Ombudsman rule, answered from the corpus with sources | Each paralegal signs in with their own Google account before Case Assist acts |

A paralegal can ask:

- “What needs my attention today?” Crisis hand-offs first, then letters waiting for approval, then complaints due for the RBI Ombudsman.
- “Summarise HS-CKA4Z.” True cost, rules broken with sources, what the borrower asked for.
- “Can an agent call the borrower's employer?” Answered from the corpus, with sources.
- “Preview the letter for HS-CKA4Z”, then “Yes, send it” in the next message.
- “Which complaints are due for the Ombudsman?” or “Draft the Ombudsman complaint for HS-…”.

![Case Assist: what it can do and what the code enforces](docs/images/case-assist-design.jpg)

**Enforced in code, not in the prompt**

| Rule | Where |
|---|---|
| Acting needs the signed-in Gemini Enterprise user: OAuth token verified with Google, issued to our client, email on the counsellor roster | `assist/identity.py`, `assist/agent.py` |
| Approval is two-step: `preview_approval` returns an id bound to the person, the exact letter text and the turn; `approve_and_send` accepts it only in a *later* message | `assist/agent.py` |
| A letter with `[BLANKS]` never leaves | `approvals.py` |
| Every approval is audited (BigQuery `approval_audit` + structured log) | `audit.py` |
| Ombudsman eligibility is date arithmetic (30 days, or an unsatisfactory reply) | `assist/ombudsman.py` |
| Voice agent: drafting a complaint or booking a callback is two-step; the second call is refused unless the borrower spoke since and did not say no (in Hindi, Marathi or English) | `gates.py`, `live/tools.py` |

Conversations are ADK sessions stored in Firestore (`assist_sessions`, TTL 7 days), so a restart
or a second instance continues the same conversation.

**Evals.** `python -m evals.run_case_assist --repeat 2` runs 12 scripted multi-turn scenarios
against real Gemini: triage order, two-turn approval, refusing to send in one breath, blanks,
unverified and unrostered users, prompt injection, rule lookup with sources, Ombudsman timing.
They are scored in code; the last run passed 24 of 24 checks. Sending is disabled during evals.

**Insights.** Anonymised case events (rules fired, money figures, hand-off urgency; no names, a
hashed case id) stream to **BigQuery** for a **Data Studio** dashboard. Over time it shows which
lenders and which rules come up most, by language and district.

<img src="docs/images/insights-dashboard.jpg" width="560" alt="Anonymised insights dashboard in Data Studio">

## How it works · कैसे काम करता है

![Google-only architecture](docs/images/architecture.jpg)

```
Borrower's phone (PWA)                 Cloud Run · asia-south1 (Mumbai)                Google
─────────────────────                  ─────────────────────────────────                ──────
mic 16 kHz PCM  ── WebSocket ──▶  LiveRelay ──── bidi stream ─────────────▶  Gemini Live (native audio)
speaker 24 kHz  ◀───────────────          ◀── audio, transcripts, tool calls ──
photo ── POST /document ──────▶  Gemini Flash (vision → typed LoanFacts)  ──▶  Gemini on Vertex AI
                                 finance engine · rules · citation gates   (deterministic, tested)
                                 tools ─┬─ Firestore (case record, TTL)
                                        ├─ BigQuery (RBI registers, insights, audit)
                                        └─ Apps Script web app ─▶ Docs · Calendar · Gmail
Paralegal ── Gemini Enterprise ─▶ Case Assist (ADK, A2A) ── preview · approve ──▶ letter to the lender
```

**Gemini listens, reads and speaks. Deterministic code decides** whether a rule was broken, what the
loan really costs, whether a lender is registered, and whether an action may go ahead.

Hrin Sahayta is the Google Cloud successor to
[Hrin Vidhi](https://github.com/supermanyu90/hrin-vidhi). It reuses Hrin Vidhi's tested core unchanged:

- the finance engine (flat-rate quote → true APR, the hidden cost in rupees)
- the 10 compliance rules
- the corpus of 31 cited legal summaries
- the six-language phrasebook

**The voice agent** is built on Google's **Agent Development Kit (ADK)**: an ADK `Agent` with seven
function tools, run in bidirectional streaming mode against Gemini Live (`backend/live/session.py`).

| Tool | What it does |
|---|---|
| `get_document_findings` | Returns the true cost and every rule broken, each with its source, plus hand-written sentences in the borrower's language |
| `calculate_true_cost` | Runs the same finance engine on loan numbers the borrower says out loud |
| `search_rights` | Grounded answers from the legal corpus, retrieved by **Vertex AI Search** and gated by citation checks. It declines anything the corpus does not cover |
| `verify_lender` | Checks the lender against RBI's registers of banks and of registered and cancelled NBFCs, loaded into **BigQuery** and held in memory (refreshed every 6 hours) |
| `raise_grievance` | Drafts the letter as a Google Doc, in two steps: read-back, then the borrower's yes. It only drafts |
| `book_callback` | Books the next free weekday slot, in IST, in Google Calendar, in two steps |
| `handoff_to_human` | Hands the case to a person and emails the counsellor. Crisis cases also get Tele-MANAS 14416 |

**Privacy and safety, in code:**

- Every legal claim comes from a tool result that carries its source.
- The letter is drafted from the rules engine's findings only.
- Every action reports `performed: false` when it was recorded but not carried out, and the agent is told not to claim otherwise.
- Photos and audio are never stored. Cases expire automatically through a Firestore TTL policy.
- Transcripts pass through **Sensitive Data Protection** before they are saved. It masks Aadhaar, PAN, phone numbers, email, card and account numbers and addresses, with a local regex redaction as the floor.
- Cloud Run, Firestore, BigQuery and Gemini Live run in Mumbai (asia-south1). The Vertex AI Search index of the legal corpus is global; it holds only public law text.
- **Voice note:** the findings as a rights voice note in the borrower's language from **Cloud Text-to-Speech**, spoken from the hand-written phrasebook, never generated.
- **Latency:** each turn's reply time is logged and becomes a **Cloud Monitoring** distribution (p50/p95) through the log-based metric `turn_latency_ms`. `bash deploy/check.sh` (read-only) reports BigQuery rows, Vertex AI Search fallbacks and latency samples.

### Google services used

Gemini Live API (native audio), Agent Development Kit (ADK), Gemini Flash, Gemini Enterprise
(custom A2A agent with OAuth, connected data store), Vertex AI, Vertex AI Search, BigQuery,
Data Studio, Sensitive Data Protection, Cloud Text-to-Speech, Cloud Monitoring, Cloud Run,
Cloud Build, Artifact Registry, Firestore, Secret Manager, Cloud Logging, Cloud Billing budgets,
and Google Apps Script (Docs, Calendar, Drive and Gmail).

There are no API keys anywhere in the code. Everything authenticates with the Cloud Run service account.

## Cost in rupees · लागत

List-price estimates, converted at **₹90 = US$1**. Google prices these services in US dollars, so
if the rupee falls 10%, the cost per case rises by about ₹2. Check the Google Cloud pricing page
before relying on these figures.

| Item | Estimate |
|---|---|
| One conversation on Gemini Live (about 7 minutes of audio) | ≈ ₹14–23 |
| Reading one document photo with Gemini Flash | < ₹3 |
| Cloud Run with `min-instances 0` | Nothing while idle |
| Firestore and Secret Manager at demo scale | Within the free tier |
| **Google Cloud cost per resolved case** | **≈ ₹21** |
| **Per case, with a paralegal's review** | **≈ ₹31**, against ₹150–225 of counsellor time today |
| A full day of rehearsals (about 30 conversations) | ≈ ₹450–720 |

**A pilot of 10,000 cases: about ₹5.35 lakh**

| Item | Estimate |
|---|---|
| AI and cloud usage (10,000 × ₹21) | ₹2.10 lakh |
| Always-on infrastructure (a warm Cloud Run instance, logs) | ₹0.75 lakh |
| An advocate's review of the legal corpus (one time) | ₹1.50 lakh |
| Paralegal review (2,000 hand-offs × ₹50) | ₹1.00 lakh |
| **Total** | **≈ ₹5.35 lakh** |

The staff-time comparison assumes a 30–45 minute manual case at ₹300 an hour; a pilot should check it.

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
- sets a **budget alert at 25%, 50% and 90% of ₹9,200** (the value of a US$100 credit) when your billing account is in rupees, counting spend before credits; other currencies get 100 in that currency
- **probes which Gemini models your project can reach**
- deploys to Cloud Run with `min-instances 0`, so there is no idle charge

Then load RBI's registers and the corpus, and set up Case Assist:

```bash
python3 deploy/setup_extras.py YOUR_PROJECT_ID                     # BigQuery, RBI registers, Vertex AI Search
bash deploy/deploy_assist.sh                                       # private service + agent card
APP_ID=<app-id> bash deploy/register_agent.sh                      # agents.create (A2A)
CLIENT_ID=<oauth-client-id> APP_ID=<app-id> bash deploy/setup_ge_oauth.sh   # paralegal sign-in
```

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
pytest -q                                    # 462 tests, no network
gcloud auth application-default login        # for real Gemini
GOOGLE_CLOUD_PROJECT=your-project uvicorn backend.main:app --port 8080
```

Without `GOOGLE_CLOUD_PROJECT` the app still starts. The voice agent is unavailable, documents fall
back to the seeded demo parse, and cases are kept in memory. `/health` says which of these is in effect.

---

*नमस्ते, घबराइए मत, आप अकेले नहीं हैं।* Namaste, don't worry, you are not alone.
