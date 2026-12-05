#!/usr/bin/env bash
# Deploy Hrin Sahayta to Google Cloud. Run from the repo root in Cloud Shell:
#
#   bash deploy/deploy.sh                      # first deploy
#   APPS_SCRIPT_URL=https://script.google.com/macros/s/.../exec \
#   LENDER_DEMO_EMAIL=you@gmail.com bash deploy/deploy.sh   # after the Apps Script step
#
# Safe to re-run: every step checks before it creates.
# Cost guards: min-instances 0 (no idle charge), max-instances 2, and a budget
# alert at 25/50/90% of the credit (US$100 or ₹9,200) counting spend BEFORE credits.
set -euo pipefail

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-hrin-sahayta}"
SA_NAME="hrin-sahayta-run"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
ME="$(gcloud config get-value account 2>/dev/null)"
LENDER_DEMO_EMAIL="${LENDER_DEMO_EMAIL:-$ME}"
COUNSELLOR_EMAIL="${COUNSELLOR_EMAIL:-$ME}"
[ -n "$PROJECT" ] || { echo "Set a project: gcloud config set project PROJECT_ID"; exit 1; }
echo "==> Project $PROJECT, region $REGION, account $ME"

echo "==> Enabling APIs (first time takes ~1 min)"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  aiplatform.googleapis.com firestore.googleapis.com secretmanager.googleapis.com \
  billingbudgets.googleapis.com bigquery.googleapis.com dlp.googleapis.com texttospeech.googleapis.com \
  discoveryengine.googleapis.com logging.googleapis.com monitoring.googleapis.com --project "$PROJECT"

echo "==> Firestore (Native mode, $REGION)"
if ! gcloud firestore databases describe --database="(default)" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud firestore databases create --location="$REGION" --type=firestore-native --project "$PROJECT"
fi
for GROUP in cases assist_sessions; do
  gcloud firestore fields ttls update expire_at --collection-group="$GROUP" --enable-ttl --async \
    --project "$PROJECT" >/dev/null 2>&1 || echo "   (TTL policy on $GROUP already set or pending)"
done

echo "==> Service account"
gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "$SA_NAME" --display-name="Hrin Sahayta Cloud Run" --project "$PROJECT"
# A new service account takes a few seconds to become visible to IAM; retry.
for ROLE in roles/aiplatform.user roles/datastore.user roles/logging.logWriter roles/secretmanager.secretAccessor \
            roles/bigquery.dataEditor roles/bigquery.jobUser roles/dlp.user roles/discoveryengine.viewer \
            roles/serviceusage.serviceUsageConsumer; do
  for TRY in 1 2 3 4 5 6; do
    if gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role="$ROLE" \
         --condition=None --quiet >/dev/null 2>&1; then break; fi
    [ "$TRY" = 6 ] && { echo "Could not grant $ROLE to $SA"; exit 1; }
    sleep 10
  done
done

echo "==> Build permissions (Cloud Build runs as the default compute account)"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
BUILD_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
for TRY in 1 2 3 4 5 6; do
  if gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$BUILD_SA" \
       --role=roles/run.builder --condition=None --quiet >/dev/null 2>&1; then break; fi
  [ "$TRY" = 6 ] && { echo "Could not grant roles/run.builder to $BUILD_SA"; exit 1; }
  sleep 10
done

echo "==> Secrets (generated once, kept in Secret Manager)"
for S in hs-counsellor-passcode hs-apps-script-secret; do
  if ! gcloud secrets describe "$S" --project "$PROJECT" >/dev/null 2>&1; then
    head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 16 | \
      gcloud secrets create "$S" --data-file=- --replication-policy=automatic --project "$PROJECT" >/dev/null
  fi
done

echo "==> Budget alert (the credit's value, counts spend before credits)"
BILLING="$(gcloud billing projects describe "$PROJECT" --format='value(billingAccountName)' | sed 's|billingAccounts/||')"
CURRENCY="$(gcloud billing accounts describe "$BILLING" --format='value(currencyCode)' 2>/dev/null || echo USD)"
case "$CURRENCY" in INR) BUDGET="${BUDGET:-9200INR}" ;; *) BUDGET="${BUDGET:-100${CURRENCY}}" ;; esac
if [ -n "$BILLING" ] && ! gcloud billing budgets list --billing-account="$BILLING" --format='value(displayName)' 2>/dev/null | grep -q "Hrin Sahayta"; then
  gcloud billing budgets create --billing-account="$BILLING" --display-name="Hrin Sahayta credits" \
    --budget-amount="$BUDGET" --credit-types-treatment=EXCLUDE_ALL_CREDITS \
    --filter-projects="projects/$PROJECT" \
    --threshold-rule=percent=0.25 --threshold-rule=percent=0.5 --threshold-rule=percent=0.9 \
    >/dev/null && echo "   budget created" || echo "   (could not create budget — set one in Billing > Budgets)"
fi

echo "==> BigQuery, Vertex AI Search, latency metric"
pip install --quiet --user google-auth requests >/dev/null 2>&1 || true
python3 deploy/setup_extras.py "$PROJECT" || echo "   (extras setup reported problems above; the app still runs without them)"

# On a re-deploy, keep what the running service already uses unless overridden.
EXISTING="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format=json 2>/dev/null || true)"
if [ -n "$EXISTING" ]; then
  prev() { python3 -c "import json,sys; d=json.load(sys.stdin); e={x['name']:x.get('value','') for x in d['spec']['template']['spec']['containers'][0].get('env',[])}; print(e.get('$1',''))" <<<"$EXISTING"; }
  APPS_SCRIPT_URL="${APPS_SCRIPT_URL:-$(prev APPS_SCRIPT_URL)}"
  LIVE_MODEL="${LIVE_MODEL:-$(prev LIVE_MODEL)}"; LIVE_LOCATION="${LIVE_LOCATION:-$(prev LIVE_LOCATION)}"
  FLASH_MODEL="${FLASH_MODEL:-$(prev FLASH_MODEL)}"; FLASH_LOCATION="${FLASH_LOCATION:-$(prev FLASH_LOCATION)}"
fi

echo "==> Checking which Gemini models this project can use"
pip install --quiet --user "google-genai>=3.7" >/dev/null 2>&1 || true
if [ -z "${LIVE_MODEL:-}" ] || [ -z "${FLASH_MODEL:-}" ] || [ -z "${LIVE_LOCATION:-}" ] || [ -z "${FLASH_LOCATION:-}" ]; then
  PROBE="$(python3 deploy/probe_models.py "$PROJECT")" || { echo "No usable Gemini model found — see the errors above."; exit 1; }
  eval "$PROBE"
fi
echo "   live:  $LIVE_MODEL @ $LIVE_LOCATION"
echo "   flash: $FLASH_MODEL @ $FLASH_LOCATION"

ENV="GOOGLE_CLOUD_PROJECT=$PROJECT,LIVE_MODEL=$LIVE_MODEL,LIVE_LOCATION=$LIVE_LOCATION,FLASH_MODEL=$FLASH_MODEL,FLASH_LOCATION=$FLASH_LOCATION,CASE_STORE=firestore,BQ_DATASET=hrin_sahayta,VERTEX_SEARCH_DATASTORE=hs-legal-corpus,USE_DLP=true,LENDER_DEMO_EMAIL=$LENDER_DEMO_EMAIL,COUNSELLOR_EMAIL=$COUNSELLOR_EMAIL"
[ -n "${APPS_SCRIPT_URL:-}" ] && ENV="$ENV,APPS_SCRIPT_URL=$APPS_SCRIPT_URL"

echo "==> Deploying to Cloud Run (builds the container with Cloud Build, ~3-4 min)"
gcloud run deploy "$SERVICE" --source . --region "$REGION" --project "$PROJECT" \
  --service-account "$SA" --allow-unauthenticated \
  --min-instances 0 --max-instances 2 --concurrency 20 --cpu 1 --memory 1Gi \
  --timeout 3600 --session-affinity \
  --set-env-vars "$ENV" \
  --set-secrets "COUNSELLOR_PASSCODE=hs-counsellor-passcode:latest,APPS_SCRIPT_SECRET=hs-apps-script-secret:latest" \
  --quiet

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.url)')"
echo
echo "==> Done"
echo "   Borrower app:      $URL"
echo "   Counsellor console: $URL/counsellor"
echo "   Health:            $URL/health"
echo "   Counsellor passcode: gcloud secrets versions access latest --secret=hs-counsellor-passcode"
echo "   Apps Script secret:  gcloud secrets versions access latest --secret=hs-apps-script-secret"
curl -s "$URL/health" || true
