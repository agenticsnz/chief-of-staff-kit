"""A fake kkernel for tests, with khive's habits: each database is separate, but within one, ids are looked up across
namespaces. A database is a JSON file at its path. Set an instance as subprocess.run in the module under test, or run this
file as kkernel. tests/khive_smoke.py checks the real one."""
import calendar
import json
import math
import pathlib
import subprocess
import sys
import tempfile
import time
import uuid


class FakeKhive:
    def __init__(self):
        self.runs, self.down = [], set()
        self.main = str(pathlib.Path(tempfile.mkdtemp()) / "main.db")

    def rows(self, path):
        p = pathlib.Path(path)
        return json.loads(p.read_text()) if p.exists() else {}

    def __call__(self, cmd, **kw):
        self.runs.append((cmd, kw))
        path = cmd[cmd.index("--db") + 1] if "--db" in cmd else self.main   # without one, it's the agent's own
        if any(d in path for d in self.down):
            return subprocess.CompletedProcess(cmd, 1, "", "can't open the database")
        rows, out = self.rows(path), ""
        if cmd[1:3] == ["db", "import-notes"]:
            for r in map(json.loads, pathlib.Path(cmd[-1]).read_text().splitlines()):
                rows.setdefault(r["full_id"], r)
        elif cmd[1] == "exec":
            ns = cmd[cmd.index("--namespace" if "--namespace" in cmd else "--actor") + 1]
            out = json.dumps({"results": [self.verb(rows, ns, op["tool"], op["args"]) for op in json.loads(cmd[-1])]})
        pathlib.Path(path).write_text(json.dumps(rows))
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def verb(self, rows, ns, verb, a):
        here = sorted((r for r in rows.values() if r["namespace"] == ns and r["kind"] == "memory"), key=lambda r: r["created_at"], reverse=True)
        if verb == "memory.remember":
            i, now = str(uuid.uuid4()), time.time_ns()
            rows[i] = {"id": i, "full_id": i, "content": a["content"], "properties": a["properties"], "salience": a.get("salience", 0.3), "decay_factor": a.get("decay_factor", 0.02), "namespace": ns, "kind": "memory",
                       "created_at": time.strftime("%FT%T", time.gmtime(now // 10**9)) + f".{now % 10**9:09}Z"}
            return {"ok": True, "result": {"id": i[:8]}}
        if verb == "memory.recall":
            return {"ok": True, "result": here[:a["limit"]]}
        if verb == "list":
            page = here[a.get("offset", 0):][:min(a["limit"], 500)]
            return {"ok": True, "result": {"items": page, "has_more": a.get("offset", 0) + len(page) < len(here)}}
        if verb == "create":   # a keyed entity: the same key gives back the one that's there
            held = next((r for r in rows.values() if r.get("key") == a["key"]), None)
            i = held["id"] if held else str(uuid.uuid4())
            rows.setdefault(i, {"id": i, "full_id": i, "kind": a["kind"], "key": a["key"], "name": a["name"], "namespace": ns, "created_at": "", "links": []})
            return {"ok": True, "result": {"id": i[:8], "created": not held}}
        if verb == "memory.prune" and a["namespace"] == ns:
            old = [r["id"] for r in here if r["salience"] * math.exp(-r["decay_factor"] * (time.time() - calendar.timegm(time.strptime(r["created_at"][:19], "%Y-%m-%dT%H:%M:%S"))) / 86400)
                   < a["min_effective_salience"]]
            for i in old:
                del rows[i]
            return {"ok": True, "result": {"pruned": len(old)}}
        if verb == "link" and a["relation"] == "supersedes":   # khive needs the namespace for this one
            if a.get("namespace") != ns or not all(any(i.startswith(a[k]) for i in rows) for k in ("source_id", "target_id")):
                return {"ok": False, "error": "not found"}
            return {"ok": True, "result": {}}
        if verb in ("link", "neighbors"):
            to = next((r for r in rows.values() if r.get("key") == a.get("target_id", a.get("id"))), None)
            if not to:
                return {"ok": False, "error": "entity not found"}
            if verb == "link":
                to["links"].append(next(i for i in rows if i.startswith(a["source_id"])))
                return {"ok": True, "result": {}}
            return {"ok": True, "result": {"neighbors": [{"id": i, "kind": "memory"} for i in to["links"] if i in rows][:a["limit"]]}}
        if verb == "gtd.tasks":
            open_ = [r for r in rows.values() if r["kind"] == "task" and r.get("status") not in ("done", "cancelled") and set(a.get("tags", [])) <= set(r.get("tags", []))]
            return {"ok": True, "result": open_[:a["limit"]]}
        if verb == "gtd.assign":
            i = str(uuid.uuid4())
            rows[i] = {"id": i, "full_id": i, "kind": "task", "namespace": ns, "created_at": time.strftime("%FT%TZ", time.gmtime()), **a}
            return {"ok": True, "result": {"id": i[:8], "full_id": i}}
        if verb in ("gtd.complete", "gtd.transition"):
            rows[a["id"]]["status"] = a.get("status", "done")
            return {"ok": True, "result": {}}
        full = next((i for i in rows if i.startswith(a["id"])), None)
        if not full:
            return {"ok": False, "error": "not found"}
        return {"ok": True, "result": rows[full] if verb == "get" else rows.pop(full) and {"deleted": True}}


if __name__ == "__main__":
    done = FakeKhive()(["kkernel", *sys.argv[1:]])
    print(done.stdout or done.stderr)
    sys.exit(done.returncode)
