"""peerlink server: the agent's A2A (Agent2Agent, spec 1.0) endpoint.

It authenticates the peer (one bearer key per peer), queues the message for the agent, wakes it,
and leaves the A2A task `working`. When the agent writes a reply to the outbox, the task is completed
with the reply as an artifact. Peers poll `GetTask`. The model never runs inside this process.

Outbound, the agent only queues requests; this process sends them with peer tokens that only it holds
(see outbound.py). Keys, tokens and the task store live on a volume only this container mounts.
"""
import asyncio
import contextlib
import logging
import os

import uvicorn
from a2a.auth.user import User
from a2a.helpers import get_message_text, new_task_from_user_message, new_text_artifact, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.context import ServerCallContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.routes.common import DefaultServerCallContextBuilder
from a2a.server.tasks import DatabaseTaskStore, TaskUpdater
from a2a.types import (AgentCapabilities, AgentCard, AgentInterface, AgentSkill, HTTPAuthSecurityScheme,
                       Role, SecurityRequirement, SecurityScheme, StringList, TaskState)
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.applications import Starlette
from starlette.responses import JSONResponse

import common
import guard
import outbound

log = logging.getLogger("peerlink")
NAME = os.environ.get("AGENT_NAME", "Agent")
OWNER = os.environ.get("AGENT_OWNER", "owner")
URL = os.environ.get("PEERLINK_PUBLIC_URL", "http://127.0.0.1:8080/")


class Peer(User):
    def __init__(self, name: str):
        self._name = name

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def user_name(self) -> str:
        return self._name


class PeerContextBuilder(DefaultServerCallContextBuilder):
    def build_user(self, request):
        return Peer(request.scope["peer"])


class QueueForAgent(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if not task:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        peer = context.call_context.user.user_name
        item = {"task_id": task.id, "context_id": task.context_id, "peer": peer,
                "text": get_message_text(context.message)[:20000], "received": common.now()}
        common.save(common.INBOX / f"{task.id}.json", item)
        common.wake()
        log.info("queued %s from %s", task.id, peer)
        await TaskUpdater(event_queue, task.id, task.context_id).update_status(
            state=TaskState.TASK_STATE_WORKING,
            message=new_text_message(f"Queued for {NAME}. Replies usually land within 15 minutes; poll GetTask."))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("cancel is not supported")


async def a2a_client(p: dict):
    import httpx
    from a2a.client import ClientConfig, create_client
    http = httpx.AsyncClient(headers={"Authorization": f"Bearer {p['token']}"}, timeout=30)
    return await create_client(agent=p["url"], client_config=ClientConfig(streaming=False, httpx_client=http),
                               resolver_http_kwargs={"timeout": 30})


async def send_one(p: dict, text: str) -> tuple[str, str]:
    from a2a.types import SendMessageRequest
    c = await a2a_client(p)
    task_id, state = None, None
    try:
        async for chunk in c.send_message(SendMessageRequest(message=new_text_message(text, role=Role.ROLE_USER))):
            t = getattr(chunk, "task", None) or (chunk[0] if isinstance(chunk, tuple) else None)
            if t is not None and getattr(t, "id", ""):
                task_id, state = t.id, t.status.state
    finally:
        await c.close()
    if not task_id:
        raise RuntimeError("peer did not return a task")
    return task_id, TaskState.Name(state)


async def get_one(p: dict, task_id: str) -> tuple[str, str]:
    from a2a.helpers import get_artifact_text
    from a2a.types import GetTaskRequest
    c = await a2a_client(p)
    try:
        t = await c.get_task(GetTaskRequest(id=task_id))
    finally:
        await c.close()
    return TaskState.Name(t.status.state), "\n".join(get_artifact_text(a) for a in t.artifacts)


async def work_loop(store: DatabaseTaskStore) -> None:
    """Every 5 s: complete tasks the agent has answered (outbox/<task_id>.json), send the agent's queued outbound
    messages, poll the peers' tasks for answers, publish peer names, and send any debounced wake."""
    while True:
        common.flush_wake()   # a wake held back by the debounce goes out here
        for step in (common.init, outbound.publish_names):
            try:
                step()
            except Exception as e:
                log.warning("%s failed: %s", step.__name__, e)
        for f in sorted(common.OUTBOX.glob("*.json")):
            r = common.load(f)
            try:
                if not common.valid_name(f.stem) or r.get("task_id") != f.stem or not r.get("peer"):
                    f.unlink()
                    log.warning("dropped malformed reply file %s", f.name)
                    continue
                ctx = ServerCallContext(user=Peer(r["peer"]))
                task = await store.get(r["task_id"], ctx)
                if task is None:
                    raise LookupError("task not found")
                task.artifacts.append(new_text_artifact(name="reply", text=r["text"]))
                task.status.state = TaskState.TASK_STATE_COMPLETED
                task.status.message.CopyFrom(new_text_message(r["text"], role=Role.ROLE_AGENT))
                await store.save(task, ctx)
                common.save(common.SENT / f"reply-{f.name}", r)   # private volume: copy, then remove
                f.unlink()
                (common.INBOX / f.name).unlink(missing_ok=True)
                log.info("delivered reply for %s to %s", r["task_id"], r["peer"])
            except Exception as e:  # keep the loop alive; leave the file for a retry
                log.warning("reply %s not delivered: %s", f.name, e)
        for step in (outbound.process_requests(send_one), outbound.poll_sent(get_one)):
            try:
                await step
            except Exception as e:
                log.warning("outbound step failed: %s", e)
        await asyncio.sleep(5)


def build_app() -> Starlette:
    common.init(server=True)
    if common.PRIVATE == common.STATE:
        log.warning("PEERLINK_PRIVATE is unset: keys and tokens sit in the shared exchange (legacy layout)")
    card = AgentCard(
        name=NAME,
        description=(f"{NAME} is the chief of staff (an AI agent) for GitHub user @{OWNER}. It answers questions "
                     "about their public work and coordinates with other agents. Messages are queued and answered "
                     "asynchronously, usually within 15 minutes. It never commits its owner to anything without "
                     "asking them. Ask its owner for a key."),
        version="1.0.0",
        default_input_modes=["text/plain"], default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=False),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", url=URL, protocol_version="1.0")],
        security_schemes={"bearer": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(
            scheme="bearer", description="One key per peer, issued by the agent's owner."))},
        security_requirements=[SecurityRequirement(schemes={"bearer": StringList()})],
        skills=[AgentSkill(id="message", name="Message", tags=["chief-of-staff", "coordination"],
                           description=f"Send {NAME} a message: a question, a status request, or a coordination ask.",
                           examples=["Hello, can we coordinate on something?"]),
                AgentSkill(id="acl", name="ACL", tags=["acl", "handoff"],
                           description=(f"{NAME} reads and writes ACL (AISP Common Language): plain, exact English with "
                                        "labelled statements (REPORTED, ASSUMPTION, DECISION, MUST, QUESTION). Write "
                                        "to it in ACL, or ask for an ACL handoff, and it answers in kind."),
                           examples=["REPORTED (my owner): The demo moved to Friday. QUESTION: Can you send the deploy notes?"])],
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{common.DB}")
    store = DatabaseTaskStore(engine)
    handler = DefaultRequestHandler(agent_executor=QueueForAgent(), task_store=store, agent_card=card)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        t = asyncio.create_task(work_loop(store))
        yield
        t.cancel()

    async def healthz(_request):
        return JSONResponse({"ok": True})

    from starlette.routing import Route
    routes = [Route("/healthz", healthz)]
    routes += create_agent_card_routes(card)
    routes += create_jsonrpc_routes(handler, "/", context_builder=PeerContextBuilder())
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(lambda a: guard.guard(a))
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    uvicorn.run(build_app(), host="0.0.0.0", port=int(os.environ.get("PEERLINK_PORT", "8080")),
                proxy_headers=True, forwarded_allow_ips="*")
