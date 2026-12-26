"""Reduce complete captures to observations and distinct plans.

Usage: python3 -B reduce.py OUT_DIR TARGET=MAIN.jsonl.gz,EXTRA.jsonl.gz...   The first target is the managed run.
plans.json holds each distinct plan once: its operator tree and its conditions, with every variable followed to a stored column.
results.jsonl holds one line per distinct outcome of a case and names the targets that share it. nodes is a digest of the ordered plan
nodes without executionStats. auto_package names the targets that reported a generated statistics package. Package names are dropped.
"""
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")
CONDITIONS = ("Residual Condition", "Seek Condition", "Condition", "Split Range")
KEY = ("suite", "seed", "hint_at", "form", "side", "col", "hint", "version")
VAR = re.compile(r"\$([A-Za-z_][\w.']*)")


def description(node):
    return node.get("shortRepresentation", {}).get("description", "")


def variables(nodes):
    """Variable -> definition, where a scan column becomes L.col, R.col or a field of a batch."""
    out = {}
    for n in nodes:
        scan = n["metadata"]["scan_target"] if n["displayName"] == "Scan" else ""
        for link in n.get("childLinks", []):
            if not link.get("variable"):
                continue
            value = description(nodes[link.get("childIndex", 0)])
            if scan:
                assert re.fullmatch(r"\w+", value), value
                value = f"{scan}.Batch.{value}" if scan.startswith("$") else f"{scan}.{value}"
            assert out.setdefault(link["variable"], value) == value, ("redefined", link["variable"])
    return out


def resolve(value, defs, depth=0):
    assert depth < 30, value

    def one(m):
        if m[1] in defs:
            return resolve(defs[m[1]], defs, depth + 1)
        head, _, last = m[1].rpartition(".")  # v2.Batch.F, where v2.Batch := $v1 and v1.F := $F
        assert head in defs, ("unresolved", m[1])
        return resolve(defs[head] + "." + last, defs, depth + 1)
    return VAR.sub(one, value)


def plan(nodes):
    """Operator tree and conditions. Each condition says where it runs and whether a Limit consumes its output."""
    assert [n.get("index", 0) for n in nodes] == list(range(len(nodes)))
    defs = variables(nodes)
    kids = {i: [l.get("childIndex", 0) for l in n.get("childLinks", []) if nodes[l.get("childIndex", 0)]["kind"] == "RELATIONAL"]
            for i, n in enumerate(nodes)}
    parent = {k: i for i, ks in kids.items() for k in ks}

    def name(i):
        n = nodes[i]
        return "Scan " + ("$batch" if n["metadata"]["scan_target"].startswith("$") else n["metadata"]["scan_target"]) if n["displayName"] == "Scan" else n["displayName"]

    def tree(i):
        return [name(i), *map(tree, kids[i])]

    def limited(i):
        while i in parent:
            i = parent[i]
            if nodes[i]["displayName"] == "Limit":
                return True
        return False

    found = []
    for i, n in enumerate(nodes):
        at = name(next(k for k in kids[i] if nodes[k]["displayName"] == "Scan")) if n["displayName"] == "Filter Scan" else name(i)
        for link in n.get("childLinks", []):
            if link.get("type", "") in CONDITIONS:
                raw = description(nodes[link.get("childIndex", 0)])
                assert raw
                # The Bloom filter stands for a set of keys and has no description of its own.
                source = resolve(raw.replace("$existence_filter", "true"), defs)
                assert not set(re.findall(r"([A-Za-z_]\w*)\.\w", source)) - {"L", "R"}, source
                found.append({"at": at, "kind": link["type"], "raw": raw, "source": source, "below_limit": limited(i)})
    return {"tree": tree(0), "conditions": found}


def scans(nodes):
    count = lambda n, k: int(n["executionStats"][k]["total"]) if k in n.get("executionStats", {}) else None
    return [[n["metadata"]["scan_target"], count(n, "scanned_rows"), count(n, "rows")]
            for n in nodes if n["displayName"] == "Scan" and n["metadata"]["scan_target"] in ("L", "R")]


def observations(suite, file, plans):
    lines = [json.loads(line) for line in gzip.open(file, "rt")]
    assert (lines[0]["kind"], lines[-1]["kind"]) == ("start", "complete"), "incomplete capture"
    pairs = {}
    for r in lines:
        if r["kind"] == "case":
            key = tuple({"suite": suite, "hint_at": "join", **r}[k] for k in KEY)
            assert r["mode"] not in pairs.setdefault(key, {}), key
            pairs[key][r["mode"]] = r
    for key, both in pairs.items():
        p, q = both["PLAN"], both["PROFILE"]
        assert p["sql"] == q["sql"] and p["expected"] == q["expected"]
        row = {"sql": q["sql"]}
        if "error" in p or "error" in q:
            # An error that a retry can clear is no evidence of a rejection.
            assert p.get("error") == q.get("error") == "INVALID_ARGUMENT" and p["message"] == q["message"], (key, p.get("error"), q.get("error"))
            row.update(error=q["error"], message=q["message"])
        else:
            stats = q["result"]["stats"]
            bare = [plan(x["result"]["stats"]["queryPlan"]["planNodes"]) for x in (p, q)]
            assert "rows" not in p["result"]
            text = json.dumps(bare[1], separators=(",", ":"))
            digest = hashlib.sha256(text.encode()).hexdigest()[:12]
            assert plans.setdefault(digest, bare[1]) == bare[1]
            strip = [[{k: v for k, v in n.items() if k != "executionStats"} for n in x["result"]["stats"]["queryPlan"]["planNodes"]] for x in (p, q)]
            package = stats["queryStats"]["optimizer_statistics_package"]
            assert not package or package.startswith("auto_"), "unexpected package"
            nodes = hashlib.sha256(json.dumps(strip[1], sort_keys=True).encode()).hexdigest()[:16]
            row.update(package=bool(package), nodes=nodes, rows=sorted(q["result"].get("rows", [])), plan=digest, plan_mode_agrees=strip[0] == strip[1],
                       effective=stats["queryStats"].get("optimizer_version"), scans=scans(stats["queryPlan"]["planNodes"]))
            assert int(stats["queryStats"]["rows_returned"]) == len(row["rows"])
        yield key, row
    signs = [[r["when"], r["table"], [x[1:] for x in r["result"]["rows"]]] for r in lines if r["kind"] == "stored"]
    types = {r["col"]: [f["type"]["code"] for f in r["result"]["metadata"]["rowType"]["fields"]] for r in lines if r["kind"] == "type"}
    # SQL equality cannot tell the two zeros apart. Retain the reciprocal as well as the value and type.
    plus_zero = {r["col"]: r["result"]["rows"] for r in lines if r["kind"] == "type"}
    yield None, {"plus_zero": plus_zero, "runtime": lines[0]["runtime"], "started": lines[0]["at"], "finished": lines[-1]["at"], "stored": signs, "types": types,
                 "sources": {**lines[0].get("sources", {}), **{k.removesuffix("_sha256") + ".py": v for k, v in lines[0].items() if k.endswith("_sha256")}}}


def main():
    out, plans, cases, capture = Path(sys.argv[1]), {}, {}, {"targets": {}}
    names = []
    for arg in sys.argv[2:]:
        target, files = arg.split("=")
        assert target not in names, target
        names.append(target)
        for suite, file in zip(("main", "extra"), files.split(","), strict=True):
            for key, row in observations(suite, file, plans):
                if key is None:
                    capture["targets"].setdefault(target, {})[suite] = row
                else:
                    cases.setdefault(key, {})[target] = row
    lines = []
    for key, seen in cases.items():
        assert list(seen) == names, key
        groups, auto = {}, [t for t, row in seen.items() if row.pop("package", False)]
        for target, row in seen.items():
            groups.setdefault(json.dumps(row), []).append(target)
        for row, targets in groups.items():
            item = {**dict(zip(KEY, key)), "targets": targets, "auto_package": [t for t in auto if t in targets], **json.loads(row)}
            lines.append(json.dumps(item, separators=(",", ":")) + "\n")
    entries = (f"{json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in sorted(plans.items()))
    outputs = {"results.jsonl": "".join(lines), "plans.json": "{\n" + ",\n".join(entries) + "\n}\n"}
    capture["files"] = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in outputs.items()}
    outputs["capture.json"] = json.dumps(capture, indent=1) + "\n"
    # Reject resource paths or email addresses before creating any public output, including server error text.
    for text in outputs.values():
        assert not re.search(r"projects/|instances/|databases/|sessions/|/Users/|/home/|[\w.+-]+@[\w-]+\.\w", text)
    for name, text in outputs.items():
        (out / name).write_bytes(text.encode())


if __name__ == "__main__":
    main()
