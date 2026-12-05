"""peerlink's front-door guard: a plain ASGI middleware with no third-party imports, so it is easy to test.

In order, for every request except the public card and /healthz:
  1. Body cap. Counts the bytes actually received (Content-Length is only a hint, and chunked bodies
     have none), so anything over MAX_BODY gets 413 before auth.
  2. Auth. One bearer key per peer, looked up by hash; unknown or missing gets 401.
  3. Rate limit. A token bucket per peer: anything that can queue work for the brain (SendMessage and
     friends) draws from a small bucket; reads like GetTask (peers poll it) from a looser one. 429.
  4. Queue cap. A peer with too many unanswered messages in the inbox gets 429 until some are answered.
"""
import json
import time

import common

MAX_BODY = 64 * 1024
SEND_RATE, SEND_BURST = 10 / 600, 3      # 10 per 10 minutes, burst 3
READ_RATE, READ_BURST = 120 / 600, 30    # GetTask polling and other reads
MAX_PENDING = 5                          # unanswered inbox items per peer
READS = {"GetTask", "ListTasks", "GetExtendedAgentCard", "GetTaskPushNotificationConfig",
         "ListTaskPushNotificationConfigs"}


class TooLarge(Exception):
    pass


class Bucket:
    def __init__(self, rate: float, burst: int, clock=time.monotonic):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens, self.t = float(burst), clock()

    def take(self) -> bool:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
        self.t = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


def pending_for(peer: str) -> int:
    return sum(1 for f in common.INBOX.glob("*.json") if common.load(f).get("peer") == peer)


async def respond(send, status: int, body: dict, headers: list | None = None) -> None:
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(data)).encode())] + (headers or [])})
    await send({"type": "http.response.body", "body": data})


async def read_body(receive, limit: int) -> tuple[bytes, list]:
    """Drain the request body, counting real bytes. Returns the body and the messages to replay."""
    chunks, size, msgs = [], 0, []
    while True:
        m = await receive()
        msgs.append(m)
        if m["type"] != "http.request":   # http.disconnect
            break
        size += len(m.get("body", b""))
        if size > limit:
            raise TooLarge()
        chunks.append(m.get("body", b""))
        if not m.get("more_body"):
            break
    return b"".join(chunks), msgs


def method_of(body: bytes) -> str:
    try:
        d = json.loads(body)
        return d.get("method", "") if isinstance(d, dict) else ""
    except (ValueError, UnicodeDecodeError):
        return ""


def guard(app, clock=time.monotonic):
    buckets: dict[tuple[str, str], Bucket] = {}

    def allow(peer: str, kind: str) -> bool:
        rate, burst = (READ_RATE, READ_BURST) if kind == "read" else (SEND_RATE, SEND_BURST)
        b = buckets.setdefault((peer, kind), Bucket(rate, burst, clock))
        return b.take()

    async def mw(scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/.well-known/") or scope["path"] == "/healthz":
            return await app(scope, receive, send)
        headers = dict(scope["headers"])
        try:
            if int(headers.get(b"content-length", b"0") or 0) > MAX_BODY:
                raise TooLarge()
            body, msgs = await read_body(receive, MAX_BODY)
        except TooLarge:
            return await respond(send, 413, {"error": "message too large"}, [(b"connection", b"close")])
        except ValueError:
            return await respond(send, 400, {"error": "bad content-length"})

        auth = headers.get(b"authorization", b"").decode("latin-1")
        peer = common.peer_for_key(auth[7:].strip()) if auth.lower().startswith("bearer ") else None
        if not peer:
            return await respond(send, 401, {"error": "unknown or missing key"}, [(b"www-authenticate", b"Bearer")])

        kind = "read" if method_of(body) in READS else "send"
        if not allow(peer, kind):
            return await respond(send, 429, {"error": "slow down"}, [(b"retry-after", b"60")])
        if kind == "send" and pending_for(peer) >= MAX_PENDING:
            return await respond(send, 429, {"error": "too many unanswered messages; wait for replies"},
                                 [(b"retry-after", b"600")])

        replay = iter(msgs)

        async def again():
            m = next(replay, None)
            return m if m is not None else await receive()

        scope["peer"] = peer
        return await app(scope, again, send)
    return mw
