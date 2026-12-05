"""Outbound messages, server side. The brain queues requests/<id>.json; the server sends them with peer
tokens only it holds, polls the peers' tasks, and writes what happened to results/<id>.json.

No a2a imports here: the server passes in `send_one(peer_cfg, text) -> (task_id, state)` and
`get_one(peer_cfg, task_id) -> (state, reply)`, with states as A2A names (TASK_STATE_...), so this is
easy to test.
"""
import contextlib
import logging
import time

import common

log = logging.getLogger("peerlink")
TERMINAL = {"TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED"}
LEGACY = {2: "TASK_STATE_WORKING", 3: "TASK_STATE_COMPLETED", 4: "TASK_STATE_FAILED", 5: "TASK_STATE_CANCELED",
          6: "TASK_STATE_INPUT_REQUIRED", 7: "TASK_STATE_REJECTED", 8: "TASK_STATE_AUTH_REQUIRED"}
POLL_EVERY = 60           # seconds between GetTask polls of one outbound task
GIVE_UP = 7 * 86400       # stop polling a peer's task after a week
MAX_TEXT = 20000


def state_name(s) -> str:
    return LEGACY.get(s, str(s)) if isinstance(s, int) else str(s or "")


def result(req_id: str, **fields) -> None:
    """One file per request; a later update replaces it, and `peerlink check` consumes it."""
    common.save(common.RESULTS / f"{req_id}.json", {"request_id": req_id, **fields, "at": common.now()})
    if fields.get("error") or fields.get("state") in TERMINAL:
        common.wake()


def publish_names() -> None:
    """Tell the brain which peers it may message: names only, never URLs or tokens."""
    names = sorted(n for n in common.load(common.PEERS) if common.valid_name(n))
    if common.load(common.NAMES).get("peers") != names:
        common.save(common.NAMES, {"peers": names})


async def process_requests(send_one) -> None:
    peers = common.load(common.PEERS)
    for f in sorted(common.REQUESTS.glob("*.json")):
        req_id = f.stem
        r = common.load(f)
        with contextlib.suppress(OSError):
            f.unlink()
        if not common.valid_name(req_id):
            continue
        peer, text = r.get("peer"), r.get("text")
        if not isinstance(text, str) or not text.strip():
            result(req_id, peer=peer, error="empty message; nothing sent")
            continue
        cfg = peers.get(peer) if isinstance(peer, str) else None
        if not cfg:
            result(req_id, peer=peer, error="unknown peer; the owner adds peers")
            continue
        try:
            task_id, state = await send_one(cfg, text[:MAX_TEXT])
        except Exception as e:  # unreachable or refused: tell the brain, don't retry on our own
            result(req_id, peer=peer, error=f"send failed: {type(e).__name__}: {str(e)[:200]}")
            log.warning("send %s to %s failed: %s", req_id, peer, e)
            continue
        if not common.valid_name(str(task_id)):   # a peer-chosen id becomes a file name
            result(req_id, peer=peer, error="peer returned no usable task id")
            continue
        common.save(common.SENT / f"out-{task_id}.json",
                    {"request_id": req_id, "peer": peer, "task_id": task_id, "text": text[:MAX_TEXT],
                     "sent": common.now(), "sent_ts": time.time(), "state": state})
        result(req_id, peer=peer, task_id=task_id, state=state)
        log.info("sent %s to %s as task %s", req_id, peer, task_id)


async def poll_sent(get_one, clock=time.time) -> None:
    peers = common.load(common.PEERS)
    for f in sorted(common.SENT.glob("out-*.json")):
        s = common.load(f)
        state = state_name(s.get("state"))
        if state in TERMINAL or s.get("gave_up") or not s.get("task_id"):
            continue
        t = clock()
        if t - s.get("polled_ts", 0) < POLL_EVERY:
            continue
        req_id = s.get("request_id") or f"legacy-{s['task_id']}"[:80]
        s["polled_ts"] = t
        if t - s.get("sent_ts", t) > GIVE_UP:
            s["gave_up"] = True
            common.save(f, s)
            result(req_id, peer=s.get("peer"), task_id=s["task_id"], error="no answer after 7 days; stopped polling")
            continue
        cfg = peers.get(s.get("peer"))
        if not cfg:
            common.save(f, s)
            continue          # peer removed; keep the record, stop bothering anyone
        try:
            new, reply = await get_one(cfg, s["task_id"])
        except Exception as e:
            common.save(f, s)
            log.warning("GetTask %s at %s failed: %s", s["task_id"], s.get("peer"), e)
            continue
        if new != state:
            s["state"], s["reply"] = new, (reply or "")[:MAX_TEXT]
            result(req_id, peer=s.get("peer"), task_id=s["task_id"], state=new, reply=s["reply"])
        common.save(f, s)
