#!/usr/bin/env bash
# Read-only health check of the extras: BigQuery insights, Vertex AI Search
# fallbacks, the latency metric, and a Looker Studio link for case_events.
# Usage: bash deploy/check.sh
set -uo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-hrin-sahayta}"
FRESH="${FRESH:-6h}"

echo "==> BigQuery: anonymised events in hrin_sahayta.case_events"
bq --project_id="$PROJECT" query --nouse_legacy_sql --format=pretty \
  'SELECT event, COUNT(*) AS n, MAX(event_time) AS latest
   FROM hrin_sahayta.case_events GROUP BY event ORDER BY n DESC'

echo "==> BigQuery: NBFC register rows"
bq --project_id="$PROJECT" query --nouse_legacy_sql --format=pretty \
  'SELECT COUNT(*) AS rows FROM hrin_sahayta.nbfc_register'

echo "==> Vertex AI Search fallbacks in the last $FRESH (0 means every rights question used Vertex AI Search)"
gcloud logging read \
  "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\" AND textPayload:\"Vertex AI Search unavailable\"" \
  --project "$PROJECT" --freshness="$FRESH" --limit=50 --format='value(timestamp)' | wc -l

echo "==> Vertex AI Search: documents in hs-legal-corpus"
TOKEN="$(gcloud auth print-access-token)"
curl -s -H "Authorization: Bearer $TOKEN" -H "x-goog-user-project: $PROJECT" \
  "https://discoveryengine.googleapis.com/v1/projects/$PROJECT/locations/global/collections/default_collection/dataStores/hs-legal-corpus/branches/default_branch/documents?pageSize=100" \
  | python3 -c 'import json,sys; print(" ", len(json.load(sys.stdin).get("documents", [])), "documents")'

echo "==> Vertex AI Search: live query 'recovery agent call before 8 am'"
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "x-goog-user-project: $PROJECT" -H "Content-Type: application/json" \
  "https://discoveryengine.googleapis.com/v1/projects/$PROJECT/locations/global/collections/default_collection/dataStores/hs-legal-corpus/servingConfigs/default_search:search" \
  -d '{"query":"recovery agent call before 8 am","pageSize":3}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("  top hits:", [r.get("id") for r in d.get("results", [])] or d.get("error", {}).get("message"))'

echo "==> Latency samples (turn_latency_ms) in the last $FRESH"
gcloud logging read \
  "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\" AND jsonPayload.metric=\"turn_latency_ms\"" \
  --project "$PROJECT" --freshness="$FRESH" --limit=20 --format='value(jsonPayload.value)' | tr '\n' ' '
echo

echo "==> Looker Studio: open this link, then click 'Edit and share' to save the report"
echo "https://lookerstudio.google.com/reporting/create?r.reportName=Hrin%20Sahayta%20insights&ds.ds0.connector=bigQuery&ds.ds0.type=TABLE&ds.ds0.projectId=$PROJECT&ds.ds0.datasetId=hrin_sahayta&ds.ds0.tableId=case_events&ds.ds0.datasourceName=case_events"
