"""peerlink CLI.

For the agent (no TTY needed; works on the shared exchange only):
  peerlink inbox                      queued messages from peers (JSON)
  peerlink reply <task_id> <file>     answer one; the server completes the peer's A2A task
  peerlink send <peer> <file>         message another agent; the server sends it within 5 s (prints a request id)
  peerlink check                      outbound updates since the last check: task ids, answers, errors (JSON)
  peerlink peers                      names of the peers you can message (never URLs or keys)

For the owner only, inside the peerlink container with a terminal
(docker compose -f deploy/compose.yaml exec peerlink peerlink <command>):
  peerlink issue-key <peer> [--days N]   create the key a peer uses to reach us; shown once, only its hash is kept
  peerlink revoke <peer>                 cut a peer off
  peerlink add-peer <name> <url>         store a peer's endpoint and the key THEY gave us (hidden prompt)
  peerlink peers                         also shows peer URLs and key dates (created, last used, expires)
"""
import getpass
import json
import os
import secrets
import sys
import time
import uuid

import common

ADMIN = {"issue-key", "revoke", "add-peer"}


def admin_only(cmd: str, args: list) -> None:
    if common.ROLE != "server":
        sys.exit(f"{cmd}: not available here. Peer keys and tokens live only in the peerlink container.\n"
                 f"The owner runs it there: {common.ADMIN} {cmd} {' '.join(args) or '...'}")
    if not sys.stdin.isatty():
        sys.exit(f"{cmd}: owner-only; needs an interactive terminal ({common.ADMIN} {cmd} ...)")


def take_results() -> list:
    """Consume results/: rename first (atomic), so an update the server writes meanwhile is kept for next time."""
    out = []
    for f in sorted(common.RESULTS.glob("*.json")):
        taken = f.with_name(f".taken-{os.getpid()}-{f.name}")
        try:
            f.rename(taken)
        except OSError:
            continue
        r = common.load(taken)
        taken.unlink(missing_ok=True)
        if r:
            out.append(r)
    return out


def peer_names() -> list:
    return [n for n in common.load(common.NAMES).get("peers", []) if isinstance(n, str)]


def main() -> None:
    server = common.ROLE == "server"
    common.init(server=server)
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd in ADMIN:
        admin_only(cmd, a[1:])
    if cmd == "inbox":
        print(json.dumps([common.load(f) for f in sorted(common.INBOX.glob("*.json"))]))
    elif cmd == "reply" and len(a) == 3:
        if not common.valid_name(a[1]):
            sys.exit(f"bad task id: {a[1]}")
        item = common.load(common.INBOX / f"{a[1]}.json")
        if not item:
            sys.exit(f"no queued message {a[1]}")
        common.save(common.OUTBOX / f"{a[1]}.json",
                    {"task_id": a[1], "peer": item["peer"], "text": open(a[2]).read()[:20000]})
        print("queued reply; delivered within 5 s")
    elif cmd == "send" and len(a) == 3:
        names = peer_names()
        if a[1] not in names:
            sys.exit(f"unknown peer: {a[1]} (known: {', '.join(names) or 'none'}; the owner adds peers)")
        req = uuid.uuid4().hex
        common.save(common.REQUESTS / f"{req}.json",
                    {"peer": a[1], "text": open(a[2]).read()[:20000], "requested": common.now()})
        print(json.dumps({"request_id": req, "peer": a[1], "status": "queued",
                          "note": "the server sends it within 5 s; `peerlink check` shows the task id, then the answer"}))
    elif cmd == "check":
        print(json.dumps(take_results()))
    elif cmd == "peers" and not server:
        print(json.dumps(peer_names()))
    elif cmd == "peers":
        print(json.dumps({
            "outbound": {k: {"url": v.get("url")} for k, v in common.load(common.PEERS).items()},
            "inbound": sorted(({k: e.get(k) for k in ("peer", "created_at", "last_used", "expires_at")}
                               for e in common.keys().values()), key=lambda e: e["peer"] or "")}, indent=2))
    elif cmd == "issue-key" and len(a) in (2, 4) and (len(a) == 2 or a[2] == "--days"):
        if not common.valid_name(a[1]):
            sys.exit("peer names: letters, digits, - and _ only")
        expires = None
        if len(a) == 4:
            if not a[3].isdigit() or int(a[3]) < 1:
                sys.exit("--days needs a whole number of days")
            expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + int(a[3]) * 86400))
        key = "pl_" + secrets.token_urlsafe(32)
        with common.locked():
            table = {h: v for h, v in common.load(common.KEYS).items() if common.entry(v).get("peer") != a[1]}
            table[common.key_hash(key)] = {"peer": a[1], "created_at": common.now(), "last_used": None,
                                           "expires_at": expires}
            common.save(common.KEYS, table)
        print(f"Key for {a[1]} (shown once, send it to them privately; expires {expires or 'never'}):\n{key}")
    elif cmd == "revoke" and len(a) == 2:
        with common.locked():
            table = common.load(common.KEYS)
            kept = {h: v for h, v in table.items() if common.entry(v).get("peer") != a[1]}
            common.save(common.KEYS, kept)
        print(f"revoked {a[1]} ({len(table) - len(kept)} key(s) removed)")
    elif cmd == "add-peer" and len(a) == 3:
        if not common.valid_name(a[1]):
            sys.exit("peer names: letters, digits, - and _ only")
        token = getpass.getpass(f"Key {a[1]} gave you (hidden): ").strip()
        if not token:
            sys.exit("empty key; nothing saved")
        peers = common.load(common.PEERS)
        peers[a[1]] = {"url": a[2], "token": token}
        common.save(common.PEERS, peers)
        print(f"saved peer {a[1]} -> {a[2]} (key {len(token)} chars); the agent sees the name within 5 s")
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
