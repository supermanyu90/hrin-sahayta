#!/usr/bin/env bash
# Register Case Assist with a Gemini Enterprise app (A2A custom agent), via the
# documented agents.create REST call. Run after deploy/deploy_assist.sh.
#   APP_ID=hrin-sahayta_1796453375538 bash deploy/register_agent.sh
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
APP_ID="${APP_ID:?set APP_ID to the Gemini Enterprise app ID}"
LOCATION="${LOCATION:-global}"
CARD="${CARD:-$HOME/agent-card.json}"
BODY="$(python3 - "$CARD" <<'PY'
import json, sys
card = json.load(open(sys.argv[1]))
print(json.dumps({
    "displayName": card["name"],
    "description": card["description"],
    "a2aAgentDefinition": {"jsonAgentCard": json.dumps(card)},
}))
PY
)"
URL="https://${LOCATION}-discoveryengine.googleapis.com/v1alpha/projects/${PROJECT}/locations/${LOCATION}/collections/default_collection/engines/${APP_ID}/assistants/default_assistant/agents"
curl -sS -X POST "$URL" \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "X-Goog-User-Project: ${PROJECT}" \
  -H "Content-Type: application/json" \
  -d "$BODY" | python3 -m json.tool | head -40
