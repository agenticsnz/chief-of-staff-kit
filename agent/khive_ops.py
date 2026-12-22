"""khive_ops.py <actor>: check a builder's khive operations, read from stdin, and print them as khive's JSON form.

khive-as runs what this prints, never what the builder typed. The text is parsed here, each operation is looked up in
VERBS, and the output is written afresh from the parsed values. So there's no second reading of the text by khive that
could find something this one missed: odd spelling, spacing, nesting or escapes either parse to an allowed operation or
are refused. One refused operation refuses them all, before anything runs.

khive's own gate can't do this in the stock binary: `deny_writes_for` also stops comm.reply, and its Rego gate isn't
built in. Accepted: khive's function form, alone or as a [a(...), b(...)] batch, and its JSON form. Not chains (a | b).
"""
import json
import re
import subprocess
import sys

# What the agent's briefs ask for, and reading one's own messages and tasks. Arguments too: khive's others would let a
# builder read another mailbox, write in another namespace or attach stored files.
MESSAGE = {"content", "tags", "idempotency_key"}
LISTING = {"limit", "offset", "fields", "status"}
VERBS = {
    "comm.send": MESSAGE | {"to", "subject", "thread_id"},
    "comm.reply": MESSAGE | {"id"},
    "comm.inbox": LISTING | {"box", "from_actor", "thread_id", "since", "before", "tags", "subject_contains", "content_contains", "wait_ms"},
    "comm.unread": set(),
    "comm.read": {"id", "ids", "mark", "body"},
    "comm.mark_read": {"id", "ids"},
    "comm.thread": {"id", "limit", "after", "order", "fields"},
    "gtd.tasks": LISTING | {"tags", "tag_mode", "priority", "compact", "paged"},
    "gtd.next": {"limit", "fields"},
    "gtd.counts": {"tag", "limit"},
    "gtd.transition": {"id", "status", "note", "expected_version", "revisit_at"},
    "gtd.complete": {"id", "status", "result", "note"},
}
OWN_ONLY = {"gtd.tasks", "gtd.next", "gtd.counts"}       # always the builder's own: assignee is filled in here
CHANGES_TASK = {"gtd.transition", "gtd.complete"}        # khive finds tasks by id whoever they're for, so check first
OPS_MAX, TEXT_MAX, DEPTH_MAX = 50, 100_000, 8
SPACE = " \t\r\n\f"
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
VERB = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)
SCALAR = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?|true|false|null")
TASK_ID = re.compile(r"[0-9a-f]{8,32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class Refused(Exception):
    pass


def no_repeats(pairs: list) -> dict:
    d = dict(pairs)
    if len(d) != len(pairs):
        raise Refused("the same name is given twice")
    return d


class Reader:
    """khive's function form: verb(name=value, ...), values as in JSON, with raw line breaks allowed in strings."""

    def __init__(self, text: str):
        self.text, self.at = text, 0

    def skip(self) -> None:
        while self.at < len(self.text) and self.text[self.at] in SPACE:
            self.at += 1

    def peek(self) -> str:
        self.skip()
        return self.text[self.at:self.at + 1]

    def take(self, want: str) -> None:
        if self.peek() != want:
            raise Refused(f"expected {want!r} at character {self.at + 1}")
        self.at += 1

    def match(self, pattern: re.Pattern, what: str) -> str:
        self.skip()
        m = pattern.match(self.text, self.at)
        if not m:
            raise Refused(f"expected {what} at character {self.at + 1}")
        self.at = m.end()
        return m[0]

    def listed(self, end: str, item) -> list:
        """item, item, ... up to the end character. No trailing comma."""
        out = []
        if self.peek() == end:
            self.at += 1
            return out
        while True:
            out.append(item())
            if self.peek() == ",":
                self.at += 1
                continue
            self.take(end)
            return out

    def string(self) -> str:
        raw = self.match(STRING, "a double-quoted string")
        try:
            return json.loads(raw, strict=False)
        except ValueError:
            raise Refused(f"bad escape in the string ending at character {self.at}") from None

    def value(self, depth: int = 0):
        if depth > DEPTH_MAX:
            raise Refused("nested too deeply")
        c = self.peek()
        if c == '"':
            return self.string()
        if c == "[":
            self.at += 1
            return self.listed("]", lambda: self.value(depth + 1))
        if c == "{":
            self.at += 1
            return no_repeats(self.listed("}", lambda: self.pair(":", self.string, depth)))
        return json.loads(self.match(SCALAR, "a value (strings need double quotes)"))

    def pair(self, sep: str, key, depth: int = 0) -> tuple:
        k = key()
        self.take(sep)
        return k, self.value(depth + 1)

    def op(self) -> tuple[str, dict]:
        verb = self.match(VERB, "an operation such as comm.reply(...)")
        self.take("(")
        return verb, no_repeats(self.listed(")", lambda: self.pair("=", lambda: self.match(NAME, "an argument name"))))

    def ops(self) -> list[tuple[str, dict]]:
        if self.peek() == "[":
            self.at += 1
            found = self.listed("]", self.op)
        else:
            found = [self.op()]
        if self.peek():
            raise Refused(f"unexpected text at character {self.at + 1}; put several operations in one [a(...), b(...)]")
        return found


def from_json(text: str) -> list[tuple[str, dict]]:
    try:
        d = json.loads(text, object_pairs_hook=no_repeats)
    except (ValueError, RecursionError):
        raise Refused("that isn't valid JSON") from None
    found = []
    for o in d if isinstance(d, list) else [d]:
        if not isinstance(o, dict) or not set(o) <= {"tool", "args"} or not isinstance(o.get("tool"), str) or not isinstance(o.get("args", {}), dict):
            raise Refused('the JSON form is {"tool": "...", "args": {...}}')
        found.append((o["tool"], o.get("args", {})))
    return found


def check(text: str, actor: str) -> list[dict]:
    """The operations, ready for khive. Raises Refused, naming the first that isn't allowed."""
    if len(text) > TEXT_MAX:
        raise Refused(f"too long (at most {TEXT_MAX} characters)")
    found = from_json(text) if re.match(r"\s*(\{|\[\s*\{)", text) else Reader(text).ops()
    if not found:
        raise Refused("no operations given")
    if len(found) > OPS_MAX:
        raise Refused(f"at most {OPS_MAX} operations at once")
    out = []
    for verb, args in found:
        if verb not in VERBS:
            raise Refused(f"{verb[:60]} isn't something builders can do. Allowed: {', '.join(VERBS)}")
        if extra := set(args) - VERBS[verb] - ({"assignee"} if verb in OWN_ONLY else set()):
            raise Refused(f"{verb} doesn't take {', '.join(sorted(extra))[:100]} here")
        if verb in OWN_ONLY:
            if args.get("assignee", actor) != actor:
                raise Refused(f"{verb} shows only your own tasks")
            args = {**args, "assignee": actor}
        if verb in CHANGES_TASK and not (isinstance(args.get("id"), str) and TASK_ID.fullmatch(args["id"])):
            raise Refused(f"{verb} needs the task's id, as the brief gives it")
        out.append({"tool": verb, "args": args})
    return out


def owned(ops: list[dict], actor: str) -> None:
    """Refuse a change to a task that isn't this builder's."""
    ids = sorted({o["args"]["id"] for o in ops if o["tool"] in CHANGES_TASK})
    if not ids:
        return
    p = subprocess.run(["kkernel", "exec", "--actor", actor, "--presentation", "agent", "--log", "error",
                        json.dumps([{"tool": "get", "args": {"id": i}} for i in ids])], capture_output=True, text=True, timeout=60)
    try:
        results = json.loads(p.stdout.strip().splitlines()[-1])["results"]
    except (ValueError, LookupError):
        raise Refused("couldn't look the task up; try again") from None
    for i, r in zip(ids, results, strict=True):
        task = r.get("result") if r.get("ok") else None
        if not isinstance(task, dict) or task.get("kind") != "task" or (task.get("properties") or {}).get("assignee") != actor:
            raise Refused(f"{i} isn't one of your tasks")


def main() -> None:
    actor = sys.argv[1]
    try:
        ops = check(sys.stdin.read(), actor)
        owned(ops, actor)
    except (Refused, RecursionError) as ex:
        sys.exit(f"khive-as: refused, nothing was run: {ex or 'nested too deeply'}")
    except (OSError, subprocess.TimeoutExpired):
        sys.exit("khive-as: khive didn't answer; nothing was run")
    print(json.dumps(ops))


if __name__ == "__main__":
    main()
