#!/usr/bin/env bash
# Tell the owner something: an ntfy push and/or a Slack DM from the agent's Slack app, whichever is configured.
# Never prints secrets.
# Usage: notify.sh [--key <subject>] "<message>"
# Rate-limited so a flood of attempts can't page you all night: at most one push per subject per
# AGENT_NOTIFY_GAP seconds (default 10 min) and AGENT_NOTIFY_DAILY pushes per UTC day (default 20).
# The subject defaults to the first URL in the message, else the message with its numbers stripped.
# Suppressed pushes are logged to $AGENT_STATE/notify.log and counted in the next push that goes out.
set -uo pipefail
key=""
if [ "${1:-}" = "--key" ]; then key="${2:?key}"; shift 2; fi
msg="${1:?message}"
slack_on=""; [ -n "${SLACK_BOT_TOKEN:-}" ] && [ -n "${SLACK_OWNER_ID:-}" ] && slack_on=1
[ -z "${AGENT_NTFY_TOPIC:-}" ] && [ -z "$slack_on" ] && { echo "notify (no channel set): $msg"; exit 0; }
state_dir="${AGENT_STATE:-/home/node/.agent}"
gap="${AGENT_NOTIFY_GAP:-600}"
cap="${AGENT_NOTIFY_DAILY:-20}"
st="$state_dir/notify.json"
nlog="$state_dir/notify.log"
mkdir -p "$state_dir"

if [ -z "$key" ]; then
  key=$(grep -oE 'https?://[^ ]+' <<<"$msg" | head -n1)
  [ -n "$key" ] || key=$(tr -d '0-9' <<<"$msg" | tr -s ' ' | cut -c1-80)
fi
key=$(printf '%s' "$key" | sha256sum | cut -c1-16)
now=$(date +%s)
day=$(date -u +%F)

exec 9>"$st.lock"
flock -w 10 9 || true
s=$(jq -c . "$st" 2>/dev/null) || s='{}'
[ -n "$s" ] || s='{}'
# new day: reset the count; forget subjects older than a day
s=$(jq -c --arg d "$day" --argjson now "$now" '
  (if .day != $d then .day = $d | .count = 0 else . end)
  | .keys = ((.keys // {}) | with_entries(select(.value > $now - 86400)))
  | .count //= 0 | .suppressed //= 0' <<<"$s")
last=$(jq -r --arg k "$key" '.keys[$k] // 0' <<<"$s")
count=$(jq -r .count <<<"$s")
why=""
[ $((now - last)) -lt "$gap" ] && why="same subject within $((gap / 60)) min"
[ -z "$why" ] && [ "$count" -ge "$cap" ] && why="daily cap of $cap reached"
if [ -n "$why" ]; then
  s=$(jq -c '.suppressed += 1' <<<"$s")
  printf '%s\n' "$s" >"$st"
  n=$(jq -r .suppressed <<<"$s")
  echo "[$(date -u +%FT%TZ)] suppressed ($why) subject=$key: ${msg:0:200}" >>"$nlog"
  echo "notify: rate-limited ($why); not sent. $n suppressed since the last push; they're counted in the next one."
  exit 0
fi
n=$(jq -r .suppressed <<<"$s")
[ "$n" -gt 0 ] && msg="$msg

(+$n earlier notification(s) suppressed by the rate limit; see $nlog)"

sent=0
if [ -n "$slack_on" ]; then
  # The token goes in a header read from a file descriptor, so it never shows on a command line.
  slack() { curl -fsS -H @<(printf 'Authorization: Bearer %s\n' "$SLACK_BOT_TOKEN") "$@"; }
  dm=$(slack --data-urlencode "users=$SLACK_OWNER_ID" https://slack.com/api/conversations.open 2>/dev/null \
    | jq -r 'select(.ok == true) | .channel.id // empty' 2>/dev/null)
  smsg=${msg//"&"/"&amp;"}; smsg=${smsg//"<"/"&lt;"}; smsg=${smsg//">"/"&gt;"}   # Slack's three control characters
  if [ -n "$dm" ] && slack --data-urlencode "channel=$dm" --data-urlencode "text=$smsg" --data "unfurl_links=false" \
      https://slack.com/api/chat.postMessage 2>/dev/null | jq -e '.ok == true' >/dev/null 2>&1; then
    sent=1 && echo "notified (slack)"
  fi
fi
if [ -n "${AGENT_NTFY_TOPIC:-}" ] && curl -fsS -H "Title: ${AGENT_NAME:-Agent}" -d "$msg" "${AGENT_NTFY_SERVER:-https://ntfy.sh}/$AGENT_NTFY_TOPIC" >/dev/null; then
  sent=1 && echo "notified (ntfy)"
fi
if [ "$sent" = 1 ]; then
  s=$(jq -c --arg k "$key" --argjson now "$now" '.keys[$k] = $now | .count += 1 | .suppressed = 0' <<<"$s")
  printf '%s\n' "$s" >"$st"
  [ "$n" -gt 0 ] && echo "[$(date -u +%FT%TZ)] sent, including a count of $n suppressed" >>"$nlog"
else
  echo "notify failed"
fi
