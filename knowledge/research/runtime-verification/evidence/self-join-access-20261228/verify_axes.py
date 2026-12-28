"""Verify the self-join replay offline, optionally checking a fresh Omni CLI report."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from axes import AXES, CHECK, PAIRS, VERSIONS, cells, inputs, sha
from cases import expected, seed_digest
from project import ENGINES, shape
from verify import ROOT, access, read

SOURCES = (*ENGINES, "omni_cli")
SCANS = "node1 target1 read1 exec1 node2 target2 read2 exec2".split()
COUNTS = ["rows_scanned", *SCANS]
VALUES = ["pairs", "lhs", "rhs"]


def timestamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert t.utcoffset() is not None
    return t


def table(name):
    with (ROOT / name).open(newline="") as f:
        return list(csv.DictReader(f))


def packages(run):
    assert run["inputs"] == {name: sha(text) for name, text in inputs().items()}
    assert run["seed_json_sha256"] == seed_digest()
    seed = run["seed_check"]
    assert seed["sql_sha256"] == sha(CHECK) and seed["rows"] == 8192
    assert seed["unchanged_after_workload"] is True
    assert run["plan_query_stats_present"] is False
    assert run["fields"] == [{"name": name, "type": {"code": "INT64"}} for name in ("Pairs", "Lhs", "Rhs")]
    assert run["wait_after_freeze_seconds"] == 180
    assert run["versions"] == list(VERSIONS) and run["ordered_pairs"] == len(PAIRS) == 15
    cleanup = run["cleanup"]
    managed = cleanup["managed"]
    assert managed["database_absent"] and managed["inventory_matches"] and cleanup["omni"]["containers_removed"]
    result = {}
    for source in SOURCES:
        before = None
        assert len(run["phases"][source]) == 2
        for phase, rec in enumerate(run["phases"][source]):
            frozen = timestamp(rec["frozen_at"])
            if source == "omni_cli":
                package = rec["statistics_package"]
                assert rec["number"] == phase and rec["capture_after_freeze_us"] >= 180_000_000
                end = timestamp(rec["read_timestamp"])
            else:
                package = rec["package"]
                assert rec["phase"] == phase and rec["allow_gc"] is False and rec["seed_hash"] == seed["rows_sha256"]
                assert timestamp(rec["requested"]) <= timestamp(rec["ddl_done"]) <= timestamp(rec["visible"]) <= frozen
                work = rec["workload"]
                profile, plan = work["PROFILE"], work["PLAN"]
                assert profile["calls"] == plan["calls"] == 210
                assert frozen <= timestamp(rec["verified"]) <= timestamp(rec["capture_start"])
                start = timestamp(profile["first_request"])
                assert frozen + timedelta(seconds=180) <= timestamp(rec["capture_start"]) <= start
                end = timestamp(rec["checked_after"])
                assert start <= timestamp(profile["last_complete"]) <= timestamp(plan["first_request"])
                assert timestamp(plan["first_request"]) <= timestamp(plan["last_complete"]) <= end
                assert start <= timestamp(work["read_timestamp"]) <= timestamp(profile["last_complete"])
            assert before is None or before < frozen
            assert re.fullmatch(r"analyze_[0-9_]+UTC", package)
            assert phase == 0 or package != result[source, 0]
            result[source, phase] = package
            before = end
        if source == "managed":
            assert end <= timestamp(managed["drop_checked_at"]) <= timestamp(managed["verify_checked_at"])
    return result


def archive():
    # The Go digest comes from the capture. Recompute the independent JSON
    # digest here so replay needs no Spanner client or protobuf dependency.
    nodes = []
    for line in (ROOT / "axes-nodes.jsonl").read_text().splitlines():
        entry = json.loads(line)
        raw = entry["planNodes"]
        assert all("executionStats" not in node for node in raw)
        assert sha(json.dumps(raw, sort_keys=True, separators=(",", ":"))) == entry["json_sha256"]
        assert re.fullmatch("[0-9a-f]{64}", entry["protobuf_sha256"])
        nodes.append(entry)
    for key in ("protobuf_sha256", "json_sha256"):
        assert len({x[key] for x in nodes}) == len(nodes) == 33
    return nodes


def verify(run, nodes):
    pinned = packages(run)
    original = {(r["engine"], r["phase"], r["requested"], r["sql_sha256"]): r for r in table("matrix.csv")}
    graphs = read("plans.json")
    projected = [shape(item["planNodes"]) for item in nodes]
    assert {graphs.index(g) for g in projected} == set(range(8))
    rows = table("axes.csv")
    assert len(rows) == 420 * len(SOURCES)
    seen, used, totals = {}, set(), {}
    previous, changes = {}, Counter()
    for index, case in enumerate(cells()):
        phase, number, label, axis, version, sql = case
        _, start, size, left, right = PAIRS[number - 1]
        kind, method = (left, right)[AXES[phase].index(axis)]
        group = rows[index * 3:index * 3 + 3]
        for source, r in zip(SOURCES, group, strict=True):
            key = (r["phase"], r["requested"], r["sql_sha256"])
            assert key == (str(phase), str(version), sha(sql))
            assert (r["source"], r["pair"], r["target"], r["axis"]) == (source, str(number), label, axis)
            assert r["effective"] == r["requested"] and r["package"] == pinned[source, phase]
            assert r["profile"] == str(int(r["profile"])) and 0 <= int(r["profile"]) < len(nodes)
            used.add(int(r["profile"]))
            if source == "omni_cli":
                assert r["plan"] == "" and all(r[k] == "" for k in VALUES)
            else:
                assert r["plan"] == r["profile"]
                assert [int(r[k]) for k in VALUES] == expected(kind, start, size)[0]
                graph = projected[int(r["profile"])]
                access(dict(r, kind=kind, method=method, size=size, start=start), graph)
                if (source, *key) in original:
                    prior = original[(source, *key)]
                    assert graph == graphs[int(prior["plan"])] == graphs[int(prior["profile"])]
                    assert all(r[k] == prior[k] for k in VALUES + COUNTS)
            assert all(r[k] == group[0][k] for k in ["profile", *COUNTS])
        metrics = tuple(group[0][k] for k in ["profile", *COUNTS, *VALUES])
        assert seen.setdefault(key, metrics) == metrics
        side = (phase, number, axis)
        if version != VERSIONS[0]:
            prior = previous[side]
            assert (metrics[0] != prior[0]) == (metrics[1] != prior[1])
            if metrics[0] != prior[0]:
                changes[phase, version] += 1
        previous[side] = metrics
        totals[label, version, axis] = int(group[0]["rows_scanned"])
    assert len(totals) == 420 and len(seen) == 392 and used == set(range(33))
    assert len(original) == 432 and all(key[1:] in seen for key in original)
    assert changes == {(0, 5): 8, (1, 5): 4}
    print("420 paired PLAN/PROFILE observations per engine match the Omni CLI on shared fields.")
    print("392 distinct conditions (216 earlier, 176 additional), 28 repeat executions.")
    print("33 node lists, 8 relational projections. Only v4 to v5 changes plans and scans (8 + 4).")
    return rows, totals


def compare_report(report, rows, nodes, run):
    """Compare shared fields only. A new run has its own package names and timestamps."""
    assert report["version"] == "v1alpha1" and report["mode"] == "ddl_phases"
    assert report["runtime"] == run["omni"]
    assert report["measurement"]["observed_runtime_platform"] == run["platform"]
    assert report["fixture"]["sha256"] == run["inputs"]["fixture.json"]
    series = report["ddl_phases"]
    assert series["complete"] and series["wait_after_freeze"] == "3m0s"
    saved = iter(rows[2::3])
    names = set()
    for phase, data in zip(range(2), series["phases"], strict=True):
        assert data["number"] == phase and data["status"] == "ok"
        assert data["ddl_statements"] == data["confirmed_statements"] == phase
        assert data["seed_check"] == run["seed_check"] and data["capture_after_freeze_us"] >= 180_000_000
        name = data["statistics_package"]
        assert name.startswith("analyze_") and name not in names
        names.add(name)
        matrix = data["optimizer_matrix"]
        assert matrix["complete"] and matrix["versions"] == list(map(str, VERSIONS))
        assert matrix["version_mismatches"] == 0 and len(matrix["rows"]) == 210
        for r in matrix["rows"]:
            ref = next(saved)
            key = (str(r["pair_number"]), r["target_id"], r["axis"], r["sql_sha256"], r["requested_version"])
            assert key == tuple(ref[k] for k in ("pair", "target", "axis", "sql_sha256", "requested")), key
            assert r["status"] == "ok" and r["result_rows"] == 1 and r["version_matches"]
            assert r["side"] == ("baseline", "candidate")[AXES[phase].index(r["axis"])]
            assert r.get("server_statistics_partial", False) is False
            assert not r.get("execution_sql_sha256")
            assert r["requested_statistics_package"] == r["effective_statistics_package"] == name
            assert r["effective_version"] == ref["effective"] and r["rows_scanned"] == ref["rows_scanned"], key
            assert r["plan_nodes_sha256"] == nodes[int(ref["profile"])]["protobuf_sha256"], key
            scans = [str(s[k]) for s in r["scans"] if s["scan_type"] != "BatchScan"
                     for k in ("index", "target", "scanned_rows", "executions")]
            assert scans == [ref[k] for k in SCANS], key
    assert next(saved, None) is None
    print("All 420 CLI records match the archived observations.")


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="also compare an Omni JSON report with the same inputs")
    parser.add_argument("--table", action="store_true", help="print the four scan counts for each pair and version")
    args = parser.parse_args()
    run = read("axes-run.json")
    nodes = archive()
    rows, totals = verify(run, nodes)
    if args.report:
        compare_report(json.loads(args.report.read_bytes()), rows, nodes, run)
    if args.table:
        columns = AXES[0] + AXES[1]
        print("target version", *columns)
        for label, *_ in PAIRS:
            for v in VERSIONS:
                print(label, v, *(totals[label, v, c] for c in columns))


if __name__ == "__main__":
    main()
