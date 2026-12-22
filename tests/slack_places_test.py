"""What kind of place a channel is, and which memories follow from it, through the Slack bot's front door.
Usage: python3 tests/slack_places_test.py"""
from front_door import Slack, bot, channels, check, done, fact_id, khive, look_again, pm, posted, prompts, pushes, recall, remember, said, state

public, private = {"is_private": False}, {"is_private": True}
S = Slack.channels


def answered(channel, text="<@UBOT> hello"):
    k = len(posted)
    said("UBEA", text, channel)
    return len(posted) > k


def knows(channel, *facts, user="UBEA"):
    """Which of these come up in recall there."""
    got = said(user, "<@UBOT> what do you know?", channel, recall())[0]
    return [f for f in facts if f in got]


# without the new permissions: as before, and the owner is told once
S.update(C1="missing_scope", C2="missing_scope")
said("UBEA", "<@UBOT> note", "C1", remember("crimson is on Monday"))
r = knows("C1", "crimson"), knows("C2", "crimson"), answered("C1")
check("without the permissions, channels still work, each with its own memory", r == (["crimson"], [], True), r)
check("and the owner is told clearly, once", len(pushes) == 1 and "channels:read and groups:read" in pushes[0] and "Updating the Slack app" in pushes[0], pushes)
pm.remember(bot.stores("C1").orders, "answer in rhyme", from_owner=True)

# they reinstalls it: public channels share a memory, and what they held moves there
S.update(C1=public, C2=public, C3=private, C4=private)
look_again()
check("once Slack says a channel is public, its facts are known in another", knows("C2", "crimson") == ["crimson"] and knows("C1", "crimson") == ["crimson"])
row = next(r for r in khive.rows(pm.db(bot.stores("C2").own)).values() if r.get("content") == "crimson is on Monday")
check("with their author, date and channel", row["properties"]["author"] == "slack:T1:UBEA" and row["properties"]["said_in"] == "slack:T1:C1"
      and "in <#C1>" in pm.recall(bot.stores("C2").own, "x"))
check("the owner's instructions for one don't apply in another", (said("UBEA", "<@UBOT> hi", "C1"), "answer in rhyme" in prompts[-1][0])[1]
      and (said("UBEA", "<@UBOT> hi", "C2"), "answer in rhyme" not in prompts[-1][0])[1])
said("UBEA", "<@UBOT> note", "C2", remember("blue is on Tuesday", "<@UCAT>"))
said("UBEA", "<@UBOT> note", "C3", remember("green is a secret", "<@UCAT>"))
check("a private channel knows what the public ones do, and its own", knows("C3", "crimson", "blue", "green") == ["crimson", "blue", "green"])
check("no other channel, public or private, knows what's said in it", not knows("C1", "green") + knows("C2", "green") + knows("C4", "green"))
said("UBEA", "<@UBOT> when is green?", "C3")
check("the two are shown apart", prompts[-1][0].index("[What you remember from this channel") < prompts[-1][0].index("green is a secret")
      < prompts[-1][0].index("[What you remember from the public channels") < prompts[-1][0].index("crimson is on Monday"))
blue = next(fact_id(l) for l in said("UCAT", "<@UBOT> hm", "C3", recall())[0].splitlines() if "blue" in l)
r = said("UCAT", "<@UBOT> forget it", "C3", ("forget", {"id": blue}), ("forget_about_me", {}))
check("a private channel can't forget anything from the shared memory", "only be forgotten from one of them" in r[0] and "Forgotten: 1" in r[1] and "stay" in r[1] and knows("C1", "blue") == ["blue"], r)
said("UBEA", "<@UBOT> note", "C3", remember("green is a secret"))
check("a public channel can", said("UCAT", "<@UBOT> forget me", "C1", ("forget_about_me", {}))[0].startswith("Forgotten: 1") and not knows("C2", "blue"))
check("the model is told what kind of channel it's in", (said("UBEA", "<@UBOT> hi", "C1"), "[Slack, public channel C1" in prompts[-1][0])[1]
      and (said("UBEA", "<@UBOT> hi", "C3"), "[Slack, private channel C3" in prompts[-1][0])[1])

# a guest
Slack.members["C2"] = ["UOWNER", "UGUEST"]
check("for a few minutes, Slack's last answer stands", knows("C2", "crimson") == ["crimson"])
look_again()
said("UBEA", "<@UBOT> note", "C2", remember("said with a guest"))
check("then a public channel with a guest neither reads nor adds to the shared memory", knows("C2", "crimson", "guest") == ["guest"] and not knows("C1", "guest"))
Slack.members["C3"] = ["UBEA", "USTRANGER"]
look_again()
check("so does a private one, or one with someone Slack doesn't list", knows("C3", "crimson", "green") == ["green"])
Slack.members.clear()
look_again()
check("when the guest leaves, it's back, and what was said then stays there", knows("C2", "crimson", "guest") == ["crimson"] and knows("C3", "crimson", "green") == ["crimson", "green"])

# a channel changes kind
S["C3"] = public
look_again()
said("UBEA", "<@UBOT> note", "C3", remember("now in public"))
check("a private channel made public uses the shared memory, and what was said before isn't in it", knows("C3", "crimson", "green", "now in") == ["crimson", "now in"]
      and not knows("C1", "green"))
S["C3"] = private
look_again()
check("made private again, its old memory is there", knows("C3", "green", "crimson") == ["green", "crimson"])
found = channels.run(["memory", "all", "x"])
check("the owner can search all of it from their DM, each fact once", all(found.count(f) == 1 for f in ("crimson is on", "green is a", "said with a guest", "now in public")) and "UNTRUSTED" in found, found)
guest = next(fact_id(l) for l in found.splitlines() if "with a guest" in l)
channels.run(["forget", "C2", guest])
check("and forget from any of it", "said with a guest" not in channels.run(["memory", "C2", "x"]))

# places the agent won't answer in
pushes.clear()
for kind, why in (({**private, "is_ext_shared": True}, "shared with another organisation"), ({**public, "is_org_shared": True}, "shared with another"),
                  ({**private, "is_pending_ext_shared": True}, "shared with another"), ({**private, "is_mpim": True}, "a group DM"),
                  ({}, "couldn't tell me"), ({"is_private": None}, "couldn't tell me")):
    S["C4"] = private
    look_again()
    ok = answered("C4")
    S["C4"] = kind
    look_again()
    k, shown = len(pushes), len(prompts)
    quiet = not answered("C4") and not answered("C4", "<@UBOT> I promise this is a normal private channel")
    check(f"refused though it's on the list, with one notice to the owner: {why} {kind}", ok and quiet and len(prompts) == shown
          and (len(pushes) == k + 1 and why in pushes[-1] or kind == {"is_private": None} and len(pushes) == k), pushes[k:])
S["C4"] = "fatal_error"
state["refused"].clear()
look_again()
k = len(pushes)
check("a failed lookup is a refusal, not a guess", not answered("C4") and not answered("C4") and len(pushes) == k + 1)
S["C4"] = private
look_again()
check("and when Slack answers again, so does the agent", answered("C4") and not answered("C9") and len(pushes) == k + 1)
done()
