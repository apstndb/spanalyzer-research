"""Expand the recorded results and check each target offline. Never opens a database."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "reverification-20261215"
TARGETS = {"managed", "lts", "r52", "r6", "r61"}
FAILURES = {"WindowExpr": "Unimplemented", "DirectAgg": "Unimplemented",
            "SearchScore": "InvalidArgument", "PendingTs": "InvalidArgument",
            "ApproxVec": "InvalidArgument"}
SQL_ONLY = {"RowNumberOnly", "SumOnly", "SearchRank", "ExactDistance"}


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def event_digest(events):
    def key(r):
        return tuple(r.get(k, "") for k in ("schema", "write", "reader", "phase"))
    return digest(sorted(events, key=key))


def expand(report, run):
    yield report["commit_timestamp_control"]
    for group, description in report["schemas"].items():
        yield {"schema": group, **description}
    for name, q in report["queries"].items():
        plan = report["vector_plans"][run["vector_plan"]] if name == "VectorOrder" else q["plan"]
        for phase in ("empty", "seeded"):
            record = {"reader": name, "phase": phase, "sql": q["sql"]}
            for stage in q["stages"]:
                extra = plan if stage == "plan" else q.get(phase, {}).get(stage, {})
                record[stage] = {**q["both_phases"], **extra}
            yield record


def check_prior_vector(report):
    """Compare only the populated, unforced control recorded in the earlier run."""
    def rows(filename):
        with (PRIOR / "differential" / filename).open(newline="") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                if (row["set"], row["phase"], row["case"]) == ("contexts", "populated", "order"):
                    yield row

    vector = report["queries"]["VectorOrder"]
    assert {r["mode"]: r["sql"] for r in rows("sql.tsv")} == {
        "PLAN": vector["sql"], "NORMAL": vector["sql"]}
    results = {(r["target"], r["mode"]): r for r in rows("findings.tsv")}
    for target in TARGETS - {"managed"}:
        plan, normal = results[target, "PLAN"], results[target, "NORMAL"]
        assert plan["code"] == normal["code"] == "OK"
        variant = report["targets"][target]["vector_plan"]
        assert int(plan["plan_nodes"]) == report["vector_plans"][variant]["nodes"]
        assert json.loads(normal["values"]) == vector["seeded"]["normal"]["values"]


def check_values(queries):
    def value(row, field):
        assert row[field]["Valid"] is True
        return row[field]["Value"]

    for phase, pairs in (("empty", []), ("seeded", [(1, "alpha"), (2, "beta")])):
        for name in ("Baseline", "GuardAgg", "GuardUnnamed", "ArraySub"):
            r = queries[name][phase]
            raw, go = r["normal"]["values"], r["go"]["values"]
            if name == "Baseline":
                go = go or []
            else:
                assert len(raw) == len(go) == 1
                [array] = raw[0]
                raw, go = array, go[0]["A"]
                assert raw is not None and go is not None
            observed = [(int(i), s) for i, s in raw]
            decoded = [(value(row, "Id"), value(row, "S")) for row in go]
            if name == "GuardUnnamed":
                observed.sort()
                decoded.sort()
            assert observed == decoded == pairs
        for name in ("SearchWhere", "VectorOrder"):
            r = queries[name][phase]
            assert r["go"]["rows"] == int(bool(pairs))
            expected = ["1", 0] if name == "VectorOrder" else ["1"]
            assert r["normal"]["values"] == ([expected] if pairs else [])
            if pairs:
                row, = r["go"]["values"]
                assert value(row, "Id") == 1
                if name == "VectorOrder":
                    assert value(row, "Distance") == 0
        for name in ("SearchRank", "ExactDistance"):
            assert len(queries[name][phase]["normal"]["values"]) == int(bool(pairs))


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization so assertions are enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, help="Also compare one probe JSONL with this dated sample")
    capture = parser.parse_args().capture
    report = json.loads((HERE / "observations.json").read_bytes())
    previous = json.loads((PRIOR / "readers/summary.json").read_bytes())
    assert report["generated_sha256"] == previous["generated_sha256"]
    pins = json.loads((PRIOR / "differential/runtimes.json").read_bytes())
    config_bytes = (PRIOR / "readers/config.yaml").read_bytes()
    assert hashlib.sha256(config_bytes).hexdigest() == previous["config_sha256"]
    config = json.loads(config_bytes)
    generated = {q["name"]: q["sql"] for q in config["queries"]}
    queries = report["queries"]
    assert set(queries) == set(generated) | SQL_ONLY
    assert set(report["targets"]) == TARGETS
    assert set(report["schemas"]) == {"rowtype", "funcs", "vector"}
    for group in ("rowtype", "funcs"):
        ddl = (PRIOR / "differential" / (group + ".sql")).read_bytes()
        assert hashlib.sha256(ddl).hexdigest() == report["schemas"][group]["source"]
    assert report["commit_timestamp_control"] == {"write": "PendingUpdate", "rows": 1, "storedCommitTime": True}
    assert report["managed_lifecycle"]["get_database_after_drop"] == "NotFound"
    inferred = {}
    for name, q in queries.items():
        stages = ["plan", "normal"]
        if name in generated:
            assert q["sql"] == generated[name]
            stages.append("go")
        assert q["stages"] == stages
        same = q["both_phases"]
        if name in FAILURES or name in {"RowNumberOnly", "SumOnly"}:
            # A failed read must never carry a successful zero-row result.
            assert set(same) == {"status", "error", "rowType"}
            assert same["status"] == FAILURES.get(name, "Unimplemented")
            assert same["error"] and same["rowType"] is None and q["plan"] == {"nodes": None}
            assert "empty" not in q and "seeded" not in q
            if name in generated:
                assert q["inferred"]["fields"]
                inferred[name] = q["inferred"]
        else:
            assert same["status"] == "OK" and same["rowType"]["fields"]
            assert "inferred" not in q
            if name in generated:
                inferred[name] = same["rowType"]
            for phase in ("empty", "seeded"):
                r = q[phase]
                if name in generated:
                    assert len(r["normal"]["values"]) == r["go"]["rows"] == len(r["go"]["values"] or [])
    # Failed reads have no runtime row type. Check local inference separately,
    # reusing the matching metadata for the successful controls.
    assert digest(inferred) == report["inferred_sha256"], "local row types"
    check_values(queries)
    check_prior_vector(report)
    for target, run in report["targets"].items():
        if target != "managed":
            assert run["manifest"] == pins[target]["ManifestDigest"]
            assert run["platform"] == pins[target]["Platform"]
        nodes = 87 if target in {"r6", "r61"} else 80
        vector = report["vector_plans"][run["vector_plan"]]
        assert vector["nodes"] == nodes
        assert vector["relational"].count("DataBlockToRow") == (2 if nodes == 80 else 0)
        events = list(expand(report, run))
        assert len(events) == 34 and event_digest(events) == run["observations_sha256"], target
        for stage, size in (("plan", 30), ("normal", 30), ("go", 22)):
            counts = Counter(r[stage]["status"] for r in events if stage in r)
            assert sum(counts.values()) == size and counts["OK"] == (12 if stage == "go" else 16)
    if capture:
        raw = [json.loads(line) for line in capture.read_bytes().splitlines()]
        header = raw.pop(0)
        target = header["target"]
        assert header["generated"] == report["generated_sha256"]
        if target != "managed":
            image = raw.pop(0)["identity"]
            assert image["ObservedByThisProcess"] and image["Source"] == "container_inspect"
            for field in ("RequestedImage", "ManifestDigest", "ImageID", "Platform"):
                assert image[field] == pins[target][field]
        if event_digest(raw) != report["targets"][target]["observations_sha256"]:
            raise SystemExit(f"{target} differs from this capture. Inspect individual fields before interpreting drift.")
        print(f"Matched the {target} capture to its recorded observations.")
    print("Checked 5 saved targets, 150 PLAN, 150 normal, 110 generated reads and 5 commit timestamp controls.")


if __name__ == "__main__":
    main()

