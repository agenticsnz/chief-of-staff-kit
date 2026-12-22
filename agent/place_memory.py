"""The memory of one place: a khive database of its own, reached only through remember, recall and forget.

Stores are ~/.khive/places/<store>/khive.db, on the same volume as the agent's own khive.db (so they survive redeploys)
but separate files: nothing here can read or write what the agent remembers for the owner, or another place's store. places.py
decides which stores a place may use.

Why not give these sessions khive's own MCP server, as the agent has? Anyone in the place can steer that model, and
khive's `request` tool can write its results to any file path (save_to), take a namespace override, and get or
delete any record by id. This is the thin adapter over khive that leaves those out: the stores are fixed on the
command line by the front end, never chosen by the model.

Run as `place_memory.py <context>`: a stdio MCP server, started by claude for one answer. The context is JSON:
own (the store), and answering (who is being answered). Front ends also import it, to look things up before deciding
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

ROOT = pathlib.Path(os.environ.get("AGENT_PLACES") or pathlib.Path.home() / ".khive/places")
NS = "place"            # one namespace in every store: the file is the boundary
FACT_MAX = 500          # characters in one fact
REMEMBER_MAX = 5        # facts stored per answer, so one message can't flood the store
PAGE = 500              # khive's most per list call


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
    """One khive verb on one database. Arguments go as JSON, so people's text can't become khive operations."""
    out = kkernel(path.parent, "exec", "--db", str(path), "--namespace", ns, "--actor", ns, "--presentation", presentation,
                  "--log", "error", json.dumps([{"tool": verb, "args": args}]))
    try:
        r = json.loads(out.strip().splitlines()[-1])["results"][0]
    except (ValueError, LookupError, TypeError) as ex:
        raise MemoryFailed(type(ex).__name__) from ex
    if not r.get("ok"):
        raise MemoryFailed(str(r.get("error"))[:200])
    return r.get("result")


def khive(store: str, verb: str, **args):
    path = db(store)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as ex:
        raise MemoryFailed(type(ex).__name__) from ex
    return run(path, NS, verb, args)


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


def source(props: dict) -> str:
    """Where a fact came from. from_owner is only ever in an orders store, which the model can't add to."""
    return "FROM THE OWNER, via a DM" if props.get("from_owner") is True else f"noted while answering {props.get('answering', 'someone')}"


def recall(store: str, query: str, limit: int = 6) -> str:
    """Matching facts, best first, one per line; empty when there are none. The text is quoted so it can't pass for
    the source that follows it."""
    if not db(store).exists():
        return ""
    hits = khive(store, "memory.recall", query=query[:1000], limit=limit,
                 fields=["full_id", "content", "created_at", "properties"])
    if isinstance(hits, dict):   # khive wraps the list when it is cut short or degraded
        hits = hits.get("results") or []
    return "\n".join(f"- {json.dumps(h['content'], ensure_ascii=False)} [{str(h.get('created_at'))[:10]}, {source(h.get('properties') or {})}, "
                     f"id {h['full_id']}]" for h in hits)


def orders(store: str) -> str:
    """Everything the owner told the agent to do in a place, oldest first: it always applies, not only when it matches. The
    store holds nothing else, so nothing said in the place can push an instruction out."""
    if not db(store).exists():
        return ""
    return "\n".join(f"- {r['content']} [{str(r.get('created_at'))[:10]}, id {r['full_id']}]"
                     for r in sorted(listed(db(store), NS), key=lambda r: str(r.get("created_at"))))


def remember(store: str, content: str, **props) -> str:
    content = " ".join(content.split())
    if not content:
        raise MemoryFailed("nothing to remember")
    if len(content) > FACT_MAX:
        raise MemoryFailed(f"too long: one fact, at most {FACT_MAX} characters")
    return khive(store, "memory.remember", content=content, properties=props)["id"]


def forget(store: str, fact_id: str) -> None:
    """Soft-delete one fact of this store's."""
    if not re.fullmatch(r"[0-9a-f]{8}((-[0-9a-f]{4}){3}-[0-9a-f]{12})?", fact_id):
        raise MemoryFailed("give the id, as recall shows it")
    if not db(store).exists():
        raise MemoryFailed("no such fact here")
    found = khive(store, "get", id=fact_id)
    if found.get("namespace") != NS or found.get("kind") != "memory":
        raise MemoryFailed("no such fact here")
    khive(store, "delete", id=found["id"])


# --- moving facts in from another khive database ---

def same(rows: list[dict]) -> dict:
    return {r["full_id"]: (r["content"], r["created_at"], r.get("properties") or {}) for r in rows}


def fill(store: str, rows: list[dict]) -> None:
    """Make a new store holding these facts, with their ids, dates and properties. khive's own import checks each
    row; it's then read back and compared before the store appears under its name, so there's never half of one."""
    final = db(store).parent
    if final.exists():   # an earlier move got this far; it was complete, or the folder wouldn't be here
        if not same(rows).items() <= same(listed(final / "khive.db", NS, "verbose")).items():
            raise MemoryFailed(f"{store} already exists with other facts")
        return
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".move-") as t:
        new = pathlib.Path(t) / store
        new.mkdir(mode=0o700)
        path, src = new / "khive.db", pathlib.Path(t) / "facts.jsonl"
        src.write_text("".join(json.dumps({**r, "namespace": NS}) + "\n" for r in rows))
        kkernel(new, "db", "migrate", "--db", str(path), timeout=300)
        kkernel(new, "db", "import-notes", "--db", str(path), "--verify", str(src), timeout=300)
        kkernel(new, "reindex", "--db", str(path), "--namespace", NS, "--no-knowledge", timeout=600)   # or recall finds nothing
        if same(listed(path, NS, "verbose")) != same(rows):
            raise MemoryFailed(f"the copy for {store} doesn't match")
        shutil.move(new, final)


def move_in(old: pathlib.Path, ns: str, split) -> dict:
    """Copy the facts of one namespace of a shared database into stores of their own, once. split(properties) names the
    store each goes to. The shared database is only read. Returns the ids moved, by store. Raises MemoryFailed, having
    changed nothing that anything else can see, if any part goes wrong."""
    done = ROOT / ".moved" / f"{ns}.json"
    if not done.exists() and not old.exists():
        return {}
    try:
        done.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(done.parent / "lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if done.exists():
                return json.loads(done.read_text())["stores"]
            to: dict[str, list] = {}
            for r in listed(old, ns, "verbose"):
                to.setdefault(split(r.get("properties") or {}), []).append(r)
            for store, rows in to.items():
                fill(store, rows)
            moved = {store: [r["full_id"] for r in rows] for store, rows in to.items()}
            part = done.with_suffix(".part")
            part.write_text(json.dumps({"at": time.strftime("%FT%TZ", time.gmtime()), "from": str(old), "stores": moved}))
            part.replace(done)
            return moved
    except (OSError, ValueError) as ex:
        raise MemoryFailed(f"move: {type(ex).__name__}") from ex


# --- the MCP server ---

def tool(name: str, description: str, arg: str, about: str) -> dict:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": {arg: {"type": "string", "description": about}},
                            "required": [arg], "additionalProperties": False}}


TOOLS = [
    tool("remember", "Store one durable fact about this place or its people, for later conversations here.",
         "content", f"One self-contained fact, with names and absolute dates. At most {FACT_MAX} characters."),
    tool("recall", "Search what you remember from here.", "query", "What to look for, in plain words."),
    tool("forget", "Delete one remembered fact: it's wrong, out of date, or someone asked you to forget it.",
         "id", "The fact's id, as recall shows it."),
]


def call(ctx: dict, name: str, args: dict, stored: list) -> str:
    if name == "recall":
        return recall(ctx["own"], str(args["query"])) or "Nothing remembered about that."
    if name == "remember":
        if len(stored) >= REMEMBER_MAX:
            raise MemoryFailed(f"that's {REMEMBER_MAX} facts for this answer; enough")
        stored.append(remember(ctx["own"], str(args["content"]), answering=ctx["answering"][:150]))
        return "Remembered."
    if name == "forget":
        forget(ctx["own"], str(args["id"]))
        return "Forgotten."
    raise MemoryFailed("no such tool")


def serve(ctx: dict) -> None:
    """MCP over stdio: one JSON-RPC message per line."""
    db(ctx["own"])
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
            reply["result"] = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                text, bad = call(ctx, params.get("name"), params.get("arguments") or {}, stored), False
            except (MemoryFailed, KeyError) as ex:
                text, bad = f"Failed: {ex}", True
            reply["result"] = {"content": [{"type": "text", "text": text}], "isError": bad}
        else:
            reply["error"] = {"code": -32601, "message": "method not found"}
        print(json.dumps(reply), flush=True)


def server(**ctx) -> str:
    """The --mcp-config that gives one claude run this memory and nothing else."""
    return json.dumps({"mcpServers": {"memory": {"command": sys.executable, "args": [str(pathlib.Path(__file__).resolve()), json.dumps(ctx)]}}})


if __name__ == "__main__":
    serve(json.loads(sys.argv[1]))
