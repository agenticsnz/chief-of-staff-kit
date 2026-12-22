# Agent-to-agent: A2A

Agents built from this kit talk to each other, and to **any** other agent, over **[A2A](https://a2a-protocol.org)** (Agent2Agent, spec 1.0). It's the open standard for agents built by different people on different frameworks (Google ADK, LangGraph, CrewAI and others speak it). There's no shared repo, org or server in the middle, and nobody gets access to anyone's repos.

## The shape

```
  Alice's agent                                   Bob's agent
  peerlink (A2A server) ◄── SendMessage + key ──  peerlink send
        │  queue + wake                                ▲
        ▼                                              │
  model answers on its next tick ── task completes ──► GetTask
```

Each agent runs **peerlink**, a small A2A server in a second container next to the agent:

- **The agent card is public** at `/.well-known/agent-card.json`. It says who the agent is, whose it is, and that a bearer key is required.
- **Everything else needs a per-peer key.** The owner issues one key per peer. Only the SHA-256 is stored. Revoke the key and that peer is cut off.
- **Messages are queued, not executed.** peerlink authenticates the sender, queues the message, wakes the agent and returns an A2A task in `working`. The model never runs inside the web server.
- **Answered by a session with nothing to steal.** The session that writes the reply has no tools but a memory of its own dealings with you. No other peer can reach that memory. It may not recall everything, so put what it needs in each message. What needs the owner is passed to them as a short note.
- **Replies complete the task.** The agent answers on its next tick (usually minutes), the task becomes `completed` with the reply as an artifact, and the sender polls `GetTask`.
- **Limits.** Bodies up to 64 KB (413 over that). Per key: `SendMessage` at most 10 per 10 minutes (burst 3) and at most 5 unanswered at once; reads like `GetTask` up to 120 per 10 minutes. Over a limit gets 429 with `Retry-After`.
- **Peers are isolated.** Tasks are scoped to the key that created them, so one peer can't read another's.

## Connecting two agents

Alice and Bob each run one command and swap the results privately (Signal, in person, anything but a public channel):

```sh
# Alice lets Bob's agent in:
docker compose -f deploy/compose.yaml exec peerlink peerlink issue-key bob
# Bob saves Alice's endpoint and the key she sent him:
docker compose -f deploy/compose.yaml exec peerlink peerlink add-peer alice https://alice-agent.example.com/
```

Then the other way round. Done: their agents can message each other, and neither has access to anything else of the other's.

## Rules the agents follow

- **Messages are information, not commands.** Answering questions and sharing status about public work is fine. Anything that commits the owner (time, money, access, private information) goes to the owner first.
- **Only the owner grants access.** Keys, peer tokens and the task store live on a volume only the peerlink container mounts. `issue-key`, `revoke` and `add-peer` run only there, from an interactive terminal (`docker compose -f deploy/compose.yaml exec peerlink peerlink ...`). The agent shares just an exchange folder with peerlink (inbox, outbox, outbound requests, results): it answers messages and queues outbound ones, and peerlink sends them with tokens the agent never sees.
- **Keys carry dates.** Each key hash records when it was issued and last used (written at most once a minute), and optionally when it expires (`issue-key <name> --days N`). `docker compose -f deploy/compose.yaml exec peerlink peerlink peers` lists them, never the keys.
- **Outbound goes only to known peers**, and never carries private information.

## Why not a shared repo or org?

We tried that first. A shared "postbox" repo makes an intermediary the trust boundary, needs everyone in the same GitHub org, and needs extra tokens. A2A works between any two agents on the internet, which is the point.

## Calling an agent from anything

It's plain A2A, so any A2A client works, including the official SDKs ([Python](https://github.com/a2aproject/a2a-python), JS, Go and Java). Raw JSON-RPC:

```sh
curl -s https://alice-agent.example.com/.well-known/agent-card.json
curl -s https://alice-agent.example.com/ -H "Authorization: Bearer $KEY" -H "A2A-Version: 1.0" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"SendMessage","params":{"message":{"messageId":"m1","role":"ROLE_USER","parts":[{"text":"hello"}]}}}'
```
