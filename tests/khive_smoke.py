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
os.environ.update(HOME=str(HOME), KHIVE_NO_DAEMON="1")
os.environ.pop("AGENT_PLACES", None)
(HOME / ".khive").mkdir()
APP = pathlib.Path(os.environ.get("AGENT_HOME", "/opt/agent"))
sys.path.insert(0, str(APP))
sys.dont_write_bytecode = True
import place_memory as pm  # noqa: E402
import places  # noqa: E402

fails = 0


def check(name, ok, why=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {why}"), flush=True)
    fails += not ok


def refused(f, *a, **k):
    try:
        f(*a, **k)
    except pm.MemoryFailed:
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


# The agent's own memory. First, because it fetches the embedding model, which place memory's 30 s limit wouldn't allow for.
r = kexec('memory.remember(content="the owner likes the red kettle")', "--actor", "agent")[0]
check("the agent remembers", r.get("ok"), r)
r = kexec('memory.recall(query="kettle")', "--actor", "agent")[0]
check("the agent recalls it", r.get("ok") and "red kettle" in json.dumps(r), r)

# each place's memory, in a khive database of its own
one, two = (places.access(places.Place("slack", "t1", c, "group")) for c in ("c1", "c2"))
fact = pm.remember(one.own, "Aroha runs the Friday demo", answering="Aroha (<@U1>)")
pm.remember(one.orders, "answer in one line", from_owner=True)
pm.remember(two.own, "Bea brings the biscuits", answering="Bea (<@U2>)")
seen = pm.recall(one.own, "who runs the demo?")
check("a place recalls its fact, with source and id", "Aroha runs the Friday demo" in seen and "noted while answering Aroha" in seen, seen)
check("the owner's instructions are kept apart", "one line" in pm.orders(one.orders) and "one line" not in pm.recall(one.own, "answer in one line"))
check("another place sees neither", "demo" not in pm.recall(two.own, "Friday demo") and pm.orders(two.orders) == "")
full = next(line for line in seen.splitlines() if "Friday demo" in line).rsplit("id ", 1)[1].rstrip("]")
check("another place can't forget it by id", refused(pm.forget, two.own, full) and refused(pm.forget, two.own, fact) and refused(pm.forget, two.orders, full))
check("khive itself can't find or delete it from another store", refused(pm.khive, two.own, "get", id=full)
      and refused(pm.khive, two.own, "delete", id=full) and "Friday demo" in pm.recall(one.own, "who runs the demo?"))
main = kexec(f'[get(id="{full}"), delete(id="{full}")]', "--actor", "agent")
check("the agent's memory isn't in a place, nor a place's in the agent's", "kettle" not in pm.recall(one.own, "red kettle")
      and "Friday" not in json.dumps(kexec('memory.recall(query="Friday demo")', "--actor", "agent")) and not any(r.get("ok") for r in main), main)
pm.forget(one.own, full)
check("its own place can forget it", "Friday demo" not in pm.recall(one.own, "who runs the demo?"))

# moving facts out of a database that places used to share
old = HOME / ".khive/slack/khive.db"
old.parent.mkdir()
for ns, text, props in (("slack-c7", "Cat books the hall", {"answering": "Cat (<@U3>)"}), ("slack-c7", "be brief", {"from_owner": True}),
                        ("slack-c8", "not for c7", {"answering": "Dee (<@U4>)"})):
    pm.run(old, ns, "memory.remember", {"content": text, "properties": props})
was = pm.same(pm.listed(old, "slack-c7", "verbose"))
got = pm.move_in(old, "slack-c7", lambda p: "orders-slack-t1-c7" if p.get("from_owner") is True else "group-slack-t1-c7")
now = {s: pm.same(pm.listed(pm.db(s), pm.NS, "verbose")) for s in got}
check("facts move with their text, dates, ids and properties", now["group-slack-t1-c7"] | now["orders-slack-t1-c7"] == was and len(was) == 2, now)
check("and are found by a search", "Cat books the hall" in pm.recall("group-slack-t1-c7", "who books the hall?") and "be brief" in pm.orders("orders-slack-t1-c7"))
pm.forget("group-slack-t1-c7", next(iter(now["group-slack-t1-c7"])))
again = pm.move_in(old, "slack-c7", lambda p: "group-slack-t1-c7")
check("moving again changes nothing, and the old database is as it was", again == got and not pm.listed(pm.db("group-slack-t1-c7"), pm.NS)
      and pm.same(pm.listed(old, "slack-c7", "verbose")) == was)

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


def builder(ops):
    """khive-as, as a builder runs it. The results, or None when it refused."""
    p = subprocess.run([str(APP / "khive-as.sh"), "host-builder"], input=ops, cwd=HOME, capture_output=True, text=True, timeout=120)
    return json.loads(p.stdout.strip().splitlines()[-1])["results"] if p.returncode == 0 else None


task, msg = (rows or [{}])[0].get("full_id"), msgs[0].get("full_id")
r = builder(f'[gtd.transition(id="{task}", status="active"), comm.send(to="agent", content="on it"), gtd.tasks(limit=5)]')
check("khive-as: a builder starts its task, pings the agent and sees its tasks", r and all(x.get("ok") for x in r) and task in json.dumps(r[2]), r)
sent = kexec('comm.send(to="host-builder", content="the brief")', "--actor", "agent")[0]
inbox = (builder('comm.inbox(status="unread")') or [{}])[0]
brief = ((inbox.get("result") or {}).get("messages") or [{}])[0].get("full_id")
r = builder(f'[comm.reply(id="{brief}", content="merged"), comm.mark_read(ids=["{brief}"]), gtd.complete(id="{task}", result="https://x/pull/1")]')
check("khive-as: it replies, marks the brief read and completes the task", sent.get("ok") and r and all(x.get("ok") for x in r), r or inbox)
mem = kexec('list(kind="memory", limit=1)', "--actor", "agent")[0]["result"]["items"][0]["full_id"]
check("khive-as: the agent's memory is out of its reach, by search or by id", builder('memory.recall(query="kettle")') is None
      and builder(f'delete(id="{mem}")') is None and builder(f'gtd.complete(id="{mem}")') is None
      and kexec(f'get(id="{mem}")', "--actor", "agent")[0].get("ok"))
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
