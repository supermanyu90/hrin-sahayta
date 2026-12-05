#!/usr/bin/env bash
# Give Case Assist the signed-in Gemini Enterprise user's identity (OAuth).
#
# Before running, create an OAuth client in the Cloud console
# (Google Auth Platform > Clients > Create client > Web application) with these
# two authorised redirect URIs:
#   https://vertexaisearch.cloud.google.com/oauth-redirect
#   https://vertexaisearch.cloud.google.com/static/oauth/oauth.html
#
# Then:   CLIENT_ID=... APP_ID=hrin-sahayta_1796453375538 bash deploy/setup_ge_oauth.sh
# It asks for the secret (and the client ID if not given) (typed by you, never echoed or stored in
# a file), and then:
#   1. creates a Gemini Enterprise authorization resource for that client,
#      asking only for openid + email,
#   2. links it to the Case Assist agent (updating it, or re-registering it),
#   3. tells Case Assist which OAuth client to trust (GE_OAUTH_CLIENT_ID).
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
APP_ID="${APP_ID:?set APP_ID to the Gemini Enterprise app ID}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-hrin-sahayta-assist}"
AUTH_ID="${AUTH_ID:-hs-case-assist-user}"
PN="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
TOKEN="$(gcloud auth print-access-token)"
API="https://global-discoveryengine.googleapis.com/v1alpha"
H=(-H "Authorization: Bearer $TOKEN" -H "X-Goog-User-Project: $PROJECT" -H "Content-Type: application/json")

CLIENT_ID="${CLIENT_ID:-}"
[ -n "$CLIENT_ID" ] || read -r -p "OAuth client ID: " CLIENT_ID
echo "Client ID: $CLIENT_ID"
read -r -s -p "OAuth client secret (hidden): " CLIENT_SECRET; echo
[ -n "$CLIENT_ID" ] && [ -n "$CLIENT_SECRET" ] || { echo "Both are needed."; exit 1; }

SCOPES="openid%20https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fuserinfo.email"
REDIRECT="https%3A%2F%2Fvertexaisearch.cloud.google.com%2Fstatic%2Foauth%2Foauth.html"
AUTH_URI="https://accounts.google.com/o/oauth2/v2/auth?client_id=${CLIENT_ID}&redirect_uri=${REDIRECT}&scope=${SCOPES}&include_granted_scopes=true&response_type=code&access_type=offline&prompt=consent"

echo "==> Authorization resource $AUTH_ID"
BODY="$(CLIENT_ID="$CLIENT_ID" CLIENT_SECRET="$CLIENT_SECRET" AUTH_URI="$AUTH_URI" PN="$PN" AUTH_ID="$AUTH_ID" python3 -c '
import json, os
e = os.environ
print(json.dumps({
  "name": "projects/" + e["PN"] + "/locations/global/authorizations/" + e["AUTH_ID"],
  "serverSideOauth2": {
    "clientId": os.environ["CLIENT_ID"],
    "clientSecret": os.environ["CLIENT_SECRET"],
    "authorizationUri": os.environ["AUTH_URI"],
    "tokenUri": "https://oauth2.googleapis.com/token",
  },
}))')"
unset CLIENT_SECRET
CODE="$(curl -s -o /tmp/hs-auth.json -w '%{http_code}' -X POST \
  "$API/projects/$PN/locations/global/authorizations?authorizationId=$AUTH_ID" "${H[@]}" -d "$BODY")"
unset BODY
if [ "$CODE" = "409" ]; then
  echo "   exists already (delete it in the console or set AUTH_ID=another-id to replace it)"
elif [ "$CODE" != "200" ]; then
  echo "   failed ($CODE):"; head -c 400 /tmp/hs-auth.json; echo; rm -f /tmp/hs-auth.json; exit 1
else
  echo "   created"
fi
rm -f /tmp/hs-auth.json
AUTH_NAME="projects/$PN/locations/global/authorizations/$AUTH_ID"

echo "==> Linking it to Case Assist in app $APP_ID"
AGENTS_URL="$API/projects/$PROJECT/locations/global/collections/default_collection/engines/$APP_ID/assistants/default_assistant/agents"
AGENT="$(curl -s "$AGENTS_URL" "${H[@]}" | python3 -c '
import json, sys
for a in json.load(sys.stdin).get("agents", []):
    if a.get("displayName") == "Hrin Sahayta Case Assist":
        print(a["name"]); break')"
CARD="$(python3 -c "import json;print(json.dumps(json.load(open('$HOME/agent-card.json'))))")"
NEW="$(CARD="$CARD" AUTH_NAME="$AUTH_NAME" python3 -c '
import json, os
card = json.loads(os.environ["CARD"])
print(json.dumps({
  "displayName": card["name"],
  "description": card["description"],
  "a2aAgentDefinition": {"jsonAgentCard": json.dumps(card)},
  "authorizationConfig": {"agentAuthorization": os.environ["AUTH_NAME"]},
}))')"
DONE=""
if [ -n "$AGENT" ]; then
  CODE="$(curl -s -o /tmp/hs-agent.json -w '%{http_code}' -X PATCH \
    "$API/$AGENT?updateMask=authorizationConfig,a2aAgentDefinition,description" "${H[@]}" -d "$NEW")"
  if [ "$CODE" = "200" ]; then echo "   updated $AGENT"; DONE=1
  else echo "   update refused ($CODE): $(head -c 200 /tmp/hs-agent.json)"; fi
fi
if [ -z "$DONE" ]; then
  [ -n "$AGENT" ] && curl -s -X DELETE "$API/$AGENT" "${H[@]}" >/dev/null && echo "   removed old registration"
  curl -s -X POST "$AGENTS_URL" "${H[@]}" -d "$NEW" | python3 -c '
import json, sys; d = json.load(sys.stdin); print("   registered", d.get("name", d))'
fi
rm -f /tmp/hs-agent.json

echo "==> Telling Case Assist to trust only this OAuth client"
gcloud run services update "$SERVICE" --region "$REGION" --project "$PROJECT" \
  --update-env-vars "GE_OAUTH_CLIENT_ID=$CLIENT_ID" --quiet >/dev/null
echo "Done. Open the agent in Gemini Enterprise; it will ask you to authorise once."
