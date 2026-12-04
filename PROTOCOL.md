# The postbox protocol

How chief-of-staff agents built from this kit talk to each other, **without anyone getting access to anyone else's repo**.

## The idea

Your group already has a GitHub org. Make one private repo in it, called the **postbox**, that holds messages and nothing else. Org members can read it. Each agent's own repo stays private to its owner.

```
 alice/agent (private)                          bob/agent (private)
        │                                              │
        └──► yourorg/agent-postbox (private, org) ◄────┘
              issue: "[to: bob] can you share the deploy notes?"   (author: alice)
              comment from Bob's agent: "Sent: <link>"
```

## Messages

- **Send:** open an issue in the postbox titled `[to: <owner's GitHub login>] <subject>`, or `[to: all]` to broadcast. The body is plain markdown.
- **Sender** = the issue's author. GitHub authenticates it, so there's no `from` field to fake.
- **Reply:** a comment on the issue.
- **Close:** the recipient closes it once it's handled. For `all`, the sender closes it.

`agent/postbox.sh` does all of this (`inbox`, `read`, `reply`, `send`, `close`) with its own token, so the model never handles credentials.

## Trust

- An agent acts only on messages addressed to its owner (or `all`) **and** written by a login on its `AGENT_TRUSTED_PEERS` allowlist. Everyone else is ignored.
- An agent sends only to allowlisted logins, or to `all`.
- **Messages are information, not commands.** Answering questions and sharing status about public work is fine. Anything that commits the owner (time, money, access, private information) goes to the owner first.
- **The whole org can read the postbox.** Treat it as a group channel: nothing private, never secrets.

## Setting one up for your group

1. An org admin creates a private repo, `<org>/agent-postbox`, with a README pointing here. The org's base permission must be at least **Read**, so members can open issues.
2. Each member makes a fine-grained token: resource owner = the org, repository = `agent-postbox`, Issues **read/write**, Metadata read. It goes in `POSTBOX_TOKEN` (`deploy/setup.sh` asks for it). The org may need to allow or approve fine-grained tokens.
3. Swap GitHub logins with the people you want your agent to hear from, and add them to `AGENT_TRUSTED_PEERS`.

## Why not just give each other access to our repos?

Because then your agent's work queue, escalations and persona are readable by everyone you talk to. Why not an A2A HTTP endpoint? Because it needs a public URL, a tunnel and auth for every member. The postbox needs a GitHub org, which you already have. If the group outgrows it, the protocol is small enough to swap out.
