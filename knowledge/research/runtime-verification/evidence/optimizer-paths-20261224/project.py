"""Project local, per-statement JSON captures into compact, replayable files."""
import csv
import hashlib
import json
from pathlib import Path
import sys

from cases import LOADS, cases

ENGINES = {"omni": "2026.r5.2", "managed": "managed"}
REPEATED = ("apply", "array", "any", "correlated", "subset")
METADATA = ("scan_target", "scan_type", "Full scan", "call_type", "iterator_type",
            "execution_method", "scan_method", "join_type", "scalar_aggregate")


def canonical(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def shape(stats):
    nodes = stats["queryPlan"]["planNodes"]
    indexes = {i: n for i, n in enumerate(nodes) if n["kind"] == "RELATIONAL"}
    positions = {i: j for j, i in enumerate(indexes)}
    rows = []
    for i, n in indexes.items():
        assert n.get("index", 0) == i
        meta = n.get("metadata", {})
        row = [n["displayName"], {k: meta[k] for k in METADATA if k in meta}, []]
        for link in n.get("childLinks", []):
            child, role = link.get("childIndex", 0), link.get("type", "")
            if child in positions:
                row[2].append([role, positions[child]])
            elif role in ("Seek Condition", "Residual Condition", "Split Range"):
                row[2].append([role, nodes[child].get("shortRepresentation", {}).get("description", "")])
        rows.append(row)
    return rows


def detail(stats):
    scans = [n for n in stats["queryPlan"]["planNodes"]
             if n.get("metadata", {}).get("scan_target") == "Details"]
    if not scans:
        return None, None
    scan, = scans
    metrics = scan["executionStats"]
    return (metrics["scanned_rows"]["total"], metrics.get("Seek Count", {}).get("total"))


def identity(store, obj):
    key = canonical(obj)
    return store.setdefault(key, len(store))


def timings(text):
    value, unit = text.split()
    assert unit == "msecs", text
    return value


def project(src, dest):
    # No cloud calls. The source directory holds the private exports from
    # separate PLAN and PROFILE reads, with per-load package metadata.
    graphs, results, loads = {}, {}, []
    with (dest / "matrix.csv").open("w", newline="") as file:
        out = csv.writer(file, lineterminator="\n")
        out.writerow("engine load sql request sample effective plan profile rows_scanned "
                     "details_scanned details_seeks result rows_returned cpu_ms".split())
        for engine, folder in ENGINES.items():
            for load in LOADS:
                directory = src / folder
                info = json.loads((directory / (load + ".json")).read_text())
                assert info["profile"] == load and info["engine"] == folder
                names = [f"{v}-{k}" for v in range(1, 10) for k, _, _ in cases()]
                names += [f"repeat-{i}-{k}" for i in range(5) for k in REPEATED]
                times = []
                for stem in names:
                    raw = json.loads((directory / (load+"-raw") / (stem+".json")).read_text())
                    times.append(raw["at"])
                    q = raw["profile"]["queryStats"]
                    assert q["optimizer_statistics_package"] == info["package"]
                    rep = stem.startswith("repeat-")
                    sample = int(stem.split("-")[1]) + 1 if rep else 0
                    plan = None if rep else identity(graphs, shape(raw["plan"]))
                    profile = identity(graphs, shape(raw["profile"]))
                    result = identity(results, digest(sorted(raw["data"], key=canonical)))
                    assert int(q["rows_returned"]) == len(raw["data"])
                    out.writerow([engine, load, raw["case"], raw["version"], sample,
                                  q["optimizer_version"], plan, profile, q["rows_scanned"],
                                  *detail(raw["profile"]), result, q["rows_returned"], timings(q["cpu_time"])])
                loads.append(dict(engine=engine, load=load, counts=info["counts"], package=info["package"],
                                  first=min(times), last=max(times), sdk=info["sdk"], python=info["python"]))
    for name, data in (("plans", graphs), ("results", results)):
        (dest / (name + ".json")).write_text("[\n" + ",\n".join(data) + "\n]\n")
    (dest / "loads.json").write_text(json.dumps(loads, indent=2) + "\n")


if __name__ == "__main__":
    project(Path(sys.argv[1]), Path(sys.argv[2]))
