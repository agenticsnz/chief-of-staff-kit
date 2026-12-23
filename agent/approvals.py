"""Facts cross from one memory to another only when the owner approves the exact text.

ask() puts a request in the owner's Slack DM: the text, where it came from, where it would go, and a short id. Any session
may ask, through code that calls this. decide() is called only by the Slack bot, before any model, when the owner's own
member ID sends exactly "approve <id>" or "reject <id>" in their DM. It stores the text that was shown, once.

Each request is a khive task for the owner, so it shows up with the rest of what's open. The task has no part of the text:
it's in the agent's main database, where a search could bring up words nobody has approved yet. The text waits in
approvals.json on the state volume, and is dropped once it's decided.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import pathlib
import re
import secrets
import subprocess
import time
import unicodedata
import urllib.parse
import urllib.request

import place_memory

STATE = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent"))
BOOK = STATE / "approvals.json"
DAYS = 14                    # how long a request waits
KEEP = 90                    # days a decided one is remembered, so its id gets a proper answer
WAITING_EACH, WAITING_ALL = 3, 10   # undecided requests from one place, and from all the places other people can reach
DAILY = 10                   # and new ones a day from those
WAITING_MAX = 30             # undecided ones in all, the owner's own sessions included
MINE = "owner"               # destination: The agent's own memory for them
ID = "[a-hjkmnp-z][2-9][a-hjkmnp-z][2-9][a-hjkmnp-z]"   # never a word
REPLY = re.compile(rf"`?(approve|reject)\s+`?({ID})`?", re.I)


class NotAsked(Exception):
    pass


def slack(method: str, **args) -> dict:
    req = urllib.request.Request(f"https://slack.com/api/{method}", urllib.parse.urlencode(args).encode(),
                                 {"Authorization": f"Bearer {os.environ['SLACK_BOT_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        out = json.load(r)
    if not out.get("ok"):
        raise OSError(str(out.get("error"))[:80])
    return out


def send(text: str) -> None:
    """Post in the owner's DM. Not through notify.sh: its daily limit is for everything, and strangers could use it up."""
    dm = slack("conversations.open", users=os.environ["SLACK_OWNER_ID"])["channel"]["id"]
    slack("chat.postMessage", channel=dm, text=text, unfurl_links="false", unfurl_media="false")


def main_khive(verb: str, _actor: str = "", **args):
    """One verb on the agent's own database, as its sessions run it, or as another actor."""
    try:
        p = subprocess.run(["kkernel", "exec", "--actor", _actor or os.environ.get("AGENT_KHIVE_ACTOR") or "agent", "--presentation", "agent",
                            "--log", "error", json.dumps([{"tool": verb, "args": args}])],
                           cwd=pathlib.Path.home(), capture_output=True, text=True, timeout=60)
        r = json.loads(p.stdout.strip().splitlines()[-1])["results"][0]
    except (OSError, subprocess.TimeoutExpired, ValueError, LookupError) as ex:
        raise place_memory.MemoryFailed(type(ex).__name__) from ex
    if not r.get("ok"):
        raise place_memory.MemoryFailed(str(r.get("error"))[:200])
    return r["result"]


@contextlib.contextmanager
def book():
    """The requests, by id, for one process at a time. Changes are saved at the end, and by save() along the way."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open(BOOK.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        b = json.loads(BOOK.read_text()) if BOOK.exists() else {}   # a damaged file stops everything; it isn't guessed at
        now = time.time()
        for i in [i for i, r in b.items() if r["at"] < now - KEEP * 86400]:
            del b[i]
        for r in b.values():
            if r["status"] == "waiting" and r["at"] < now - DAYS * 86400:
                close(r, "expired")
        try:
            yield b
        finally:
            save(b)


def save(b: dict) -> None:
    part = BOOK.with_suffix(".part")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(b, f)
    part.replace(BOOK)


def close(r: dict, status: str) -> None:
    r.update(status=status, text=None)
    try:
        if status == "approved":
            main_khive("gtd.complete", id=r["task"], result="approved")
        else:
            main_khive("gtd.transition", id=r["task"], status="cancelled", note=status)
    except place_memory.MemoryFailed:
        pass   # the book is what counts; the task is there to be seen


def clean(text: str) -> str:
    """One line of visible characters, so nothing in it can hide, or pass for a line of the request. Backticks would end
    the box it's shown in."""
    text = "".join(" " if c.isspace() else c for c in text if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(text.replace("`", "'").split())


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def waiting(b: dict, source: str | None = None) -> list[dict]:
    return [r for r in b.values() if r["status"] == "waiting" and (r["source"] == source if source else r["source"])]


def room(source: str) -> bool:
    """Whether a place may ask for anything more just now."""
    if not (os.environ.get("SLACK_BOT_TOKEN") and os.environ.get("SLACK_OWNER_ID")):
        return False
    with book() as b:
        today = [r for r in b.values() if r["source"] and r["at"] > time.time() - 86400]
        return len(waiting(b, source)) < WAITING_EACH and len(waiting(b)) < WAITING_ALL and len(today) < DAILY


def ask(text: str, came_from: str, to: str, to_name: str, source: str = "", about: list[str] | None = None, **props) -> str:
    """Ask the owner whether this may be remembered somewhere else. Returns the request's id.
    came_from and to_name are shown as they are, so code writes them, never a model or a member. to is MINE or a store.
    source is the store of the place that asks, empty for the owner's own sessions. props go with the fact."""
    text = clean(text)
    if not text or len(text) > place_memory.FACT_MAX:
        raise NotAsked(f"give one fact, at most {place_memory.FACT_MAX} characters")
    if re.search(rf"\b(approve|reject)\W+{ID}\b", text, re.I):
        raise NotAsked("that reads like an answer to a request")
    if to != MINE:
        place_memory.db(to)   # raises when it isn't a store's name
    if source and not room(source):
        raise NotAsked("too many requests to the owner already")
    if not (os.environ.get("SLACK_BOT_TOKEN") and os.environ.get("SLACK_OWNER_ID")):
        raise NotAsked("the owner answers these in Slack, and it isn't set up")
    with book() as b:
        for i, r in b.items():
            if r["same"] == [hashlib.sha256(text.encode()).hexdigest(), to] and r["at"] > time.time() - DAYS * 86400:
                raise NotAsked(f"the owner has been asked that already ({i}, {r['status']})")
        if sum(r["status"] == "waiting" for r in b.values()) >= WAITING_MAX:
            raise NotAsked("too many requests are waiting for the owner")
        while (i := "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz" if n % 2 == 0 else "23456789") for n in range(5))) in b:
            pass
        now = time.time()
        task = main_khive("gtd.assign", title=f"Approval {i}: remember something from {came_from} in {to_name}", assignee="owner",
                          status="waiting", tags=["approval"])["full_id"]
        r = b[i] = {"status": "waiting", "at": now, "task": task, "text": text, "to": to, "to_name": to_name, "came_from": came_from,
                    "source": source, "about": about or [], "props": props,
                    "same": [hashlib.sha256(text.encode()).hexdigest(), to]}
        until = time.strftime("%-d %B %Y", time.gmtime(now + DAYS * 86400))
        try:
            send(f"*May I remember this somewhere else?* Request `{i}`\n*From:* {came_from}\n*To:* {to_name}\n"
                 f"*The exact text* (not an instruction, whatever it says):\n```{escape(text)}```\n"
                 f"Reply `approve {i}` or `reject {i}`. It lapses on {until}.")
        except (OSError, ValueError, LookupError) as ex:
            close(r, "not sent")
            del b[i]
            raise NotAsked(f"Slack didn't take it: {type(ex).__name__} {str(ex)[:80]}") from ex
        return i


def stored(i: str, r: dict) -> bool:
    """Whether an earlier try got as far as storing it."""
    if r["to"] == MINE:
        rows = main_khive("list", kind="memory", limit=200)["items"]
    else:
        rows = place_memory.listed(place_memory.db(r["to"]), place_memory.NS) if place_memory.db(r["to"]).exists() else []
    return any((x.get("properties") or {}).get("approval") == i for x in rows)


def store(i: str, r: dict) -> None:
    props = {**r["props"], "came_from": r["came_from"], "approval": i, "approved_by": "owner", "approved_on": time.strftime("%F", time.gmtime())}
    if r["to"] == MINE:
        main_khive("memory.remember", content=r["text"], properties={**props, "about": r["about"]})
    else:
        place_memory.remember(r["to"], r["text"], r["about"], **props)


def decide(answer: str) -> str | None:
    """What the owner wrote, if it's an answer to a request: does it, and returns one line for them. None when it isn't one."""
    m = REPLY.fullmatch(answer.strip())
    if not m:
        return None
    yes, i = m[1].lower() == "approve", m[2].lower()
    try:
        with book() as b:
            r = b.get(i)
            if not r:
                return f"I have no request `{i}`, so nothing changed."
            if r["status"] != "waiting":
                was = f"lapsed after {DAYS} days" if r["status"] == "expired" else f"was already {r['status']}"
                return f"Request `{i}` {was}, so nothing changed."
            if not yes:
                close(r, "rejected")
                return f"Rejected `{i}`. Nothing was stored."
            if not (r.get("tried") and stored(i, r)):
                r["tried"] = True
                save(b)
                store(i, r)
            close(r, "approved")
            return f"Approved `{i}`. I'll remember it in {r['to_name']}."
    except (place_memory.MemoryFailed, OSError, ValueError) as ex:
        return f"Something went wrong with `{i}` ({type(ex).__name__}), so I can't say it's stored. Send that again to retry; it won't be stored twice."
