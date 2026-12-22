#!/usr/bin/env bash
# The night shift: tick, sleep for as long as the agent asked, repeat. Forever.
set -uo pipefail
: "${AGENT_STATE:=/home/node/.agent}"
: "${AGENT_INTERVAL:=900}"     # default sleep (s) when the agent doesn't ask for one
mkdir -p "$AGENT_STATE"

# Wait for config rather than failing in a loop. Checks every 10 min; heartbeat stays fresh.
until /opt/agent/bootstrap.sh; do
  echo "[$(date -u +%FT%TZ)] not configured yet; see agent.env.example. Retrying in 10 min."
  for _ in $(seq 10); do date +%s > "$AGENT_STATE/heartbeat"; sleep 60; done
done

# Slack chat (Socket Mode, DMs from SLACK_OWNER_ID only), if its tokens are set, restarted if it dies.
if [ -n "${SLACK_BOT_TOKEN:-}" ] && [ -n "${SLACK_APP_TOKEN:-}" ]; then
  ( while true; do /home/node/.peerlink/bin/python /opt/agent/slack/bot.py; echo "slack bot exited; restarting in 10s"; sleep 10; done ) &
fi

# Web chat on :8090 (refuses everyone until Cloudflare Access is configured), restarted if it dies.
( cd /opt/agent/webchat && while true; do /home/node/.peerlink/bin/python server.py; echo "webchat exited; restarting in 10s"; sleep 10; done ) &

# Between ticks, once a minute: fire due khive reminders/schedules, and wake early if the agent's unread
# comm grew (a builder replied, or a reminder came due).
unread() { (cd ~ && kkernel exec --actor "${AGENT_KHIVE_ACTOR:-agent}" --presentation agent --log error 'comm.unread()' 2>/dev/null) | jq -r '.results[0].result.count // empty' 2>/dev/null; }
pulse() {  # 0 = wake now
  (cd ~ && kkernel exec --pending-events >/dev/null 2>&1)
  local n; n=$(unread)
  [ -n "$n" ] && [ -n "$base" ] && [ "$n" -gt "$base" ]
}

fails=0
while true; do
  date +%s > "$AGENT_STATE/heartbeat"
  rm -f "$AGENT_STATE/next_sleep"
  if /opt/agent/tick.sh; then fails=0; else fails=$((fails+1)); fi

  s=$(cat "$AGENT_STATE/next_sleep" 2>/dev/null | tr -dc 0-9)
  s=${s:-$AGENT_INTERVAL}
  [ "$s" -lt 300 ] && s=300
  [ "$s" -gt 21600 ] && s=21600
  [ -f "$AGENT_STATE/peer-retry" ] && [ "$s" -gt 900 ] && s=900   # another agent is still waiting for an answer
  # back off on repeated failures, so a broken token doesn't burn the night
  [ "$fails" -gt 0 ] && s=$(( s * (fails < 5 ? fails : 5) ))
  [ "$fails" -eq 3 ] && /opt/agent/notify.sh "$AGENT_NAME: 3 ticks failed in a row. Check docker logs."
  echo "[$(date -u +%FT%TZ)] sleeping ${s}s"
  # sleep in slices so the heartbeat stays fresh for the healthcheck
  base=$(unread)
  end=$(( $(date +%s) + s ))
  while [ "$(date +%s)" -lt "$end" ]; do
    date +%s > "$AGENT_STATE/heartbeat"
    # peerlink wakes us through peerlink/wake (it can only see that directory); ./wake is for anything else
    if [ -f "$AGENT_STATE/wake" ] || [ -f "$AGENT_STATE/peerlink/wake" ]; then
      rm -f "$AGENT_STATE/wake" "$AGENT_STATE/peerlink/wake"; break
    fi
    sleep 60
    pulse && { echo "[$(date -u +%FT%TZ)] new khive comm; waking early"; break; }
  done
done
