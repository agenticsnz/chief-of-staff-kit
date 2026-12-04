#!/usr/bin/env bash
# One tick: build a briefing from GitHub, skip if nothing changed, otherwise wake Claude.
set -uo pipefail

: "${AGENT_HOME_REPO:?set AGENT_HOME_REPO, e.g. you/your-agent}"
: "${AGENT_OWNER:?set AGENT_OWNER to your GitHub login}"
: "${AGENT_NAME:=Agent}"
: "${AGENT_TRUSTED_PEERS:=}"          # comma-separated GitHub logins
: "${AGENT_STATE:=/home/node/.agent}"
: "${AGENT_IDLE_MAX:=21600}"          # force a full tick at least this often (s)
: "${AGENT_TICK_TIMEOUT:=3000}"       # hard cap on one tick (s)
: "${AGENT_MODEL:=}"
: "${AGENT_MAX_PARALLEL:=3}"
: "${AGENT_PEERS_FILE:=/opt/agent/peers.yaml}"
export AGENT_NAME AGENT_HOME_REPO AGENT_OWNER AGENT_TRUSTED_PEERS AGENT_STATE AGENT_MAX_PARALLEL AGENT_PEERS_FILE

mkdir -p "$AGENT_STATE/ticks"
log() { echo "[$(date -u +%FT%TZ)] $*"; }

trusted_json=$(jq -cn --arg s "$AGENT_TRUSTED_PEERS" '$s | split(",") | map(select(length>0) | ascii_downcase)')

tasks=$(gh issue list -R "$AGENT_HOME_REPO" -l task -s open -L 50 \
  --json number,title,labels,author,updatedAt \
  | jq --arg o "$AGENT_OWNER" '[.[] | select(.author.login==$o) | {number,title,labels:[.labels[].name],updatedAt}]') || { log "gh failed (tasks)"; exit 1; }
# Any open issue from a trusted peer is inbox, label or not (peers may lack permission to label).
inbox=$(gh issue list -R "$AGENT_HOME_REPO" -s open -L 100 \
  --json number,title,author,updatedAt \
  | jq --argjson t "$trusted_json" '[.[] | select((.author.login|ascii_downcase) as $a | $t | index($a)) | {number,title,from:.author.login,updatedAt}]') || exit 1
escalations=$(gh issue list -R "$AGENT_HOME_REPO" -l escalation -s open -L 20 --json number,title,updatedAt) || exit 1
prs=$(gh search prs "Opened by $AGENT_NAME" in:body --owner "$AGENT_OWNER" --state open --json repository,number,title,updatedAt -L 30 2>/dev/null || echo '[]')

briefing=$(jq -n --argjson tasks "$tasks" --argjson inbox "$inbox" --argjson esc "$escalations" --argjson prs "$prs" \
  '{open_tasks:$tasks, trusted_inbox:$inbox, open_escalations:$esc, open_agent_prs:$prs}')

hash=$(printf '%s' "$briefing" | sha256sum | cut -c1-16)
last_hash=$(cat "$AGENT_STATE/last_hash" 2>/dev/null || true)
last_full=$(cat "$AGENT_STATE/last_full" 2>/dev/null || echo 0)
now=$(date +%s)
busy=$(jq '[.open_tasks[] | select(.labels|index("in-progress"))] | length' <<<"$briefing")

if [ "$hash" = "$last_hash" ] && [ "$busy" = 0 ] && [ $((now - last_full)) -lt "$AGENT_IDLE_MAX" ]; then
  log "nothing changed ($hash); not waking the model"
  exit 0
fi

log "waking $AGENT_NAME (briefing $hash, $busy in progress)"
prompt=$(cat <<EOF
Tick at $(date -u +%FT%TZ). Home repo: $AGENT_HOME_REPO. Owner: $AGENT_OWNER.
Trusted peers: ${AGENT_TRUSTED_PEERS:-none}. Max parallel tasks: $AGENT_MAX_PARALLEL.

Briefing (filtered: tasks by owner only, inbox from trusted peers only):
\`\`\`json
$briefing
\`\`\`

Follow /opt/agent/operating-rules.md. Do one round of work, write next_sleep, then give the tick log.
EOF
)

args=(-p "$prompt"
      --append-system-prompt "$(cat /opt/agent/persona.md)"
      --mcp-config /opt/agent/mcp.json
      --dangerously-skip-permissions
      --output-format text)
[ -n "$AGENT_MODEL" ] && args+=(--model "$AGENT_MODEL")

out="$AGENT_STATE/ticks/$(date -u +%Y%m%dT%H%M%SZ).log"
cd /work || exit 1
timeout "$AGENT_TICK_TIMEOUT" claude "${args[@]}" >"$out" 2>&1
rc=$?
tail -n 20 "$out"
ls -1t "$AGENT_STATE/ticks" | tail -n +200 | sed "s|^|$AGENT_STATE/ticks/|" | xargs -r rm -f

if [ $rc -eq 0 ]; then
  echo "$hash" > "$AGENT_STATE/last_hash"
  echo "$now" > "$AGENT_STATE/last_full"
else
  log "tick failed rc=$rc (see $out)"
fi
exit $rc
