"""Replay the archived checks using only the Python standard library."""

import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path

from cases import expected, matrix, seed, seed_digest, statement
from project import ENGINES, EXCERPTS, project

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / name).read_bytes())


def access(row, graph):
    """Check the observed counts against the fixture, independent of graph IDs."""
    kind, phase, method = row["kind"], int(row["phase"]), row["method"]
    size, start, v = (int(row[k]) for k in ("size", "start", "requested"))
    outer = kind == "left"
    if method == "auto":
        use_hash = (not phase or v <= 4) if outer else not phase and v >= 5
    else:
        use_hash = method == "hash"
    names = [n for _, n, _, _ in graph]
    by_index = {i: meta for i, name, meta, _ in graph if name == "Scan" and meta["scan_type"] != "BatchScan"}
    assert ("Hash Join" in names) == use_hash
    assert ("Distributed Outer Apply" in names) == (outer and not use_hash)
    assert ("Distributed Cross Apply" in names) == (not outer and not use_hash)
    assert len(by_index) == 2 and len(set(i for i, *_ in graph)) == len(graph)
    for _, _, _, links in graph:
        assert all(dst in {i for i, *_ in graph} for _, dst in links)
    nodes = [int(row["node1"]), int(row["node2"])]
    assert list(by_index) == nodes
    assert [by_index[i]["scan_target"] for i in nodes] == [row["target1"], row["target2"]]
    assert (row["target1"], int(row["read1"]), int(row["exec1"])) == ("Visit", size, 1)
    if use_hash or not phase:
        assert by_index[nodes[1]]["Full scan"] == "true"
        executions = 1 if use_hash else size
        second = ("Visit", 8192 * executions, executions)
    else:
        assert by_index[nodes[1]].get("Full scan") != "true"
        second = ("ByTenantTick", size * (4 if start == 2048 or kind == "window" else 2048), size)
    assert (row["target2"], int(row["read2"]), int(row["exec2"])) == second
    assert size + second[1] == int(row["rows_scanned"])


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    run = read("run.json")
    assert len(seed()) == run["seed_rows"] == 8192 and seed_digest() == run["seed_sha256"]
    assert run["managed"]["database_absent"] and run["managed"]["inventory_matches"] and run["omni"]["removed"]
    phases = run["managed"]["packages"]
    for phase in phases:
        assert datetime.fromisoformat(phase["pinned"]) <= datetime.fromisoformat(phase["verified"])
        elapsed = datetime.fromisoformat(phase["first_pair_complete"]) - datetime.fromisoformat(phase["visible"])
        assert elapsed.total_seconds() >= run["statistics"]["minimum_wait_seconds"]
    packages = {"managed": [p["package"] for p in phases], "omni": run["omni"]["packages"]}
    assert all(len(set(v)) == 2 and all(x.startswith("analyze_") for x in v) for v in packages.values())
    plans = read("plans.json")
    assert len(plans) == 8
    with (ROOT / "matrix.csv").open(newline="") as f:
        raw = list(csv.DictReader(f))
    rows = {}
    for r in raw:
        key = (r["engine"], int(r["phase"]), r["kind"], int(r["start"]), int(r["size"]),
               r["method"], int(r["requested"]))
        assert key not in rows
        rows[key] = r
    assert len(rows) == 432
    all_graphs = set()
    excerpts = set()
    for phase in (0, 1):
        cases = list(matrix(phase))
        assert len(set(cases)) == len(cases) == run["conditions_per_phase"] == 108
        for case in cases:
            kind, start, size, method, version = case
            sql = statement(*case[:-1])
            peers = []
            for engine in ENGINES:
                key = (engine, phase, *case)
                row = rows[key]
                assert row["sql_sha256"] == hashlib.sha256(sql.encode()).hexdigest()
                assert row["package"] == packages[engine][phase] and int(row["effective"]) == version
                assert row["plan"] == row["profile"]
                graph = int(row["plan"])
                all_graphs.add(graph)
                assert [int(row[k]) for k in ("pairs", "lhs", "rhs")] == expected(kind, start, size)[0]
                access(row, plans[graph])
                peers.append({k: v for k, v in row.items() if k not in ("engine", "package")})
                if (start, size) == (0, 104) and (phase, kind, method, version) in EXCERPTS:
                    excerpts.add(key)
            assert peers[0] == peers[1]
    assert all_graphs == set(range(len(plans))) and len(excerpts) == 16
    for line in (ROOT / "samples.jsonl").read_text().splitlines():
        sample = json.loads(line)
        key = (sample["engine"], sample["phase"], *sample["case"])
        excerpts.remove(key)
        assert sample["sql"] == statement(*sample["case"][:-1])
        assert list(rows[key].values())[8:] == list(map(str, project(sample, plans)))
    assert not excerpts and len(plans) == 8
    print("216 paired conditions, 432 PLAN and PROFILE projections, 8 graphs, 16 excerpts verified")


if __name__ == "__main__":
    main()
