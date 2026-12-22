"""Rehearse a khive upgrade on a copy of the agent's real databases, before the running container is replaced.

  docker exec <running container> python3 /opt/agent/khive_rehearse.py copy \\
    | docker run --rm -i <new image> python3 /opt/agent/khive_rehearse.py check

copy writes a consistent copy of every khive database to stdout, as a tar. check opens that copy with this image's
khive, which migrates it, then makes sure no record went missing and the agent can still read its memory, messages and
tasks. It exits non-zero if not. The real databases are only read, and only counts are printed, never content.
tests/khive_smoke.py covers what khive does; this covers our data.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tarfile
import tempfile


def copy() -> None:
    src = pathlib.Path.home() / ".khive"
    with tempfile.TemporaryDirectory() as t, tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar:
        for n, db in enumerate(p for p in sorted(src.rglob("*.db")) if src / "backups" not in p.parents):
            out = pathlib.Path(t) / str(n)
            con = sqlite3.connect(db, timeout=60)
            con.execute("VACUUM INTO ?", (str(out),))
            con.close()
            tar.add(out, arcname=str(db.relative_to(src)))
            out.unlink()


def live(db: pathlib.Path) -> dict[str, set]:
    """The ids of every record that isn't deleted, by table."""
    con = sqlite3.connect(db)
    try:
        return {t: {r[0] for r in con.execute(f"SELECT id FROM {t} WHERE deleted_at IS NULL")} for t in ("notes", "entities")}
    finally:
        con.close()


def check() -> int:
    home = pathlib.Path(tempfile.mkdtemp())
    root = home / ".khive"
    root.mkdir(mode=0o700)
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
        tar.extractall(root)   # our own copy(), so no untrusted paths
    # the embedding model stays where it is; only the databases are the copy
    models = pathlib.Path.home() / ".lattice"
    if models.is_dir():
        (home / ".lattice").symlink_to(models)
    os.environ.update(HOME=str(home), KHIVE_NO_DAEMON="1", AGENT_PLACES=str(root / "places"))
    actor = os.environ.get("AGENT_KHIVE_ACTOR", "agent")
    dbs = sorted(root.rglob("khive.db"))   # not the .events.db khive keeps beside each
    if root / "khive.db" not in dbs:
        print("FAIL no khive.db in the copy")
        return 1
    before = {d: live(d) for d in dbs}
    fails = 0

    def say(name, ok, why=""):
        nonlocal fails
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {why}"), flush=True)
        fails += not ok

    p = subprocess.run(["kkernel", "exec", "--actor", actor, "--presentation", "agent", "--log", "error",
                        '[comm.inbox(status="unread", limit=30), gtd.tasks(limit=50), memory.recall(query="owner")]'],
                       cwd=home, capture_output=True, text=True, timeout=600)
    try:
        for r in json.loads(p.stdout.strip().splitlines()[-1])["results"]:
            say(f"{r['tool']} works on the agent's data", r.get("ok"), str(r.get("error"))[:300])
    except (ValueError, LookupError):
        say("khive opens the agent's databases", False, p.stderr[-400:])

    sys.dont_write_bytecode = True
    import place_memory as pm
    stores = [d.parent.name for d in dbs if d.parent.parent == root / "places"]
    shared = root / "slack/khive.db"
    if not stores and shared in dbs:   # the first start with a store per place moves these; try that on the copy too
        con = sqlite3.connect(shared)
        spaces = con.execute("SELECT DISTINCT namespace FROM notes WHERE kind = 'memory' AND deleted_at IS NULL").fetchall()
        con.close()
        moved = 0
        for n, (ns,) in enumerate(spaces):
            try:
                got = pm.move_in(shared, ns, lambda props, n=n: f"group-rehearsal-{n}")
                stores += got
                moved += sum(map(len, got.values()))
            except pm.MemoryFailed as ex:
                say("facts move to a store per place", False, ex)
        con = sqlite3.connect(shared)
        want = con.execute("SELECT count(*) FROM notes WHERE kind = 'memory' AND deleted_at IS NULL").fetchone()[0]
        con.close()
        say(f"all {want} shared facts move to a store per place", moved == want, f"{moved} moved")
    for n, store in enumerate(stores, 1):
        try:
            if facts := pm.listed(pm.db(store), pm.NS):   # a store can be empty: people ask the agent to forget things
                say(f"place {n} still recalls", bool(pm.recall(store, facts[0]["content"])), "nothing came back")
        except pm.MemoryFailed as ex:
            say(f"place {n} still recalls", False, ex)

    for d in dbs:
        after = live(d)
        for table, ids in before[d].items():
            gone = ids - after[table]
            say(f"{d.relative_to(root)}: all {len(ids)} {table} kept", not gone, f"{len(gone)} missing")
    return 1 if fails else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["copy"]:
        copy()
    elif sys.argv[1:] == ["check"]:
        sys.exit(check())
    else:
        sys.exit(__doc__)
