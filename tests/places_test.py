"""The memory policy: given a place, which stores it may use, or a refusal. Usage: python3 tests/places_test.py"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))
import places  # noqa: E402
from places import Place, Refused, access  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok   " if ok else "FAIL ") + name)
    fails += not ok


def refused(*a, **k):
    try:
        access(Place(*a, **k))
    except Refused:
        return True
    return False


a, b = access(Place("slack", "t1", "c1", "group")), access(Place("slack", "t1", "c2", "group"))
check("a group has a store and its own instructions, and reads the open places' memory",
      (a.own, a.orders, a.reads) == ("group-slack-t1-c1", "orders-slack-t1-c1", ("community-slack-t1",)))
o, o2 = access(Place("slack", "t1", "c1", "open")), access(Place("slack", "t1", "c2", "open"))
check("open places share a store but not instructions, and read nothing else", o.own == o2.own == "community-slack-t1" and o.orders != o2.orders and o.reads == ())
g, h = access(Place("slack", "t1", "c1", "group", True)), access(Place("slack", "t1", "c1", "open", True))
check("with an outsider there, either keeps to itself, and an open one apart from its closed days", (g.own, g.reads) == (a.own, ()) and (h.own, h.reads) == ("open-slack-t1-c1", ()))
check("another workspace has another community", access(Place("slack", "t2", "c1", "open")).own == "community-slack-t2")
d, e = access(Place("slack", "t1", "u1", "person")), access(Place("slack", "t1", "u1", "person", True))
check("a person has a store too, and sees only what's theirs in the open places' memory", (d.own, d.reads, d.only_theirs) == ("person-slack-t1-u1", ("community-slack-t1",), True)
      and not a.only_theirs)
check("an outsider alone has only their own", (e.own, e.reads) == (d.own, ()))
p = access(Place("a2a", "x", "pip", "peer"))
check("another agent has its own too", p.own == "peer-a2a-x-pip" and p.own != access(Place("a2a", "x", "pip", "group")).own != access(Place("a2a", "x", "Pip", "peer")).own)
check("two groups share nothing", not {a.own, a.orders} & {b.own, b.orders})
check("nor do the same ids on another platform or in another workspace",
      len({access(Place(*p, "group")).own for p in (("slack", "t1", "c1"), ("discord", "t1", "c1"), ("slack", "t2", "c1"))}) == 3)
odd = [("a", "b-c", "d"), ("a-b", "c", "d"), ("a", "b", "c-d"), ("a", "b_2d_c", "d"), ("a", "b", "../../x"), ("a", "b", "C"), ("a", "b", "c"),
       ("email", "example.com", "list@example.com"), ("a", "b", "ü"), ("a", "b", "c\n")]
names = [access(Place(*p, "group")).own for p in odd]
check("odd ids can't collide or leave their folder", len(set(names)) == len(odd) and all(re.fullmatch(r"[a-z0-9_-]+", n) for n in names))
check("an unknown kind of place is refused", refused("slack", "t1", "c1", "party") and refused("slack", "t1", "c1", "") and refused("slack", "t1", "c1", None))
check("so is one with something missing", refused("slack", "", "c1", "group") and refused("", "t1", "c1", "group") and refused("slack", "t1", "", "group"))
check("the policy knows nothing about any platform", not re.search(r"slack|discord|telegram|channel",
      "\n".join(l for l in re.sub(r'""".*?"""', "", (ROOT / "agent/places.py").read_text(), flags=re.S).splitlines() if "# " not in l), re.I))
sys.exit(1 if fails else 0)
