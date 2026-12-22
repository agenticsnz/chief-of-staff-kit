#!/usr/bin/env bash
# Rebuild the agent and replace the running container only if the new image works. Safe to run daily from cron:
# with nothing new, it changes nothing. khive follows its latest stable release, so two checks come first:
#   1. the image build runs tests/khive_smoke.py against the khive it just installed
#   2. the new image migrates and reads a copy of the live khive databases (agent/khive_rehearse.py)
# If either fails, this exits non-zero and the running container stays as it is.
# Usage: deploy/update.sh [force]   (force skips the second check)
set -euo pipefail
cd "$(dirname "$0")/.."
dc() { docker compose -f deploy/compose.yaml "$@"; }
r=/opt/agent/khive_rehearse.py
dc build
if [ "${1:-}" != force ] && dc exec -T agent test -f "$r" 2>/dev/null; then
  dc exec -T agent python3 "$r" copy | docker run --rm -i -v agent_models:/home/node/.lattice agent:local python3 "$r" check \
    || { echo "the new image can't use the live khive data; keeping the running container" >&2; exit 1; }
fi
dc up -d
