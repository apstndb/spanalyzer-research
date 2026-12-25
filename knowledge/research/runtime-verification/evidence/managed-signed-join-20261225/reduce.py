"""Reduce private runs of signed.py, normal.py and right.py to compact lines, one per observation.

Usage: reduce.py OUT NAME=SIGNED.jsonl,NORMAL.jsonl,RIGHT.jsonl...
OUT/results.jsonl keeps every line of the first target. OUT/differences.jsonl keeps the lines of the other targets that
are not identical, under the target name. OUT/capture.json keeps the times, runtimes and digests of each target.
OUT/delete-trees.jsonl groups PROFILE deletes by their ordered relational operator names.
It omits scalar links, metadata and statistics. Error messages, session data and full plans stay private.
"""
import hashlib
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")

SCANS = ("scanned_rows", "rows")


def text(node):
    return node.get("shortRepresentation", {}).get("description", "")


def trace(stats):
    """Name the stored columns in each condition, and say where the plan evaluates it.

    A variable is followed through its definitions, including the batch that an apply join sends to the other side.
    L is the left table under any of its names, and R is the right table. A delete scans its table twice under one name,
    so its Id variables keep their original names. So does a variable whose definition has no description.
    """
    nodes = stats["queryPlan"]["planNodes"]
    assert [n.get("index", 0) for n in nodes] == list(range(len(nodes)))
    defined = {}
    side = lambda name: "R" if name in ("R", "RW") else "L" if re.fullmatch(r"L|[DXY]\d+", name) else None
    for n in nodes:
        scan = n.get("metadata", {}).get("scan_target", "") if n["displayName"] == "Scan" else ""
        for link in n.get("childLinks", []):
            child = nodes[link.get("childIndex", 0)]
            if link.get("variable") and child["kind"] == "SCALAR":
                value = text(child)
                if not value or value == "Id" and re.fullmatch(r"[DXY]\d+", scan):
                    continue
                if scan and re.fullmatch(r"\w+", value):
                    value = f"{side(scan)}.{value}" if side(scan) else f"{scan}.Batch.{value}"
                defined[link["variable"]] = value

    def resolve(value, depth=0):
        def one(match):
            name = match[1]
            if name in defined and depth < 12:
                return resolve(defined[name], depth + 1)
            head, _, last = name.rpartition(".")
            if head in defined and depth < 12:
                return resolve(defined[head] + "." + last, depth + 1)
            return match[0]
        return re.sub(r"\$([A-Za-z_][\w.']*)", one, value)

    where = []
    for n in nodes:
        for link in n.get("childLinks", []):
            kind = link.get("type", "")
            if kind not in ("Residual Condition", "Seek Condition", "Condition"):
                continue
            below = n if n["displayName"] == "Scan" else next(
                (c for c in (nodes[x.get("childIndex", 0)] for x in n["childLinks"]) if c["displayName"] == "Scan"), None)
            table = below and side(below["metadata"]["scan_target"])
            place = f"{table} scan" if table else n["displayName"]
            value = resolve(text(nodes[link.get("childIndex", 0)]))
            where.append([place, kind.removesuffix(" Condition"), value.removeprefix("Function ").strip()])
    scans = {}
    for n in nodes:
        if n["displayName"] == "Scan" and side(n["metadata"]["scan_target"]):
            got = n.get("executionStats", {})
            scans.setdefault(side(n["metadata"]["scan_target"]), []).append(
                [int(got[k]["total"]) if k in got else None for k in SCANS])
    joins = [n["displayName"] + (" " + n["metadata"]["join_type"] if "join_type" in n.get("metadata", {}) else "")
             for n in nodes if re.search("Join|Apply", n["displayName"])]
    return {"version": stats["queryStats"]["optimizer_version"], "joins": joins, "where": where, "scans": scans}


def digest(stats):
    """Hash the whole plan without execution statistics, to compare two queries that name different columns."""
    nodes = [{k: v for k, v in n.items() if k != "executionStats"} for n in stats["queryPlan"]["planNodes"]]
    return hashlib.sha256(json.dumps(nodes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def operator_tree(stats):
    """Preserve the position of Serialize Result, which the join and scan summary discards."""
    nodes = stats["queryPlan"]["planNodes"]

    def visit(node):
        children = (nodes[e["childIndex"]] for e in node.get("childLinks", []))
        return (node["displayName"], *(visit(c) for c in children if c["kind"] == "RELATIONAL"))

    return visit(nodes[0])


def reduce(files, target, trees):
    lines, runs, runtimes = [], [], []
    for file in files:
        rows = [json.loads(line) for line in Path(file).read_text().splitlines()]
        assert (rows[0]["case"], rows[-1]["case"]) == ("start", "complete"), "incomplete run"
        assert len({(r["series"], r["case"]) for r in rows}) == len(rows)
        runs.append({"started": rows[0]["at"], "finished": rows[-1]["at"], "source_sha256": rows[0]["source_sha256"]})
        runtimes.append(rows[0]["runtime"])
        for r in rows[1:-1]:
            out = {k: r[k] for k in ("series", "case", "sql", "select", "error", "rows", "state", "before", "after") if r.get(k) is not None}
            if r.get("version"):
                out["requested"] = r["version"]
            if "stats" in r:
                out["plan"] = trace(r["stats"])
                if r["sql"].endswith((" WHERE IEEE_DIVIDE(1.0, l.F) < 0", " WHERE IEEE_DIVIDE(1.0, r.F) < 0")):
                    out["plan"]["nodes_sha256"] = digest(r["stats"])
            if r.get("chosen"):
                out["chosen"] = r["chosen"]["rows"]
                out["select_plan"] = trace(r["chosen"]["stats"])
            if r.get("dml"):
                out["dml_plan"] = trace(r["dml"])
                out["deleted"] = int(r["dml"]["rowCountExact"])
                tree = operator_tree(r["dml"])
                trees.setdefault(tree, {}).setdefault(target, []).append(r["case"])
            assert r.get("sent", 1) == 1
            lines.append(json.dumps(out, separators=(",", ":"), sort_keys=True))
    assert all(r == runtimes[0] for r in runtimes), "one target mixes runtimes"
    return runtimes[0], runs, "\n".join(lines) + "\n"


def main():
    out, results, capture, differences = Path(sys.argv[1]), None, {"targets": {}}, []
    trees = {}
    for argument in sys.argv[2:]:
        name, files = argument.split("=", 1)
        assert name not in capture["targets"]
        runtime, runs, lines = reduce(files.split(","), name, trees)
        results = results or lines
        for number, (a, b) in enumerate(zip(results.splitlines(), lines.splitlines(), strict=True)):
            if a != b:
                differences.append(json.dumps({"target": name, "line": number, "record": json.loads(b)},
                                              separators=(",", ":"), sort_keys=True))
        capture["targets"][name] = {"runtime": runtime, "runs": dict(zip(("signed.py", "normal.py", "right.py"), runs, strict=True)),
                                    "output_sha256": hashlib.sha256(lines.encode()).hexdigest()}
    shapes = "".join(json.dumps({"tree": tree, "cases": cases}, separators=(",", ":")) + "\n"
                     for tree, cases in trees.items())
    assert not re.search(r"projects/|instances/|databases/|sessions/|[\w.+-]+@[\w-]+\.\w", results + shapes + "".join(differences) + json.dumps(capture))
    (out / "results.jsonl").write_text(results)
    (out / "differences.jsonl").write_text("".join(d + "\n" for d in differences))
    (out / "delete-trees.jsonl").write_text(shapes)
    (out / "capture.json").write_text(json.dumps(capture, indent=1) + "\n")
    print("statements", len(results.splitlines()), "bytes", len(results), "differences", len(differences))


if __name__ == "__main__":
    main()
