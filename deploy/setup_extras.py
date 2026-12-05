"""One-time setup of the Google services around the agent. Run in Cloud Shell:

    python3 deploy/setup_extras.py PROJECT_ID

Idempotent. Creates:
  * BigQuery dataset `hrin_sahayta` (asia-south1) with
      - lender_register (RBI's lists of banks and registered/cancelled NBFCs; deploy/load_rbi_registers.py)
      - case_events     (anonymised insights the app streams in)
  * Vertex AI Search data store `hs-legal-corpus` with the 31 legal summaries
  * Cloud Logging metric `turn_latency_ms` (distribution) for Cloud Monitoring
"""

from __future__ import annotations

import base64
import json
import pathlib
import subprocess
import sys
import time

import google.auth
import google.auth.transport.requests
import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROJECT = sys.argv[1]
DATASET, LOCATION, STORE = "hrin_sahayta", "asia-south1", "hs-legal-corpus"
creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
creds.refresh(google.auth.transport.requests.Request())
H = {
    "Authorization": f"Bearer {creds.token}",
    "X-Goog-User-Project": PROJECT,
    "Content-Type": "application/json",
}


def call(method, url, body=None, ok=(200,)):
    r = requests.request(method, url, headers=H, json=body, timeout=60)
    if r.status_code not in ok:
        print(
            f"  {method} {url.split('googleapis.com')[-1][:90]} -> {r.status_code} {r.text[:200]}"
        )
    return r


def sh(cmd):
    return subprocess.run(cmd, shell=True, text=True, capture_output=True)


# ---------------------------------------------------------------- BigQuery
print("==> BigQuery")
sh(
    f"bq --location={LOCATION} mk --dataset --description='Hrin Sahayta: NBFC register sample and anonymised insights' {PROJECT}:{DATASET}"
)
schema_events = (
    "event_time:TIMESTAMP,event:STRING,case_hash:STRING,language:STRING,lender:STRING,violation_rules:STRING,"
    "flag_rules:STRING,violations:INTEGER,flags:INTEGER,quoted_rate:FLOAT,all_in_apr:FLOAT,hidden_cost_gap:FLOAT,"
    "handoff_urgency:STRING,status:STRING"
)
sh(
    f"bq mk --table --time_partitioning_field=event_time {PROJECT}:{DATASET}.case_events {schema_events}"
)
schema_audit = (
    "event_time:TIMESTAMP,action:STRING,case_ref:STRING,approver:STRING,approver_verified:BOOLEAN,"
    "channel:STRING,letter_hash:STRING,sent:BOOLEAN"
)
r = sh(
    f"bq mk --table --time_partitioning_field=event_time {PROJECT}:{DATASET}.approval_audit {schema_audit}"
)
print("  approval_audit:", "created" if r.returncode == 0 else "exists")
print("==> RBI lender registers (banks, registered and cancelled NBFCs) from rbi.org.in")
r = subprocess.run([sys.executable, str(ROOT / "deploy" / "load_rbi_registers.py"), PROJECT])
if r.returncode != 0 and sh(f"bq show {PROJECT}:{DATASET}.lender_register").returncode != 0:
    # First deploy and rbi.org.in unreachable: a labelled sample keeps the tool working.
    sample = pathlib.Path("/tmp/hs_register_sample.jsonl")
    with sample.open("w", encoding="utf-8") as out:
        for line in (ROOT / "data" / "nbfc_register_sample.jsonl").read_text().splitlines():
            row = json.loads(line)
            row.update(kind="nbfc", status="registered (sample)", regional_office=None)
            out.write(json.dumps(row) + "\n")
    sh(
        f"bq load --source_format=NEWLINE_DELIMITED_JSON {PROJECT}:{DATASET}.lender_register {sample} "
        "name:STRING,norm_name:STRING,kind:STRING,status:STRING,category:STRING,cor_number:STRING,"
        "regional_office:STRING,as_of:DATE,source:STRING"
    )
    print("  lender_register: loaded the labelled SAMPLE (rbi.org.in was unreachable)")

# ---------------------------------------------------------------- Vertex AI Search
print("==> Vertex AI Search")
base = f"https://discoveryengine.googleapis.com/v1/projects/{PROJECT}/locations/global/collections/default_collection"
r = call(
    "POST",
    f"{base}/dataStores?dataStoreId={STORE}",
    {
        "displayName": "Hrin Sahayta legal corpus",
        "industryVertical": "GENERIC",
        "solutionTypes": ["SOLUTION_TYPE_SEARCH"],
        "contentConfig": "CONTENT_REQUIRED",
    },
    ok=(200, 409),
)
if r.status_code == 200:
    print("  data store creating...")
    time.sleep(20)
docs = []
for f in sorted((ROOT / "backend" / "corpus").glob("*.json")):
    data = json.loads(f.read_text(encoding="utf-8"))
    for c in data.get("chunks", data if isinstance(data, list) else []):
        text = f"{c['title']}\n{' '.join(c.get('topics', []))}\n{c['text']}"
        docs.append(
            {
                "id": c["chunk_id"],
                "structData": {
                    "chunk_id": c["chunk_id"],
                    "title": c["title"],
                    "source": c.get("source", ""),
                },
                "content": {
                    "mimeType": "text/plain",
                    "rawBytes": base64.b64encode(text.encode()).decode(),
                },
            }
        )
r = call(
    "POST",
    f"{base}/dataStores/{STORE}/branches/default_branch/documents:import",
    {"inlineSource": {"documents": docs}, "reconciliationMode": "INCREMENTAL"},
)
print(f"  importing {len(docs)} legal summaries:", r.status_code)

# ---------------------------------------------------------------- Cloud Monitoring
print("==> Log-based latency metric")
cfg = ROOT / "deploy" / "latency_metric.yaml"
cfg.write_text(
    'filter: resource.type="cloud_run_revision" AND jsonPayload.metric="turn_latency_ms"\n'
    "description: Borrower end-of-speech to first agent audio, per turn (ms)\n"
    "valueExtractor: EXTRACT(jsonPayload.value)\n"
    "metricDescriptor:\n  metricKind: DELTA\n  valueType: DISTRIBUTION\n  unit: ms\n"
    "bucketOptions:\n  exponentialBuckets:\n    numFiniteBuckets: 20\n    growthFactor: 1.4\n    scale: 100\n"
)
r = sh(
    f"gcloud logging metrics create turn_latency_ms --project {PROJECT} --config-from-file={cfg}"
)
print(
    "  metric:",
    "created"
    if r.returncode == 0
    else ("exists" if "already exists" in r.stderr else r.stderr[-200:]),
)
print("Done.")
