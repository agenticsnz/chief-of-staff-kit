#!/usr/bin/env bash
# agent-gate.sh tests: `relay` runs a stub claude found on the login PATH; `peek` reads fixture
# transcripts in a temp HOME (filtering, redaction, caps, strict parsing); everything else is denied,
# and the log never holds the prompt or peek output.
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
[ "$(( $(wc -l <"$H/.agent-gate.log") ))" = 8 ] && ok "a newline in the request stays on one log line" || bad "log lines: $(wc -l <"$H/.agent-gate.log")"
# --- peek: fixture transcripts in the temp HOME -------------------------------------------------
P=$H/.claude/projects/-work-proj; S=$H/.claude/sessions; mkdir -p "$P" "$S"
U1=11111111-2222-4333-8444-555555555555; U2=22222222-2222-4333-8444-555555555555
U3=33333333-2222-4333-8444-555555555555; U4=44444444-2222-4333-8444-555555555555
sess() {  # sess <file> <name> <uuid> <pid>
  jq -cn --arg n "$2" --arg u "$3" --argjson p "$4" '{pid:$p,sessionId:$u,cwd:"/work/proj",name:$n,nameSource:"derived",kind:"interactive",status:"idle",updatedAt:1}' >"$S/$1.json"
}
asst() {  # asst <timestamp> <text> [sidechain]: an assistant entry with thinking, text and a tool_use
  jq -cn --arg t "$1" --arg x "$2" --argjson sc "${3:-false}" '{type:"assistant",isSidechain:$sc,timestamp:$t,message:{role:"assistant",content:[{type:"thinking",thinking:"THINKINGTEXT"},{type:"text",text:$x},{type:"tool_use",id:"t1",name:"Bash",input:{command:"echo TOOLINPUT"}}]}}'
}
user() { jq -cn --arg x "$1" '{type:"user",timestamp:"2026-01-01T00:00:00Z",message:{role:"user",content:$x}}'; }
{
  user "USERMESSAGE please do it"
  asst 2026-01-01T00:00:01Z "reply one"
  jq -cn '{type:"user",message:{role:"user",content:[{type:"tool_result",tool_use_id:"t1",content:"TOOLRESULT assistant"}]}}'
  jq -cn '{type:"system",subtype:"x",content:"SYSTEMENTRY assistant"}'
  jq -cn '{type:"attachment",attachment:{type:"file",content:"ATTACHMENTX assistant"}}'
  asst 2026-01-01T00:00:02Z "reply two"
  asst 2026-01-01T00:00:03Z "SIDECHAINX" true
  jq -cn '{type:"assistant",message:{role:"assistant",content:[{type:"image",source:{data:"IMAGEDATA"}},{type:"tool_use",id:"t2",name:"Read",input:{file_path:"/TOOLONLY"}}]}}'
  asst 2026-01-01T00:00:04Z "reply three"
  user "USERMESSAGE2"
} >"$P/$U1.jsonl"
sess 1001 builder-1a "$U1" $$
sess 1002 stale-1 "$U2" 999999999       # dead pid: not a live session
cp "$P/$U1.jsonl" "$P/$U2.jsonl"
sess 1003 '../../etc' "$U1" $$          # a name the gate refuses before reading anything

out=$(gate "peek builder-1a" 2>&1); rc=$?
[ $rc -eq 0 ] && ok "peek runs" || bad "peek rc=$rc: $out"
[ "$(grep -c '^reply ' <<<"$out")" = 3 ] && grep -q '^\[2026-01-01T00:00:04Z\]$' <<<"$out" && ok "peek prints the last 3 text blocks with timestamps" || bad "peek default: $out"
for x in USERMESSAGE TOOLRESULT TOOLINPUT TOOLONLY THINKINGTEXT SYSTEMENTRY ATTACHMENTX IMAGEDATA SIDECHAINX; do
  grep -q "$x" <<<"$out" && bad "peek leaked $x" || ok "peek leaves out $x"
done
out=$(gate "peek builder-1a 2" 2>&1)
[ "$(grep -c '^reply ' <<<"$out")" = 2 ] && ! grep -q 'reply one' <<<"$out" && [ "$(tail -1 <<<"$out")" = "reply three" ] && ok "peek n=2: newest two, oldest first" || bad "peek 2: $out"
out=$(gate "peek builder-1a 1" 2>&1)
[ "$out" = $'[2026-01-01T00:00:04Z]\nreply three' ] && ok "peek n=1" || bad "peek 1: $out"
out=$(gate "peek stale-1" 2>&1); rc=$?
[ $rc -eq 2 ] && [ "$out" = "no such session" ] && ok "peek skips dead sessions" || bad "stale: rc=$rc $out"
out=$(gate "peek nosuch" 2>&1); rc=$?
[ $rc -eq 2 ] && [ "$out" = "no such session" ] && ok "peek: no such session, exit 2" || bad "missing: rc=$rc $out"

# redaction: each secret shape becomes [redacted]. Fakes are assembled here so no scanner sees them whole.
a36=$(printf 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8'); hex40=$(printf '0123456789abcdef0123456789abcdef01234567')
declare -a SEC=(
  "gh""p_$a36" "gh""o_$a36" "github""_pat_11ABCDEFG0123456789_$a36" "sk-""ant-api03-$a36"
  "AK""IA0123456789ABCDEF" "xo""xb-1234567890-abcdefABCDEF" "xo""xp-1234567890-abcdefABCDEF"
  "$hex40" "QUJD+REVGR0hJSktMTU5PUFFSU1RVVldYWVo/YWJjZGVmZ2g=")
txt="keys: ${SEC[*]}
Authorization: Bearer eyJhbGciOi.payload123.sig456
password=hunter2pw token=tokvalue77 secret=\"quoted secret val\" DB_PASSWORD=dbpw99
-----BEGIN OPENSSH PRIVATE KEY-----
PRIVKEYBODYLINE
-----END OPENSSH PRIVATE KEY-----
plain words stay: /home/user/Projects/app and abc123"
asst 2026-01-02T00:00:00Z "$txt" >"$P/$U3.jsonl"
sess 1004 redact-1 "$U3" $$
out=$(gate "peek redact-1 1" 2>&1)
for s in "${SEC[@]}" eyJhbGciOi hunter2pw tokvalue77 "quoted secret val" dbpw99 PRIVKEYBODYLINE "PRIVATE KEY"; do
  grep -qF -- "$s" <<<"$out" && bad "not redacted: ${s:0:12}..." || ok "redacted: ${s:0:12}..."
done
grep -q 'Bearer \[redacted\]' <<<"$out" && grep -q 'password=\[redacted\]' <<<"$out" && grep -q 'DB_PASSWORD=\[redacted\]' <<<"$out" && ok "redaction keeps the key names" || bad "redaction shape: $out"
grep -q '/home/user/Projects/app and abc123' <<<"$out" && ok "ordinary text survives redaction" || bad "over-redacted: $out"

# caps: 1500 characters a block, 4 KB in all
long=$(head -c 3000 </dev/zero | tr '\0' 'w')
for i in 1 2 3 4 5; do asst "2026-01-03T00:00:0${i}Z" "$i ${long// /}"; done >"$P/$U4.jsonl"
sess 1005 long-1 "$U4" $$
out=$(gate "peek long-1 5" 2>/dev/null)
[ "$(printf '%s' "$out" | wc -c)" -le 4096 ] && ok "peek output capped at 4 KB ($(printf '%s' "$out" | wc -c) bytes)" || bad "total cap: $(printf '%s' "$out" | wc -c)"
max=$(grep -v '^\[' <<<"$out" | awk '{ if (length($0) > m) m = length($0) } END { print m }')
[ "$max" -le 1506 ] && grep -q '^5 w' <<<"$out" && ok "blocks cut to 1500 characters, newest kept (longest line $max)" || bad "block cap: $max"

# strict request parsing
long65=$(printf 'a%.0s' $(seq 65))
for req in "peek" "peek " "peek ../../etc" "peek ../x" "peek a/b" "peek builder 1a" "peek builder-1a;id" "peek builder-1a 0" \
  "peek builder-1a 6" "peek builder-1a x" "peek builder-1a 1.5" "peek builder-1a -1" "peek builder-1a 3 4" "peek builder-1a 03" \
  "peek  builder-1a" "peek builder-1a " "peek $long65" $'peek builder-1a\nid' "peek \$(id)" "PEEK builder-1a" "peek builder-1a | cat"; do
  out=$(gate "$req" </dev/null 2>&1); rc=$?
  [ $rc -eq 1 ] && [ "$out" = "denied" ] && ok "denied: ${req//$'\n'/\\n}" || bad "not denied: $req (rc=$rc, $out)"
done
out=$(gate "peek $(printf 'a%.0s' $(seq 64))" 2>&1); rc=$?
[ $rc -eq 2 ] && ok "a 64-character name is accepted (and not found)" || bad "64 chars: rc=$rc $out"
grep -q "verb=peek\\\\ builder-1a\\\\ 2 .* allowed" "$H/.agent-gate.log" && ok "peek calls are logged" || bad "peek log: $(grep peek "$H/.agent-gate.log" | head -3)"
grep -q 'reply three\|hunter2pw' "$H/.agent-gate.log" && bad "peek output leaked into the log" || ok "peek output not logged"
rm -rf "$H"
exit $fail
