#!/bin/bash
# khive-as <actor> [ops]: message the agent and update your own tasks in the agent's khive, as a builder. Builders reach it with
#   ssh <container host> docker exec -i <container> khive-as <host>-<session> <<'EOF'
#   comm.reply(id="...", content="...")
#   EOF
# Ops come from stdin (use that over ssh, so no remote shell re-parses them) or the arguments;
# several ops go in one [a, b] batch. `boss reach` prints the exact command.
# Only the message and task verbs in khive_ops.py are accepted. The agent's memory, graph and reminders are out of reach.
set -uo pipefail
a=${1:-}; shift
[[ "$a" =~ ^[a-z0-9][a-z0-9._-]{0,63}$ ]] || { echo "usage: khive-as <actor> [ops]   (ops on stdin if omitted)" >&2; exit 2; }
case "$a" in
  "${AGENT_KHIVE_ACTOR:-agent}"|agent|owner|local) echo "khive-as: builders use their own actor, not $a" >&2; exit 2 ;;
esac
if [ $# -gt 0 ]; then ops="$*"; else ops=$(cat); fi
[ -n "${ops//[[:space:]]/}" ] || { echo "khive-as: no ops given" >&2; exit 2; }
cd "$HOME" || exit 1
checked=$(python3 -I "${AGENT_HOME:-/opt/agent}/khive_ops.py" "$a" <<<"$ops") || exit 2
exec kkernel exec --actor "$a" --presentation agent --log error "$checked" 2> >(grep -Ev '^(actor|database|volume locks|wal_ceiling): | (INFO|WARN) khive\.boot: ' >&2)
