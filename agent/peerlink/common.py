"""Shared state for peerlink: the agent's A2A front door. Plain files on the shared state volume."""
import hashlib
import json
import os
import pathlib
import time

STATE = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "peerlink"
INBOX, OUTBOX, SENT = STATE / "inbox", STATE / "outbox", STATE / "sent"
KEYS, PEERS, DB = STATE / "keys.json", STATE / "peers.json", STATE / "tasks.db"
WAKE = STATE / "wake"          # the brain's loop watches this; inside peerlink/ so peerlink needs nothing else
WAKE_EVERY = 60               # seconds: at most one wake per minute, however many messages arrive
_wake = {"last": 0.0, "pending": False}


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


def wake(clock=time.monotonic) -> None:
    """Ask the brain to wake. Debounced: inside the window the wake is held, and flush_wake() sends it later."""
    _wake["pending"] = True
    flush_wake(clock)


def flush_wake(clock=time.monotonic) -> None:
    if _wake["pending"] and (not _wake["last"] or clock() - _wake["last"] >= WAKE_EVERY):
        WAKE.touch()
        _wake["last"], _wake["pending"] = clock(), False


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
