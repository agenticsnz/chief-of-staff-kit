"""What the agent relies on from khive, against the real kkernel. The Dockerfile runs this in every image build, because
khive isn't pinned: if a new stable release changes any of it, the build fails and the old container keeps running.
The other tests fake kkernel, so only this one can notice. Works in a throwaway HOME.
Usage: python3 khive_smoke.py (inside the image)"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

HOME = pathlib.Path(tempfile.mkdtemp())
os.environ.update(HOME=str(HOME), KHIVE_NO_DAEMON="1", AGENT_SLACK_MEMORY=str(HOME / ".khive/slack/khive.db"))
(HOME / ".khive").mkdir()
APP = pathlib.Path(os.environ.get("AGENT_HOME", "/opt/agent"))
sys.path.insert(0, str(APP / "slack"))
sys.dont_write_bytecode = True
import channel_memory as cm  # noqa: E402

fails = 0


def check(name, ok, why=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {why}"), flush=True)
    fails += not ok


def refused(f, *a):
    try:
        f(*a)
    except cm.MemoryFailed:
        return True
    return False


def kexec(ops, *flags):
    """kkernel exec as tick.sh runs it, on the agent's own database. Returns the results."""
    p = subprocess.run(["kkernel", "exec", *flags, "--presentation", "agent", "--log", "error", ops], cwd=HOME,
                       capture_output=True, text=True, timeout=300)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])["results"]
    except (ValueError, LookupError):
        return [{"ok": False, "error": (p.stderr or p.stdout)[-400:]}] * 5


# The agent's own memory. First, because it fetches the embedding model, which channel memory's 30 s limit wouldn't allow for.
r = kexec('memory.remember(content="The owner likes the red kettle")', "--actor", "agent")[0]
check("the agent remembers", r.get("ok"), r)
r = kexec('memory.recall(query="kettle")', "--actor", "agent")[0]
check("the agent recalls it", r.get("ok") and "red kettle" in json.dumps(r), r)

# channel memory
fact = cm.remember("C1", "Aroha runs the Friday demo", "Aroha (<@U1>)")
cm.remember("C1", "answer in one line", "", from_owner=True)
seen = cm.recall("C1", "who runs the demo?")
check("a channel recalls its fact, with source and id", "Aroha runs the Friday demo" in seen and "noted while answering Aroha" in seen, seen)
check("The owner's instructions are listed on their own", "one line" in cm.from_owner("C1") and "demo" not in cm.from_owner("C1"), cm.from_owner("C1"))
check("another channel sees neither", cm.recall("C2", "Friday demo") == "" and cm.from_owner("C2") == "")
full = next(line for line in seen.splitlines() if "Friday demo" in line).rsplit("id ", 1)[1].rstrip("]")
check("another channel can't forget it", refused(cm.forget, "C2", full) and refused(cm.forget, "C2", fact))
check("the agent's memory isn't in the channel, nor the channel's in the agent's", "kettle" not in cm.recall("C1", "red kettle")
      and "Friday" not in json.dumps(kexec('memory.recall(query="Friday demo")', "--actor", "agent")))
cm.forget("C1", full)
check("its own channel can forget it", "Friday demo" not in cm.recall("C1", "who runs the demo?"))

# builders and the tick: comm, gtd, reminders, in the shapes tick.sh and loop.sh read
r = kexec('comm.send(to="agent", content="started: smoke")', "--actor", "host-builder")[0]
check("a builder can message the agent", r.get("ok"), r)
r = kexec('gtd.assign(title="smoke", assignee="host-builder", status="next")', "--actor", "agent")[0]
check("the agent can assign a task", r.get("ok"), r)
r = kexec('[comm.inbox(status="unread", limit=30), gtd.tasks(limit=50)]', "--actor", "agent")
inbox, tasks = r[0].get("result") or {}, r[1].get("result") or {}
msgs = inbox.get("messages") or [{}]
check("the briefing sees the message", {"full_id", "from", "created_at"} <= msgs[0].keys() and "started: smoke" in json.dumps(msgs), r[0])
rows = tasks.get("tasks") if isinstance(tasks, dict) else tasks
check("and the task", rows and {"full_id", "title", "assignee", "status"} <= rows[0].keys(), r[1])
r = kexec("comm.unread()", "--actor", "agent")[0]
check("the unread count is a number", isinstance((r.get("result") or {}).get("count"), int), r)
r = kexec('schedule.remind(content="chase", at="2099-01-01T00:00:00Z")', "--actor", "agent")[0]
check("reminders can be set", r.get("ok"), r)
p = subprocess.run(["kkernel", "exec", "--pending-events"], cwd=HOME, capture_output=True, text=True, timeout=120)
check("due events can be fired", p.returncode == 0, p.stderr[-400:])

# khive's MCP server, with the arguments the agent's brain gets
srv = json.loads((APP / "mcp.json").read_text())["mcpServers"]["khive"]
msgs = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}},
        {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"}]
p = subprocess.Popen([srv["command"], *srv["args"]], cwd=HOME, env={**os.environ, **srv["env"]}, text=True,
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
tools = []
try:
    for m in msgs:
        p.stdin.write(json.dumps({"jsonrpc": "2.0", **m}) + "\n")
        p.stdin.flush()
        while "id" in m:
            line = p.stdout.readline()
            if not line:
                raise EOFError
            out = json.loads(line)
            if out.get("id") == m["id"]:
                tools = [t["name"] for t in out["result"].get("tools", [])]
                break
except (EOFError, OSError, ValueError, KeyError) as ex:
    print("mcp:", type(ex).__name__)
finally:
    p.kill()
check("the MCP server offers request", "request" in tools, tools)
sys.exit(1 if fails else 0)
