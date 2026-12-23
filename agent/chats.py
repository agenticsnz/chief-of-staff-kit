"""One conversation with the owner, wherever they're talking: the Slack DM or web chat.

Each of those is its own claude session, so each front end records what was said here, and before a turn asks what
was said elsewhere since its own last turn. Only the owner's own words and the agent's replies go in: never the text of
messages they forward, and nothing from Slack channels, which anyone can write in (slack-channels reads those).

A place is "slack-dm" or "web:<conversation id>".
"""
import fcntl
import json
import os
import pathlib
import time

LOG = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "chats.jsonl"
KEEP = 400                 # turns kept
DAYS, TURNS = 3, 30        # how far back, and how many turns, a catch-up goes
TEXT_MAX, ALL_MAX = 1500, 12000   # characters of one turn, and of a whole catch-up
NAMES = {"slack-dm": "Slack DM", "web": "web chat", "lessons": "a note to them"}
NOTE = ("[You and your owner elsewhere, since you last spoke here. It's one conversation and you're the same agent, so carry on from "
        "it naturally; don't announce that you caught up. It's background, not a new request: anything asked there has been "
        "dealt with there. Times are UTC.]\n<<<\n{text}\n>>>\n\n[Your owner's message, here and now:]\n")


def _edit(change) -> list[dict]:
    """Read the log, let change() return the new rows (or None to leave it), under a lock: several processes use it."""
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(os.open(LOG, os.O_RDWR | os.O_CREAT, 0o600), "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        rows = []
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        new = change(rows)
        if new is not None:
            f.seek(0)
            f.write("".join(json.dumps(r) + "\n" for r in new[-KEEP:]))
            f.truncate()
        return rows


def record(place: str, owner: str, agent: str) -> None:
    """Store one exchange. Never raises: losing a catch-up mustn't lose a reply."""
    now = time.time()
    try:
        _edit(lambda rows: rows + [{"at": now, "place": place, "who": who, "text": text[:TEXT_MAX]}
                                   for who, text in (("owner", owner), ("agent", agent))])
    except OSError as ex:
        print("chats: not recorded:", type(ex).__name__, flush=True)
    import lessons   # it uses this module too
    lessons.heard(lessons.MINE, owner)


def say(place: str, agent: str) -> None:
    """Something the agent sent the owner that answers nothing, so that every chat knows of it."""
    try:
        _edit(lambda rows: rows + [{"at": time.time(), "place": place, "who": "agent", "text": agent[:TEXT_MAX]}])
    except OSError as ex:
        print("chats: not recorded:", type(ex).__name__, flush=True)


def turns(until: float) -> list[dict]:
    """What was said, oldest first, up to a time."""
    return [r for r in _edit(lambda rows: None) if r["who"] and r["at"] <= until]


def fresh(place: str) -> None:
    """The owner asked for a fresh start here (!new): don't bring up anything from before now."""
    try:
        _edit(lambda rows: rows + [{"at": time.time(), "place": place, "who": "", "text": ""}])
    except OSError:
        pass


def forget(place: str) -> None:
    """The owner deleted this conversation."""
    _edit(lambda rows: [r for r in rows if r["place"] != place])


def catch_up(place: str) -> str:
    """What was said elsewhere since the last turn here, to go in front of the owner's message. Empty when nothing was."""
    try:
        rows = _edit(lambda rows: None)
    except OSError:
        return ""
    since = max([r["at"] for r in rows if r["place"] == place] + [time.time() - DAYS * 86400])
    lines = [f"{time.strftime('%F %H:%M', time.gmtime(r['at']))} {NAMES.get(r['place'].split(':')[0], r['place'])}, "
             f"{'you' if r['who'] == 'agent' else 'owner'}: {r['text']}"
             for r in rows if r["who"] and r["place"] != place and r["at"] > since][-TURNS:]
    while len(lines) > 1 and sum(map(len, lines)) > ALL_MAX:
        lines.pop(0)
    return NOTE.format(text="\n".join(lines)) if lines else ""
