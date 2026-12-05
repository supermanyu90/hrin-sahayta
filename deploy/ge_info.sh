#!/usr/bin/env bash
# Print the Gemini Enterprise app's web-app link and its registered agents.
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
APP_ID="${APP_ID:?set APP_ID}"
B="https://global-discoveryengine.googleapis.com/v1alpha/projects/${PROJECT}/locations/global/collections/default_collection/engines/${APP_ID}"
H=(-H "Authorization: Bearer $(gcloud auth print-access-token)" -H "X-Goog-User-Project: ${PROJECT}")
CID="$(curl -sS "$B/widgetConfigs/default_search_widget_config" "${H[@]}" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('configId') or d.get('name','').split('/')[-1] or d)")"
echo "configId: $CID"
echo "Web app:  https://vertexaisearch.cloud.google.com/home/cid/$CID"
curl -sS "$B/assistants/default_assistant/agents" "${H[@]}" | python3 -c "import json,sys; [print('agent:', a['name'].split('/')[-1], a.get('displayName'), a.get('state')) for a in json.load(sys.stdin).get('agents',[])]"
