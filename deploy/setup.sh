#!/usr/bin/env bash
# One-time setup, run IN BASH on the box that will host the agent (zsh users: `bash deploy/setup.sh`).
# Prompts for secrets with hidden input, writes agent.env (chmod 600) and starts the container.
# Never prints a secret value.
set -euo pipefail
cd "$(dirname "$0")/.."
ENV="$PWD/agent.env"

ask_secret() { # name prompt
  local v=""
  while [ -z "$v" ]; do read -rsp "$2: " v; echo; [ -z "$v" ] && echo "   (empty; paste again)"; done
  printf -v "$1" '%s' "$v"; echo "   got ${#v} chars"
}

echo "1) Claude token: run 'claude setup-token' anywhere Claude Code is installed (starts sk-ant-oat)."
ask_secret CLAUDE "   Paste CLAUDE_CODE_OAUTH_TOKEN"
echo "2) GitHub fine-grained token: https://github.com/settings/personal-access-tokens/new"
echo "   Repository access: your repos. Contents, Issues, Pull requests, Actions, Workflows RW; Metadata R."
ask_secret GHT "   Paste GH_TOKEN"
read -rp "3) Agent name (e.g. Ruru): " NAME
read -rp "4) Home repo for its issues (owner/repo): " REPO
read -rp "5) Your GitHub login: " OWNER
read -rp "6) Public HTTPS URL for its A2A front door (blank to set up later): " PUBURL
TOPIC="$(echo "$NAME" | tr '[:upper:]' '[:lower:]')-$(openssl rand -hex 10)"

umask 077
cat > "$ENV" <<EOV
CLAUDE_CODE_OAUTH_TOKEN=$CLAUDE
GH_TOKEN=$GHT
AGENT_NAME=$NAME
AGENT_HOME_REPO=$REPO
AGENT_OWNER=$OWNER
PEERLINK_PUBLIC_URL=${PUBURL:-http://127.0.0.1:8080/}
AGENT_NTFY_TOPIC=$TOPIC
AGENT_INTERVAL=900
AGENT_MAX_PARALLEL=3
EOV
echo "Wrote $ENV (keys: $(cut -d= -f1 "$ENV" | tr '\n' ' '))"
ln -sfn ../agent.env deploy/.env   # compose reads peerlink's public settings from here

for l in task:0e8a16 inbox:1d76db escalation:b60205 in-progress:fbca04 blocked:d93f0b; do
  GH_TOKEN="$GHT" gh label create "${l%%:*}" -c "${l##*:}" -R "$REPO" >/dev/null 2>&1 || true
done
echo "Labels ensured on $REPO"

docker compose -f deploy/compose.yaml up -d --build --force-recreate
echo
echo "Phone pushes: install the ntfy app and subscribe to topic:  $TOPIC   (treat it like a password)"
echo "Watch it wake up: docker compose -f deploy/compose.yaml logs -f"
echo "Let a peer in:    docker compose -f deploy/compose.yaml exec peerlink peerlink issue-key <their-name>"
