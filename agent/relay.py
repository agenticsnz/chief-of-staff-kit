"""Pass what the owner asks for in a channel to the full agent, over khive comm.

The session that answers in a channel has no tools, so it can only say that something is for doing. This sends on the owner's own words,
exactly as they posted them, never anything that session wrote: other people's text could have shaped that. The Slack bot calls
send() only for a message it has checked, by member ID, to be theirs.

Any builder can send the agent a khive message under a name of its choosing, so the sender's name proves nothing. What does is the id khive gave the
message when it was sent: it's kept here, in a file builders can't reach, and khive records it on the copy that arrives (outbound_ref).
tick.sh shows a message as the owner's only when the two match.
"""
import fcntl
import json
import os
import pathlib

import approvals

ACTOR = "agent-channels"
SENT = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "relayed.json"   # khive ids, oldest first
KEEP = 200
WORDS_MAX = 4000


def send(words: str, channel: str, thread: str, link: str) -> None:
    """Raises MemoryFailed or OSError when it didn't go."""
    text = f"In {channel}, thread {thread}{f' ({link})' if link else ''}, the owner wrote:\n" + "\n".join(f"> {l}" for l in words[:WORDS_MAX].splitlines())
    SENT.parent.mkdir(parents=True, exist_ok=True)
    with open(os.open(SENT, os.O_RDWR | os.O_CREAT, 0o600), "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        i = approvals.main_khive("comm.send", _actor=ACTOR, to=os.environ.get("AGENT_KHIVE_ACTOR") or "agent", subject="From the owner, in a channel", content=text)["full_id"]
        try:
            ids = json.load(f)
        except ValueError:
            ids = []
        f.seek(0)
        json.dump([*ids, i][-KEEP:], f)
        f.truncate()
