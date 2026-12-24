"""Reduce per-request JSON captures to the observations used in the note.

Input directories managed/ and 2026.r5.2/ contain pinned.json, schema.json,
four full-read checks and one JSON object per pair in raw/, control/ or sorted/.
Each pair includes the SQL and bindings, issue time, PLAN and PROFILE stats
(protobuf JSON), and the complete PROFILE rows with UTC timestamps as strings.
"""
import csv
import hashlib
import json
from pathlib import Path
import sys

from cases import LOADS, cases, ddl
from follow import extra, ordered

ENGINES = {"managed": "managed", "omni": "2026.r5.2"}
TABLES = ("OrdersByFlags", "Orders", "VersionsLatestDesc", "Versions", "DetailsByScheme", "Details")
METADATA = ("iterator_type", "call_type", "scan_type", "scan_target", "execution_method", "scan_method")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def inputs():
    for load in LOADS:
        for key, sql, args in cases(load):
            yield "raw", load, key, sql, args
    for area, experiment in (("control", extra), ("sorted", ordered)):
        for row in experiment():
            yield area, *row


def graph(stats, suffix):
    """Keep relational edges and selected metadata. Only strip known table suffixes."""
    nodes = {i: n for i, n in enumerate(stats["queryPlan"]["planNodes"]) if n["kind"] == "RELATIONAL"}
    pos = {i: j for j, i in enumerate(nodes)}
    names = {t + suffix: t for t in TABLES}
    result = []
    for i, node in nodes.items():
        assert node.get("index", 0) == i
        meta = {k: v for k, v in node.get("metadata", {}).items() if k in METADATA}
        if meta.get("scan_target") in names:
            meta["scan_target"] = names[meta["scan_target"]]
        edges = [[e.get("type", ""), pos[e.get("childIndex", 0)]]
                 for e in node.get("childLinks", []) if e.get("childIndex", 0) in pos]
        result.append([node["displayName"], meta, edges])
    return result


def scans(stats, suffix):
    # A missing counter is different from a reported zero.
    names = {t + suffix: t for t in TABLES}
    out = {}
    for node in stats["queryPlan"]["planNodes"]:
        target = node.get("metadata", {}).get("scan_target")
        if target not in names:
            continue
        name = names[target]
        assert name not in out
        x = node["executionStats"]
        out[name] = [x["scanned_rows"]["total"], x["rows"]["total"],
                     x["execution_summary"]["num_executions"], x.get("Seek Count", {}).get("total"),
                     x["deleted_rows"]["total"]]
    return out


def project(src, dest):
    plans, results, runtime = {}, {}, {}

    def intern(store, obj):
        return store.setdefault(encode(obj), len(store))

    def read(name):
        return json.loads((folder / (name + ".json")).read_text())

    with (dest / "matrix.csv").open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(("engine load case issued request effective package plan profile result "
                      "returned scanned flags orders versions v_rows v_exec v_seeks "
                      "details d_rows d_exec d_seeks deleted v_deleted").split())
        for engine, directory in ENGINES.items():
            folder = src / directory
            pin = read("pinned")
            schema = read("schema")
            assert schema == [q for load in LOADS for q in ddl(load)]
            phases = {k: read(k) for k in ("before", "after", "final", "done")}
            data = phases["before"]["data"]
            assert all(x["data"] == data for x in phases.values())
            runtime[engine] = dict(pin=pin, ddl_sha256=digest(schema), tables=data,
                                   inputs_sha256=digest(list(inputs())),
                                   verified_at={k: x["utc"] for k, x in phases.items()})
            for area, load, case, sql, args in inputs():
                raw = read(f"{area}/{load}-{case}")
                assert [raw["load"], raw["case"], raw["sql"]] == [load, case, sql]
                assert raw["args"] == json.loads(encode(args))
                q = raw["profile"]["queryStats"]
                assert pin["package"] == q["optimizer_statistics_package"]
                suffix, groups, _, _ = LOADS[load]
                plans_for_pair = [intern(plans, graph(raw[m], suffix)) for m in ("plan", "profile")]
                data_rows = raw["data"]
                assert len(data_rows) == int(q["rows_returned"])
                bag = sorted(data_rows, key=encode)
                result = dict(bag_sha256=digest(bag))
                # Retain the actual members of unordered partial limits. A complete
                # expansion or a uniquely ordered prefix can be regenerated offline.
                if case.startswith(("both-", "limit-")) and len(bag) < groups * 2:
                    result["members"] = bag
                if area == "sorted":
                    result["ordered_sha256"] = digest(data_rows)
                metrics = scans(raw["profile"], suffix)
                v = [m for t, m in metrics.items() if t.startswith("Versions")]
                d = [m for t, m in metrics.items() if t.startswith("Details")]
                assert len(v) == 1 and len(d) <= 1
                assert int(q["deleted_rows_scanned"]) == sum(int(m[4]) for m in metrics.values())
                out.writerow([engine, load, case, raw["issued"], raw["version"], q["optimizer_version"],
                              q["optimizer_statistics_package"], *plans_for_pair, intern(results, result),
                              len(data_rows), q["rows_scanned"], metrics["OrdersByFlags"][0],
                              metrics["Orders"][0], *v[0][:4], *(d[0][:4] if d else [None] * 4),
                              q["deleted_rows_scanned"], v[0][4]])
    for name, store in (("plans", plans), ("results", results)):
        (dest / (name + ".json")).write_text("[\n" + ",\n".join(store) + "\n]\n")
    (dest / "runtime.json").write_text(json.dumps(runtime, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python without -O")
    project(Path(sys.argv[1]), Path(sys.argv[2]))
