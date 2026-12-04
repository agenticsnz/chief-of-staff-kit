"""Shared state for peerlink: the agent's A2A front door. Plain files on the shared state volume."""
import hashlib
import json
import os
import pathlib
import time

STATE = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "peerlink"
INBOX, OUTBOX, SENT = STATE / "inbox", STATE / "outbox", STATE / "sent"
KEYS, PEERS, DB = STATE / "keys.json", STATE / "peers.json", STATE / "tasks.db"
WAKE = STATE.parent / "wake"


def init() -> None:
    for d in (INBOX, OUTBOX, SENT):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE, 0o700)


def load(p: pathlib.Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(p: pathlib.Path, data: dict) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def peer_for_key(key: str) -> str | None:
    """Inbound auth: keys.json maps sha256(key) -> peer name. Only hashes are stored."""
    return load(KEYS).get(key_hash(key)) if key else None


def wake() -> None:
    WAKE.touch()


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
