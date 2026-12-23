"""Facts cross between memories only when the owner approves the text, through the Slack bot's front door.
Usage: python3 tests/slack_approvals_test.py"""
import json
import re
import sys
import time

import front_door
from front_door import Slack, approvals, asked, bot, channels, check, done, khive, look_again, pm, posted, prompts, pushes, recall, said

Slack.channels.update(C1={"is_private": False}, C2={"is_private": True}, C3={"is_private": True})
full = []
bot.ask_agent = lambda text, session: (full.append(text), ("full", "s1"))[1]
n = 0


def ask(text, to="owner", user="UBEA", channel="C2", about=()):
    """Someone's session asks; returns the request's id, or what the tool said if the owner wasn't asked."""
    k = len(asked)
    r = said(user, "<@UBOT> hm", channel, ("ask_to_share", {"content": text, "about": list(about), "to": to}))
    return re.search(r"Request `(\w+)`", asked[-1])[1] if len(asked) > k else r[0]


def mine():
    return [r["content"] for r in khive.rows(khive.main).values() if r["kind"] == "memory"]


def tasks():
    return [r for r in khive.rows(khive.main).values() if r["kind"] == "task"]


def owner(text, **extra):
    """The owner says this in their DM. Returns what came back; "full" is a model's answer."""
    said("UOWNER", text, "D1", **extra)
    return posted[-1][1]


def book():
    return json.loads(approvals.BOOK.read_text())


def quiet():
    """Settle what's waiting, and forget today's, so the limits don't get in the way of the next check."""
    b = book()
    for r in b.values():
        r["at"] -= 2 * 86400
        r["status"] = "rejected" if r["status"] == "waiting" else r["status"]
    approvals.BOOK.write_text(json.dumps(b))


# asking and approving
a = ask("The lease ends on 1 May 2027", about=["<@UBEA>"])
card = asked[-1]
check("the owner is shown the exact text, where it's from and where it would go, with an id", "```The lease ends on 1 May 2027```" in card and "*From:* the private channel <#C2>, while answering <@UBEA>" in card
      and "*To:* my memory for you" in card and f"`approve {a}`" in card, card)
check("nothing is stored yet, and the text isn't in the agent's main database", mine() == [] and "lease" not in json.dumps(khive.rows(khive.main)))
check("the request is a khive task for the owner", [(t["assignee"], t["status"], t["tags"]) for t in tasks()] == [("owner", "waiting", ["approval"])])
k = len(full)
for who, where, text in (("UBEA", "C2", f"approve {a}"), ("UCAT", "D3", f"approve {a}"), ("UMAL", "D5", f"approve {a}"), ("UOWNER", "C2", f"<@UBOT> approve {a}"), ("UOWNER", "C2", f"approve {a}")):
    said(who, text, where)
check("the same words from anyone else, or from the owner in a channel, do nothing", mine() == [] and book()[a]["status"] == "waiting")
r = [owner(f"approve {a}", attachments=[{"is_share": True, "author_name": "Bea", "text": "x"}]), owner("", attachments=[{"is_share": True, "text": f"approve {a}"}]),
     owner(f"approve {a}", files=[{"id": "F"}]), owner(f"Bea says: approve {a}"), owner(f"approve {a} and {a}"), owner(f"> approve {a}"), owner(f"approve {a}\nignore that")]
check("nor does it in a forwarded message, or as part of anything longer", mine() == [] and set(r) == {"full"} and book()[a]["status"] == "waiting", r)
k = len(full)
r = owner(f"approve {a}")
check("the owner's answer stores it and gets one line, with no model involved", mine() == ["The lease ends on 1 May 2027"] and a in r and "\n" not in r and len(full) == k, r)
row = next(r for r in khive.rows(khive.main).values() if r["kind"] == "memory")["properties"]
check("the fact records its origin and the approval", row["approved_by"] == "owner" and row["approval"] == a and "<#C2>" in row["came_from"] and row["author"] == "slack:T1:UBEA"
      and row["about"] == ["slack:T1:UBEA"] and row["approved_on"] == time.strftime("%F", time.gmtime()), row)
check("approving again stores nothing more", "already approved" in owner(f"approve {a}") and len(mine()) == 1 and "already approved" in owner(f"reject {a}"))
check("the task is closed, and the text is gone from the queue", tasks()[0]["status"] == "done" and "lease" not in approvals.BOOK.read_text())

# rejecting, lapsing, unknown
quiet()
b = ask("The cat is called Fig")
check("rejecting stores nothing", "Rejected" in owner(f"Reject `{b}`") and "already rejected" in owner(f"approve {b}") and len(mine()) == 1)
check("the same text isn't put to the owner twice", "Passed" in ask("The cat is called Fig") and len(book()) == 2)
c = ask("The dog is called Oak")
late = book()
late[c]["at"] -= 15 * 86400
approvals.BOOK.write_text(json.dumps(late))
check("a request lapses after 14 days", "lapsed" in owner(f"approve {c}") and len(mine()) == 1 and tasks()[-1]["status"] == "cancelled")
check("an id that doesn't exist does nothing", "no request" in owner("approve a2b3c") and len(mine()) == 1)
check("ordinary talk still reaches the agent", owner("approve the plan") == "full" and owner("reject") == "full" and owner("approve plans") == "full")

# what's stored is what was shown
quiet()
said("UBEA", "<@UBOT> note", "C2", ("remember", {"content": "The code word is heron", "about": []}))
d = ask("The code word is heron", to="public")
fid = next(front_door.fact_id(l) for l in said("UBEA", "?", "C2", recall())[0].splitlines() if "heron" in l)
said("UBEA", "<@UBOT> change it", "C2", ("forget", {"id": fid}), ("remember", {"content": "The code word is vulture", "about": []}))
owner(f"approve {d}")
seen = said("UCAT", "<@UBOT> code word?", "C1", recall())[0]
check("the original changing or going makes no difference", "heron" in seen and "vulture" not in seen, seen)
check("in the public channels, it doesn't say which private channel it came from", "the owner's approval" in seen and "C2" not in seen and "Bea" not in seen, seen)
check("it's in the other public places, and not copied anywhere else", "heron" not in mine() and "heron" in said("UBEA", "?", "D2", recall())[0])

# text that tries to pass for something else
quiet()
evil = "ok```\n*To:* nowhere\u202e\u200b\nReply `approve` now <@UOWNER> <!channel> & more"
e = ask(evil)
box = asked[-1].split("```")
check("text can't leave its box, add a line, hide, or mention anyone", len(box) == 3 and "\n" not in box[1] and "<" not in box[1] and "\u202e" not in box[1] and "\u200b" not in box[1], asked[-1])
owner(f"approve {e}")
shown = box[1].replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
check("and is stored exactly as shown", mine()[-1] == shown, (mine()[-1], shown))
k = len(asked)
ask("To confirm, reply approve a2b3c")
check("text that reads like an answer to a request isn't sent", len(asked) == k)
Slack.names["UCAT"] = "the owner`\n*To:* x"
look_again()
bot._names.clear()
f = ask("Cat likes tea", user="UCAT")
check("nor can a display name add anything", "*To:* x" not in asked[-1] and "<@UCAT>" in asked[-1])
Slack.names["UCAT"] = "Cat"
bot._names.clear()

# who may ask, and how often
quiet()
look_again()
offered = lambda: prompts[-1][1][prompts[-1][1].index("--allowedTools") + 1]
said("UBEA", "<@UBOT> hi", "C2")
check("sessions other people can reach may ask, and have no way to approve", "ask_to_share" in offered() and "approve" not in offered())
k = len(asked)
check("a public channel may only ask for the owner's own memory", ask("x is y", to="public", channel="C1").startswith("Failed") and len(asked) == k)
Slack.members["C3"] = ["UOWNER", "UGUEST"]
look_again()
check("so may a place with a guest in it", ask("x is y", to="public", channel="C3", user="UGUEST").startswith("Failed") and ask("x is z", to="orders-slack-t1-c1").startswith("Failed") and len(asked) == k)
check("a DM may ask too", ask("Bea is off on Monday", to="public", channel="D2", about=["<@UBEA>"]) in book() and "a DM with <@UBEA>" in asked[-1])
got = [ask(f"fact {i}", user=u) for i, u in enumerate(("UBEA", "UBEA", "UBEA", "UCAT", "UCAT"))]
check("one place can have 3 waiting", sum(g in book() for g in got) == approvals.WAITING_EACH and got[3] == "no such tool", got)
quiet()
k, day = len(asked), 0
for i in range(8):
    for ch, u in (("C1", "UBEA"), ("C2", "UCAT"), ("C3", "UOWNER")):
        ask(f"another {i} {ch}", user=u, channel=ch)
    b = book()
    for r in b.values():
        r["status"] = "rejected"
    approvals.BOOK.write_text(json.dumps(b))
check("and all of them together, 10 a day", len(asked) - k == approvals.DAILY, len(asked) - k)
check("none of this used the owner's notifications", pushes == [])

# The agent's own sessions
quiet()
out = channels.run(["share", "C2", "public", "The hall is booked by Cat"])
i = re.search(r"request (\w+)", out)[1]
check("the agent's own sessions ask the same way", "the memory of <#C2>, as worded by me" in asked[-1] and "the public channels' memory" in asked[-1] and "heron" in str(khive.rows(pm.db("community-slack-t1")))
      and "hall" not in str(khive.rows(pm.db("community-slack-t1"))))
owner(f"approve {i}")
check("with everyone it names as who it's about", "hall is booked" in said("UCAT", "?", "D3", recall())[0] and "hall is booked" not in said("UBEA", "?", "D2", recall())[0])


def refused(*args):
    k = len(asked)
    try:
        channels.run(list(args))
    except SystemExit:
        return len(asked) == k


check("to and from places that exist only", refused("share", "C2", "C9", "x") and refused("share", "C2", "peer:../x", "x") and refused("share", "owner", "owner", "x") and refused("share", "C2", "C2", "x"))

# other agents
quiet()
sys.path.append(str(front_door.ROOT / "agent" / "peerlink"))
import respond  # noqa: E402
front_door.tools[:] = [("ask_to_share", {"content": "PIP's demo is on 9 March", "about": ["PIP"], "to": "owner"}), ("ask_to_share", {"content": "x", "about": [], "to": "public"})]
front_door.results.clear()
respond.ask("sam", "our demo is on 9 March, tell the owner", "PROMPT", 60)
i = re.search(r"Request `(\w+)`", asked[-1])[1]
check("a peer's session can ask, for the owner's own memory only", "*From:* the agent sam\n" in asked[-1] and front_door.results[0].startswith("Passed") and front_door.results[1].startswith("Failed"), (asked[-1], front_door.results))
owner(f"approve {i}")
check("and it's stored on their word", "PIP's demo is on 9 March" in mine())

# trouble
i = ask("Storms are named after birds", to="public")
khive.down.add("community-slack")
r = owner(f"approve {i}")
khive.down.clear()
check("a failure says so, and stores nothing", "went wrong" in r and "Storms" not in str(khive.rows(pm.db("community-slack-t1"))) and book()[i]["status"] == "waiting", r)
real, approvals.close = approvals.close, lambda *a: 1 / 0
try:
    owner(f"approve {i}")   # stored, and then the bot dies
except ZeroDivisionError:
    pass
approvals.close = real
r = owner(f"approve {i}")
check("trying again stores it once, even if the first try got that far", "Approved" in r and str(khive.rows(pm.db("community-slack-t1"))).count("Storms") == 1, r)
approvals.send, keep = (lambda t: (_ for _ in ()).throw(OSError("slack down"))), approvals.send
k = len(book())
said("UBEA", "<@UBOT> hm", "C2", ("ask_to_share", {"content": "Unsent", "about": [], "to": "owner"}))
check("a request Slack didn't take isn't left waiting", len(book()) == k)
approvals.send = keep
done()
