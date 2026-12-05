#!/bin/bash
# agent-gate: the forced command for the agent's SSH key on a builder host. Install it as ~/bin/agent-gate
# (mode 755) and lock the key in ~/.ssh/authorized_keys to it:
#   restrict,from="<source>",command="/home/<you>/bin/agent-gate" ssh-ed25519 AAAA... agent@container
# sshd runs this instead of whatever the client asked for. The client's request ($SSH_ORIGINAL_COMMAND)
# is only matched against two allowed verbs, never run:
#   relay              a throwaway headless Claude (haiku) that reads the prompt on stdin and can use
#                      only ListAgents and SendMessage: no shell, no files, no web, no MCP servers. This
#                      is what `boss` uses to list sessions and nudge them.
#   peek <session> [n] read-only: the last n (1-5, default 3) assistant text blocks of a live Claude
#                      Code session on this host, i.e. what it said to its user. No tool calls or
#                      results, thinking, user messages, system entries or attachments. Each block is
#                      cut to 1500 characters, the whole output to 4 KB, and secret-shaped strings
#                      become [redacted]. The session name is only compared with the `name` field of
#                      ~/.claude/sessions/<pid>.json (Claude Code's live-session registry); the session
#                      id read from that file, checked as a UUID, picks ~/.claude/projects/*/<id>.jsonl.
#                      The name never builds a path. Unknown session: "no such session", exit 2.
# Anything else is refused ("denied" on stderr, exit 1). One line per call goes to ~/.agent-gate.log
# (time, request, SSH_CLIENT, allowed/denied); stdin and peek output are never logged.
set -u
LOG=${AGENT_GATE_LOG:-$HOME/.agent-gate.log}
REQ=${SSH_ORIGINAL_COMMAND-}

log() {  # log <allowed|denied>
  local v=${REQ:0:80}
  v=${v//[^[:print:]]/?}
  printf '%s verb=%q client=%q %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$v" "${SSH_CLIENT:-}" "$1" >>"$LOG" 2>/dev/null || true
}
deny() { log denied; echo "denied" >&2; exit 1; }

# The peek reader. Fixed text, run with python3 -I; the session name and n arrive as argv only.
# Written for Python 3.9 (macOS's /usr/bin/python3).
read -r -d '' PEEK <<'PY'
import glob, json, os, re, sys

NAME, N = sys.argv[1], int(sys.argv[2])
BLOCK_MAX, TOTAL_MAX = 1500, 4096
CLAUDE = os.path.join(os.path.expanduser("~"), ".claude")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

def alive(pid):
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True

def find_session():
    best = None
    for path in glob.glob(os.path.join(CLAUDE, "sessions", "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("name") != NAME:
            continue
        sid, pid = d.get("sessionId"), d.get("pid")
        if not isinstance(sid, str) or not UUID.fullmatch(sid):
            continue
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not alive(pid):
            continue
        key = d.get("updatedAt") or d.get("startedAt") or 0
        key = key if isinstance(key, (int, float)) else 0
        if best is None or key > best[0]:
            best = (key, sid)
    if best is None:
        return None
    files = [p for p in glob.glob(os.path.join(CLAUDE, "projects", "*", best[1] + ".jsonl")) if os.path.isfile(p)]
    return max(files, key=os.path.getmtime) if files else None

def lines_backwards(path, chunk=1 << 20):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos, tail = f.tell(), b""
        while pos > 0:
            step = min(chunk, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + tail
            parts = buf.split(b"\n")
            tail = parts.pop(0)
            for line in reversed(parts):
                yield line
        yield tail

def text_blocks(entry):
    if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
        return []
    msg = entry.get("message")
    if not isinstance(msg, dict) or msg.get("role") != "assistant":
        return []
    content = msg.get("content")
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return []
    return [c["text"] for c in content
            if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str) and c["text"].strip()]

PATTERNS = [
    (re.compile(r"-----BEGIN[A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----.*?(-----END[A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----|\Z)", re.S), "[redacted]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{10,}"), "[redacted]"),
    (re.compile(r"\bgh[opusr]_[A-Za-z0-9]{10,}"), "[redacted]"),
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{6,}"), "[redacted]"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{12,}"), "[redacted]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{6,}"), "[redacted]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"), "Bearer [redacted]"),
    (re.compile(r"""(?i)([A-Za-z0-9_.-]*(?:password|passwd|token|secret|api[_-]?key)[A-Za-z0-9_.-]*["']?\s*[=:]\s*)("[^"\n]*"|'[^'\n]*'|[^\s"',;]+)"""), r"\1[redacted]"),
    (re.compile(r"[0-9A-Fa-f]{32,}"), "[redacted]"),
    (re.compile(r"(?=[A-Za-z0-9+/_-]*[0-9])(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{32,}={0,2}"), "[redacted]"),
]
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\x80-\x9f]")

def clean(text):
    for rx, rep in PATTERNS:
        text = rx.sub(rep, text)
    text = CTRL.sub("", text).strip()
    if len(text) > BLOCK_MAX:
        text = text[:BLOCK_MAX] + " [...]"
    return text

def main():
    path = find_session()
    if path is None:
        sys.stderr.write("no such session\n")
        return 2
    found = []  # newest first: (timestamp, text)
    for raw in lines_backwards(path):
        if b'"assistant"' not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        ts = entry.get("timestamp") if isinstance(entry, dict) else None
        ts = ts if isinstance(ts, str) and re.fullmatch(r"[0-9T:.+Z-]{10,40}", ts) else "?"
        for t in reversed(text_blocks(entry)):
            found.append((ts, t))
            if len(found) >= N:
                break
        if len(found) >= N:
            break
    if not found:
        print("(no replies yet)")
        return 0
    out, used = [], 0
    for ts, t in found:  # newest first, so the cap drops the oldest
        piece = "[%s]\n%s\n\n" % (ts, clean(t))
        size = len(piece.encode("utf-8"))
        if used + size > TOTAL_MAX:
            room = TOTAL_MAX - used - len(" [...]\n\n")
            if room > 40:
                out.append(piece.encode("utf-8")[:room].decode("utf-8", "ignore") + " [...]\n\n")
            break
        out.append(piece)
        used += size
    sys.stdout.write("".join(reversed(out)).rstrip("\n") + "\n")
    return 0

try:
    sys.exit(main())
except SystemExit:
    raise
except BaseException:
    sys.stderr.write("peek failed\n")
    sys.exit(1)
PY

if [ "$REQ" = relay ]; then
  log allowed
  cd "$HOME" || exit 1
  # A login shell finds claude the same way an interactive one does (Homebrew on macOS, mise
  # wrappers on Linux). The command string is fixed: nothing from the client reaches a shell.
  exec bash -lc 'command -v claude >/dev/null || { echo "claude is not installed or not on the login PATH" >&2; exit 127; }
cd ~ && exec claude -p --model haiku --output-format text --strict-mcp-config \
  --tools "ListAgents,SendMessage" --allowedTools "ListAgents,SendMessage" \
  --disallowedTools "Bash,Edit,Write,Read,WebFetch,WebSearch,Agent,NotebookEdit"'
elif [[ "$REQ" =~ ^peek\ ([A-Za-z0-9._-]{1,64})(\ ([1-5]))?$ ]]; then
  name=${BASH_REMATCH[1]}; n=${BASH_REMATCH[3]:-3}
  py=
  for p in /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    [ -x "$p" ] && { py=$p; break; }
  done
  [ -n "$py" ] || { log denied; echo "peek: python3 not found" >&2; exit 127; }
  log allowed
  cd "$HOME" || exit 1
  exec "$py" -I -c "$PEEK" "$name" "$n" </dev/null
else
  deny
fi
