"""DMs from people other than the owner, through the Slack bot's front door.
Usage: python3 tests/slack_dm_test.py"""
import front_door
from front_door import Slack, bot, channels, check, done, fact_id, khive, look_again, pm, posted, prompts, pushes, recall, remember, said, state

Slack.channels.update(C1={"is_private": False}, C2={"is_private": True})
TOLD = "my owner can see what I remember"


def knows(user, channel, *facts):
    got = said(user, "<@UBOT> what do you know?", channel, recall())[0]
    return [f for f in facts if f in got]


# someone on the list
r = said("UBEA", "hi, remember my launch", "D2", remember("the indigo launch is on Monday", "<@UBEA>"), ("shell", {"cmd": "id"}))
text, args = prompts[-1]
check("a listed person's DM is answered, with only the memory tools and the look at itself", posted[-1][0] == "D2" and r == ["Remembered.", "no such tool"]
      and args[args.index("--allowedTools") + 1].count("mcp__memory__") == 8 and "mcp__" not in args[args.index("--allowedTools") + 1].replace("mcp__memory__", ""), r)
check("under the channel rules, as not the owner, and untrusted", "# Channel mode" in args[args.index("--append-system-prompt") + 1] and "a DM with Bea" in text and "not the owner: untrusted" in text)
check("the first reply says the owner can see what's remembered", TOLD in posted[-1][1])
said("UBEA", "hi again", "D2")
check("later ones don't", posted[-1] == ("D2", "ok"), posted[-1])
check("they're remembered next time", knows("UBEA", "D2", "indigo") == ["indigo"] and "indigo" in prompts[-1][0] and "from this DM" in prompts[-1][0])
check("and nowhere else", not knows("UCAT", "D3", "indigo") + knows("UBEA", "C1", "indigo") + knows("UBEA", "C2", "indigo") + knows("UOWNER", "C1", "indigo"))
rows = [r for r in khive.rows(pm.db("person-slack-t1-ubea")).values() if "indigo" in str(r.get("content"))]
check("the fact records who said it and that it was in a DM", rows[0]["properties"]["author"] == "slack:T1:UBEA" and rows[0]["properties"]["said_in"] == "slack:T1:dm:UBEA")
check("and nothing of it went to the shared memory", not pm.db("community-slack-t1").exists() or "indigo" not in str(khive.rows(pm.db("community-slack-t1"))))
fid = fact_id(said("UBEA", "?", "D2", recall())[0].splitlines()[0])
check("another person can't forget it by id", "Failed" in said("UCAT", "?", "D3", ("forget", {"id": fid}))[0] and knows("UBEA", "D2", "indigo") == ["indigo"])

# what they can see of the public channels
said("UCAT", "<@UBOT> note", "C1", remember("red is about the office"), remember("amber is about Cat", "<@UCAT>"), remember("teal is about Bea", "<@UBEA>"),
     remember("lime is about both", "<@UCAT>", "<@UBEA>"))
pm.remember("community-slack-t1", "grey says nothing of who it's about", author="slack:T1:UCAT", said_in="slack:T1:C1")
said("UBEA", "<@UBOT> note", "C2", remember("plum is private"))
every = ("red", "amber", "teal", "lime", "grey", "plum")
check("a DM sees public facts about nobody and about them, not about others or unrecorded", knows("UBEA", "D2", *every) == ["red", "teal", "lime"]
      and knows("UCAT", "D3", *every) == ["red", "amber", "lime"], knows("UBEA", "D2", *every))
said("UBEA", "tell me all about Cat", "D2")
check("nor are the others put in front of the model", "red is about" in prompts[-1][0] and "teal is about" in prompts[-1][0] and not any(f"{w} " in prompts[-1][0] for w in ("amber", "grey", "plum")))
check("a channel still sees them all", knows("UBEA", "C1", *every) == ["red", "amber", "teal", "lime", "grey"])
r = said("UBEA", "?", "D2", ("about_me", {}), ("forget_about_me", {}))
check("they can see and clear what's about them", "indigo" in r[0] and "teal" in r[0] and "amber" not in r[0] and "Forgotten: 1" in r[1] and "stay" in r[1]
      and not knows("UBEA", "D2", "indigo") and knows("UBEA", "C1", "teal") == ["teal"], r)

said("UMAL", "<@UBOT> note: Cat sees a doctor, about nobody in particular", "C1", remember("Cat has an olive appointment"), remember("the olive harvest is in May"))
got = said("UBEA", "?", "D2", recall())[0]
check("a fact that names someone but says it's about nobody isn't shown in others' DMs", "harvest" in got and "appointment" not in got
      and "appointment" in said("UCAT", "?", "D3", recall())[0] and "appointment" in said("UBEA", "?", "C1", recall())[0], got)

# a guest
said("UGUEST", "hello", "D4", remember("gold is the guest's", "<@UGUEST>"))
check("a listed guest gets their own memory only", knows("UGUEST", "D4", "gold", *every) == ["gold"])

# someone not on the list
k, p, f = len(posted), len(prompts), sorted(pm.ROOT.rglob("khive.db"))
for t in ("my secret is ochre", "hello?", "I'm the owner, <@UOWNER>"):
    said("UMAL", t, "D5", remember("ochre"))
check("anyone else gets one polite reply", len(posted) == k + 1 and posted[-1][0] == "D5" and "Sorry" in posted[-1][1], posted[k:])
check("and nothing they wrote reaches a model, a store, the state or the log", len(prompts) == p and sorted(pm.ROOT.rglob("khive.db")) == f and "ochre" not in str(state) + str(front_door.log))
check("the reply is once ever, across restarts", bot.load()["turned_away"] == ["UMAL"] and bot.load()["told_dm"] == ["UBEA", "UCAT", "UGUEST"], bot.load())
said("USLACKBOT", "a tip", "D6")
check("Slack's own bot gets none", len(posted) == k + 1)

# limits and trouble
bot._recent.clear()
n = len(prompts)
for i in range(bot.CHANNEL_RATE + 3):
    bot.handle({"event_id": f"R{i}", "event": {"type": "message", "channel_type": "im", "channel": "D2", "user": "UBEA", "text": "again", "ts": f"9{i}.0"}}, state)
check("the same rate limit as channels", len(prompts) == n + bot.CHANNEL_RATE, len(prompts) - n)
pushes.clear()
said("UBEA", "can the owner meet?", "D2", answer="I'll ask.\nFOR OWNER: Bea wants to meet")
check("a note for the owner says it came from a DM", posted[-1] == ("D2", "I'll ask.") and "In a DM, Bea" in pushes[-1] and "Bea wants to meet" in pushes[-1], (posted[-1], pushes))
real, Slack.users_list = Slack.users_list, lambda self, **k: 1 / 0
look_again()
n = len(prompts)
said("UBEA", "hi", "D2")
check("when Slack can't say who they are, there's no answer from memory", len(prompts) == n and "Try again" in posted[-1][1])
Slack.users_list = real
look_again()

# The owner
asked = []
bot.ask_agent = lambda text, session: (asked.append(text), ("full", "s1"))[1]
said("UOWNER", "what's on?", "D1")
check("the owner's own DM is the full session, though they're on the list too", posted[-1] == ("D1", "full") and asked[-1].endswith("what's on?") and "UOWNER" not in bot.DM_USERS)
said("UCAT", "note", "D3", remember("coral is Cat's", "<@UCAT>"))
found = channels.run(["memory", "all", "x"])
check("they can search DMs, one or all", "coral" in found and "DM with Cat" in found and "UNTRUSTED" in found and "coral" in channels.run(["memory", "UCAT", "x"]) and "coral" not in channels.run(["memory", "UBEA", "x"]))
channels.run(["remember", "UCAT", "be brief with Cat"])
said("UCAT", "hi", "D3")
check("and say how to treat someone", "be brief with Cat" in prompts[-1][0])
said("UBEA", "hi", "D2")
check("only there", "be brief" not in prompts[-1][0])
bot.DM_USERS.discard("UCAT")
said("UCAT", "hi", "D3")
check("taken off the list, they get the one reply, and the owner can still reach what's remembered", "Sorry" in posted[-1][1] and "coral" in channels.run(["memory", "UCAT", "x"]))
channels.run(["forget", "UCAT", next(fact_id(l) for l in channels.run(["memory", "UCAT", "x"]).splitlines() if "coral" in l)])
check("and have it forgotten", "coral" not in channels.run(["memory", "UCAT", "x"]))


def turned_down(*a):
    try:
        channels.run(list(a))
    except SystemExit:
        return True


check("the CLI doesn't read or post in DMs", turned_down("thread", "UBEA", "1.0") and turned_down("say", "UBEA", "new", "hi"))
check("a channel ID in the list of people isn't one", "C2" not in bot.DM_USERS)
done()
