#!/usr/bin/env bash
# Usage: ./switch.sh local   -> Nemotron config for development
#        ./switch.sh final   -> google-cloud/<id> config for the competition
#        ./switch.sh check   -> just show which one is active
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in
  local) cp submission.local-nemotron.yaml submission.yaml ;;
  gemini) cp submission.local-gemini.yaml submission.yaml ;;
  final) cp submission.google-cloud.yaml submission.yaml ;;
  check) ;;
  *) echo "usage: $0 local|gemini|final|check" >&2; exit 2 ;;
esac
echo "submission.yaml: $(grep '^model_api:' submission.yaml)"
if grep -q '^model_api: google-cloud/' submission.yaml; then
  echo "OK: valid for the competition."
else
  echo "LOCAL ONLY: the competition will refuse this. Run ./switch.sh final before submitting."
fi
