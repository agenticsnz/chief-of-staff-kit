"""The channel agent's memory: khive, in its own database, reached only through remember, recall and forget.

The database is ~/.khive/slack/khive.db, on the same volume as the agent's own khive.db (so it survives redeploys)
but a separate file: nothing here can read or write what the agent remembers for its owner. Each Slack channel has its
own khive namespace, so what's said in a private channel never comes up in another one.

Why not give the channel khive's own MCP server, as the main agent has? Anyone in the channel can steer that model, and
khive's `request` tool can write its results to any file path (save_to), take a namespace override, and get or
delete any record by id. This is the thin adapter over khive that leaves those out: the channel is fixed on the
command line by bot.py, never chosen by the model.

Run as `channel_memory.py <channel id> <who is being answered>`: a stdio MCP server, started by claude for one answer.
bot.py also imports recall() to look things up before deciding whether to speak, and channels.py gives the full agent the same
memory from the owner's DM. Nothing goes the other way.
"""
import json
import os
import pathlib
import re
import subprocess
import sys

DB = pathlib.Path(os.environ.get("AGENT_SLACK_MEMORY", "/home/node/.khive/slack/khive.db"))
FACT_MAX = 500          # characters in one fact
REMEMBER_MAX = 5        # facts stored per answer, so one message can't flood the store


class MemoryFailed(Exception):
    pass


def namespace(channel: str) -> str:
    if not re.fullmatch(r"[A-Z0-9]{2,20}", channel):
        raise MemoryFailed("bad channel id")
    return f"slack-{channel.lower()}"


def khive(channel: str, verb: str, **args):
    """Run one khive verb in this channel's namespace and return its result. Arguments go as JSON, so text from
    Slack can't become khive operations. kkernel gets a bare environment: no tokens, no receipt key, no daemon."""
    ns = namespace(channel)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "KHIVE_NO_DAEMON": "1",
           "KHIVE_PACKS": "kg,memory", "KHIVE_RECEIPT_KEY_FILE": "/dev/null"}
    cmd = ["kkernel", "exec", "--db", str(DB), "--namespace", ns, "--actor", ns, "--presentation", "agent",
           "--log", "error", json.dumps([{"tool": verb, "args": args}])]
    try:
        DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        p = subprocess.run(cmd, cwd=DB.parent, env=env, capture_output=True, text=True, timeout=30)
        out = json.loads(p.stdout.strip().splitlines()[-1])["results"][0]
    except (OSError, subprocess.TimeoutExpired, ValueError, LookupError, TypeError) as ex:
        raise MemoryFailed(type(ex).__name__) from ex
    if not out.get("ok"):
        raise MemoryFailed(str(out.get("error"))[:200])
    return out.get("result")


def source(props: dict) -> str:
    """Where a fact came from. from_owner is set only by slack-channels, which the channel agent can't run."""
    return "FROM THE OWNER, via a DM" if props.get("from_owner") is True else f"noted while answering {props.get('answering', 'someone')}"


def recall(channel: str, query: str, limit: int = 6) -> str:
    """Matching facts, best first, one per line; empty when there are none. The text is quoted so it can't pass for
    the source that follows it."""
    hits = khive(channel, "memory.recall", query=query[:1000], limit=limit,
                 fields=["full_id", "content", "created_at", "properties"])
    if isinstance(hits, dict):   # khive wraps the list when it is cut short or degraded
        hits = hits.get("results") or []
    return "\n".join(f"- {json.dumps(h['content'], ensure_ascii=False)} [{str(h.get('created_at'))[:10]}, {source(h.get('properties') or {})}, "
                     f"id {h['full_id']}]" for h in hits)


def from_owner(channel: str) -> str:
    """Everything the owner told the agent to do in this channel, oldest first: it always applies, not only when it matches."""
    found = khive(channel, "list", kind="memory", limit=200)
    rows = [r for r in found.get("items", []) if (r.get("properties") or {}).get("from_owner") is True]
    return "\n".join(f"- {r['content']} [{str(r.get('created_at'))[:10]}, id {r['full_id']}]"
                     for r in sorted(rows, key=lambda r: str(r.get("created_at"))))


def remember(channel: str, content: str, answering: str, from_owner: bool = False) -> str:
    content = " ".join(content.split())
    if not content:
        raise MemoryFailed("nothing to remember")
    if len(content) > FACT_MAX:
        raise MemoryFailed(f"too long: one fact, at most {FACT_MAX} characters")
    props = {"from_owner": True} if from_owner else {"answering": answering[:150]}
    return khive(channel, "memory.remember", content=content, properties=props)["id"]


def forget(channel: str, fact_id: str) -> None:
    """Soft-delete one fact, only if it's this channel's: khive looks ids up across namespaces."""
    if not re.fullmatch(r"[0-9a-f]{8}((-[0-9a-f]{4}){3}-[0-9a-f]{12})?", fact_id):
        raise MemoryFailed("give the id, as recall shows it")
    found = khive(channel, "get", id=fact_id)
    if found.get("namespace") != namespace(channel) or found.get("kind") != "memory":
        raise MemoryFailed("no such fact here")
    khive(channel, "delete", id=found["id"])


def tool(name: str, description: str, arg: str, about: str) -> dict:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": {arg: {"type": "string", "description": about}},
                            "required": [arg], "additionalProperties": False}}


TOOLS = [
    tool("remember", "Store one durable fact about this Slack channel or its people, for later conversations here.",
         "content", f"One self-contained fact, with names and absolute dates. At most {FACT_MAX} characters."),
    tool("recall", "Search what you remember from this Slack channel.", "query", "What to look for, in plain words."),
    tool("forget", "Delete one remembered fact: it's wrong, out of date, or someone asked you to forget it.",
         "id", "The fact's id, as recall shows it."),
]


def call(channel: str, answering: str, name: str, args: dict, stored: list) -> str:
    if name == "recall":
        return recall(channel, str(args["query"])) or "Nothing remembered about that."
    if name == "remember":
        if len(stored) >= REMEMBER_MAX:
            raise MemoryFailed(f"that's {REMEMBER_MAX} facts for this answer; enough")
        stored.append(remember(channel, str(args["content"]), answering))
        return "Remembered."
    if name == "forget":
        forget(channel, str(args["id"]))
        return "Forgotten."
    raise MemoryFailed("no such tool")


def serve(channel: str, answering: str) -> None:
    """MCP over stdio: one JSON-RPC message per line."""
    namespace(channel)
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
                text, bad = call(channel, answering, params.get("name"), params.get("arguments") or {}, stored), False
            except (MemoryFailed, KeyError) as ex:
                text, bad = f"Failed: {ex}", True
            reply["result"] = {"content": [{"type": "text", "text": text}], "isError": bad}
        else:
            reply["error"] = {"code": -32601, "message": "method not found"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    serve(sys.argv[1], sys.argv[2])
