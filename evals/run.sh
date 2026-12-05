#!/usr/bin/env bash
# Install deps (once) and run the Case Assist evals, streaming one line per scenario.
#   bash evals/run.sh [--repeat 2]
set -uo pipefail
cd "$(dirname "$0")/.."
python3 -c "import google.adk" 2>/dev/null || pip install -q -r requirements.txt 2>&1 | grep -vi warning | tail -2
export GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
python3 -u -m evals.run_case_assist "$@" 2>&1 | grep --line-buffered -E "^(PASS|FAIL|      -|Pass rate|Set GOOGLE)"
