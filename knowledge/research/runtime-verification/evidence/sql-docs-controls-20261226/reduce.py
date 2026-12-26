"""Reduce private runs of the documentation checks to one line per observation.

Usage: reduce.py OUT RUNS_DIR MANAGED.jsonl
RUNS_DIR holds NAME-6.3.json and NAME-5.2.json as written by examples.py, tables.py and limits.py, follow_up-*.jsonl and
variants-6.3.json. MANAGED.jsonl is the managed run of follow_up.py. OUT/results.jsonl holds Omni 2026.r6.3 and the managed run.
OUT/differences.jsonl holds the lines of Omni 2026.r5.2 that differ from 2026.r6.3.
"""
import hashlib
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")
BUILDS = ("6.3", "5.2")
MISSING = re.compile(r"not found|Unrecognized name|does not exist|Failed to find", re.I)


def kind(item):
    """Sort a failed example by what the page and the message say. The rest needs a reader."""
    if re.search(r"error|fail|invalid|not (allowed|supported|valid)|produces an", item["note"], re.I):
        return "documented"
    return "missing object" if MISSING.search(item["error"]) else "other"


def example(item):
    row = {"series": "example", "case": f"{item['file']}:{item['line']}.{item['k']}", "heading": item["heading"], "result": item["result"],
           "printed": bool(item["table"]), "sql_sha256": hashlib.sha256(item["sql"].encode()).hexdigest()[:16]}
    if item["result"] == "error":
        code, _, message = item["error"].partition(": ")
        return {**row, "code": code, "message": message.split("\n")[0].split("\\n")[0][:160], "failure": kind(item)}
    if item["table"] and not item["result"].startswith("match"):
        cut = lambda rows: [[c[:80] for c in r] for r in rows[:3]]
        return {**row, "documented": [item["table"][0], cut(item["table"][1])], "returned": [item["names"], cut(item["actual"])]}
    return row


def omni(runs, build):
    read = lambda name: json.loads((runs / f"{name}-{build}.json").read_text())
    examples, tables, limits = read("examples"), read("tables"), read("limits")
    rows = [example(x) for x in examples["items"] if x["kind"] == "query"]
    rows += [{"series": "value table", "case": f"{x['f']}({', '.join(x['args'])}) {i}", **{k: x[k] for k in ("doc", "literal", "param", "ok")}}
             for i, x in enumerate(tables["values"])]
    rows += [{"series": "type table", "case": f"{x['f']} {' '.join(x['in'])}", "doc": x["doc"], "returned": x["got"], "ok": x["ok"]}
             for x in tables["types"]]
    rows += [{**x, "series": "limit " + x["series"], "case": f"{x['case']} {x['n']}"} for x in limits["observations"]]
    follow = [json.loads(line) for line in (runs / f"follow_up-{build}.jsonl").read_text().splitlines()]
    return rows + follow_up(follow, "omni"), {"runtime": examples["runtime"], "finished": follow[-1]["at"]}


def follow_up(rows, target):
    """Name the target and keep retryinfo as the only trailer. The other names are transport details."""
    assert rows[-1]["case"] == "complete"
    kept = [{**r, "series": f"{target} {r['series']}"} for r in rows[:-1]]
    for r in kept:
        if "trailing" in r:
            r["trailing"] = [t for t in r["trailing"] if t == "google.rpc.retryinfo-bin"]
    return kept


def main():
    out, runs, managed = map(Path, sys.argv[1:])
    data, capture = {}, {"targets": {}}
    for build in BUILDS:
        rows, about = omni(runs, build)
        data[build] = {(r["series"], r["case"]): r for r in rows}
        assert len(data[build]) == len(rows), "repeated case"
        capture["targets"]["2026.r" + build] = {**about, "observations": len(rows)}
    first, second = data.values()
    assert first.keys() == second.keys()
    service = [json.loads(line) for line in managed.read_text().splitlines()]
    capture["targets"]["managed"] = {"finished": service[-1]["at"], "observations": len(service) - 1}
    variants = json.loads((runs / "variants-6.3.json").read_text())
    changed = [{"series": "variant", "case": f"{x['file']}:{x['line']}.{x['k']}", "stable": x["got"]["base"] == x["got"]["again"],
                "settings": [n for n, v in x["got"].items() if v != x["got"]["base"]],
                "got": {n: str(v)[:160] for n, v in x["got"].items() if n == "base" or v != x["got"]["base"]}}
               for x in variants if len({json.dumps(v) for v in x["got"].values()}) > 1]
    capture["variants"] = {"examples": len(variants), "changed": len(changed)}
    capture["sources"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parent.glob("*.py")) if p.name not in ("reduce.py", "verify.py")}

    def encode(rows):
        return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)

    outputs = {"results.jsonl": encode([*first.values(), *follow_up(service, "managed"), *changed]),
               "differences.jsonl": encode(second[k] for k in first if first[k] != second[k])}
    capture["files"] = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in outputs.items()}
    outputs["capture.json"] = json.dumps(capture, indent=1) + "\n"
    # Check all outputs before writing any of them. Server errors can include resource names.
    for name, text in outputs.items():
        if re.search(r"projects/|instances/|databases/|sessions/|/Users/|/home/|[\w.+-]+@[\w-]+\.\w", text):
            raise ValueError(f"Possible private path or email in {name}")
    for name, text in outputs.items():
        (out / name).write_bytes(text.encode())


if __name__ == "__main__":
    main()
