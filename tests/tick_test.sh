#!/usr/bin/env bash
# tick.sh briefing tests with stub gh/peerlink/kkernel/claude. Usage: tests/tick_test.sh [path/to/tick.sh]
# Covers the red-team R1 failure (7 x 20 KB inbox items, or one 20k-emoji item, used to blank the briefing
# with "jq: Argument list too long"), the inbox cap, briefing_error, and the M1 author filter on PRs.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tick=${1:-$here/../agent/tick.sh}
fail=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fail=1; }

run() {  # run <inbox-jq-expr> [env...]: fresh state, run tick.sh, leave results in $STUB_DIR
  STUB_DIR=$(mktemp -d); export STUB_DIR
  mkdir -p "$STUB_DIR/home" "$STUB_DIR/work" "$STUB_DIR/state"
  cp "$here/../agent/persona.md" "$here/../agent/mcp.json" "$STUB_DIR/home/"
  # printed the way peerlink prints it (json.dumps: non-ASCII escaped, so one emoji is 12 bytes)
  jq -n "$1" | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)))' >"$STUB_DIR/inbox.json"
  shift
  env "$@" PATH="$here/stubs:$PATH" AGENT_HOME="$STUB_DIR/home" AGENT_WORK="$STUB_DIR/work" AGENT_STATE="$STUB_DIR/state" \
    AGENT_OWNER=owner AGENT_HOME_REPO=owner/agent bash "$tick" </dev/null >"$STUB_DIR/out" 2>&1
  echo $? >"$STUB_DIR/rc"
  # the briefing is the fenced json block in the prompt claude read on stdin
  sed -n '/^```json$/,/^```$/p' "$STUB_DIR/claude.stdin" 2>/dev/null | sed '1d;$d' >"$STUB_DIR/briefing.json"
}
B() { jq -r "$1" "$STUB_DIR/briefing.json" 2>/dev/null; }

big='[range(7) | {task_id: "t\(.)", peer: "kea", text: ("A" * 20000), received: "now"}]'
run "$big"
if grep -q "Argument list too long" "$STUB_DIR/out"; then bad "7x20KB: jq argv overflow"; else ok "7x20KB: no argv overflow"; fi
[ "$(B '.peer_messages_untrusted.items | length')" = 7 ] && ok "7x20KB: 7 items in briefing" || bad "7x20KB: items=$(B '.peer_messages_untrusted.items|length') out=$(cat "$STUB_DIR/out")"
[ "$(B '[.peer_messages_untrusted.items[].text | utf8bytelength] | max')" -le 2200 ] 2>/dev/null && ok "7x20KB: each text cut to ~2 KB" || bad "7x20KB: text not cut"
[ "$(B '.peer_messages_untrusted.items[0].text_cut_from_chars')" = 20000 ] && ok "7x20KB: original length recorded" || bad "7x20KB: no cut marker"
[ "$(B 'has("briefing_error")')" = false ] && ok "7x20KB: no briefing_error" || bad "7x20KB: unexpected briefing_error $(B .briefing_error)"
[ "$(B '.open_tasks | map(.number)')" = "$(jq -n '[1]')" ] && ok "tasks filtered to owner" || bad "tasks: $(B .open_tasks)"
[ "$(sort -n "$STUB_DIR/claude.argsizes" | tail -1)" -lt 32768 ] && ok "no huge argv to claude (prompt on stdin)" || bad "claude argv too big"
grep -qx -- "-p" "$STUB_DIR/claude.args" && grep -q "Tick at" "$STUB_DIR/claude.stdin" && ok "prompt arrives on stdin" || bad "prompt not on stdin"
grep -q 'search prs.*--author owner' "$STUB_DIR/calls" && ok "PR search filters by author" || bad "PR search has no --author"
grep -q '_untrusted hold text from outside' "$STUB_DIR/claude.stdin" && ok "prompt labels untrusted fields" || bad "no untrusted label"

run '[{task_id: "e", peer: "kea", text: ("😀" * 20000), received: "now"}]'
[ "$(B '.peer_messages_untrusted.items[0].text | utf8bytelength')" -le 2200 ] 2>/dev/null && ok "20k emoji: cut to ~2 KB" || bad "20k emoji: $(cat "$STUB_DIR/out")"
[ "$(B 'has("briefing_error")')" = false ] && ok "20k emoji: no briefing_error" || bad "20k emoji: briefing_error"

run '[range(15) | {task_id: "t\(.)", peer: "kea", text: "hi", received: "now"}]'
[ "$(B '"\(.peer_messages_untrusted.items | length),\(.peer_messages_untrusted.truncated)"')" = "10,5" ] \
  && ok "15 items: 10 shown, truncated=5" || bad "15 items: $(B .peer_messages_untrusted)"

run '[]' STUB_FAIL=inbox
B '.briefing_error' | grep -q '^inbox: inbox exploded' && ok "failed inbox: briefing_error says so" || bad "failed inbox: $(B .briefing_error)"
grep -q 'briefing_error: inbox' "$STUB_DIR/out" && ok "failed inbox: logged" || bad "failed inbox: not logged"

exit $fail
