#!/usr/bin/env bash
# agent-gate.sh tests: only the `relay` verb runs (a stub claude found on the login PATH), everything
# else is denied, and the log never holds the prompt.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
H=$(mktemp -d); mkdir -p "$H/bin"
cat >"$H/bin/claude" <<'STUB'
#!/bin/bash
echo "args: $*"; echo "pwd: $PWD"; echo "stdin: $(cat)"
STUB
chmod +x "$H/bin/claude"
printf 'export PATH="%s/bin:$PATH"\n' "$H" >"$H/.bash_profile"
gate() { env -i HOME="$H" PATH=/usr/bin:/bin SSH_CLIENT="10.0.0.9 5555 22" SSH_ORIGINAL_COMMAND="$1" bash "$here/../agent/agent-gate.sh"; }
fail=0
ok() { echo "ok   $1"; }; bad() { echo "FAIL $1"; fail=1; }

out=$(echo "secret prompt" | gate relay 2>&1); rc=$?
[ $rc -eq 0 ] && ok "relay runs" || bad "relay rc=$rc: $out"
grep -q -- "-p --model haiku --output-format text --strict-mcp-config --tools ListAgents,SendMessage --allowedTools ListAgents,SendMessage --disallowedTools" <<<"$out" && ok "relay limits claude to ListAgents and SendMessage" || bad "relay args: $out"
grep -qx "pwd: $H" <<<"$out" && ok "relay runs in HOME" || bad "relay cwd: $out"
grep -qx "stdin: secret prompt" <<<"$out" && ok "stdin reaches claude" || bad "stdin: $out"
for req in "" "id" "relay; id" "relay id" "bash -lc relay" "cat ~/.ssh/authorized_keys" $'relay\nid'; do
  out=$(gate "$req" </dev/null 2>&1); rc=$?
  [ $rc -eq 1 ] && [ "$out" = "denied" ] && ok "denied: ${req//$'\n'/\\n}" || bad "not denied: $req (rc=$rc, $out)"
done
[ "$(grep -c ' allowed$' "$H/.agent-gate.log")" = 1 ] && [ "$(grep -c ' denied$' "$H/.agent-gate.log")" = 7 ] && ok "one log line per call" || bad "log: $(cat "$H/.agent-gate.log")"
grep -q "10.0.0.9" "$H/.agent-gate.log" && ok "log has SSH_CLIENT" || bad "no client in log"
grep -q "secret prompt" "$H/.agent-gate.log" && bad "prompt leaked into the log" || ok "prompt not logged"
[ "$(wc -l <"$H/.agent-gate.log")" = 8 ] && ok "a newline in the request stays on one log line" || bad "log lines: $(wc -l <"$H/.agent-gate.log")"
rm -rf "$H"
exit $fail
