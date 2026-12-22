"""Which memory a place may use. The one policy for every way people reach the agent outside the owner's own chats.

The rule: a place may read another compartment only if everyone who can see its answers could already see that
compartment. The place decides, never the person talking or the model. A front end (Slack, say) works out from its own
platform what the place is and describes it as a Place; access() answers with the stores it may use, or refuses.
Nothing here knows about any platform.

A store is a khive database of its own (place_memory.py), because khive isolates by database: within one database, any
record can be read or deleted by id whatever its namespace. The agent's own memory for the owner isn't a store and no
place can reach it.
"""
import re
from dataclasses import dataclass


class Refused(Exception):
    """This place isn't one the agent may answer in."""


@dataclass(frozen=True)
class Place:
    transport: str   # how people reach it, e.g. "slack"
    boundary: str    # the workspace, server or domain that ids belong to
    id: str          # the place itself, within that boundary
    kind: str        # what it is; see access()
    outsiders: bool = False   # someone there can't see everything the boundary's members can: a guest, say


@dataclass(frozen=True)
class Access:
    own: str                      # the store it reads, adds to and forgets from. Open places in one boundary share one
    orders: str                   # The owner's instructions for this place: shown to the model, never in its tools' reach
    reads: tuple[str, ...] = ()   # other stores it may read
    only_theirs: bool = False     # and from those, only facts about nobody in particular or about the person there


def key(*parts: str) -> str:
    """A store's name, safe as a folder. Anything but a-z and 0-9 is written as _hex_, so two places can't share one."""
    out = []
    for p in parts:
        if not p or len(p) > 100:
            raise Refused("a place needs a transport, a boundary and an id")
        out.append(re.sub(r"[^a-z0-9]", lambda m: f"_{ord(m[0]):x}_", p))
    return "-".join(out)


def every(p: Place) -> list[str]:
    """Every store that may hold something said in a place, whatever kind it is now or used to be. For the owner's eyes."""
    ids = (p.transport, p.boundary, p.id)
    return [*(key(k, *ids) for k in ("orders", "group", "open", "person", "peer")), key("community", *ids[:2])]


def access(p: Place) -> Access:
    ids = (p.transport, p.boundary, p.id)
    orders, community = key("orders", *ids), key("community", *ids[:2])
    if p.kind == "peer":    # one other agent: what's said there stays there
        return Access(own=key("peer", *ids), orders=orders)
    if p.kind == "group":   # a closed set of people: what's said there stays there, but they can all see the open places
        return Access(own=key("group", *ids), orders=orders, reads=() if p.outsiders else (community,))
    if p.kind == "person":  # one person, alone with the agent. Nobody else is there to see them ask, so no looking up other people
        return Access(own=key("person", *ids), orders=orders, reads=() if p.outsiders else (community,), only_theirs=True)
    if p.kind == "open":    # any member can walk in and read it. A guest can't see the others, so then it keeps to itself, in
        return Access(own=key("open", *ids) if p.outsiders else community, orders=orders)   # a store apart from its closed days
    raise Refused(f"not a kind of place the agent knows: {p.kind!r}")
