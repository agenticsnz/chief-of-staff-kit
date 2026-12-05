"""Web chat with your agent: a Claude-style chat page, behind Cloudflare Access.

Fail-closed auth: every request must carry a valid Cloudflare Access JWT (RS256, checked against the
team's published keys, the app's AUD tag, and an allowed email). With Access unconfigured, nobody gets in.
Each conversation is an agent session (persona, operating rules, chat rules, khive) resumed with --resume, streamed as SSE.
"""
import asyncio
import json
import os
import pathlib
import secrets
import time

import jwt
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

TEAM = os.environ.get("AGENT_CHAT_ACCESS_TEAM", "")         # Zero Trust team name (<team>.cloudflareaccess.com)
AUD = os.environ.get("AGENT_CHAT_ACCESS_AUD", "")            # the Access application's AUD tag
EMAILS = {e.strip().lower() for e in os.environ.get("AGENT_CHAT_EMAILS", "").split(",") if e.strip()}
NAME = os.environ.get("AGENT_NAME", "Agent")
OWNER_NAME = os.environ.get("AGENT_OWNER_NAME", "")
STATE = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "webchat"
STATIC = pathlib.Path(__file__).parent / "static"
HOME = pathlib.Path(os.environ.get("AGENT_HOME", "/opt/agent"))
WORK = os.environ.get("AGENT_WORK", "/work")
TIMEOUT = int(os.environ.get("AGENT_CHAT_TIMEOUT", "900"))
CHANNEL = ("\n\nChannel: web chat in a browser. Markdown renders: code blocks, lists, links, **bold**, and short "
           "headings are fine. Keep tables narrow; they may be on a phone.")

_jwks = jwt.PyJWKClient(f"https://{TEAM}.cloudflareaccess.com/cdn-cgi/access/certs", cache_keys=True) if TEAM else None
_locks: dict[str, asyncio.Lock] = {}


def who(request: Request) -> str | None:
    """Return the verified email, or None. Never trusts headers other than the signed JWT."""
    if not (_jwks and AUD and EMAILS):
        return None
    token = request.headers.get("cf-access-jwt-assertion") or request.cookies.get("CF_Authorization")
    if not token:
        return None
    try:
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=AUD,
                            issuer=f"https://{TEAM}.cloudflareaccess.com")
    except jwt.PyJWTError:
        return None
    email = str(claims.get("email", "")).lower()
    return email if email in EMAILS else None


def guard(handler):
    async def wrapped(request: Request):
        if request.url.path == "/healthz":
            return await handler(request)
        if not who(request):
            return JSONResponse({"error": "forbidden"}, 403)
        if request.method == "POST" and request.headers.get("origin") not in (f"https://{request.headers.get('host', '')}", None):
            return JSONResponse({"error": "bad origin"}, 403)
        resp = await handler(request)
        resp.headers.update({"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
                             "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                             "Cache-Control": "no-store"})
        return resp
    return wrapped


def conv_path(cid: str) -> pathlib.Path:
    if not cid.isalnum() or len(cid) > 32:
        raise ValueError("bad id")
    return STATE / f"{cid}.json"


def load_conv(cid: str) -> dict:
    return json.loads(conv_path(cid).read_text())


def save_conv(c: dict) -> None:
    p = conv_path(c["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(c))
    tmp.replace(p)


async def index(_r):
    return FileResponse(STATIC / "index.html")


async def static(r: Request):
    name = r.path_params["name"]
    if name not in ("app.js", "app.css", "icon.svg"):
        return Response(status_code=404)
    return FileResponse(STATIC / name)


async def meta(_r):
    return JSONResponse({"name": NAME, "owner": OWNER_NAME})


async def healthz(_r):
    return JSONResponse({"ok": True})


async def list_convs(_r):
    convs = []
    for f in STATE.glob("*.json"):
        c = json.loads(f.read_text())
        convs.append({"id": c["id"], "title": c["title"], "updated": c["updated"]})
    return JSONResponse(sorted(convs, key=lambda c: c["updated"], reverse=True)[:100])


async def get_conv(r: Request):
    try:
        return JSONResponse(load_conv(r.path_params["cid"]))
    except (ValueError, FileNotFoundError):
        return JSONResponse({"error": "not found"}, 404)


async def delete_conv(r: Request):
    try:
        conv_path(r.path_params["cid"]).unlink(missing_ok=True)
    except ValueError:
        pass
    return JSONResponse({"ok": True})


async def send(r: Request):
    body = await r.json()
    text = str(body.get("text", "")).strip()[:20000]
    if not text:
        return JSONResponse({"error": "empty"}, 400)
    cid = body.get("id") or secrets.token_hex(8)
    try:
        conv = load_conv(cid)
    except FileNotFoundError:
        conv = {"id": cid, "title": text[:60], "session": None, "messages": [], "updated": time.time()}
    except ValueError:
        return JSONResponse({"error": "bad id"}, 400)
    conv["messages"].append({"role": "user", "text": text, "at": time.time()})
    save_conv(conv)

    async def stream():
        lock = _locks.setdefault(cid, asyncio.Lock())
        async with lock:
            yield sse("conv", {"id": cid, "title": conv["title"]})
            system = "\n\n".join((HOME / f).read_text() for f in ("persona.md", "operating-rules.md", "chat.md")) + CHANNEL
            args = ["claude", "-p", text, "--append-system-prompt", system, "--mcp-config", str(HOME / "mcp.json"),
                    "--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
                    "--include-partial-messages"]
            if os.environ.get("AGENT_MODEL"):
                args += ["--model", os.environ["AGENT_MODEL"]]
            if conv.get("session"):
                args += ["--resume", conv["session"]]
            proc = await asyncio.create_subprocess_exec(*args, cwd=WORK, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.DEVNULL, limit=16 * 1024 * 1024)
            reply, session, deadline = "", conv.get("session"), time.time() + TIMEOUT
            try:
                while True:
                    line = await asyncio.wait_for(proc.stdout.readline(), timeout=max(1, deadline - time.time()))
                    if not line:
                        break
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    session = ev.get("session_id") or session
                    if ev.get("type") == "stream_event":
                        e = ev.get("event", {})
                        if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                            reply += e["delta"]["text"]
                            yield sse("delta", {"text": e["delta"]["text"]})
                        elif e.get("type") == "content_block_start" and e.get("content_block", {}).get("type") == "tool_use":
                            yield sse("tool", {"name": e["content_block"].get("name", "tool")})
                        elif e.get("type") == "message_start" and reply and not reply.endswith("\n\n"):
                            reply += "\n\n"
                            yield sse("delta", {"text": "\n\n"})
                    elif ev.get("type") == "result" and not reply.strip():
                        reply = str(ev.get("result") or "")
                        yield sse("delta", {"text": reply})
            except asyncio.TimeoutError:
                proc.kill()
                note = f"\n\n_(Stopped after {TIMEOUT // 60} min. Big jobs belong in a task issue.)_"
                reply += note
                yield sse("delta", {"text": note})
            await proc.wait()
            conv.update(session=session, updated=time.time())
            conv["messages"].append({"role": "agent", "text": reply.strip() or "(no reply)", "at": time.time()})
            save_conv(conv)
            yield sse("done", {})

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


STATE.mkdir(parents=True, exist_ok=True)
app = Starlette(routes=[
    Route("/", guard(index)),
    Route("/healthz", healthz),
    Route("/static/{name}", guard(static)),
    Route("/api/meta", guard(meta)),
    Route("/api/conversations", guard(list_convs)),
    Route("/api/conversations/{cid}", guard(get_conv), methods=["GET"]),
    Route("/api/conversations/{cid}", guard(delete_conv), methods=["DELETE"]),
    Route("/api/send", guard(send), methods=["POST"]),
])

if __name__ == "__main__":
    if not (TEAM and AUD and EMAILS):
        print("webchat: Cloudflare Access not configured (AGENT_CHAT_ACCESS_TEAM/AUD, AGENT_CHAT_EMAILS); refusing all requests", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("AGENT_CHAT_PORT", "8090")),
                proxy_headers=True, forwarded_allow_ips="*")
