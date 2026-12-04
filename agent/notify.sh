#!/usr/bin/env bash
# Push one line to your phone via ntfy, if a topic is configured. Silent no-op otherwise.
msg="${1:?message}"
[ -z "${AGENT_NTFY_TOPIC:-}" ] && { echo "notify (no topic set): $msg"; exit 0; }
curl -fsS -H "Title: ${AGENT_NAME:-Agent}" -d "$msg" "${AGENT_NTFY_SERVER:-https://ntfy.sh}/$AGENT_NTFY_TOPIC" >/dev/null \
  && echo "notified" || echo "notify failed"
