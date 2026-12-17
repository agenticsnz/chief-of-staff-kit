#!/usr/bin/env bash
# notify.sh rate-limit tests, with a stub curl that logs pushes instead of sending them.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
STUB_DIR=$(mktemp -d); export STUB_DIR
unset SLACK_BOT_TOKEN SLACK_OWNER_ID
export PATH="$here/stubs:$PATH" AGENT_STATE="$STUB_DIR/state" AGENT_NTFY_TOPIC=test-topic AGENT_NOTIFY_DAILY=5
n() { bash "$here/../agent/notify.sh" "$@"; }
pushes() { wc -l <"$STUB_DIR/pushes" 2>/dev/null || echo 0; }
fail=0
check() { if [ "$1" = "$2" ]; then echo "ok   $3"; else echo "FAIL $3 (got $1, want $2)"; fail=1; fi; }

n "Blocked on a token https://github.com/o/r/issues/1" >/dev/null
check "$(pushes)" 1 "first push goes out"
out=$(n "Blocked on a token, again https://github.com/o/r/issues/1")
check "$(pushes)" 1 "same subject within 10 min is suppressed"
grep -q "rate-limited" <<<"$out" && echo "ok   suppression is reported to the caller" || { echo "FAIL no suppression message"; fail=1; }
grep -q "suppressed (same subject" "$AGENT_STATE/notify.log" && echo "ok   suppression is logged" || { echo "FAIL not logged"; fail=1; }
n "3 ticks failed in a row" >/dev/null; n "4 ticks failed in a row" >/dev/null
check "$(pushes)" 2 "subject without a URL ignores numbers"
n --key k2 "Something else https://github.com/o/r/issues/1" >/dev/null
check "$(pushes)" 3 "--key sets the subject"
[ "$(grep -c "+1 earlier notification" "$STUB_DIR/pushes")" = 2 ] && echo "ok   next push carries the suppressed count" || { echo "FAIL suppressed count not carried"; fail=1; }
n "d https://x/4" >/dev/null; n "e https://x/5" >/dev/null; n "f https://x/6" >/dev/null
check "$(pushes)" 5 "daily cap reached at 5"
n "g https://x/7" | grep -q "daily cap" && echo "ok   over the cap is suppressed" || { echo "FAIL cap not enforced"; fail=1; }
check "$(pushes)" 5 "no push over the cap"
# a new UTC day resets the cap; an old subject is allowed again after the gap
jq '.day = "2000-01-01" | .keys |= map_values(. - 700)' "$AGENT_STATE/notify.json" >"$STUB_DIR/s" && mv "$STUB_DIR/s" "$AGENT_STATE/notify.json"
n "Blocked on a token https://github.com/o/r/issues/1" >/dev/null
check "$(pushes)" 6 "new day and gap passed: allowed again"

# Slack: escalations go to the owner's DM, the token never appears in curl's arguments
STUB_DIR=$(mktemp -d); export STUB_DIR AGENT_STATE="$STUB_DIR/state" SLACK_BOT_TOKEN=xoxb-test-secret-123 SLACK_OWNER_ID=UOWNER
unset AGENT_NTFY_TOPIC
out=$(n "Need a DNS change <now> & then https://github.com/o/r/issues/9")
grep -q "notified (slack)" <<<"$out" && echo "ok   slack DM sent" || { echo "FAIL slack not sent: $out"; fail=1; }
grep -q "users=UOWNER .*conversations.open" "$STUB_DIR/pushes" && grep -q "chat.postMessage" "$STUB_DIR/pushes" \
  && grep -q "channel=D123" "$STUB_DIR/pushes" && echo "ok   DM opened with the owner and posted there" || { echo "FAIL wrong slack calls"; fail=1; }
grep -q "text=Need a DNS change &lt;now&gt; &amp; then" "$STUB_DIR/pushes" && echo "ok   slack control characters escaped" || { echo "FAIL not escaped"; fail=1; }
grep -q "xoxb-test-secret-123" "$STUB_DIR/pushes" && { echo "FAIL token on the command line"; fail=1; } || echo "ok   token never on the command line"
exit $fail
