#!/usr/bin/env bash
# Deploy Case Assist (the Gemini Enterprise A2A agent) as a PRIVATE Cloud Run
# service, and print the agent card to paste into Gemini Enterprise.
#   bash deploy/deploy_assist.sh
# Run after deploy/deploy.sh. Reuses the same image, service account, secrets.
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"
APP_SERVICE="${APP_SERVICE:-hrin-sahayta}"
SERVICE="${SERVICE:-hrin-sahayta-assist}"
SA="hrin-sahayta-run@${PROJECT}.iam.gserviceaccount.com"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
GE_AGENT="service-${PROJECT_NUMBER}@gcp-sa-discoveryengine.iam.gserviceaccount.com"

echo "==> Reading settings from the borrower app ($APP_SERVICE)"
ENV_JSON="$(gcloud run services describe "$APP_SERVICE" --region "$REGION" --project "$PROJECT" --format=json)"
getenv() { python3 -c "import json,sys; d=json.load(sys.stdin); e={x['name']:x.get('value','') for x in d['spec']['template']['spec']['containers'][0].get('env',[])}; print(e.get('$1',''))" <<<"$ENV_JSON"; }
APP_URL="$(python3 -c "import json,sys; print(json.load(sys.stdin)['status']['url'])" <<<"$ENV_JSON")"
ENV="APP_MODULE=backend.assist.server:app,GOOGLE_CLOUD_PROJECT=$PROJECT,FLASH_MODEL=$(getenv FLASH_MODEL),FLASH_LOCATION=$(getenv FLASH_LOCATION),CASE_STORE=firestore,PUBLIC_APP_URL=$APP_URL,LENDER_DEMO_EMAIL=$(getenv LENDER_DEMO_EMAIL)"
ENV="$ENV,BQ_DATASET=$(getenv BQ_DATASET),VERTEX_SEARCH_DATASTORE=$(getenv VERTEX_SEARCH_DATASTORE)"
A="$(getenv APPS_SCRIPT_URL)"; [ -n "$A" ] && ENV="$ENV,APPS_SCRIPT_URL=$A"
# Who may approve in Gemini Enterprise: COUNSELLOR_EMAILS (comma or semicolon separated), else
# the account running this script. Kept from the running service on re-deploy.
OLD_JSON="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format=json 2>/dev/null || echo '{}')"
oldenv() { python3 -c "import json,sys; d=json.load(sys.stdin); c=(d.get('spec',{}).get('template',{}).get('spec',{}).get('containers') or [{}])[0]; e={x['name']:x.get('value','') for x in c.get('env',[])}; print(e.get('$1',''))" <<<"$OLD_JSON"; }
ROSTER="${COUNSELLOR_EMAILS:-$(oldenv COUNSELLOR_EMAILS)}"
[ -n "$ROSTER" ] || ROSTER="$(gcloud config get-value account 2>/dev/null)"
# Semicolons, not commas, inside the value: commas separate --set-env-vars entries.
ENV="$ENV,COUNSELLOR_EMAILS=${ROSTER//,/;}"
CID="${GE_OAUTH_CLIENT_ID:-$(oldenv GE_OAUTH_CLIENT_ID)}"
[ -n "$CID" ] && ENV="$ENV,GE_OAUTH_CLIENT_ID=$CID"

echo "==> Deploying $SERVICE (private: no unauthenticated access)"
gcloud run deploy "$SERVICE" --source . --region "$REGION" --project "$PROJECT" \
  --service-account "$SA" --no-allow-unauthenticated \
  --min-instances 0 --max-instances 1 --concurrency 10 --cpu 1 --memory 512Mi --timeout 300 \
  --set-env-vars "$ENV" \
  --set-secrets "APPS_SCRIPT_SECRET=hs-apps-script-secret:latest" --quiet

echo "==> Letting Gemini Enterprise (Discovery Engine service agent) call it"
gcloud beta services identity create --service=discoveryengine.googleapis.com --project "$PROJECT" >/dev/null 2>&1 || true
for TRY in 1 2 3 4 5 6; do
  if gcloud run services add-iam-policy-binding "$SERVICE" --region "$REGION" --project "$PROJECT" \
       --member="serviceAccount:$GE_AGENT" --role=roles/run.invoker --quiet >/dev/null 2>&1; then break; fi
  [ "$TRY" = 6 ] && { echo "Could not grant run.invoker to $GE_AGENT"; exit 1; }
  sleep 10
done

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.url)')"
curl -s -H "Authorization: Bearer $(gcloud auth print-identity-token)" "$URL/.well-known/agent-card.json" \
  | python3 -m json.tool > ~/agent-card.json
echo
echo "==> Done. Case Assist: $URL (private)"
echo "    Agent card saved to ~/agent-card.json — paste it into Gemini Enterprise:"
echo "    Gemini Enterprise > your app > Agents > Add agents > Custom agent via A2A"
cat ~/agent-card.json | head -c 600; echo
