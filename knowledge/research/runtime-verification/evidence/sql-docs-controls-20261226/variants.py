"""Run each example that succeeded under other optimizer settings. The result multiset must not change."""
import json, re, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.dont_write_bytecode = True
from examples import probe
IMAGE, SRC, OUT = sys.argv[1:]
items = [x for x in json.loads(Path(SRC).read_text())["items"] if x["kind"] == "query" and x["result"] != "error"]
fx = json.loads(Path("fixtures.json").read_text())
SET = {"base": ("", ""), "again": ("", ""), "param": ("@{AUTO_PARAMETER='ON'} ", ""), "v1": ("", "1"), "v5": ("", "5"), "v9": ("", "9")}
with probe.Server(IMAGE) as server:
    db = server.database("vdb", fx["ddl"])
    for s in fx["dml"]: db.dml(s)
    def run(x):
        got = {}
        for name, (hint, version) in SET.items():
            sql = x["sql"]
            if hint and sql.lstrip().startswith("@{"): continue
            try: got[name] = sorted(json.dumps(r) for r in db.query(hint + sql, version=version).get("rows", []))
            except probe.grpc.RpcError as e: got[name] = "ERROR " + (e.details() or "")[:140]
        return x, got
    with ThreadPoolExecutor(4) as pool: done = list(pool.map(run, items))
Path(OUT).write_text(json.dumps([{**{k: x[k] for k in ("file", "line", "k", "sql")}, "got": g} for x, g in done], ensure_ascii=False))
print("examples", len(done))
for x, g in done:
    if g["base"] != g["again"]: continue
    bad = [n for n in g if g[n] != g["base"]]
    if bad: print(f"{x['file']}:{x['line']}.{x['k']} {bad} {' '.join(x['sql'].split())[:200]} | base {str(g['base'])[:150]} | {bad[0]} {str(g[bad[0]])[:200]}")
print("unstable", [(x["file"], x["line"]) for x, g in done if g["base"] != g["again"]])
