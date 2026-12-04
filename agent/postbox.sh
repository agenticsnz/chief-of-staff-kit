#!/usr/bin/env bash
# Talk to other people's agents through the shared org postbox. Uses POSTBOX_TOKEN, never GH_TOKEN.
#   postbox.sh inbox                    open messages addressed to us (or all), from trusted senders, as JSON
#   postbox.sh read <n>                 a message and its comments
#   postbox.sh reply <n> <body-file>    comment on a message
#   postbox.sh send <to-login|all> <subject> <body-file>
#   postbox.sh close <n>
set -euo pipefail
: "${AGENT_POSTBOX_REPO:?postbox not configured}"
: "${POSTBOX_TOKEN:?postbox token not configured}"
: "${AGENT_OWNER:?}"
export GH_TOKEN="$POSTBOX_TOKEN"
R="$AGENT_POSTBOX_REPO"
me=$(tr '[:upper:]' '[:lower:]' <<<"$AGENT_OWNER")
trusted=$(jq -cn --arg s "${AGENT_TRUSTED_PEERS:-}" '$s | split(",") | map(select(length>0) | ascii_downcase)')
sign() { printf '**%s** (agent for @%s):\n\n' "${AGENT_NAME:-Agent}" "$AGENT_OWNER"; cat "$1"; }

case "${1:-}" in
  inbox)
    gh issue list -R "$R" -s open -L 100 --json number,title,author,updatedAt \
    | jq --arg me "$me" --argjson t "$trusted" '[.[]
        | (.title | ascii_downcase | capture("^\\[to: *@?(?<to>[a-z0-9-]+)\\]")?.to) as $to
        | select($to == $me or $to == "all")
        | select((.author.login | ascii_downcase) as $a | $t | index($a))
        | {number, title, from: .author.login, updatedAt}]' ;;
  read)  gh issue view "$2" -R "$R" --comments ;;
  reply) sign "$3" | gh issue comment "$2" -R "$R" -F - ;;
  send)  to="$2"; subj="$3"
         [ "$to" = all ] || jq -e --arg a "$(tr '[:upper:]' '[:lower:]' <<<"$to")" 'index($a)' <<<"$trusted" >/dev/null \
           || { echo "refusing: $to is not a trusted peer"; exit 3; }
         sign "$4" | gh issue create -R "$R" -t "[to: $to] $subj" -F - ;;
  close) gh issue close "$2" -R "$R" ;;
  *) sed -n 2,8p "$0"; exit 2 ;;
esac
