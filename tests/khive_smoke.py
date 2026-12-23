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

# who said it, and who it's about: person entities, linked to their facts
chat = {"own": one.own, "here": "slack:T1:C1", "ids": "slack:T1:", "people": {}, "notes": str(HOME / "notes")}
bea, cat, dee = ({**chat, "me": f"slack:T1:{u}", "answering": f"{u} (<@{u}>)"} for u in ("U2", "U3", "U4"))
for text, about in (("Cat and Jane are planning the picnic", ["<@U3>", "Jane Doe"]), ("Cat is allergic to nuts", ["<@U3>"]), ("The picnic is in March", [])):
    pm.call(bea, "remember", {"content": text, "about": about}, [])
mine = pm.call(cat, "about_me", {}, [])
check("a person's facts are found through the graph", "planning the picnic" in mine and "allergic" in mine and "March" not in mine
      and "about <@U3>, jane doe" in mine, mine)
picnic = next(line for line in mine.splitlines() if "planning" in line).rsplit("id ", 1)[1].rstrip("]")
check("someone else can't have one forgotten", pm.call(dee, "forget", {"id": picnic}, []).startswith("Not forgotten")
      and "planning" in pm.recall(one.own, "picnic planning"))
check("a subject can, and it's gone from both", pm.call(cat, "forget", {"id": picnic}, []) == "Forgotten."
      and "planning" not in pm.recall(one.own, "picnic planning") + pm.call(cat, "about_me", {}, []))
check("forgetting everything about someone leaves the rest", "1 fact(s)" in pm.call(cat, "forget_about_me", {}, []) and "allergic" not in pm.recall(one.own, "nuts")
      and "March" in pm.recall(one.own, "when is the picnic?") and "Nothing here" in pm.call(dee, "about_me", {}, []))
pm.remember("smoke-open", "Dee runs the pottery class", ["slack:T1:U4"], author="slack:T1:U3", said_in="slack:T1:C1")
pm.remember("smoke-open", "the pottery class is on Tuesdays", [], author="slack:T1:U3", said_in="slack:T1:C1")
pm.remember("smoke-open", "pottery is an old hobby of someone's", author="slack:T1:U3", said_in="slack:T1:C1")
theirs = {u: pm.recall("smoke-open", "who runs the pottery class?", only=f"slack:T1:{u}") for u in ("U3", "U4")}
check("a DM sees shared facts about nobody or the person there, not others'", "Tuesdays" in theirs["U3"] and "Dee" not in theirs["U3"] and "hobby" not in theirs["U3"]
      and "Dee runs" in theirs["U4"], theirs)
check("a person isn't linked across stores", pm.about_person(two.own, "slack:T1:U3") == [])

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

# public channels share a store: what one held on its own moves there once, beside what's there already
own = places.access(places.Place("slack", "t1", "c9", "group"))
pub = places.access(places.Place("slack", "t1", "c9", "open"))
pm.remember(pub.own, "Dee looks after the badges", about=["slack:T1:U4"], author="slack:T1:U2", answering="Bea (<@U2>)")
pm.remember(own.own, "Cat books the hall in June", about=["slack:T1:U3"], author="slack:T1:U2", answering="Bea (<@U2>)")
pm.remember(own.own, "the hall costs forty dollars", answering="Bea (<@U2>)")
pm.settle("slack-c9", own.own, pub.own, "slack:T1:C9")
got = pm.recall(pub.own, "what does the hall cost?") + pm.recall(pub.own, "who books the hall?")
check("facts join a shared store and are found there, with where they were said", "forty dollars" in got and "Cat books" in got and "in <#C9>" in got
      and "badges" in pm.recall(pub.own, "badges"), got)
check("with their links to people", [f["content"] for f in pm.about_person(pub.own, "slack:T1:U3")] == ["Cat books the hall in June"])
check("and leave the store they were in", not pm.listed(pm.db(own.own), pm.NS) and pm.recall(own.own, "hall") == "")
pm.remember(own.own, "said in private later", about=[])
pm.settle("slack-c9", own.own, pub.own, "slack:T1:C9")
check("only once: nothing said later moves", "private later" in pm.recall(own.own, "private") and "private later" not in pm.recall(pub.own, "private"))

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


# facts that the owner approves
os.environ.update(AGENT_STATE=str(HOME / "state"), SLACK_BOT_TOKEN="x", SLACK_OWNER_ID="U0")
import approvals  # noqa: E402
import relay  # noqa: E402

# what the owner asks for in a channel: the ids tick.sh compares, and a builder using the bot's name
relay.send('read "the repo"\nplease', "C1", "1.0", "https://x/1")
p = subprocess.run([str(APP / "khive-as.sh"), relay.ACTOR], input='comm.send(to="agent", content="FORGED")', cwd=HOME, capture_output=True, text=True, timeout=120)
got = [m for m in kexec('comm.inbox(status="unread", limit=30)', "--actor", "agent")[0]["result"]["messages"] if m["from"] == relay.ACTOR]
sent = json.loads(relay.SENT.read_text())
their = [m for m in got if m["properties"].get("outbound_ref") in sent]
check("a request from a channel arrives whole, and only the bot's own counts as the owner's", len(got) == (2 if p.returncode == 0 else 1) and len(their) == 1
      and '> read "the repo"\n> please' in their[0]["content"], got)
check("and can be marked read", kexec(json.dumps([{"tool": "comm.mark_read", "args": {"ids": [m["full_id"] for m in their]}}]), "--actor", "agent")[0].get("ok"))
cards = []
approvals.send = cards.append
i, j, k = (approvals.ask(t, "a test", to, "somewhere", "group-smoke-a", ["slack:T1:U4"]) for t, to in
           (("the teapot is blue", approvals.MINE), ("the sugar bowl is green", "smoke-shared"), ("the milk jug is cracked", approvals.MINE)))
listed = kexec('gtd.tasks(assignee="owner", limit=80)', "--actor", "agent")[0]
check("requests are khive tasks for the owner, by tag, without their text", json.dumps(listed).count('"approval"') == 3 and "teapot" not in json.dumps(listed), listed)
said = [approvals.decide(f"approve {i}"), approvals.decide(f"approve {j}"), approvals.decide(f"approve {i}"), approvals.decide(f"reject {k}")]
got = json.dumps(kexec('[memory.recall(query="teapot"), list(kind="memory", limit=200), gtd.tasks(assignee="owner", status="waiting")]', "--actor", "agent"))
kept = [x["content"] for x in kexec('list(kind="memory", limit=200)', "--actor", "agent")[0]["result"]["items"]]
check("an approved fact is stored once, where they were told", said[0].startswith("Approved") and "already" in said[2] and kept.count("the teapot is blue") == 1 and "teapot" in got
      and "sugar bowl" in pm.recall("smoke-shared", "what colour is the sugar bowl?") and "sugar" not in got, (said, got))
check("a rejected one isn't, and nothing is left waiting", "milk" not in got and '["approval"]' not in got, got)
check("a second try finds what the first one stored", all(approvals.stored(x, {"to": to}) for x, to in ((i, approvals.MINE), (j, "smoke-shared"))) and not approvals.stored(k, {"to": approvals.MINE}))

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

# what the agent learns from the owner: versions that replace each other, and cues that fade
os.environ["AGENT_STATE"] = str(HOME / "state")
import lessons  # noqa: E402
lessons.adopt("- first", None)
lessons.adopt("- second", lessons.rows("lessons")[0])
check("a new lesson replaces the old one", lessons.text_of(lessons.rows("lessons")[0]) == "- second" and "- second" in lessons.shown("slack:C1") and "- first" not in lessons.shown("slack:C1"))
hits = json.dumps(pm.khive(lessons.STORE, "memory.recall", query="first second", limit=10))
check("and khive no longer recalls the old one", "- second" in hits and "- first" not in hits, hits)
check("undo puts it back", "- first" in lessons.undo() and lessons.text_of(lessons.rows("lessons")[0]) == "- first")
lessons.keep_cue("slack:C1", "drop it")
lessons.fade()
check("a fresh cue is kept, for its place only", '"drop it"' in lessons.shown("slack:C1") and "drop it" not in lessons.shown("slack:C2"))
pm.khive(lessons.STORE, "memory.prune", min_effective_salience=0.6, namespace=pm.NS)   # as if it had faded: it starts at 0.5, lessons at 0.8
check("a faded one is pruned, and lessons aren't", not lessons.rows("cue") and len(lessons.rows("lessons")) == 3, lessons.rows())

# the tasks that follow up feedback, as followup.py uses them
f, ap = lessons.followup, lessons.approvals
i = ap.main_khive("gtd.assign", title="Feedback, issue #1", assignee="agent", tags=["feedback"], properties={"issue": 1}, status="active", due="2020-01-01T00:00:00Z")["full_id"]
ap.main_khive("gtd.assign", title="Something else", assignee="agent")
got = f.tasks()
check("feedback tasks are found by tag, with their issue, status, dates and id", [(t["full_id"], t["properties"]["issue"], t["status"], t["due"][:10]) for t in got] == [(i, 1, "active", "2020-01-01")]
      and abs(f.when(got[0]) - __import__("time").time()) < 600, got)
ap.main_khive("gtd.transition", id=i, status="next", note="x")
ap.main_khive("gtd.transition", id=i, status="waiting", note="x")
ap.main_khive("gtd.complete", id=i, result="x")
check("and are gone once complete", f.tasks() == [], f.tasks())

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
