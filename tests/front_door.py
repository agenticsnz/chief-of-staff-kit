"""The Slack bot's front door, for tests: say who said what where, and what the model does with its memory tools, then
look at what reached the model, what was stored and what was posted. Slack, claude and kkernel are fakes; everything
between them is real."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
tmp = pathlib.Path(tempfile.mkdtemp())
os.environ.update(AGENT_STATE=str(tmp), AGENT_LEARN="0", AGENT_PLACES=str(tmp / "places"), SLACK_OWNER_ID="UOWNER", SLACK_CHANNELS="C1, C2, C3, C4",
                  SLACK_DM_USERS="UBEA, UCAT UGUEST,UOWNER, C2")
os.environ.pop("AGENT_MODEL", None)
sys.path[:0] = [str(ROOT / "agent" / "slack"), str(ROOT / "agent"), str(ROOT / "tests")]
from fake_khive import FakeKhive  # noqa: E402

spec = importlib.util.spec_from_file_location("bot", ROOT / "agent" / "slack" / "bot.py")
bot = sys.modules["bot"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bot)
import channels  # noqa: E402
pm, khive, approvals = bot.place_memory, FakeKhive(), bot.approvals
os.environ.update(SLACK_BOT_TOKEN="x")
real_read = pathlib.Path.read_text
pathlib.Path.read_text = lambda self, *a, **k: real_read(ROOT / "agent" / self.relative_to("/opt/agent") if str(self).startswith("/opt/agent/") else self, *a, **k)

fails = 0
posted, prompts, results, pushes, log = [], [], [], [], []   # what was posted, shown to the model, returned by its tools, sent to the owner
asked: list[str] = []                                        # requests for their approval
approvals.send = asked.append
n = 0


def check(name, ok, why=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {why}"))
    fails += not ok


class Slack:
    names = {"UOWNER": "Olga", "UBEA": "Bea", "UCAT": "Cat", "UMAL": "Mallory", "UGUEST": "Gus"}
    private = {"is_private": True}
    channels = {"C1": private, "C2": private, "C3": private, "C4": private}   # what Slack says each is; an exception is raised
    members = {}                                                              # who's in each, if not the owner and Bea
    flags = {"UGUEST": {"is_restricted": True}}

    def conversations_info(self, channel):
        c = self.channels.get(channel, {})
        if isinstance(c, str):
            raise type("SlackApiError", (Exception,), {"response": {"error": c}})()
        return {"channel": {"id": channel, **c}}

    def conversations_members(self, channel, limit, cursor=None):
        return {"members": ["UBOT", *self.members.get(channel, ["UOWNER", "UBEA"])]}

    def users_info(self, user):
        return {"user": {"id": user, "profile": {"display_name": self.names.get(user, user.title())}}}

    def users_list(self, limit, cursor=None):
        return {"members": [{"id": u, "profile": {"display_name": x, "real_name": f"{x} Realname"}, **self.flags.get(u, {})} for u, x in self.names.items()]}

    def conversations_history(self, channel, limit):
        return {"messages": []}

    def conversations_replies(self, channel, ts, limit, oldest=None):
        return {"messages": []}

    def chat_getPermalink(self, channel, message_ts):
        return {"permalink": f"https://x.slack.com/{channel}/{message_ts}"}

    def chat_postMessage(self, channel, text, thread_ts=None, **k):
        posted.append((channel, text))

    def reactions_add(self, **k):
        pass

    reactions_remove = reactions_add


def fake_run(cmd, **kw):
    if cmd[0] == "kkernel":
        return khive(cmd, **kw)
    if cmd[0] == bot.NOTIFY:
        pushes.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, "", "")
    raise AssertionError(cmd[0])


tools: list = []
reply = ["ok"]


def model(text, *args, timeout, log=None):
    prompts.append((text, args))
    if "--append-system-prompt" not in args:
        return "NO"   # the judge
    if "--mcp-config" in args:
        ctx = json.loads(json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["memory"]["args"][1])
        offered, stored = args[args.index("--allowedTools") + 1].split(","), []
        for name, a in tools:
            try:
                results.append(pm.call(ctx, name, a, stored) if f"mcp__memory__{name}" in offered else "no such tool")
            except (pm.MemoryFailed, KeyError) as ex:
                results.append(f"Failed: {ex}")
    return reply[0]


subprocess.run = fake_run
bot.fenced.run, bot.web, bot.ME, bot.TEAM = model, Slack(), "UBOT", "T1"
bot.log = lambda *a: log.append(" ".join(map(str, a)))
state = bot.load()


def said(user, text, channel="C1", *use, answer="ok", **extra):
    """Someone @mentions the agent; the model uses these tools and answers. Returns what the tools gave back."""
    global n
    n += 1
    tools[:], results[:], reply[0] = use, [], answer
    bot._recent.clear()
    kind = {"type": "message", "channel_type": "im"} if channel.startswith("D") else {"type": "app_mention"}
    bot.handle({"event_id": f"F{n}", "event": {**kind, "channel": channel, "user": user, "text": text, "ts": f"{n}.0", **extra}}, state)
    return list(results)


def look_again():
    """As if the few minutes that Slack's answers are kept had passed."""
    bot._kinds.clear()
    bot._directory = (0, {})


def remember(content, *about):
    return "remember", {"content": content, "about": list(about)}


def recall(query="x"):
    return "recall", {"query": query}


def fact_id(line):
    return line.rsplit("id ", 1)[1].rstrip("]")


def done():
    sys.exit(1 if fails else 0)
