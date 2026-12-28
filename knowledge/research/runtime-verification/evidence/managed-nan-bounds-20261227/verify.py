"""Compare Q22 offline or print the exact SQL pairs for a separate replay."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from itertools import product
from pathlib import Path

if not __debug__:
    raise SystemExit("Run with assertions enabled")

HERE = Path(__file__).resolve().parent
OMNI = HERE.parent / "omni-counterprobes-20261226"
FIX = json.loads((OMNI / "fixtures.json").read_bytes())
RUN = json.loads((HERE / "run.json").read_bytes())
REF = json.loads((OMNI / "reference.json").read_bytes())


def inputs():
    sql = FIX["nan"]["sql"]
    for mode in ("PROFILE", "NORMAL"):
        grid = product(("1", "5", "8", "9"), ("default", "ON", "OFF"),
                       ("upper", "lower"), ("lit", "bind", "div"), ("between", "and"))
        for version, hint, side, kind, form in grid:
            if mode == "NORMAL" and (hint != "default" or kind == "div"):
                continue
            name = "-".join(("v" + version, hint, side, kind, form))
            prefix = "" if hint == "default" else sql["hint_" + hint.lower()] + " "
            expr = sql[form + "_" + side].replace("X", sql[kind])
            bind = dict(name="n", type="FLOAT64", python="NaN", wire="NaN") if kind == "bind" else None
            yield dict(case=name, mode=mode, version=version, bind=bind,
                       sql_project=prefix + sql["project"].replace("expr", expr),
                       sql_not=prefix + sql["not"].replace("expr", expr))


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def automatic_parameters(kind, side):
    # The explicit @n is separate from generated parameters for numeric literals.
    values = {"bind": ["0"], "div": ["0", "0", "0"], "lit": ["0", "nan"]}[kind]
    if side == "lower":
        values.reverse()
    return {f"_auto_p{i}_float64_": value for i, value in enumerate(values)}


def result(row):
    values, kept = json.loads(row["values"]), json.loads(row["kept"])
    assert isinstance(values, list) and len(values) == 3
    assert all(v is None or type(v) is bool for v in values)
    assert all(type(i) is int for i in kept)
    assert kept == [i for i, value in enumerate(values, 1) if value is False]
    return values, kept


def check_profile(case, row, omni, profile, differs):
    version, hint, side, kind, _ = case.split("-")
    for r, package in [(row, RUN["package"]), (omni, FIX["nan"]["package"])]:
        assert r["version"] == r["not_version"] == version[1:]
        assert r["package"] == r["not_package"] == package
        assert r["scanned"] == r["not_scanned"] == "3"
    for part in ("project", "not"):
        excerpt = profile[part]
        terms, prior = excerpt["scalars"], json.loads(omni["plan_" + part])
        assert "$F" in terms and ("$F" in prior) == (not differs)
        assert (terms != prior) == differs
        if differs:
            bounds = "0, nan" if side == "upper" else "nan, 0"
            assert f"BETWEEN($F, {bounds})" in terms
            assert ("false" in prior) == (part == "project")
        if hint == "ON":
            params = automatic_parameters(kind, side)
            assert excerpt["auto_parameters"] == excerpt["omni_auto_parameters"] == params
            assert {s[1:] for s in terms if s.startswith("@_auto_")} == set(params)
        else:
            assert set(excerpt) == {"scalars"}
            assert all("@_auto_" not in s for s in terms + prior)


def check_samples(results, profiles):
    # Only these ten statements have full plans from both producers.
    cases = {"v5-default-upper-lit-between", "v5-default-lower-lit-between",
             "v5-default-upper-bind-between", "v5-default-upper-lit-and", "v9-ON-upper-lit-between"}
    samples = list(map(json.loads, (HERE / "samples.jsonl").read_text().splitlines()))
    assert Counter((x["case"], x["part"]) for x in samples) == Counter(product(cases, ("project", "not")))
    for sample in samples:
        case, part = sample["case"], sample["part"]
        row, omni = results["PROFILE", case]
        differs = result(row) != result(omni)
        assert (sample["managed"] != sample["omni"]) == differs
        for engine, data in [("managed", row), ("omni", omni)]:
            nodes = sample[engine]
            folded = engine == "omni" and differs
            filtered = part == "not" and not folded
            expected = ["Distributed Union", "Distributed Union", "Serialize Result"]
            assert [n["operator"] for n in nodes] == expected + (["Filter Scan"] if filtered else []) + ["Scan"]
            assert nodes[-1]["columns"] == (["Id"] if folded else ["Id", "F"])
            assert nodes[-1]["scanned_rows"] == "3"
            values, kept = result(data)
            rows = str(len(kept if part == "not" else values))
            assert all(n["rows"] == rows for n in nodes if n["operator"] != "Filter Scan")
            terms = (profiles[row["profile"]][part]["scalars"] if engine == "managed"
                     else json.loads(omni["plan_" + part]))
            assert all(expr in terms for n in nodes for expr in n.get("expressions", []))
            if part == "project":
                assert nodes[2]["expressions"] == ["$Id", "false" if folded else terms[3]]
            elif filtered:
                assert len(nodes[3]["expressions"]) == 1 and "$F" in nodes[3]["expressions"][0]


def check_reference(results):
    # Reuse one reference pair across versions. No Spanner option was sent to execute_query.
    assert set(REF["sha256"]) == {"2026.12.1", "2026.12.3"}
    assert len(REF["cases"]) == len(set(REF["cases"])) == 12
    assert set(REF["cases"]) == {c[3:] for m, c in results if m == "PROFILE" and c.startswith("v1-default-")}
    records = []
    for build, digest in REF["sha256"].items():
        observations = [dict(case=c, project=REF["project"], kept=REF["kept"]) for c in REF["cases"]]
        record = dict(build=build, sha256=digest, args=REF["args"], seed=REF["seed"],
                      bind=REF["bind"], observations=observations)
        records.append(json.dumps(record) + "\n")
    assert hashlib.sha256("".join(records).encode()).hexdigest() == RUN["reference_replay_sha256"]
    for (_, case), (managed, _) in results.items():
        if case.split("-", 1)[1] in REF["cases"]:
            values, kept = result(managed)
            cells = [[str(i), "NULL" if v is None else str(v).lower()] for i, v in enumerate(values, 1)]
            assert cells == REF["project"] and [[str(i)] for i in kept] == REF["kept"]


def verify(specs):
    assert RUN["ddl"] == FIX["nan"]["ddl"] and RUN["seed"] == FIX["nan"]["seed"]
    assert RUN["client"]["google-cloud-spanner"] == FIX["google-cloud-spanner"] == "3.72.3"
    assert RUN["omni_source_sha256"] == FIX["source_sha256"]["nan"]
    assert RUN["allow_gc"] is False and RUN["package"].startswith("analyze_")
    assert RUN["cleanup"] == {"get_database": "NOT_FOUND", "inventory_equal": True}
    records = list(map(json.loads, (HERE / "profiles.jsonl").read_text().splitlines()))
    profiles = {r["id"]: r for r in records}
    assert len(profiles) == len(records) == 24
    managed, previous = read_csv(HERE / "pairs.csv"), read_csv(OMNI / "nan.csv")
    assert set(profiles) == {r["profile"] for r in managed if r["mode"] == "PROFILE"}
    results, counts, differences = {}, Counter(), Counter()
    assert len(specs) == len(managed) == len(previous)
    for spec, row, omni in zip(specs, managed, previous):
        mode, case = spec["mode"], spec["case"]
        assert (mode, case) not in results and mode == row["mode"] == omni["mode"]
        assert case == row["case"] == omni["case"] and spec["bind"] == json.loads(omni["bind"])
        results[mode, case] = row, omni
        _, hint, _, kind, form = case.split("-")
        actual, earlier = result(row), result(omni)
        assert actual == ([None, False, False], [2, 3])
        differs = actual != earlier
        assert differs == (hint in ("default", "OFF") and kind == "lit" and form == "between")
        if differs:
            assert earlier == ([False, False, False], [1, 2, 3])
            differences[mode, hint] += 1
        counts[mode] += 1
        if mode == "PROFILE":
            check_profile(case, row, omni, profiles[row["profile"]], differs)
        else:
            assert not any(v for k, v in row.items() if k not in ("case", "mode", "values", "kept"))
            assert (actual, earlier) == tuple(map(result, results["PROFILE", case]))
    assert counts == {"PROFILE": 144, "NORMAL": 32}
    assert differences == {("PROFILE", "default"): 8, ("PROFILE", "OFF"): 8, ("NORMAL", "default"): 8}
    check_samples(results, profiles)
    check_reference(results)
    print("Q22  PROFILE 128/144 pairs agree, 8 omitted + 8 OFF differ, 48/48 ON agree")
    print("Q22  NORMAL 24/32 pairs agree across engines, 32/32 match PROFILE per engine")
    print("Q22  Managed and both reference builds keep IDs 2, 3 in all 12 unhinted forms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", action="store_true", help="write the 176 input pairs as JSON Lines")
    args = parser.parse_args()
    specs = list(inputs())
    payload = "".join(json.dumps(s, sort_keys=True, separators=(",", ":")) + "\n" for s in specs)
    assert hashlib.sha256(payload.encode()).hexdigest() == RUN["inputs_sha256"]
    if args.inputs:
        print(payload, end="")
    else:
        verify(specs)
