"""Shared state for peerlink: the agent's A2A front door. Plain files, in two places.

EXCHANGE (STATE): AGENT_STATE/peerlink, shared by the brain and the peerlink container.
  inbox/      peer messages waiting for an answer (server writes, respond.py answers)
  outbox/     the brain's replies (brain writes, server delivers and removes)
  requests/   the brain's outbound messages (brain writes, server sends and removes)
  results/    outbound task updates: sent, then the peer's answer (server writes, respond.py consumes)
  peer-names.json   names of the peers we can message, nothing else (server writes)
  wake        touched by the server to wake the brain's loop

PRIVATE: PEERLINK_PRIVATE, a volume only the peerlink container mounts.
  keys.json   sha256(key) -> {peer, created_at, last_used, expires_at}; raw keys are never stored
  peers.json  outbound peers: name -> {url, token}
  tasks.db    the A2A task store
  sent/       outbound task state and delivered replies

Everything the brain can write is untrusted to the server: exchange files are read without following
symlinks, names are checked, and writes go through a fresh temp file and an atomic rename.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
import time

STATE = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "peerlink"
# Unset only under a pre-split compose file: then private state still sits in the exchange (legacy layout).
PRIVATE = pathlib.Path(os.environ.get("PEERLINK_PRIVATE") or STATE)
ROLE = os.environ.get("PEERLINK_ROLE", "")   # "server" only in the peerlink container
ADMIN = os.environ.get("PEERLINK_ADMIN", "docker compose -f deploy/compose.yaml exec peerlink peerlink")

INBOX, OUTBOX = STATE / "inbox", STATE / "outbox"
REQUESTS, RESULTS = STATE / "requests", STATE / "results"
NAMES = STATE / "peer-names.json"
WAKE = STATE / "wake"          # the brain's loop watches this
KEYS, PEERS, DB, SENT = PRIVATE / "keys.json", PRIVATE / "peers.json", PRIVATE / "tasks.db", PRIVATE / "sent"
LOCK = PRIVATE / ".keys.lock"
EXCHANGE_DIRS = (INBOX, OUTBOX, REQUESTS, RESULTS)

WAKE_EVERY = 60               # seconds: at most one wake per minute, however many messages arrive
TOUCH_EVERY = 60              # seconds: last_used is written at most once a minute per key
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_wake = {"last": 0.0, "pending": False}
_touched: dict[str, float] = {}


def init(server: bool = False) -> None:
    """Make the exchange directories (both sides) and, on the server, the private ones."""
    for d in EXCHANGE_DIRS:
        if d.is_symlink():      # the brain can write here; never follow its links
            d.unlink()
        d.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(STATE, 0o700)
    if server:
        SENT.mkdir(parents=True, exist_ok=True)
        os.chmod(PRIVATE, 0o700)


def valid_name(s: str) -> bool:
    return isinstance(s, str) and bool(NAME_RE.match(s))


def load(p: pathlib.Path) -> dict:
    """Read a JSON object. Never follows a symlink; anything odd reads as empty."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(p: pathlib.Path, data) -> None:
    """Atomic write: a fresh temp file (O_EXCL, so a planted link is never followed), then a rename."""
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def locked():
    """Serialise read-modify-write of keys.json between the server and the admin CLI."""
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def take_results() -> list:
    """Consume results/: rename first (atomic), so an update the server writes meanwhile is kept for next time."""
    out = []
    for f in sorted(RESULTS.glob("*.json")):
        taken = f.with_name(f".taken-{os.getpid()}-{f.name}")
        try:
            f.rename(taken)
        except OSError:
            continue
        r = load(taken)
        taken.unlink(missing_ok=True)
        if r:
            out.append(r)
    return out


# What was said to and by each peer, one JSON line each. The brain's side only: the peerlink container can't see it.
HISTORY = STATE.parent / "peer-history"
HISTORY_MAX = 200             # lines kept per peer


def history(peer: str) -> list:
    if not valid_name(peer):
        return []
    try:
        lines = (HISTORY / f"{peer}.jsonl").read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        with contextlib.suppress(ValueError):
            out.append(json.loads(line))
    return out


def remember_text(peer: str, kind: str, text: str, ref: str, once: bool = False) -> None:
    """Add a line to a peer's history. With once, only if that kind and ref aren't there yet."""
    if not valid_name(peer):
        return
    rows = history(peer)
    if once and any(r.get("kind") == kind and r.get("ref") == ref for r in rows):
        return
    HISTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    rows = (rows + [{"at": now(), "kind": kind, "ref": ref, "text": text}])[-HISTORY_MAX:]
    fd, tmp = tempfile.mkstemp(dir=HISTORY, prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    os.replace(tmp, HISTORY / f"{peer}.jsonl")


def sent_text(peer: str, ref: str) -> str | None:
    """The message the agent sent as this request, if it's still in the history."""
    return next((r["text"] for r in reversed(history(peer)) if r.get("kind") == "sent" and r.get("ref") == ref), None)


def talked_to() -> list[str]:
    return [f.stem for f in HISTORY.glob("*.jsonl") if valid_name(f.stem)]


def stores(peer: str):
    """The memory for a peer (brain's side only). The name is the one its key was issued to, so give a key for a
    different agent a new name: whoever holds the name has its memory."""
    sys.path.append(str(pathlib.Path(__file__).resolve().parent.parent))
    import places
    return places.access(places.Place("a2a", "peerlink", peer, "peer"))


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def entry(v) -> dict:
    """A keys.json value. Old tables map hash -> peer name; read those as entries with no dates."""
    if isinstance(v, str):
        return {"peer": v, "created_at": None, "last_used": None, "expires_at": None}
    return v if isinstance(v, dict) else {}


def keys() -> dict:
    return {h: entry(v) for h, v in load(KEYS).items()}


def peer_for_key(key: str, clock=time.monotonic) -> str | None:
    """Inbound auth: look the key up by hash; refuse expired keys; note when it was last used."""
    if not key:
        return None
    h = key_hash(key)
    e = entry(load(KEYS).get(h))
    if not e.get("peer"):
        return None
    if e.get("expires_at") and e["expires_at"] <= now():
        return None
    touch(h, clock)
    return e["peer"]


def touch(h: str, clock=time.monotonic) -> None:
    t = clock()
    if h in _touched and t - _touched[h] < TOUCH_EVERY:
        return
    _touched[h] = t
    try:
        with locked():
            table = load(KEYS)
            if h in table:       # revoked in the meantime: leave it gone
                e = entry(table[h])
                e["last_used"] = now()
                table[h] = e
                save(KEYS, table)
    except OSError:
        pass                     # bookkeeping only; auth already succeeded


def wake(clock=time.monotonic) -> None:
    """Ask the brain to wake. Debounced: inside the window the wake is held, and flush_wake() sends it later."""
    _wake["pending"] = True
    flush_wake(clock)


def flush_wake(clock=time.monotonic) -> None:
    if _wake["pending"] and (not _wake["last"] or clock() - _wake["last"] >= WAKE_EVERY):
        with contextlib.suppress(OSError):
            os.close(os.open(WAKE, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))
        _wake["last"], _wake["pending"] = clock(), False


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
