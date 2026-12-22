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
check("a group has a store and its own instructions, and reads nothing else",
      (a.own, a.orders, a.reads) == ("group-slack-t1-c1", "orders-slack-t1-c1", ()))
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
