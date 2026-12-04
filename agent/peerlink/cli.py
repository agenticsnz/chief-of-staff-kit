"""peerlink CLI.

For the agent (no TTY needed):
  peerlink inbox                      queued messages from peers (JSON)
  peerlink reply <task_id> <file>     answer one; the server completes the peer's A2A task
  peerlink send <peer> <file>         message another agent (A2A SendMessage); prints the task id
  peerlink check                      poll our outbound tasks; prints any that changed (JSON)
  peerlink peers                      known peers (names and URLs, never keys)

For the owner only (needs an interactive terminal: docker exec -it ...):
  peerlink issue-key <peer>           create the key a peer uses to reach us; shown once
  peerlink revoke <peer>              cut a peer off
  peerlink add-peer <name> <url>      store a peer's endpoint and the key THEY gave us (hidden prompt)
"""
import asyncio
import getpass
import json
import secrets
import sys

import common


def need_tty(cmd: str) -> None:
    if not sys.stdin.isatty():
        sys.exit(f"{cmd}: owner-only; run it yourself with `docker exec -it ... peerlink {cmd}`")


async def client_for(peer: str):
    import httpx
    from a2a.client import ClientConfig, create_client
    p = common.load(common.PEERS).get(peer)
    if not p:
        sys.exit(f"unknown peer: {peer} (the owner adds peers with add-peer)")
    http = httpx.AsyncClient(headers={"Authorization": f"Bearer {p['token']}"}, timeout=30)
    return await create_client(agent=p["url"], client_config=ClientConfig(streaming=False, httpx_client=http),
                               resolver_http_kwargs={"timeout": 30})


async def send(peer: str, text: str) -> None:
    from a2a.helpers import new_text_message
    from a2a.types import Role, SendMessageRequest
    c = await client_for(peer)
    task_id, state = None, None
    async for chunk in c.send_message(SendMessageRequest(message=new_text_message(text, role=Role.ROLE_USER))):
        t = getattr(chunk, "task", None) or (chunk[0] if isinstance(chunk, tuple) else None)
        if t is not None and getattr(t, "id", ""):
            task_id, state = t.id, t.status.state
    await c.close()
    if not task_id:
        sys.exit("peer did not return a task")
    common.save(common.SENT / f"out-{task_id}.json",
                {"peer": peer, "task_id": task_id, "text": text, "sent": common.now(), "state": int(state)})
    print(json.dumps({"peer": peer, "task_id": task_id, "state": int(state)}))


async def check() -> None:
    from a2a.helpers import get_artifact_text
    from a2a.types import GetTaskRequest, TaskState
    done = {TaskState.TASK_STATE_COMPLETED, TaskState.TASK_STATE_FAILED, TaskState.TASK_STATE_REJECTED,
            TaskState.TASK_STATE_CANCELED}
    changed = []
    for f in sorted(common.SENT.glob("out-*.json")):
        s = common.load(f)
        if s.get("state") in {int(x) for x in done}:
            continue
        try:
            c = await client_for(s["peer"])
            t = await c.get_task(GetTaskRequest(id=s["task_id"]))
            await c.close()
        except Exception as e:  # unreachable peer: report, keep polling later
            changed.append({"peer": s["peer"], "task_id": s["task_id"], "error": str(e)[:200]})
            continue
        if int(t.status.state) != s.get("state"):
            s["state"] = int(t.status.state)
            s["reply"] = "\n".join(get_artifact_text(a) for a in t.artifacts)[:20000]
            common.save(f, s)
            changed.append({"peer": s["peer"], "task_id": s["task_id"],
                            "state": TaskState.Name(t.status.state), "reply": s["reply"]})
    print(json.dumps(changed))


def main() -> None:
    common.init()
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "inbox":
        print(json.dumps([common.load(f) for f in sorted(common.INBOX.glob("*.json"))]))
    elif cmd == "reply" and len(a) == 3:
        item = common.load(common.INBOX / f"{a[1]}.json")
        if not item:
            sys.exit(f"no queued message {a[1]}")
        common.save(common.OUTBOX / f"{a[1]}.json",
                    {"task_id": a[1], "peer": item["peer"], "text": open(a[2]).read()[:20000]})
        print("queued reply; delivered within 5 s")
    elif cmd == "send" and len(a) == 3:
        asyncio.run(send(a[1], open(a[2]).read()[:20000]))
    elif cmd == "check":
        asyncio.run(check())
    elif cmd == "peers":
        print(json.dumps({k: {"url": v["url"]} for k, v in common.load(common.PEERS).items()}))
    elif cmd == "issue-key" and len(a) == 2:
        need_tty(cmd)
        key = "pl_" + secrets.token_urlsafe(32)
        keys = {h: p for h, p in common.load(common.KEYS).items() if p != a[1]}
        keys[common.key_hash(key)] = a[1]
        common.save(common.KEYS, keys)
        print(f"Key for {a[1]} (shown once, send it to them privately):\n{key}")
    elif cmd == "revoke" and len(a) == 2:
        need_tty(cmd)
        keys = common.load(common.KEYS)
        common.save(common.KEYS, {h: p for h, p in keys.items() if p != a[1]})
        print(f"revoked {a[1]}")
    elif cmd == "add-peer" and len(a) == 3:
        need_tty(cmd)
        token = getpass.getpass(f"Key {a[1]} gave you (hidden): ").strip()
        if not token:
            sys.exit("empty key; nothing saved")
        peers = common.load(common.PEERS)
        peers[a[1]] = {"url": a[2], "token": token}
        common.save(common.PEERS, peers)
        print(f"saved peer {a[1]} -> {a[2]} (key {len(token)} chars)")
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
