"""Web chat with your agent: a Claude-style chat page, behind Cloudflare Access.

Fail-closed auth: every request must carry a valid Cloudflare Access JWT (RS256, checked against the
team's published keys, the app's AUD tag, and an allowed email). With Access unconfigured, nobody gets in.
Each conversation is an agent session (persona, operating rules, chat rules, khive) resumed with --resume, streamed as SSE.
If a session can't be resumed, the turn retries in a fresh session seeded with the recent stored history.
"""
import asyncio
import base64
import json
import os
import pathlib
import re
import secrets
import sys
import time

import jwt
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

sys.path.append(str(pathlib.Path(__file__).resolve().parent.parent))   # for chats.py
import chats  # noqa: E402
import lessons  # noqa: E402

TEAM = os.environ.get("AGENT_CHAT_ACCESS_TEAM", "")         # Zero Trust team name (<team>.cloudflareaccess.com)
AUD = os.environ.get("AGENT_CHAT_ACCESS_AUD", "")            # the Access application's AUD tag
EMAILS = {e.strip().lower() for e in os.environ.get("AGENT_CHAT_EMAILS", "").split(",") if e.strip()}
NAME = os.environ.get("AGENT_NAME", "Agent")
OWNER_NAME = os.environ.get("AGENT_OWNER_NAME", "")
STATE = pathlib.Path(os.environ.get("AGENT_STATE", "/home/node/.agent")) / "webchat"
STATIC = pathlib.Path(__file__).parent / "static"
HOME = pathlib.Path(os.environ.get("AGENT_HOME", "/opt/agent"))
WORK = os.environ.get("AGENT_WORK", "/work")
IMG_MAX = int(os.environ.get("AGENT_CHAT_IMG_MAX", str(5 * 1024 * 1024)))   # bytes per image
IMG_COUNT = 4
IMG_TYPES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"GIF87a": "gif", b"GIF89a": "gif"}
TIMEOUT = int(os.environ.get("AGENT_CHAT_TIMEOUT", "900"))
RECAP_N, RECAP_CHARS = 10, 1500   # fallback history: last N messages, each cut to this many chars
CLIP, TOOLS_KEEP = 4096, 30       # tool details: chars kept per input/output, tool calls kept per reply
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


def same_origin(request: Request) -> bool:
    """Non-GET requests must prove they come from our own page: an Origin matching the host the request
    was sent to, or (when a browser leaves Origin out) Sec-Fetch-Site: same-origin. Neither means refused."""
    origin = request.headers.get("origin")
    if origin is not None:
        return origin == f"https://{request.headers.get('host', '')}"
    return request.headers.get("sec-fetch-site") == "same-origin"


def guard(handler):
    async def wrapped(request: Request):
        if request.url.path == "/healthz":
            return await handler(request)
        if not who(request):
            return JSONResponse({"error": "forbidden"}, 403)
        if request.method not in ("GET", "HEAD") and not same_origin(request):
            return JSONResponse({"error": "bad origin"}, 403)
        resp = await handler(request)
        resp.headers.update({"Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; "
                                                        "frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
                             "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                             "Cache-Control": "no-store"})
        return resp
    return wrapped


def sniff(data: bytes) -> str | None:
    """Image type from magic bytes (never from what the client claims)."""
    for magic, ext in IMG_TYPES.items():
        if data.startswith(magic):
            return ext
    return "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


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
    if name not in ("app.js", "tools.js", "app.css", "icon.svg"):
        return Response(status_code=404)
    return FileResponse(STATIC / name)


async def healthz(_r):
    return JSONResponse({"ok": True})


async def meta(_r):
    return JSONResponse({"name": NAME, "owner": OWNER_NAME})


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
        path = conv_path(r.path_params["cid"])
        if path.exists():
            for n in json.loads(path.read_text()).get("messages", []):
                for img in n.get("images", []):
                    if re.fullmatch(r"[0-9a-f]{24}\.(png|jpg|gif|webp)", img):
                        (IMGS / img).unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        chats.forget(f"web:{r.path_params['cid']}")
    except ValueError:
        pass
    return JSONResponse({"ok": True})


async def image(r: Request):
    name = r.path_params["name"]
    if not re.fullmatch(r"[0-9a-f]{24}\.(png|jpg|gif|webp)", name) or not (IMGS / name).is_file():
        return Response(status_code=404)
    return FileResponse(IMGS / name, headers={"Content-Disposition": "inline"})


async def send(r: Request):
    if int(r.headers.get("content-length") or 0) > IMG_COUNT * IMG_MAX * 4 // 3 + 100_000:
        return JSONResponse({"error": "too large"}, 413)
    try:
        body = await r.json()
    except ValueError:
        return JSONResponse({"error": "bad json"}, 400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "bad json"}, 400)
    text, cid, raw = body.get("text", ""), body.get("id"), body.get("images") or []
    if not isinstance(text, str) or not (cid is None or isinstance(cid, str)):
        return JSONResponse({"error": "text and id must be strings"}, 400)
    text = text.strip()[:20000]
    if not isinstance(raw, list) or len(raw) > IMG_COUNT:
        return JSONResponse({"error": f"at most {IMG_COUNT} images"}, 400)
    blobs = []
    for item in raw:
        if not isinstance(item, str):
            return JSONResponse({"error": "bad image"}, 400)
        try:
            data = base64.b64decode(item, validate=True)
        except ValueError:
            return JSONResponse({"error": "bad image"}, 400)
        if len(data) > IMG_MAX:
            return JSONResponse({"error": f"image over {IMG_MAX // 1024 // 1024} MB limit"}, 413)
        ext = sniff(data)
        if not ext:
            return JSONResponse({"error": "images must be PNG, JPEG, GIF or WebP"}, 415)
        blobs.append((data, ext))
    if not text and not blobs:
        return JSONResponse({"error": "empty"}, 400)
    names = []
    for data, ext in blobs:
        name = f"{secrets.token_hex(12)}.{ext}"
        (IMGS / name).write_bytes(data)
        names.append(name)
    prompt = text
    if names:
        prompt += "\n\n" + "\n".join(f"[Image attached by {OWNER_NAME or 'the user'}, view it with the Read tool: {IMGS / n}]" for n in names)
    prompt = prompt.strip()
    text = text or "(image)"
    cid = cid or secrets.token_hex(8)
    try:
        conv = load_conv(cid)
    except FileNotFoundError:
        conv = {"id": cid, "title": text[:60], "session": None, "messages": [], "updated": time.time()}
    except ValueError:
        return JSONResponse({"error": "bad id"}, 400)
    conv["messages"].append({"role": "user", "text": text, "images": names, "at": time.time()})
    save_conv(conv)

    async def stream():
        lock = _locks.setdefault(cid, asyncio.Lock())
        async with lock:
            yield sse("conv", {"id": cid, "title": conv["title"]})
            run = {"reply": "", "tools": {}, "deadline": time.time() + TIMEOUT}
            old, place = conv.get("session"), f"web:{cid}"
            elsewhere = chats.catch_up(place)
            if not old and len(conv["messages"]) > 1:   # an earlier fallback also failed: seed from history
                prompt_now = recap(conv["messages"][:-1]) + elsewhere + prompt
            else:
                prompt_now = elsewhere + prompt
            async for chunk in claude(prompt_now, old, run):
                yield chunk
            if old and run["failed"]:
                # The session is gone (new image, pruned): start fresh, seeded with the stored history.
                print(f"webchat: resume of {old} failed ({run['why']}); starting a fresh session", flush=True)
                async for chunk in claude(recap(conv["messages"][:-1]) + elsewhere + prompt, None, run):
                    yield chunk
            conv.update(session=run["session"] if run["got"] else old, updated=time.time())
            msg = {"role": "agent", "text": run["reply"].strip() or "(no reply)", "at": time.time()}
            if run["tools"]:
                msg["tools"] = list(run["tools"].values())[:TOOLS_KEEP]
            conv["messages"].append(msg)
            save_conv(conv)
            chats.record(place, text, msg["text"])
            yield sse("done", {})

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


def recap(messages: list) -> str:
    """The last few stored messages, as a clearly marked preamble for a fresh session."""
    lines = []
    for m in messages[-RECAP_N:]:
        text = str(m.get("text", "")).strip()
        if len(text) > RECAP_CHARS:
            text = text[:RECAP_CHARS] + " [...]"
        lines.append(f"{(OWNER_NAME or 'User') if m.get('role') == 'user' else NAME}: {text}")
    if not lines:
        return ""
    return ("[Earlier conversation, restored from the web chat history because the previous session could not be "
            "resumed. Messages are truncated. Use it as context; don't reply to it.]\n" + "\n\n".join(lines)
            + "\n[End of earlier conversation]\n\nNew message:\n")


async def claude(prompt: str, session: str | None, run: dict):
    """Run one claude turn, yielding SSE chunks. Sets run["failed"] when a resume plainly didn't work
    (no content and a non-zero exit, "No conversation found", or no events at all), so the caller can retry."""
    system = "\n\n".join((HOME / f).read_text() for f in ("persona.md", "operating-rules.md", "chat.md")) + CHANNEL
    system += await asyncio.to_thread(lessons.shown, lessons.MINE)
    args = ["claude", "-p", prompt, "--append-system-prompt", system, "--mcp-config", str(HOME / "mcp.json"),
            "--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages"]
    if os.environ.get("AGENT_MODEL"):
        args += ["--model", os.environ["AGENT_MODEL"]]
    if session:
        # snapshot off: otherwise a resumed session keeps the rules it started with and ignores later changes
        args += ["--resume", session, "--system-prompt-snapshot", "off"]
    proc = await asyncio.create_subprocess_exec(*args, cwd=WORK, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, limit=16 * 1024 * 1024)
    errors = asyncio.create_task(proc.stderr.read())
    got, events, result, new_session, timed_out = False, 0, "", None, False
    blocks, partial = {}, {}   # content-block index -> tool id; tool id -> input JSON so far
    try:
        while True:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=max(1, run["deadline"] - time.time()))
            if not line:
                break
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            events += 1
            new_session = ev.get("session_id") or new_session
            kind, sub = ev.get("type"), ev.get("parent_tool_use_id")   # sub: a subagent's own traffic; skipped
            if kind == "stream_event":
                e = ev.get("event", {})
                delta, block = e.get("delta", {}), e.get("content_block", {})
                if e.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    got = True
                    run["reply"] += delta["text"]
                    yield sse("delta", {"text": delta["text"]})
                elif e.get("type") == "content_block_delta" and delta.get("type") == "input_json_delta":
                    tid = blocks.get(e.get("index"))
                    if tid in partial and len(partial[tid]) < 4 * CLIP * 16:
                        partial[tid] += str(delta.get("partial_json", ""))
                elif e.get("type") == "content_block_start" and block.get("type") == "tool_use":
                    got = True
                    tid = str(block.get("id") or f"tool{len(run['tools'])}")
                    blocks[e.get("index")], partial[tid] = tid, ""
                    yield tool_start(run, tid, block.get("name"))
                elif e.get("type") == "content_block_stop" and e.get("index") in blocks:
                    tid = blocks.pop(e["index"])
                    try:   # empty or cut short: the whole input also comes in the assistant event
                        chunk = tool_input(run, tid, json.loads(partial.pop(tid, "") or "null"))
                    except json.JSONDecodeError:
                        chunk = None
                    if chunk:
                        yield chunk
                elif e.get("type") == "message_start":
                    blocks.clear()
                    if run["reply"] and not run["reply"].endswith("\n\n"):
                        run["reply"] += "\n\n"
                        yield sse("delta", {"text": "\n\n"})
            elif kind == "assistant" and not sub:
                for b in content(ev):
                    if b.get("type") == "tool_use" and b.get("id"):
                        got = True
                        if str(b["id"]) not in run["tools"]:
                            yield tool_start(run, str(b["id"]), b.get("name"))
                        chunk = tool_input(run, str(b["id"]), b.get("input"))
                        if chunk:
                            yield chunk
            elif kind == "user" and not sub:
                for b in content(ev):
                    if b.get("type") == "tool_result" and str(b.get("tool_use_id")) in run["tools"]:
                        yield tool_result(run, str(b["tool_use_id"]), b.get("content"), bool(b.get("is_error")))
            elif kind == "result":
                result = str(ev.get("result") or "")
                got = got or bool(result.strip() and not ev.get("is_error"))
    except asyncio.TimeoutError:
        proc.kill()
        timed_out = got = True
    await proc.wait()
    err = (await errors).decode(errors="replace")
    gone = "No conversation found" in err + result
    run["got"] = got
    run["session"] = new_session or session
    run["failed"] = bool(session) and not got and (proc.returncode != 0 or gone or events == 0)
    run["why"] = "session not found" if gone else f"exit {proc.returncode}, {events} events"
    if run["failed"]:
        return
    if timed_out:
        note = f"\n\n_(Stopped after {TIMEOUT // 60} min. Big jobs belong in a task issue.)_"
        run["reply"] += note
        yield sse("delta", {"text": note})
    elif not run["reply"].strip() and result:
        run["reply"] = result
        yield sse("delta", {"text": result})


def content(ev: dict) -> list:
    c = (ev.get("message") or {}).get("content")
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def clip(t: dict, field: str, text: str) -> dict:
    """Store text in t[field], cut to CLIP chars; t[field + "_cut"] records the full length when cut."""
    t[field] = text[:CLIP]
    if len(text) > CLIP:
        t[field + "_cut"] = len(text)
    return {k: v for k, v in t.items() if k.startswith(field)}


def tool_start(run: dict, tid: str, name) -> str:
    run["tools"][tid] = {"name": str(name or "tool")[:100]}
    return sse("tool", {"id": tid, "name": run["tools"][tid]["name"]})


def tool_input(run: dict, tid: str, inp) -> str | None:
    t = run["tools"].get(tid)
    if t is None or "input" in t or inp is None:
        return None
    if t["name"] == "Bash" and isinstance(inp, dict) and isinstance(inp.get("command"), str):
        text = inp["command"]
    else:
        text = inp if isinstance(inp, str) else json.dumps(inp, indent=1, ensure_ascii=False)
    return sse("tool_input", {"id": tid, **clip(t, "input", text)})


def tool_result(run: dict, tid: str, out, is_error: bool) -> str:
    if isinstance(out, list):
        out = "\n".join(str(c.get("text", "")) if c.get("type") == "text" else f"[{c.get('type', 'content')}]"
                        for c in out if isinstance(c, dict))
    elif not isinstance(out, str):
        out = "" if out is None else json.dumps(out, ensure_ascii=False)
    t = run["tools"][tid]
    if is_error:
        t["is_error"] = True
    return sse("tool_result", {"id": tid, "is_error": is_error, **clip(t, "output", out)})


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


IMGS = STATE / "img"
IMGS.mkdir(parents=True, exist_ok=True)
app = Starlette(routes=[
    Route("/", guard(index)),
    Route("/healthz", healthz),
    Route("/static/{name}", guard(static)),
    Route("/api/meta", guard(meta)),
    Route("/api/conversations", guard(list_convs)),
    Route("/api/conversations/{cid}", guard(get_conv), methods=["GET"]),
    Route("/api/conversations/{cid}", guard(delete_conv), methods=["DELETE"]),
    Route("/api/img/{name}", guard(image)),
    Route("/api/send", guard(send), methods=["POST"]),
])

if __name__ == "__main__":
    if not (TEAM and AUD and EMAILS):
        print("webchat: Cloudflare Access not configured (AGENT_CHAT_ACCESS_TEAM/AUD, AGENT_CHAT_EMAILS); refusing all requests", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("AGENT_CHAT_PORT", "8090")),
                proxy_headers=True, forwarded_allow_ips="*")
