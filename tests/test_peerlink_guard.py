"""Unit tests for peerlink's guard and wake debounce. Stdlib only; uses a throwaway key table in a temp dir.

    python3 -m unittest discover -s tests
"""
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ["AGENT_STATE"] = TMP
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "agent" / "peerlink"))
import common  # noqa: E402
import guard   # noqa: E402

KEY = "test-key-not-real"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


async def app(scope, receive, send):  # echoes the body it was handed, so replay can be checked
    body = b""
    while True:
        m = await receive()
        body += m.get("body", b"")
        if not m.get("more_body"):
            break
    await guard.respond(send, 200, {"peer": scope.get("peer"), "len": len(body)})


def call(mw, path="/", body=b"", key=KEY, chunks=None, headers=None):
    hs = [(b"content-type", b"application/json")] + (headers or [])
    if key is not None:
        hs.append((b"authorization", f"Bearer {key}".encode()))
    if chunks is None:
        hs.append((b"content-length", str(len(body)).encode()))
        chunks = [body]
    msgs = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]
    out = []

    async def receive():
        return msgs.pop(0) if msgs else {"type": "http.disconnect"}

    async def send(m):
        out.append(m)

    asyncio.run(mw({"type": "http", "path": path, "headers": hs}, receive, send))
    return out[0]["status"], json.loads(out[1]["body"])


def rpc(method):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}).encode()


class GuardTest(unittest.TestCase):
    def setUp(self):
        common.init()
        common.save(common.KEYS, {common.key_hash(KEY): "tester"})
        for f in common.INBOX.glob("*.json"):
            f.unlink()
        self.clock = Clock()
        self.mw = guard.guard(app, clock=self.clock)

    def test_auth(self):
        self.assertEqual(call(self.mw, key=None)[0], 401)
        self.assertEqual(call(self.mw, key="garbage")[0], 401)
        self.assertEqual(call(self.mw, body=rpc("GetTask")), (200, {"peer": "tester", "len": len(rpc("GetTask"))}))

    def test_public_paths_skip_auth(self):
        self.assertEqual(call(self.mw, path="/healthz", key=None), (200, {"peer": None, "len": 0}))
        self.assertEqual(call(self.mw, path="/.well-known/agent-card.json", key=None)[0], 200)

    def test_declared_too_large(self):
        self.assertEqual(call(self.mw, key=None, headers=[(b"content-length", b"999999")], chunks=[b"x"])[0], 413)

    def test_chunked_too_large_before_auth(self):
        chunks = [b"x" * 16384] * 128   # 2 MB, no content-length
        self.assertEqual(call(self.mw, key=None, chunks=chunks)[0], 413)
        self.assertEqual(call(self.mw, chunks=chunks)[0], 413)

    def test_chunked_small_is_replayed(self):
        status, body = call(self.mw, chunks=[b'{"method":', b'"GetTask"}'])
        self.assertEqual((status, body["len"]), (200, 20))

    def test_send_bucket(self):
        codes = [call(self.mw, body=rpc("SendMessage"))[0] for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])
        self.clock.t += 60   # one token back per minute
        self.assertEqual(call(self.mw, body=rpc("SendMessage"))[0], 200)
        self.assertEqual(call(self.mw, body=rpc("SendMessage"))[0], 429)
        self.assertEqual(call(self.mw, body=rpc("GetTask"))[0], 200)   # polling has its own bucket

    def test_unparseable_counts_as_send(self):
        codes = [call(self.mw, body=b"not json")[0] for _ in range(4)]
        self.assertEqual(codes[-1], 429)

    def test_pending_cap(self):
        for i in range(guard.MAX_PENDING):
            common.save(common.INBOX / f"t{i}.json", {"peer": "tester"})
        self.assertEqual(call(self.mw, body=rpc("SendMessage"))[0], 429)
        self.assertEqual(call(self.mw, body=rpc("GetTask"))[0], 200)
        (common.INBOX / "t0.json").unlink()
        self.assertEqual(call(self.mw, body=rpc("SendMessage"))[0], 200)


class WakeTest(unittest.TestCase):
    def test_debounce(self):
        c = Clock()
        common._wake.update(last=0.0, pending=False)
        common.WAKE.unlink(missing_ok=True)
        common.wake(c)
        self.assertTrue(common.WAKE.exists())
        common.WAKE.unlink()
        c.t += 10
        common.wake(c)
        common.flush_wake(c)
        self.assertFalse(common.WAKE.exists())   # held back
        c.t += 50
        common.flush_wake(c)
        self.assertTrue(common.WAKE.exists())    # sent once the minute is up
        common.WAKE.unlink()
        c.t += 5
        common.flush_wake(c)
        self.assertFalse(common.WAKE.exists())   # nothing pending


if __name__ == "__main__":
    unittest.main()
