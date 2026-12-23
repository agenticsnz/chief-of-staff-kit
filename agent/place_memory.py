"""The memory of one place: a khive database of its own, reached only through remember, recall and forget.

Stores are ~/.khive/places/<store>/khive.db, on the same volume as the agent's own khive.db (so they survive redeploys)
but separate files: nothing here can read or write what the agent remembers for the owner, or another place's store. places.py
decides which stores a place may use.

Why not give these sessions khive's own MCP server, as the agent has? Anyone in the place can steer that model, and
khive's `request` tool can write its results to any file path (save_to), take a namespace override, and get or
delete any record by id. This is the thin adapter over khive that leaves those out: the stores are fixed on the
command line by the front end, never chosen by the model.

Every fact records its author, where it was said, and who it's about. People are khive `person` entities, linked to the
facts about them, in each store separately: nobody is joined up across places. A person is named by an id the front
end vouches for ("slack:T1:U1"), or "name:jane" for someone known only by name. A fact can be forgotten by its author, by
someone it's about. Any other request goes to the owner, who decides from a chat of their own. That includes their own requests here,
because the model also reads what others wrote, and could take their words for the owner's.

Run as `place_memory.py <context>`: a stdio MCP server, started by claude for one answer. The context is JSON, all of it
from the front end and none from the model:
  own        the store it uses, and reads, other stores it may only read
  share      where it may ask the owner to have a fact remembered too: any of "owner" and "public"
  only       a person: from the stores in reads, only facts about nobody in particular or about them
  me         who is being answered, as a person ("slack:T1:U1"), and answering, the same for reading ("Bea (<@U1>)")
  here       the place ("slack:T1:C1")
  ids        what goes in front of an id people use here ("slack:T1:"), if they have ids
  people     id -> names, for the people the chat may be about
  boss       true when it's the owner
  about      true to let it look things up about the agent itself, in the public repo (about.py)
  notes      a file to leave notes for the owner in, one JSON object a line; the front end sends them
Front ends also import it, to look things up before deciding
whether to speak, and so that the full agent can reach the same memory from the owner's DM. Nothing goes the other way.
"""
import fcntl
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

import about as about_agent

ROOT = pathlib.Path(os.environ.get("AGENT_PLACES") or pathlib.Path.home() / ".khive/places")
NS = "place"            # one namespace in every store: the file is the boundary
FACT_MAX = 500          # characters in one fact
REMEMBER_MAX = 5        # facts stored per answer, so one message can't flood the store
PAGE = 200              # khive's most per list call
ABOUT_MAX = 10          # people one fact can be about
RELEVANT = 0.5          # khive's rank score below which a fact has little to do with a message, for facts nobody asked for
WORD = re.compile(r"\w+")
NOTES_MAX = 3           # notes to the owner per answer


class MemoryFailed(Exception):
    pass


def db(store: str) -> pathlib.Path:
    if not re.fullmatch(r"[a-z0-9_]+(-[a-z0-9_]+)+", store):
        raise MemoryFailed("bad store name")
    return ROOT / store / "khive.db"


def kkernel(cwd: pathlib.Path, *args: str, timeout: int = 30) -> str:
    """Run kkernel with a bare environment: no tokens, no receipt key, no daemon. Returns stdout. exec reports a failed
    verb in its output; anything else must exit 0."""
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "KHIVE_NO_DAEMON": "1",
           "KHIVE_PACKS": "kg,memory", "KHIVE_RECEIPT_KEY_FILE": "/dev/null"}
    try:
        p = subprocess.run(["kkernel", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise MemoryFailed(type(ex).__name__) from ex
    if p.returncode and (args[0] != "exec" or not p.stdout.strip()):
        raise MemoryFailed(f"kkernel failed: {p.stderr.strip()[-200:]}")
    return p.stdout


def run(path: pathlib.Path, ns: str, verb: str, args: dict, presentation: str = "agent"):
    """One khive verb on one database."""
    return runs(path, ns, [(verb, args)], presentation)[0]


def runs(path: pathlib.Path, ns: str, ops: list[tuple[str, dict]], presentation: str = "agent") -> list:
    """Several khive verbs on one database. Arguments go as JSON, so people's text can't become khive operations."""
    out = kkernel(path.parent, "exec", "--db", str(path), "--namespace", ns, "--actor", ns, "--presentation", presentation,
                  "--log", "error", json.dumps([{"tool": verb, "args": args} for verb, args in ops]))
    try:
        results = json.loads(out.strip().splitlines()[-1])["results"]
        bad = next((r for r in results if not r.get("ok")), None)
    except (ValueError, LookupError, TypeError, AttributeError) as ex:
        raise MemoryFailed(type(ex).__name__) from ex
    if bad or len(results) != len(ops):
        raise MemoryFailed(str((bad or {}).get("error"))[:200])
    return [r.get("result") for r in results]


def khive(store: str, verb: str, **args):
    return khives(store, [(verb, args)])[0]


def khives(store: str, ops: list[tuple[str, dict]]) -> list:
    path = db(store)
    try:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.parent.mkdir(mode=0o700, exist_ok=True)
    except OSError as ex:
        raise MemoryFailed(type(ex).__name__) from ex
    return runs(path, NS, ops)


def listed(path: pathlib.Path, ns: str, presentation: str = "agent") -> list[dict]:
    """Every fact in a database, newest first, however many there are."""
    rows: dict[str, dict] = {}
    while True:
        page = run(path, ns, "list", {"kind": "memory", "limit": PAGE, "offset": len(rows)}, presentation)
        new = {r["full_id"]: r for r in page.get("items") or []}
        if new.keys() <= rows.keys():
            if page.get("has_more"):
                raise MemoryFailed("khive's paging went round in circles")
            return list(rows.values())
        rows.update(new)
        if not page.get("has_more"):
            return list(rows.values())


def person(key: str) -> str:
    """A person as people write them: <@U1>, or a name."""
    kind, _, rest = key.partition(":")
    return rest if kind == "name" else f"<@{key.rsplit(':', 1)[-1]}>"


def source(props: dict) -> str:
    """Where a fact came from and who it's about. from_owner is only ever in an orders store, which the model can't add to."""
    if props.get("from_owner") is True:
        return "FROM THE OWNER, via a DM"
    if props.get("approval"):   # where it came from may be private, so that isn't shown
        return "shared here with the owner's approval, about " + (", ".join(map(person, props.get("about") or [])) or "nobody in particular")
    about, where = props.get("about"), str(props.get("said_in", "")).split(":")
    return (f"noted while answering {props.get('answering', 'someone')}" + (f" in <#{where[2]}>" if len(where) == 3 else "") + ", about "
            + ("not recorded" if about is None else ", ".join(map(person, about)) or "nobody in particular"))


def author(props: dict, ids: str) -> str | None:
    """Who a fact came from. Older ones have it only at the end of `answering`, where the front end wrote it."""
    if props.get("author"):
        return props["author"]
    m = re.search(r"\(<@([A-Za-z0-9]+)>\)$", str(props.get("answering", "")))
    return ids + m[1] if ids and m else None


def shown(f: dict) -> str:
    """One fact on one line. The text is quoted so it can't pass for the source that follows it."""
    return (f"- {json.dumps(f['content'], ensure_ascii=False)} [{str(f.get('created_at'))[:10]}, {source(f.get('properties') or {})}, "
            f"id {f['full_id']}]")


def recall(store: str, query: str, limit: int = 6, only: str = "", at_least: float = 0) -> str:
    """Matching facts, best first, one per line; empty when there are none. at_least leaves out weak matches (khive's min_score). With only (a person), just the facts about
    nobody in particular or about them: not other people's, nor older ones that don't say."""
    if not db(store).exists():
        return ""
    hits = khive(store, "memory.recall", query=query[:1000], limit=50 if only else limit, **({"min_score": at_least} if at_least else {}),
                 fields=["full_id", "content", "created_at", "properties"])
    if isinstance(hits, dict):   # khive wraps the list when it is cut short or degraded
        hits = hits.get("results") or []
    if only:
        about = [(h.get("properties") or {}).get("about") for h in hits]
        named = [(h.get("properties") or {}).get("may_be_about") or [] for h in hits]
        hits = [h for h, a, n in zip(hits, about, named) if (a == [] and not set(n) - {only}) or isinstance(a, list) and only in a]
    return "\n".join(map(shown, hits[:limit]))


def orders(store: str) -> str:
    """Everything the owner told the agent to do in a place, oldest first: it always applies, not only when it matches. The
    store holds nothing else, so nothing said in the place can push an instruction out."""
    if not db(store).exists():
        return ""
    return "\n".join(f"- {r['content']} [{str(r.get('created_at'))[:10]}, id {r['full_id']}]"
                     for r in sorted(listed(db(store), NS), key=lambda r: str(r.get("created_at"))))


def remember(store: str, content: str, about: list[str] | None = None, **props) -> str:
    """Store a fact, linked to the people it's about ([] for nobody; None for the owner's instructions)."""
    content = " ".join(content.split())
    if not content:
        raise MemoryFailed("nothing to remember")
    if len(content) > FACT_MAX:
        raise MemoryFailed(f"too long: one fact, at most {FACT_MAX} characters")
    if about is None:
        return khive(store, "memory.remember", content=content, properties=props)["id"]
    fact = khive(store, "memory.remember", content=content, properties={**props, "about": about})["id"]
    try:
        link(db(store), fact, about)
    except MemoryFailed:
        khive(store, "delete", id=fact)   # never a fact its subjects can't find
        raise
    return fact


def about_person(store: str, key: str) -> list[dict]:
    """The facts linked to a person here, newest first (khive's 200 at most)."""
    if not db(store).exists():
        return []
    try:
        near = khive(store, "neighbors", id=key, direction="incoming", relations=["annotates"], limit=PAGE)["neighbors"]
    except MemoryFailed as ex:
        if "not found" in str(ex):   # nobody has said anything about them
            return []
        raise
    facts = khives(store, [("get", {"id": n["id"]}) for n in near]) if near else []
    return sorted(({**f, "full_id": n["id"]} for f, n in zip(facts, near) if f.get("kind") == "memory"),
                  key=lambda f: str(f.get("created_at")), reverse=True)


def fetch(store: str, fact_id: str) -> dict:
    """One fact of this store's."""
    if not re.fullmatch(r"[0-9a-f]{8}((-[0-9a-f]{4}){3}-[0-9a-f]{12})?", fact_id):
        raise MemoryFailed("give the id, as recall shows it")
    if not db(store).exists():
        raise MemoryFailed("no such fact here")
    found = khive(store, "get", id=fact_id)
    if found.get("namespace") != NS or found.get("kind") != "memory":
        raise MemoryFailed("no such fact here")
    return found


def forget(store: str, fact_id: str) -> None:
    khive(store, "delete", id=fetch(store, fact_id)["id"])


# --- for the owner, from their own chats ---

def search(stores: list[str], words: str, limit: int = 20) -> str:
    return "\n".join(filter(None, (recall(s, words, limit) for s in stores)))


def drop(stores: list[str], fact_id: str) -> None:
    """Forget a fact in whichever of these has it."""
    for s in stores:
        try:
            return forget(s, fact_id)
        except MemoryFailed as ex:
            last = ex
    raise last


# --- moving facts in from another khive database ---

def same(rows: list[dict]) -> dict:
    return {r["full_id"]: (r["content"], r["created_at"], r.get("properties") or {}) for r in rows}


def fill(store: str, rows: list[dict]) -> None:
    """Put these facts in a store, with their ids, dates and properties. khive's own import checks each row and skips
    any that's there already; they're then read back and compared. A new store appears under its name only after that,
    so there's never half of one."""
    final = db(store).parent
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".move-") as t:
        into, src = final if final.exists() else pathlib.Path(t) / store, pathlib.Path(t) / "facts.jsonl"
        into.mkdir(mode=0o700, exist_ok=True)
        path = into / "khive.db"
        src.write_text("".join(json.dumps({**r, "namespace": NS}) + "\n" for r in rows))
        kkernel(into, "db", "migrate", "--db", str(path), timeout=300)
        kkernel(into, "db", "import-notes", "--db", str(path), "--verify", str(src), timeout=300)
        kkernel(into, "reindex", "--db", str(path), "--namespace", NS, "--no-knowledge", "--stale-only", timeout=600)   # or recall finds nothing
        for r in rows:   # khive's note import doesn't carry links
            link(path, r["full_id"], (r.get("properties") or {}).get("about") or [])
        if not same(rows).items() <= same(listed(path, NS, "verbose")).items():
            raise MemoryFailed(f"the copy for {store} doesn't match")
        if into != final:
            shutil.move(into, final)


def link(path: pathlib.Path, fact: str, about: list[str]) -> None:
    """Link a fact to the people it's about. The same key gives back the person already there; their only name is the key,
    so a new display name changes nothing."""
    if about:
        runs(path, NS, [("create", {"kind": "person", "name": p, "key": p}) for p in about])
        runs(path, NS, [("link", {"source_id": fact, "target_id": p, "relation": "annotates"}) for p in about])


def move_in(old: pathlib.Path, ns: str, split) -> dict:
    """Copy the facts of one namespace of a shared database into stores of their own, once. split(properties) names the
    store each goes to. The shared database is only read. Returns the ids moved, by store. Raises MemoryFailed, having
    changed nothing that anything else can see, if any part goes wrong."""
    if not old.exists() and not (ROOT / ".moved" / f"{ns}.json").exists():
        return {}

    def move() -> dict:
        to: dict[str, list] = {}
        for r in listed(old, ns, "verbose"):
            to.setdefault(split(r.get("properties") or {}), []).append(r)
        for store, rows in to.items():
            fill(store, rows)
        return {store: [r["full_id"] for r in rows] for store, rows in to.items()}
    return once(ns, move)


def settle(name: str, src: str, dst: str, said_in: str) -> dict:
    """The first time a place's kind is known, move what it already holds to the store that kind uses. Once, ever: when
    the kind changes later, what was said stays where it was said. Raises MemoryFailed if anything goes wrong; the
    facts are then still in src."""
    def move() -> dict:
        rows = listed(db(src), NS, "verbose") if src != dst and db(src).exists() else []
        if rows:
            fill(dst, [{**r, "properties": {"said_in": said_in, **(r.get("properties") or {})}} for r in rows])
            for i in range(0, len(rows), PAGE):
                khives(src, [("delete", {"id": r["full_id"]}) for r in rows[i:i + PAGE]])
        return {dst: [r["full_id"] for r in rows]}
    return once(f"{name}.settled", move)


def once(name: str, move) -> dict:
    """Run a move that hasn't been done, and record the ids it moved, by store. One at a time, across processes."""
    done = ROOT / ".moved" / f"{name}.json"
    try:
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        done.parent.mkdir(mode=0o700, exist_ok=True)
        if not done.exists():
            with open(done.parent / "lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not done.exists():
                    moved = move()
                    part = done.with_suffix(".part")
                    part.write_text(json.dumps({"at": time.strftime("%FT%TZ", time.gmtime()), "stores": moved}))
                    part.replace(done)
        return json.loads(done.read_text())["stores"]
    except (OSError, ValueError) as ex:
        raise MemoryFailed(f"move: {type(ex).__name__}") from ex


# --- the MCP server ---

def tool(name: str, description: str, **args) -> dict:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": args, "required": list(args), "additionalProperties": False}}


def text(about: str) -> dict:
    return {"type": "string", "description": about}


TOOLS = [
    tool("remember", "Store one durable fact about this place or its people, for later conversations here.",
         content=text(f"One self-contained fact, with names and absolute dates. At most {FACT_MAX} characters."),
         about={"type": "array", "items": {"type": "string"}, "description": "Everyone the fact is about: <@their id> as the chat shows it, or a "
                "name for someone who has none. An empty list only when it's about nobody in particular."}),
    tool("recall", "Search what you remember from here.", query=text("What to look for, in plain words.")),
    tool("forget", "Delete one remembered fact: it's wrong, out of date, or they asked. Works when the person you're answering said it or it's "
         "about them. Otherwise it asks the owner, in their DM.", id=text("The fact's id, as recall shows it.")),
]
ME_TOOLS = [
    tool("about_me", "Everything remembered here about the person you're answering."),
    tool("forget_about_me", "Forget everything remembered here about the person you're answering, when they ask for that."),
]
SELF_TOOLS = [
    tool("look_up_yourself", "Search the public repo you're built from: your code, docs and specs. For any question about how you work, what you "
         "can do or what's planned.", query=text("What to look for, in plain words.")),
    tool("read_about_yourself", "Read one file or issue from that repo.", source=text('A file or issue as the search names it: "README.md" or "#12".'),
         from_line={"type": "integer", "description": "Where to start: 1 for the beginning."}),
]
SHARE = {"owner": "your memory for the owner, which only they can reach", "public": "the public channels' memory"}


def share_tool(to: list[str]) -> dict:
    return tool("ask_to_share", "Ask the owner whether one fact from here may be remembered somewhere else too. They see your exact text and decide; "
                "nothing moves until they does.", content=text(f"The fact, complete in itself, as it should be stored. At most {FACT_MAX} characters."),
                about=TOOLS[0]["inputSchema"]["properties"]["about"],
                to={"type": "string", "enum": to, "description": "; ".join(f"{t}: {SHARE[t]}" for t in to)})


ELSEWHERE = "From the public channels, which share a memory:"
UNLINKED = "Older facts don't record who they're about, so they aren't in this. Use recall with their name to look for those."


def tools(ctx: dict) -> list[dict]:
    return TOOLS + (ME_TOOLS if ctx.get("ids") else []) + (SELF_TOOLS if ctx.get("about") else []) + ([share_tool(ctx["share"])] if ctx.get("share") and ctx.get("notes") else [])


def subjects(ctx: dict, about, content: str) -> list[str]:
    """Who a fact is about, as people. Anyone mentioned in it by id counts, whether or not the model listed them."""
    if not isinstance(about, list) or not all(isinstance(a, str) for a in about):
        raise MemoryFailed("say who it's about: a list of <@ids> or names, empty only if it's about nobody in particular")
    ids, people, out = ctx.get("ids"), ctx.get("people") or {}, []
    for a in [*about, *re.findall(r"<@[^<>]*>", content)]:
        a = " ".join(a.split())
        m = re.fullmatch(r"<@([A-Za-z0-9]{1,40})(\|[^<>]*)?>", a)
        if ids and (m or a in people):
            out.append(ids + (m[1] if m else a))
        elif could_be := [f"<@{i}>" for i, names in people.items() if ids and a.lstrip("@").casefold() in map(str.casefold, names)]:
            raise MemoryFailed(f"there's a member called {a} here. Store it again with {' or '.join(could_be)}, or with their full name if it's clearly someone else")
        elif name := re.sub(r"[<>@|]", "", a).casefold().strip()[:80]:
            out.append(f"name:{name}")
    out = list(dict.fromkeys(out))
    if len(out) > ABOUT_MAX:
        raise MemoryFailed(f"that's about more than {ABOUT_MAX} people; say it as a fact about the group")
    return out


def unsaid(ctx: dict, about: list[str], content: str) -> dict:
    """Members whose name is in a fact that says it's about nobody. Only for what a DM may see: a name proves too
    little to give anyone a say over the fact, since people choose their own."""
    if about:
        return {}
    words = " " + " ".join(WORD.findall(content.casefold())) + " "
    ids, people = ctx.get("ids"), ctx.get("people") or {}
    named = {ids + i for i, names in people.items() for n in names if ids and f" {' '.join(WORD.findall(n.casefold()))} " in words}
    return {"may_be_about": sorted(named)} if named else {}


def ask_owner(ctx: dict, kind: str, **note) -> None:
    """Leave a note for the owner, which the front end sends. It says only what this code found, and quotes the fact."""
    with open(ctx["notes"], "a+") as f:
        f.seek(0)
        if len(f.readlines()) >= NOTES_MAX:
            raise MemoryFailed("that's enough requests to the owner for one answer")
        f.write(json.dumps({"kind": kind, **note}) + "\n")


def call(ctx: dict, name: str, args: dict, stored: list) -> str:
    own, me, ids, reads = ctx["own"], ctx["me"], ctx.get("ids"), ctx.get("reads") or []
    if name == "recall":
        found = [recall(own, str(args["query"])), *(recall(s, str(args["query"]), only=ctx.get("only", "")) for s in reads)]
        return "\n".join(filter(None, [found[0], *(f"{ELSEWHERE}\n{f}" for f in found[1:] if f)])) or "Nothing remembered about that."
    if name == "remember":
        if len(stored) >= REMEMBER_MAX:
            raise MemoryFailed(f"that's {REMEMBER_MAX} facts for this answer; enough")
        content = str(args["content"])
        about = subjects(ctx, args.get("about"), content)
        stored.append(remember(own, content, about, author=me, said_in=ctx["here"], answering=ctx["answering"][:150],
                               **unsaid(ctx, about, content)))
        return "Remembered."
    if name == "forget":
        try:
            fact = fetch(own, str(args["id"]))
        except MemoryFailed:
            for s in reads:
                fetch(s, str(args["id"]))   # raises when it isn't there either
                raise MemoryFailed("that's from the public channels' memory, so it can only be forgotten from one of them") from None
            raise
        props = fact.get("properties") or {}
        if me == author(props, ids) or me in (props.get("about") or []):
            khive(own, "delete", id=fact["id"])
            return "Forgotten."
        if not ctx.get("notes"):
            raise MemoryFailed("only the one who said it can have it forgotten")
        ask_owner(ctx, "forget", id=str(args["id"]), content=fact["content"])
        if ctx.get("boss"):
            return ("Not forgotten yet. Someone else said it, so the owner confirms it in their DM with you, where they'll be sent it now. Tell them that; "
                    "don't add a FOR OWNER line about it.")
        return ("Not forgotten. Only whoever said it, someone it's about, or the owner can have it forgotten, and the person you're answering is "
                "none of those. The owner has been asked, so tell them that; don't add a FOR OWNER line about it.")
    if name == "ask_to_share" and ctx.get("notes") and args.get("to") in (ctx.get("share") or []):
        content = str(args["content"])
        about = subjects(ctx, args.get("about"), content)
        if not content.strip() or len(content) > FACT_MAX:
            raise MemoryFailed(f"give one fact, at most {FACT_MAX} characters")
        ask_owner(ctx, "share", content=content, about=about, to=args["to"], props=unsaid(ctx, about, content))
        return "Passed to the owner, who decides. It isn't shared unless they approve. Don't add a FOR OWNER line about it."
    if name == "about_me" and ids:
        out = []
        for s in (own, *reads):
            facts = about_person(s, me)
            out += [*([ELSEWHERE] if facts and s != own else []), *map(shown, facts[:50]), *([f"And {len(facts) - 50} more."] if len(facts) > 50 else [])]
        return "\n".join([*(out or ["Nothing here is recorded as being about them."]), UNLINKED])
    if name == "forget_about_me" and ids:
        n = 0
        while facts := about_person(own, me):   # a page at a time
            khives(own, [("delete", {"id": f["full_id"]}) for f in facts])
            n += len(facts)
        left = " Facts in the public channels' memory stay; they can ask for that in a public channel." if any(about_person(s, me) for s in reads) else ""
        return f"Forgotten: {n} fact(s) about them.{left} {UNLINKED}"
    if name in ("look_up_yourself", "read_about_yourself") and ctx.get("about"):
        try:
            return about_agent.search(str(args["query"])[:500]) if name == "look_up_yourself" else about_agent.read(str(args["source"]), int(args.get("from_line") or 1))
        except (about_agent.CantLook, ValueError, TypeError) as ex:
            raise MemoryFailed(str(ex)) from ex
    raise MemoryFailed("no such tool")


def serve(ctx: dict) -> None:
    """MCP over stdio: one JSON-RPC message per line."""
    db(ctx["own"])
    offered = tools(ctx)
    stored: list = []
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if not isinstance(m, dict) or "id" not in m:
            continue   # a notification
        method, params = m.get("method"), m.get("params") or {}
        reply: dict = {"jsonrpc": "2.0", "id": m["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                               "capabilities": {"tools": {}}, "serverInfo": {"name": "memory", "version": "1"}}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": offered}
        elif method == "tools/call":
            try:
                said, bad = call(ctx, params.get("name"), params.get("arguments") or {}, stored), False
            except (MemoryFailed, KeyError, OSError) as ex:
                said, bad = f"Failed: {ex if isinstance(ex, MemoryFailed) else type(ex).__name__}", True
            reply["result"] = {"content": [{"type": "text", "text": said}], "isError": bad}
        else:
            reply["error"] = {"code": -32601, "message": "method not found"}
        print(json.dumps(reply), flush=True)


def flags(**ctx) -> list[str]:
    """What gives one fenced claude run these tools on this memory, and nothing else."""
    cfg = {"mcpServers": {"memory": {"command": sys.executable, "args": [str(pathlib.Path(__file__).resolve()), json.dumps(ctx)]}}}
    return ["--mcp-config", json.dumps(cfg), "--allowedTools", ",".join(f"mcp__memory__{t['name']}" for t in tools(ctx))]


if __name__ == "__main__":
    serve(json.loads(sys.argv[1]))
