#!/usr/bin/env bash
# Choose Google identity (sign in with Google accounts) for Gemini Enterprise.
# Same as Overview > "Set up identity" > "Use Google identity" in the console.
set -euo pipefail
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
LOCATION="${LOCATION:-global}"
URL="https://discoveryengine.googleapis.com/v1/projects/${PROJECT}/locations/${LOCATION}/aclConfig"
BODY="{\"name\":\"projects/${PROJECT}/locations/${LOCATION}/aclConfig\",\"idpConfig\":{\"idpType\":\"GSUITE\"}}"
H=(-H "Authorization: Bearer $(gcloud auth print-access-token)" -H "X-Goog-User-Project: ${PROJECT}" -H "Content-Type: application/json")
echo "PATCH:"; curl -sS -X PATCH "$URL" "${H[@]}" -d "$BODY"; echo
echo "Now:";   curl -sS "$URL" "${H[@]}"; echo
