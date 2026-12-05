#!/usr/bin/env bash
# One tick: build a briefing from GitHub, skip if nothing changed, otherwise wake Claude.
set -uo pipefail

: "${AGENT_HOME_REPO:?set AGENT_HOME_REPO, e.g. you/your-agent}"
: "${AGENT_OWNER:?set AGENT_OWNER to your GitHub login}"
: "${AGENT_NAME:=Agent}"
: "${AGENT_STATE:=/home/node/.agent}"
: "${AGENT_IDLE_MAX:=21600}"          # force a full tick at least this often (s)
: "${AGENT_TICK_TIMEOUT:=3000}"       # hard cap on one tick (s)
: "${AGENT_MODEL:=}"
: "${AGENT_MAX_PARALLEL:=3}"
export AGENT_NAME AGENT_HOME_REPO AGENT_OWNER AGENT_STATE AGENT_MAX_PARALLEL

mkdir -p "$AGENT_STATE/ticks"
log() { echo "[$(date -u +%FT%TZ)] $*"; }

tasks=$(gh issue list -R "$AGENT_HOME_REPO" -l task -s open -L 50 \
  --json number,title,labels,author,updatedAt \
  | jq --arg o "$AGENT_OWNER" '[.[] | select(.author.login==$o) | {number,title,labels:[.labels[].name],updatedAt}]') || { log "gh failed (tasks)"; exit 1; }
# Peer agents reach this agent over A2A (peerlink container); messages queue on the shared volume.
inbox=$(peerlink inbox 2>/dev/null || echo '[]')
peer_replies=$(peerlink check 2>/dev/null || echo '[]')
# khive: fire due reminders/schedules first (no daemon here, so nothing else does), then read the agent's
# unread comm (builder replies, reminders) and open gtd tasks. Stable fields only, so the hash moves
# exactly when something new arrives or a task changes.
(cd ~ && kkernel exec --pending-events >/dev/null 2>&1) || log "khive pending-events drain failed"
khive=$(cd ~ && kkernel exec --actor "${AGENT_KHIVE_ACTOR:-agent}" --presentation agent --log error \
  '[comm.inbox(status="unread", limit=30), gtd.tasks(limit=50)]' 2>/dev/null \
  | jq -c '{unread: [.results[0].result.messages[]? | {id: .full_id, from, subject, thread_id: .properties.thread_id, at: .created_at, text: (.content // .preview | .[0:600])}],
            tasks: [(.results[1].result | if type=="object" then .tasks else . end)[]? | {id: .full_id, title, assignee, status, priority, updated_at}]}' 2>/dev/null) \
  || khive='{"error":"khive unavailable"}'
[ -n "$khive" ] || khive='{"error":"khive unavailable"}'
escalations=$(gh issue list -R "$AGENT_HOME_REPO" -l escalation -s open -L 20 --json number,title,updatedAt) || exit 1
prs=$(gh search prs "Opened by $AGENT_NAME" in:body --owner "$AGENT_OWNER" --state open --json repository,number,title,updatedAt -L 30 2>/dev/null || echo '[]')

briefing=$(jq -n --argjson tasks "$tasks" --argjson inbox "$inbox" --argjson esc "$escalations" --argjson prs "$prs" --argjson replies "$peer_replies" --argjson khive "$khive" \
  '{open_tasks:$tasks, trusted_inbox:$inbox, open_escalations:$esc, open_agent_prs:$prs, replies_from_peers:$replies,
    khive_unread:$khive.unread, gtd_open:$khive.tasks, khive_error:$khive.error}')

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
Known peers: $(peerlink peers 2>/dev/null | jq -r 'keys|join(", ")' 2>/dev/null || echo none). Builder hosts: $(boss hosts 2>/dev/null | tr '\n' ' ' || echo unset); default builder session: ${AGENT_BUILDER_SESSION:-unset}.

Briefing (filtered: tasks by owner only; trusted_inbox = A2A messages from keyed peers, replies_from_peers = answers to messages you sent; use `peerlink`. khive_unread = your unread khive comm: builder replies and your own due reminders; gtd_open = open khive tasks, with each builder as assignee):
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
