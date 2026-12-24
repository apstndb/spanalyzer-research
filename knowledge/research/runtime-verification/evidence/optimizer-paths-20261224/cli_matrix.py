"""Rebuild the s32 CLI inputs and check the recorded matrices without network access."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from cases import COLUMNS, DDL, cases, seed
from project import ENGINES
from verify import CTE, structural

HERE = Path(__file__).resolve().parent
VERSIONS = [str(i) for i in range(1, 10)]
PAIRS = [(q, q) for q in ("apply", "bound_item", "same_scheme", "absent_scheme", "subset")] + [
    ("array", "any"), ("array", "correlated"), ("ordered", "ordered_pipe"),
    ("unordered", "unordered_pipe"), ("single", "ordered"), ("shared", "shared_pipe"),
    ("shared", "duplicate"), ("join", "left_apply"), ("join", "right_apply")]
SQL = {name: (sql, params) for name, sql, params in cases()}
SIDES = ("baseline", "candidate")
COMPARISONS = ("multiset_equal", "ordered_equal", "column_names_equal")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, datetime):
        return f"TIMESTAMP '{value.isoformat()}'"
    assert isinstance(value, str) and "'" not in value and "\\" not in value
    return f"'{value}'"


def binding(value):
    if isinstance(value, datetime):
        return dict(type=dict(code="TIMESTAMP"), value=value.isoformat().replace("+00:00", "Z"))
    return dict(type=dict(code="INT64" if isinstance(value, int) else "STRING"), value=str(value))


def inputs():
    statements = []
    for table, rows in seed("s32").items():
        for i in range(0, len(rows), 256):
            values = ",".join("(" + ",".join(map(literal, row)) + ")" for row in rows[i:i+256])
            statements.append(f"INSERT INTO {table} ({','.join(COLUMNS[table])}) VALUES {values}")
    assert len(statements) == 66 and len(DDL) == 5
    pairs = []
    for a, b in PAIRS:
        assert SQL[a][1] == SQL[b][1]
        pairs.append(dict(case_id=f"{a}__{b}", baseline_sql=SQL[a][0], candidate_sql=SQL[b][0],
                          bindings={k: binding(v) for k, v in SQL[a][1].items()}))
    # Preserve the key order and spacing in the files originally read by the CLI.
    fixture = dict(version="v1alpha1", ddl=DDL, seed=statements, analyze=True)
    return {"s32-fixture.json": json.dumps(fixture).encode(),
            "s32-capture.json": json.dumps(dict(version="v1alpha1", pairs=pairs)).encode()}


def cells():
    for number, pair in enumerate(PAIRS, 1):
        for version in VERSIONS:
            for side, name in zip(SIDES, pair):
                yield number, "__".join(pair), side, name, version


def archive():
    with (HERE / "matrix.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if r["load"] == "s32" and r["sample"] == "0"]
    index = {(r["engine"], r["sql"], r["request"]): r for r in rows}
    assert len(index) == len(rows) == 342
    return index, json.loads((HERE / "plans.json").read_text())


def check_observation(obs, record, graph):
    assert obs["sql_sha256"] == sha(SQL[record["sql"]][0].encode())
    assert obs["rows_scanned"] == record["rows_scanned"]
    assert obs["result_rows"] == int(record["rows_returned"])
    assert obs["full_scans"] == sum(str(meta.get("Full scan")).lower() == "true" for _, meta, _ in graph)
    counts = Counter(name.replace(" ", "") for name, _, _ in graph)
    assert (obs["spool_builds"], obs["spool_scans"]) == (counts["SpoolBuild"], counts["SpoolScan"])
    scans = obs["scans"]
    assert [(s["target"], s["scan_type"]) for s in scans] == [
        (meta["scan_target"], meta["scan_type"]) for _, meta, _ in graph if "scan_target" in meta]
    reported = [int(s["seek_count"]) for s in scans if s["seek_count"] is not None]
    assert obs["scans_reporting_seeks"] == len(reported)
    assert obs["seek_count"] == (sum(reported) if reported else None)
    details = [s for s in scans if s["target"] == "Details"]
    assert len(details) == int(bool(record["details_scanned"]))
    if details:
        assert details[0]["scanned_rows"] == record["details_scanned"]
        assert details[0]["seek_count"] == (record["details_seeks"] or None)


def check_image(image):
    # The Python sweep used an OCI index. The CLI pinned the platform manifest.
    index = image["index"]
    assert "sha256:" + sha(json.dumps(index, indent=2).encode()) == image["index_digest"]
    assert image["version"] == ENGINES["omni"] and image["platform"] == "linux/arm64"
    match, = [m for m in index["manifests"] if m["platform"] == {"os": "linux", "architecture": "arm64"}]
    assert image["manifest_digest"] == match["digest"]


def comparisons(cell, refs):
    # Check the CLI flags against actual row sequences from the independent reads.
    pair, side, version, _, _, baseline, first = cell
    other_case, candidate = pair.split("__")
    name = candidate if side == "candidate" else other_case
    key = f"{name}/{version}"
    against = (("baseline", baseline, f"{other_case}/{version}" if side == "candidate" else None),
               ("first", first, f"{name}/1" if version != "1" else None))
    for field, flags, other in against:
        if other is None:
            assert flags is None
            continue
        multiset, ordered, names = flags
        assert multiset is True and names is True
        assert refs[key]["control"]["result"] == refs[other]["control"]["result"]
        assert ordered is (refs[key]["row_order"] == refs[other]["row_order"])
        yield field, ordered


def verify(data):
    history, graphs = archive()
    results = json.loads((HERE / "results.json").read_text())
    assert data["inputs"] == {name: sha(raw) for name, raw in inputs().items()}
    fp, samples, refs = data["fingerprints"], data["observations"], data["reference"]
    assert len(set(map(tuple, fp))) == len(fp)
    assert all(len(pair) == 2 and all(re.fullmatch("[0-9a-f]{64}", h) for h in pair) for pair in fp)
    assert set(refs) == {f"{name}/{v}" for name in SQL for v in VERSIONS}
    assert set(data["runs"]) == set(ENGINES)
    assert data["comparison_fields"] == list(COMPARISONS)
    check_image(data["omni_image"])
    order_hashes = data["ordered_results"]
    assert len(set(order_hashes)) == len(order_hashes)
    assert all(re.fullmatch("[0-9a-f]{64}", h) for h in order_hashes)
    for record in refs.values():
        omni_id, managed_id, control_id = record["row_order"]
        assert 0 <= control_id < len(order_hashes) and omni_id == managed_id == control_id
    used, distinct, differences = set(), set(), []
    for engine, run in data["runs"].items():
        stamp = datetime.fromisoformat(run["read_timestamp"])
        assert stamp.tzinfo and run["complete"] is True and run["status"] == "ok"
        assert run["requested_statistics_package"] == run["effective_statistics_package"]
        assert re.fullmatch(r"analyze_\d{8}_\d\d_\d\d_\d\dUTC", run["effective_statistics_package"])
        fallback, checks, order = Counter(), Counter(), Counter()
        for cell, (_, pair, side, name, v) in zip(run["cells"], cells(), strict=True):
            target, role, request, actual, sample_id, _, _ = cell
            assert (target, role, request) == (pair, side, v)
            r = history[engine, name, v]
            assert actual == r["effective"]
            if actual != v:
                assert (v, actual) == ("5", "4")
                fallback[name] += 1
            assert 0 <= sample_id < len(samples)
            used.add(sample_id)
            obs = samples[sample_id]
            key = f"{name}/{v}"
            ref = refs[key]
            graph = graphs[int(r["profile"])]
            check_observation(obs, r, graph)
            idx = obs["fingerprint"]
            assert 0 <= idx < len(fp)
            distinct.add(idx)
            # Independent ordered PlanNodes and operator digests from both archived reads.
            assert ref[engine] == [idx, idx], (engine, key)
            for field, ordered in comparisons(cell, refs):
                checks[field] += 1
                order[field] += int(not ordered)
        assert fallback == Counter({q: 2 if q in ("shared", "join") else 1 for q in CTE})
        assert sum(fallback.values()) == run["version_mismatches"] == 8
        assert checks == {"baseline": 126, "first": 224} and order == {"baseline": 9, "first": 15}
        print(engine, len(run["cells"]), "cells, v5 reported v4", dict(fallback),
              "order differences", dict(order))
    assert used == set(range(len(samples))) and distinct == set(range(len(fp)))
    managed, omni = (data["runs"][e] for e in ("managed", "omni"))
    assert data["control"]["read_timestamp"] == managed["read_timestamp"]
    assert data["control"]["statistics_package"] == managed["effective_statistics_package"]
    for key, record in refs.items():
        name, v = key.split("/")
        ctrl = record["control"]
        assert ctrl["fingerprint"] == record["managed"][1]
        for engine in ENGINES:
            r = history[engine, name, v]
            assert ctrl["effective"] == r["effective"] and ctrl["rows_scanned"] == r["rows_scanned"]
            assert ctrl["rows_returned"] == int(r["rows_returned"])
            assert 0 <= ctrl["result"] < len(results) and ctrl["result"] == int(r["result"])
            assert 0 <= ctrl["profile"] < len(graphs)
            assert structural(graphs[ctrl["profile"]]) == structural(graphs[int(r["profile"])])
            assert (ctrl["profile"] != int(r["profile"])) == (engine == "omni" and name == "unordered_pipe")
    for a, b in zip(managed["cells"], omni["cells"], strict=True):
        assert a[:4] == b[:4] and a[5:] == b[5:]
        x, y = (samples[c[4]].copy() for c in (a, b))
        xfp, yfp = fp[x.pop("fingerprint")], fp[y.pop("fingerprint")]
        assert x == y, a[:3]
        if xfp != yfp:
            assert all(i != j for i, j in zip(xfp, yfp))
            differences.append(a[:3])
    assert differences == [["unordered__unordered_pipe", "candidate", v] for v in VERSIONS]
    print(len(refs), "managed snapshot controls matched both archives,",
          len(managed["cells"]) - len(differences), "cross-engine digest matches,",
          len(differences), "unordered_pipe differences")


def project_report(report, data, engine):
    """Resolve a raw CLI export against the retained samples. Never copy target details."""
    matrix = report["optimizer_matrix"]
    assert report["mode"] == "optimizer_matrix" and report["version"] == "v1alpha1"
    assert matrix["complete"] is True and matrix["versions"] == VERSIONS
    assert datetime.fromisoformat(report["read_timestamp"].replace("Z", "+00:00")).tzinfo
    package = matrix["rows"][0]["requested_statistics_package"]
    assert re.fullmatch(r"analyze_[A-Za-z0-9_]+", package)
    if engine == "omni":
        fixture, image = report["fixture"], data["omni_image"]
        assert fixture["sha256"] == data["inputs"]["s32-fixture.json"]
        assert fixture["statistics_package"] == package
        assert report["runtime"]["kind"] == "omni" and report["runtime"]["version"] == image["version"]
        assert report["runtime"]["image_digest"] == image["manifest_digest"]
        assert report["measurement"]["observed_runtime_platform"] == image["platform"]
    else:
        assert "fixture" not in report and "runtime" not in report
    out = []
    for r, (number, pair, side, name, v) in zip(matrix["rows"], cells(), strict=True):
        key = (pair, side, v)
        assert (r["target_id"], r["side"], r["requested_version"]) == key and r["pair_number"] == number
        assert r["status"] == "ok" and r["requested_statistics_package"] == r["effective_statistics_package"] == package
        assert r["version_matches"] is (r["effective_version"] == v)
        assert not r.get("execution_sql_sha256") and r["sql_sha256"] == sha(SQL[name][0].encode())
        observation = {k: r[k] for k in ("sql_sha256", "rows_scanned", "result_rows", "full_scans",
                       "spool_builds", "spool_scans", "scans", "scans_reporting_seeks", "seek_count")}
        try:
            observation["fingerprint"] = data["fingerprints"].index(
                [r["plan_nodes_sha256"], r["operator_tree_digest"]])
            sample = data["observations"].index(observation)
        except ValueError:
            raise ValueError(f"Unknown plan or scan metrics at {key}") from None
        checks = [[r[k][field] for field in COMPARISONS] if k in r else None
                  for k in ("vs_baseline", "vs_first_version")]
        out.append([pair, side, v, r["effective_version"], sample, *checks])
    return dict(read_timestamp=report["read_timestamp"], requested_statistics_package=package,
                effective_statistics_package=package, complete=matrix["complete"], status="ok",
                version_mismatches=matrix["version_mismatches"], cells=out)


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable the offline assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--inputs", type=Path, help="write the original capture and fixture to a new directory")
    group.add_argument("--report", nargs=2, metavar=("ENGINE", "FILE"),
                       help="also check a CLI export for managed or omni with a fresh timestamp and package")
    args = parser.parse_args()
    data = json.loads((HERE / "cli-matrix.json").read_text())
    verify(data)
    if args.inputs:
        args.inputs.mkdir()
        for name, raw in inputs().items():
            (args.inputs / name).write_bytes(raw)
    if args.report:
        engine, path = args.report
        if engine not in ENGINES:
            parser.error("expected managed or omni")
        run = project_report(json.loads(Path(path).read_bytes()), data, engine)
        for actual, saved in zip(run["cells"], data["runs"][engine]["cells"], strict=True):
            assert actual == saved, (actual, saved)
        assert run["version_mismatches"] == data["runs"][engine]["version_mismatches"]
        print(engine, "CLI report matches the recorded matrix, including observed row order checks")


if __name__ == "__main__":
    main()
