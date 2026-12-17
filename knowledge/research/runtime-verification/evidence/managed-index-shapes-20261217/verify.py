"""Verify only the archived measurements. This script has no Spanner client."""
from collections import Counter
from copy import deepcopy
from fractions import Fraction
import csv
from hashlib import sha256
import json
from pathlib import Path

import fixture

ROOT = Path(__file__).resolve().parent
INPUT_HASHES = {
    "gsql": ("8a1507db2e170aa5b5dd7eec5f2e22d7655fd8e7781ffa7ff7971d1451b51f6b",
             "f93d96d451e5625f23665e48eeb39b62b5da6550e2ec981254d347438fb4fad9"),
    "pg": ("cfab248b8183d20fdf887ad82c9c744e85f629b4768ce48a6a8ae232a8bf8f03",
           "aafb9873c7bf55a5b513589d86f7a0443df0390e02423bb16eee9c215bf2e521"),
}


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(raw.encode()).hexdigest()


def rows(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def indexed(name, field, n):
    data = rows(name)
    result = {r[field]: r for r in data}
    assert len(data) == len(result) == n, name
    return result


def expected(case):
    variant, mode, kind = case.split(".")
    defaulted = (variant, mode) == ("check", "defaulted")
    normal = []
    for i, tenant, raw, date in fixture.seed():
        folded = raw.lower() if raw is not None else ("alice@example.test" if defaulted else None)
        if kind == "all" or tenant == 1:
            normal.append((i, raw, date, folded))
    fields = [("id", "INT64"), ("created_at", "TIMESTAMP")]
    if kind == "all":
        result = [[str(i), email] for i, _, _, email in normal]
        fields = [("id", "INT64"), ("folded", "STRING")]
    elif kind == "group":
        counts = Counter(email for _, _, _, email in normal)
        result = [[k, str(n)] for k, n in sorted(counts.items(), key=lambda x: (-x[1], x[0] or ""))]
        fields = [("folded", "STRING"), ("n", "INT64")]
    else:
        def match(row):
            if kind == "null":
                return row[3] is None
            return row[1 if kind == "raw" else 3] == "alice@example.test"

        # The input is in ascending id order. A stable date sort keeps the tie-break.
        page = sorted(filter(match, normal), key=lambda row: row[2], reverse=True)[:5]
        result = [[str(i), date] for i, _, date, _ in page]
    metadata = {"fields": [{"name": name, "type": {"code": code}} for name, code in fields]}
    return str(len(result)), digest(result), digest(metadata)


def renamed_count(nodes):
    """Rebuild the second digest by changing just the observed aggregate binding."""
    copy = deepcopy(nodes)
    by_id = {n.get("index", 0): n for n in copy}
    links = {n["metadata"]["call_type"]: c for n in copy if n["displayName"] == "Aggregate"
             for c in n["childLinks"] if c.get("type") == "Agg"}
    local = links["Local"]
    assert local["variable"] == "v3"
    assert by_id[local["childIndex"]]["shortRepresentation"]["description"] == "COUNT()"
    final = by_id[links["Global"]["childIndex"]]
    arg, = final["childLinks"]
    ref = by_id[arg["childIndex"]]
    assert final["shortRepresentation"]["description"] == "COUNT_FINAL($v3)"
    assert ref["displayName"] == "Reference" and ref["shortRepresentation"]["description"] == "$v3"
    local["variable"] = "v1"
    final["shortRepresentation"]["description"] = "COUNT_FINAL($v1)"
    ref["shortRepresentation"]["description"] = "$v1"
    return digest(copy)


def check_workload(primary, plans):
    """Compute the two crossings from the unhinted lookup measurements."""
    def reads(label, kind):
        return int(primary[label + ".auto." + kind]["rows_scanned"])

    costs = {label: (reads(label, "raw"), reads(label, "lookup")) for label in fixture.LAYOUTS}
    assert costs == {"base": (1000, 1000), "plain": (5, 250), "time": (246, 123),
                     "expr": (1000, 5), "gen": (1000, 5)}

    def crossing(left, right):
        a, b = costs[left]
        c, d = costs[right]
        return Fraction(c - a, (b - a) - (d - c))

    assert crossing("plain", "time") == Fraction(241, 368)
    assert crossing("time", "expr") == Fraction(377, 436)
    for label, count in zip(fixture.LAYOUTS, [1000, 250, 56, 5, 5]):
        assert reads(label, "null") == count
        assert reads(label, "group") == (1000 if label == "base" else 250)
        ops = plans[primary[label + ".auto.lookup"]["plan"]]["operators"]
        assert ("Sort" in ops) == (label in {"base", "plain"})
        assert "Sort" in plans[primary[label + ".auto.group"]["plan"]]["operators"]
    for label in ("expr", "gen", "rewrite"):
        assert primary[label + ".forced.raw"]["scan_totals"] == "250|-|250"
    for kind in ("lookup", "null"):
        checks = [primary[f"check.{form}.{kind}"] for form in ("case", "function", "generated")]
        assert [m["rows_scanned"] for m in checks] == ["1000", "5", "5"]
        assert [plans[m["plan"]]["targets"] for m in checks] == ["peoplegen", "ixgen", "ixgen"]
    assert primary["check.defaulted.lookup"]["result"] == primary["check.case.null"]["result"]


def check_profiles(run, profiles):
    """Rebuild the per-run digest from the compact evidence in execution order."""
    version = run.get("returned_version", run.get("requested_and_returned_version"))
    package = run.get("returned_package", run.get("requested_and_returned_package"))
    records = [[case, version, package, *fields] for case, *fields in profiles]
    assert len(records) == int(run["pairs"])
    assert digest(records) == run["profiles_sha256"], run["run"]


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable the checks.")
    assert digest(list(fixture.seed())) == "b32766998a889842fddfe8afefccf0df23dd8dd4f750a08d23bbfdedc8061ee1"
    for dialect, (schema, sql) in INPUT_HASHES.items():
        assert digest(list(fixture.ddl(dialect))) == schema
        assert digest(list(fixture.workload(dialect))) == sql
    cases = [name for name, _, _ in fixture.workload("gsql")]
    assert len(set(cases)) == 56 and cases == [name for name, _, _ in fixture.workload("pg")]
    groups = [case for case in cases if case.endswith(".group")]
    wanted = {case: expected(case) for case in cases}
    assert len(groups) == 11
    plans = indexed("plans", "plan", 39)
    results = indexed("results", "result", 7)
    base = json.loads((ROOT / "group-plans.json").read_text(encoding="utf-8"))
    assert len(base) == 6
    for key, nodes in base.items():
        assert digest(nodes) == plans[key]["plan_nodes_sha256"]
    runs = indexed("runs", "run", 6)
    assert set(runs) == {f"{engine}-{d}" for engine in ("lts", "r61", "managed") for d in INPUT_HASHES}
    data = rows("measurements")
    assert len(data) == 336 + 22
    assert {m["plan"] for m in data} == set(plans) and {m["result"] for m in data} == set(results)
    reference = {m["case"]: m for m in data if m["run"] == "lts-gsql"}
    assert set(reference) == set(cases)
    check_workload(reference, plans)
    for key, run in runs.items():
        assert run["requested_version"] == run["returned_version"] == "9"
        assert run["requested_package"] == run["returned_package"]
        assert run["requested_package"].startswith("analyze_")
        assert [int(run[k]) for k in fixture.LAYOUTS] == [4000, 5000, 5000, 7000, 7000]
        assert run["python_spanner"] == "3.72.3"
        if key.startswith("managed-"):
            assert run["managed_allow_gc"] == ("NO" if key.endswith("-pg") else "false")
            assert run["managed_get_after_drop"] == "NOT_FOUND"
            assert run["repeat_new_multiplexed_session"] == "true"
        sample = [r for r in data if r["run"] == key]
        assert int(run["pairs"]) == len(sample)
        assert [r["case"] for r in sample if r["series"] == "primary"] == cases
        again = list(reversed(groups)) if key.startswith("managed-") else []
        assert [r["case"] for r in sample if r["series"] == "reverse"] == again
        assert len(sample) == len(cases) + len(again)
        profiles = []
        dialect = key.split("-")[1]
        for m in sample:
            tag = m["case"]
            result, plan = results[m["result"]], plans[m["plan"]]
            assert m["plan"] == m["profile"] == plan["plan_nodes_sha256"][:12]
            assert m["result"] == result["ordered_rows_sha256"][:12]
            assert (result["row_count"], result["ordered_rows_sha256"], result["row_type_sha256"]) == wanted[tag]
            totals = m["scan_totals"].split("|") if m["scan_totals"] else []
            targets = plan["targets"].split("|") if plan["targets"] else []
            assert len(targets) == len(totals)
            assert all((v == "-") == ("BatchScan " + t in plan["operators"]) for t, v in zip(targets, totals))
            assert sum(int(v) for v in totals if v != "-") == int(m["rows_scanned"])
            ref = reference[tag]
            assert all(m[k] == ref[k] for k in ("result", "rows_scanned", "scan_totals")), (key, tag)
            if key == "managed-pg" and tag in groups:
                assert renamed_count(base[ref["plan"]]) == plan["plan_nodes_sha256"]
                for field in ("operators", "targets", "conditions"):
                    assert plan[field] == plans[ref["plan"]][field]
            else:
                assert m["plan"] == ref["plan"], (key, tag)
            profiles.append([dialect + "." + tag, plan["plan_nodes_sha256"], plan["targets"],
                             m["scan_totals"], int(m["rows_scanned"]), int(result["row_count"]),
                             result["ordered_rows_sha256"], result["row_type_sha256"]])
        check_profiles(run, profiles)
    print("Verified 336 primary pairs, 22 repeats, 30 insert commits and 6 grouped plan variants.")


if __name__ == "__main__":
    main()
