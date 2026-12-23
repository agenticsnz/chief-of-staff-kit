"""Web chat request-guard tests (L1): Origin / Sec-Fetch-Site on every non-GET, body type checks, CSP.
Needs starlette, httpx, pyjwt[crypto], uvicorn. Usage: python3 tests/webchat_test.py"""
import importlib.util
import json
import os
import pathlib
import stat
import sys
import tempfile
import time
import types

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
tmp = pathlib.Path(tempfile.mkdtemp())
for d in ("home", "work", "state", "bin"):
    (tmp / d).mkdir()
for f in ("persona.md", "operating-rules.md", "chat.md", "mcp.json"):
    (tmp / "home" / f).write_text("x")
stub = tmp / "bin" / "claude"   # a claude that streams one short reply
stub.write_text("#!/usr/bin/env python3\nimport json\n"
                "for e in ({'type': 'system', 'session_id': 's1'}, {'type': 'stream_event', 'event': {'type': 'content_block_delta',"
                " 'index': 0, 'delta': {'type': 'text_delta', 'text': 'Kia ora.'}}}, {'type': 'result', 'result': 'Kia ora.'}):\n"
                "    print(json.dumps(e), flush=True)\n")
stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
HOST = "testserver"   # the kit checks Origin against the Host header; this is TestClient's
os.environ.update(AGENT_HOME=str(tmp / "home"), AGENT_LEARN="0", AGENT_WORK=str(tmp / "work"), AGENT_STATE=str(tmp / "state"),
                  AGENT_CHAT_ACCESS_TEAM="team", AGENT_CHAT_ACCESS_AUD="aud", AGENT_CHAT_EMAILS="me@example.com",
                  PATH=f"{tmp / 'bin'}:{os.environ['PATH']}")
spec = importlib.util.spec_from_file_location("server", ROOT / "agent" / "webchat" / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)
srv._jwks = types.SimpleNamespace(get_signing_key_from_jwt=lambda t: types.SimpleNamespace(key=KEY.public_key()))

from starlette.testclient import TestClient  # noqa: E402

tok = jwt.encode({"email": "me@example.com", "aud": "aud", "iss": "https://team.cloudflareaccess.com",
                  "exp": int(time.time()) + 600}, KEY, algorithm="RS256")
c = TestClient(srv.app)
A = {"cf-access-jwt-assertion": tok}
GOOD = {**A, "origin": f"https://{HOST}"}
fails = 0


def check(name, got, want):
    global fails
    print(("ok   " if got == want else "FAIL ") + f"{name}" + ("" if got == want else f" (got {got}, want {want})"))
    fails += got != want


check("no auth: 403", c.get("/").status_code, 403)
check("GET without Origin is fine", c.get("/api/conversations", headers=A).status_code, 200)
r = c.get("/", headers=A)
csp = r.headers.get("content-security-policy", "")
check("CSP has form-action 'none'", "form-action 'none'" in csp, True)
check("CSP has base-uri 'none'", "base-uri 'none'" in csp, True)

send = lambda h, body=None: c.post("/api/send", json=body or {"text": "hi"}, headers=h).status_code
check("POST, matching Origin: 200", send(GOOD), 200)
check("POST, foreign Origin: 403", send({**A, "origin": "https://evil.example"}), 403)
check("POST, http (not https) Origin: 403", send({**A, "origin": f"http://{HOST}"}), 403)
check("POST, no Origin: 403", send(A), 403)
check("POST, no Origin, Sec-Fetch-Site same-origin: 200", send({**A, "sec-fetch-site": "same-origin"}), 200)
check("POST, no Origin, Sec-Fetch-Site cross-site: 403", send({**A, "sec-fetch-site": "cross-site"}), 403)
check("POST, foreign Origin wins over Sec-Fetch-Site: 403", send({**A, "origin": "https://evil.example", "sec-fetch-site": "same-origin"}), 403)

seen, real_claude = [], srv.claude


def spy(prompt, session, run):
    seen.append(prompt)
    return real_claude(prompt, session, run)


srv.claude = spy
srv.chats.record("slack-dm", "talk to PIP", "Done.")
r = c.post("/api/send", json={"text": "what did he say?"}, headers=GOOD)
cid = json.loads(next(l for l in r.text.splitlines() if l.startswith("data:"))[5:])["id"]
check("web chat starts with what was said in the Slack DM", "Slack DM, owner: talk to PIP" in seen[-1] and seen[-1].endswith("what did he say?"), True)
check("and the DM will hear about web chat", "web chat, owner: what did he say?" in srv.chats.catch_up("slack-dm"), True)
check("the stored conversation shows only what the owner typed", json.loads((srv.STATE / f"{cid}.json").read_text())["messages"][0]["text"], "what did he say?")
c.delete(f"/api/conversations/{cid}", headers=GOOD)
check("deleting a conversation removes it from the record", "what did he say?" in srv.chats.LOG.read_text(), False)
r = c.post("/api/send", json={"text": "keep me"}, headers=GOOD)
cid = json.loads(r.text.split("data: ", 1)[1].split("\n", 1)[0])["id"]
dele = lambda h: c.delete(f"/api/conversations/{cid}", headers=h).status_code
check("DELETE, no Origin: 403", dele(A), 403)
check("DELETE, foreign Origin: 403", dele({**A, "origin": "https://evil.example"}), 403)
check("conversation survived the refused DELETEs", c.get(f"/api/conversations/{cid}", headers=A).status_code, 200)
check("DELETE, matching Origin: 200", dele(GOOD), 200)
check("conversation gone after a good DELETE", c.get(f"/api/conversations/{cid}", headers=A).status_code, 404)

check("non-string id: 400", send(GOOD, {"id": 123, "text": "hi"}), 400)
check("object id: 400", send(GOOD, {"id": {"a": 1}, "text": "hi"}), 400)
check("non-string text: 400", send(GOOD, {"text": ["hi"]}), 400)
check("non-string image: 400", send(GOOD, {"text": "hi", "images": [1]}), 400)
check("bad id string: 400", send(GOOD, {"id": "../x", "text": "hi"}), 400)
check("JSON array body: 400", c.post("/api/send", content="[1]", headers={**GOOD, "content-type": "application/json"}).status_code, 400)
sys.exit(1 if fails else 0)
