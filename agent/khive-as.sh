#!/bin/bash
# khive-as <actor> [ops]: run khive verbs in the agent's khive as a builder. Builders reach it with
#   ssh <container host> docker exec -i <container> khive-as <host>-<session> <<'EOF'
#   comm.reply(id="...", content="...")
#   EOF
# Ops come from stdin (use that over ssh, so no remote shell re-parses them) or the arguments;
# several ops go in one [a, b] batch. `boss reach` prints the exact command.
set -uo pipefail
a=${1:-}; shift
[[ "$a" =~ ^[a-z0-9][a-z0-9._-]{0,63}$ ]] || { echo "usage: khive-as <actor> [ops]   (ops on stdin if omitted)" >&2; exit 2; }
[ "$a" = "${AGENT_KHIVE_ACTOR:-agent}" ] && { echo "khive-as: builders use their own actor, not the agent's" >&2; exit 2; }
if [ $# -gt 0 ]; then ops="$*"; else ops=$(cat); fi
[ -n "${ops//[[:space:]]/}" ] || { echo "khive-as: no ops given" >&2; exit 2; }
cd "$HOME" || exit 1
exec kkernel exec --actor "$a" --presentation agent --log error "$ops" 2> >(grep -Ev '^(actor|database|volume locks|wal_ceiling): | (INFO|WARN) khive\.boot: ' >&2)
