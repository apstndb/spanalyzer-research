"""Reduce private ExecuteSql exports into portable observations. No RPCs."""
import csv
import hashlib
import json
from pathlib import Path
import sys

from cases import matrix, statement

ENGINES = ("omni", "managed")
EXCERPTS = {
    (0, "residual", "auto", 4), (0, "residual", "auto", 5),
    (0, "delta", "auto", 9), (1, "delta", "auto", 9),
    (1, "window", "auto", 9), (1, "residual", "hash", 9),
    (1, "left", "auto", 4), (1, "left", "auto", 5),
}
META = ("scan_target", "scan_type", "Full scan", "seekable_key_size",
        "iterator_type", "join_type", "call_type", "execution_method", "scan_method")
QSTATS = ("optimizer_version", "optimizer_statistics_package", "rows_scanned",
          "rows_returned", "statistics_since_last_restart")


def shape(nodes):
    """Relational nodes, original indices, ordered edges, and selected metadata."""
    rel = {i for i, n in enumerate(nodes) if n["kind"] == "RELATIONAL"}
    plan = []
    for i, node in enumerate(nodes):
        assert node.get("index", 0) == i
        if i not in rel:
            continue
        meta = node.get("metadata", {})
        edges = [[link.get("type", ""), link.get("childIndex", 0)]
                 for link in node.get("childLinks", []) if link.get("childIndex", 0) in rel]
        plan.append([i, node["displayName"], {k: meta[k] for k in META if k in meta}, edges])
    return plan


def physical(nodes):
    # The in-memory BatchScan can have executions but no scanned_rows.
    for i, node in enumerate(nodes):
        if node["displayName"] != "Scan" or node["metadata"]["scan_type"] == "BatchScan":
            continue
        stats = node["executionStats"]
        yield (i, node["metadata"]["scan_target"], stats["scanned_rows"]["total"],
               stats["execution_summary"]["num_executions"])


def project(obj, plans):
    plans_in = obj["plan"]["stats"]["queryPlan"]["planNodes"]
    profile = obj["profile"]
    nodes = profile["stats"]["queryPlan"]["planNodes"]
    qs = profile["stats"]["queryStats"]
    assert qs.get("statistics_since_last_restart") in (None, "false", False)
    assert len(profile["rows"]) == 1 and int(qs["rows_returned"]) == 1
    assert qs["optimizer_statistics_package"] == obj["package"]
    ids = []
    for raw in (plans_in, nodes):
        graph = shape(raw)
        if graph not in plans:
            plans.append(graph)
        ids.append(plans.index(graph))
    metrics = list(physical(nodes))
    assert len(metrics) == 2
    return [qs["optimizer_version"], qs["optimizer_statistics_package"], *ids,
            *profile["rows"][0], qs["rows_scanned"], *metrics[0], *metrics[1]]


def main(source, out):
    assert __debug__
    out.mkdir(parents=True, exist_ok=True)
    plans = []
    with (out / "matrix.csv").open("x", newline="") as f, (out / "samples.jsonl").open("x") as samples:
        csvout = csv.writer(f, lineterminator="\n")
        csvout.writerow(["engine", "phase", "kind", "start", "size", "method", "requested",
                         "sql_sha256", "effective", "package", "plan", "profile", "pairs",
                         "lhs", "rhs", "rows_scanned", "node1", "target1", "read1", "exec1",
                         "node2", "target2", "read2", "exec2"])
        for phase in (0, 1):
            for case in matrix(phase):
                kind, start, size, method, version = case
                name = "-".join(map(str, (phase, *case))) + ".json"
                sql = statement(*case[:-1])
                digest = hashlib.sha256(sql.encode()).hexdigest()
                for engine in ENGINES:
                    obj = json.loads((source / ("final-" + engine) / name).read_bytes())
                    assert (obj["sql"], obj["case"], obj["phase"]) == (sql, list(case), phase)
                    csvout.writerow([engine, phase, *case, digest, *project(obj, plans)])
                    if (start, size) == (0, 104) and (phase, kind, method, version) in EXCERPTS:
                        # The original query stats may include a trace ID.
                        qs = obj["profile"]["stats"]["queryStats"]
                        saved = {"engine": engine, "phase": phase, "case": case,
                                 "package": obj["package"], "sql": sql,
                                 "plan": {"stats": {"queryPlan": obj["plan"]["stats"]["queryPlan"]}},
                                 "profile": {"rows": obj["profile"]["rows"], "stats": {
                                     "queryPlan": obj["profile"]["stats"]["queryPlan"],
                                     "queryStats": {k: qs[k] for k in QSTATS if k in qs}}}}
                        samples.write(json.dumps(saved, sort_keys=True, separators=(",", ":")) + "\n")
    (out / "plans.json").write_text(json.dumps(plans, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    assert len(sys.argv) == 3
    main(Path(sys.argv[1]), Path(sys.argv[2]))
