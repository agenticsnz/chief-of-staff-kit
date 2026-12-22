#!/usr/bin/env bash
# khive-as tests, like the SSH gate's: what the agent's briefs ask builders for goes through, everything else is refused and
# nothing at all reaches khive. kkernel is faked; tests/khive_smoke.py tries the same command on the real one.
# Usage: tests/khive_as_test.sh [path/to/khive-as.sh]
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cmd=${1:-$here/../agent/khive-as.sh}
export AGENT_HOME; AGENT_HOME=$(cd "$(dirname "$cmd")" && pwd)
D=$(mktemp -d); export D HOME=$D
T=11111111-2222-3333-4444-555555555555      # the builder's task
O=99999999-2222-3333-4444-555555555555      # someone else's
M=aaaaaaaa-2222-3333-4444-555555555555      # a memory
mkdir "$D/bin"
cat >"$D/bin/kkernel" <<'STUB'
#!/usr/bin/env bash
ops="${*: -1}"
case "$ops" in
  *'"tool": "get"'*)
    jq -c '{results: [.[] | .args.id as $i
      | if ($i | startswith("1111")) then {ok: true, result: {kind: "task", properties: {assignee: "laptop-x-1"}}}
        elif ($i | startswith("9999")) then {ok: true, result: {kind: "task", properties: {assignee: "owner"}}}
        elif ($i | startswith("aaaa")) then {ok: true, result: {kind: "memory", properties: {assignee: "laptop-x-1"}}}
        else {ok: false, error: "not found"} end]}' <<<"$ops" ;;
  *) printf '%s\n' "$@" >"$D/ran" ;;
esac
STUB
chmod +x "$D/bin/kkernel"
fail=0
as() { rm -f "$D/ran"; PATH="$D/bin:$PATH" bash "$cmd" "$1" >"$D/out" 2>"$D/err" <<<"$2"; }
yes() {  # yes <name> <ops> <jq check on what reached khive>
  if as laptop-x-1 "$2" && tail -n1 "$D/ran" | jq -e "$3" >/dev/null 2>&1; then echo "ok   $1"; else
    echo "FAIL $1: $(cat "$D/err") ran=$(tail -n1 "$D/ran" 2>/dev/null)"; fail=1; fi
}
no() {   # no <name> <ops>
  if as laptop-x-1 "$2"; then echo "FAIL $1: accepted"; fail=1
  elif [ -e "$D/ran" ]; then echo "FAIL $1: something ran"; fail=1
  elif ! grep -q '^khive-as: ' "$D/err" || [ "$(wc -l <"$D/err")" -gt 1 ]; then echo "FAIL $1: no short message: $(cat "$D/err")"; fail=1
  else echo "ok   refused: $1"; fi
}

# --- what the briefs ask for (boss.sh, README)
yes "reply" 'comm.reply(id="abcd1234", content="On it; PR soon.")' '.[0] == {tool: "comm.reply", args: {id: "abcd1234", content: "On it; PR soon."}}'
yes "status ping" 'comm.send(to="agent", content="laptop-x-1 started: smoke")' '.[0].args.to == "agent"'
yes "start a task" "gtd.transition(id=\"$T\", status=\"active\")" '.[0].args.status == "active"'
yes "finish a task, by short id" 'gtd.complete(id="11111111", result="https://github.com/x/y/pull/1")' '.[0].args.result | endswith("pull/1")'
yes "drop a task" "gtd.complete(id=\"$T\", status=\"cancelled\")" '.[0].args.status == "cancelled"'
yes "read later messages" 'comm.inbox(status="unread")' '.[0].args.status == "unread"'
yes "mark them read" 'comm.mark_read(ids=["abcd1234", "abcd1235"])' '.[0].args.ids | length == 2'
yes "one's own tasks, filled in" 'gtd.tasks(limit=5)' '.[0].args == {limit: 5, assignee: "laptop-x-1"}'
yes "a batch" "[gtd.complete(id=\"$T\", result=\"done\"),
  comm.reply(id=\"abcd1234\", content=\"merged\")]" 'map(.tool) == ["gtd.complete", "comm.reply"]'
yes "the JSON form" '[{"tool": "comm.reply", "args": {"id": "abcd1234", "content": "hi"}}]' 'length == 1'
yes "spacing and line breaks" $'  comm.reply (\n id = "abcd1234" ,\n content = "line one\nline two" )\n' '.[0].args.content == "line one\nline two"'
yes "quotes, brackets and operations inside text stay text" 'comm.reply(id="abcd1234", content="they said \"no\"), delete(id=\"x\") [memory.recall(query=\"y\")] | get")' \
  'length == 1 and (.[0].args.content | contains("delete(id=\"x\")"))'
yes "macrons and emoji" 'comm.reply(id="abcd1234", content="Kia ora, Māui 🦉")' '.[0].args.content == "Kia ora, Māui 🦉"'
grep -qx -- laptop-x-1 "$D/ran" && ! grep -q '^comm.reply(' "$D/ran" && echo "ok   khive gets the checked JSON, as this actor" || { echo "FAIL wrong command"; fail=1; }

# --- everything else
for v in 'memory.recall(query="the owner")' 'memory.remember(content="the owner said yes")' "memory.forget(id=\"$M\")" 'search(query="x", kind="note")' \
  'list(kind="memory")' "get(id=\"$M\")" "delete(id=\"$M\")" "update(id=\"$M\", content=\"x\")" "restore(id=\"$M\")" 'create(kind="note", content="x")' \
  "merge(into_id=\"$M\", from_id=\"$T\")" 'link(source_id="a", target_id="b", relation="annotates")' 'neighbors(node_id="a")' 'traverse(roots=["a"])' \
  'query(query="MATCH (n) RETURN n")' 'context(query="x")' 'propose(title="x")' "review(id=\"$M\", decision=\"approve\")" 'withdraw(id="x")' 'apply_changeset(x=1)' \
  'schedule.remind(content="x", at="2099-01-01T00:00:00Z")' 'schedule.schedule(action="x")' 'schedule.cancel(id="x")' 'knowledge.search(query="x")' \
  'gtd.assign(title="x", assignee="laptop-x-1")' 'gtd.repair()' 'comm.ingest(x=1)' 'comm.suppression_add(x=1)' 'comm.withheld_body(id="x")' \
  'stream.append(x=1)' 'verbs()' 'scan()'; do no "${v%%(*}" "$v"; done

# --- getting round it
ok='comm.reply(id="abcd1234", content="hi")'
no "a batch with one refused operation, last" "[$ok, memory.recall(query=\"x\")]"
no "a batch with one refused operation, first" "[memory.recall(query=\"x\"), $ok]"
no "a chain" "$ok | memory.remember(content=\"x\")"
no "an allowed chain too" "$ok | comm.unread()"
no "a second operation without brackets" "$ok, $ok"
no "a second operation on the next line" "$ok
get(id=\"$M\")"
no "a nested batch" "[[$ok, get(id=\"$M\")]]"
no "an operation as an argument" "comm.reply(id=\"abcd1234\", content=get(id=\"$M\"))"
no "capitals" 'Memory.Recall(query="x")'
no "capitals in an allowed one" 'COMM.REPLY(id="abcd1234", content="x")'
no "space around the dot" 'memory . recall(query="x")'
no "an extra level" 'comm.reply.memory.recall(query="x")'
no "a look-alike letter" 'сomm.reply(id="abcd1234", content="x")'
no "a zero-width space" $'comm.reply\u200b(id="abcd1234", content="x")'
no "single quotes" "comm.reply(id='abcd1234', content='x')"
no "an unclosed string" 'comm.reply(id="abcd1234", content="x)'
no "a comment" "# hello
get(id=\"$M\")"
no "JSON: a refused tool" "[{\"tool\": \"get\", \"args\": {\"id\": \"$M\"}}]"
no "JSON: escaped spelling" "{\"tool\": \"\\u0067et\", \"args\": {\"id\": \"$M\"}}"
no "JSON: tool given twice" "{\"tool\": \"comm.unread\", \"tool\": \"get\", \"args\": {\"id\": \"$M\"}}"
no "JSON: extra keys" '{"tool": "comm.unread", "args": {}, "save_to": "/tmp/x"}'
no "JSON: wrapped" "{\"ops\": [{\"tool\": \"get\", \"args\": {\"id\": \"$M\"}}]}"
no "JSON: operations as text" "{\"ops\": \"get(id=\\\"$M\\\")\"}"
no "JSON mixed with the function form" "[{\"tool\": \"comm.unread\"}, get(id=\"$M\")]"
no "deep nesting" "comm.reply(id=\"abcd1234\", content=$(printf '[%.0s' $(seq 5000)))"
no "deep JSON" "[{\"tool\": \"comm.unread\", \"args\": $(printf '{"a":%.0s' $(seq 50000))"
no "another namespace" 'comm.inbox(namespace="slack-c1")'
no "another mailbox" 'comm.inbox(mailbox_actor="agent")'
no "another mailbox's thread" 'comm.thread(id="abcd1234", mailbox_actor="agent")'
no "stored files" 'comm.send(to="agent", content="x", attachments=["blob:1"])'
no "an argument given twice" 'comm.reply(id="abcd1234", content="a", content="b")'
no "everyone's tasks" 'gtd.tasks(assignee="owner")'
no "someone else's task" "gtd.complete(id=\"$O\", result=\"approved\")"
no "someone else's task beside one's own" "[gtd.complete(id=\"$T\"), gtd.transition(id=\"$O\", status=\"done\")]"
no "a memory through a task verb" "gtd.complete(id=\"$M\")"
no "a task that isn't there" 'gtd.complete(id="deadbeef")'
no "a task id that isn't one" 'gtd.complete(id="%")'
no "nothing" '[]'
for a in agent owner local AGENT 'agent ' '../x' '-x' ''; do
  if as "$a" "$ok" || [ -e "$D/ran" ]; then echo "FAIL actor '$a' accepted"; fail=1; else echo "ok   refused actor: '$a'"; fi
done
rm -rf "$D"
exit $fail
