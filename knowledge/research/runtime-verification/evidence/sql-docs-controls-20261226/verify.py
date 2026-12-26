"""Check the archived observations offline. Usage: python3 -B verify.py"""
from collections import Counter
import hashlib
import json
from pathlib import Path

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")
HERE = Path(__file__).resolve().parent
LIMITS = {  # case: (last accepted value, first refused value, words of the refusal)
    "GROUP BY columns": (1000, 1001, "grouping columns"), "IN values": (10000, 10001, "IN list"), "parameters": (10000, 10001, "parameters"),
    "joins": (20, 21, "joins"), "nested ABS calls": (75, 76, "nested"), "nested GROUP BY": (35, 36, "nested aggregations"),
    "nested subquery expressions": (25, 26, "nested subqueries"), "nested SELECT": (60, 61, "nested subselects"),
    "STRUCT fields": (1000, 1001, "struct fields"), "ABS calls": (1000, 1001, "functions"), "+ operators": (1000, 1001, "functions"),
    "UNION ALL operators": (199, 200, "UNION operations"), "UNION DISTINCT operators": (199, 200, "UNION operations"),
    "ASCII statement bytes": (1048576, 1048577, "1048576"), "3-byte characters in a statement": (349500, 349600, "1048576"),
    "graph hops": (29, 30, "nested subselects"), "path {1,n} on a cycle": (100, 101, "recursion depth"),
    "path {n,n} on a cycle": (100, 101, "recursion depth")}
SCHEMAS = {"columns per table": 1024, "key columns": 16, "index key columns with the table key": 16, "interleaved tables": 7,
           "nested views": 10, "indexes per table": 128, "change streams per database": 10, "change streams per column": 3,
           **{f"{x} name length": 128 for x in ("table", "column", "index", "view", "property graph")}}


def read(name):
    return [json.loads(line) for line in (HERE / name).read_text().splitlines()]


def limits(rows):
    # Both sides of every reported boundary must be present, not just valid when present.
    cases = {(r["series"], r["case"]) for r in rows}
    for label, (low, high, _) in LIMITS.items():
        assert all(("limit query", f"{label} {n}") in cases for n in (low, high)), label
    for label, low in SCHEMAS.items():
        assert all(("limit schema", f"{label} {n}") in cases for n in (low, low + 1)), label
    for r in rows:
        if r["series"] == "limit query":
            low, high, words = LIMITS[r["case"].rsplit(" ", 1)[0]]
            assert (r["result"] == "ok") is (r["n"] <= low) and (r["n"] <= low or r["n"] >= high), r
            if r["n"] == high:
                assert words in r["message"] and r["result"] == ("ABORTED" if "path" in r["case"] else "INVALID_ARGUMENT"), r
        elif r["series"] == "limit schema":
            assert (r["result"] == "ok") is (r["n"] <= SCHEMAS[r["case"].rsplit(" ", 1)[0]]), r


def shared(rows, target):
    """Results of follow_up.py that hold on every target."""
    by = {(r["series"].removeprefix(target + " "), r["case"]): r for r in rows if r["series"].startswith(target + " ")}
    assert Counter(s for s, _ in by) == {"docs": 120, "limit": 11, "nan": 112, "path": 74, "set": 80}
    for name, low, high in (("UNION ALL", 199, 200), ("ASCII bytes", 1048576, 1048577),
                            ("3-byte characters", 349500, 349600), ("operators", 1000, 1001)):
        assert "rows" in by["limit", f"{name} {low}"]
        assert by["limit", f"{name} {high}"]["error"] == "INVALID_ARGUMENT"
    for n, message in ((30, "nested subselects"), (50, "joins")):
        refusal = by["limit", f"graph hops {n}"]
        assert refusal["error"] == "INVALID_ARGUMENT" and message in refusal["message"]
    assert by["limit", "8th interleaved table"]["refused"]["code"] == "FAILED_PRECONDITION"
    assert by["limit", "8th interleaved table"]["catalog"] == [f"A{i}" for i in range(7)]
    for v in ("default", "1", "5"):
        for f in ("STDDEV_SAMP", "VAR_SAMP", "STDDEV", "VARIANCE"):
            got = {n: by["docs", f"{f} [{n}] v{v}"]["rows"] for n in ("10,14,inf", "inf,10,14", "inf,inf", "10,14,nan")}
            assert got == {"10,14,inf": [["Infinity"]], "inf,10,14": [["Infinity"]], "inf,inf": [["NaN"]], "10,14,nan": [["NaN"]]}, got
        for f, code in (*((f, "FLOAT32") for f in ("CEIL", "FLOOR", "ROUND", "TRUNC", "ABS")), ("SQRT", "FLOAT64")):
            assert json.loads(by["docs", f"{f}(FLOAT32) v{v}"]["types"][0]) == {"code": code}
        for f in ("CEIL", "FLOOR", "ROUND", "TRUNC"):
            assert json.loads(by["docs", f"{f}(column) v{v}"]["types"][0]) == {"code": "FLOAT32"}
        assert by["docs", f"cast v{v}"]["rows"] == [["2020-06-02T17:00:53.11Z"]]
        assert by["docs", f"25 hour v{v}"]["rows"] == [["2021-01-03T01:01:02.345Z"]]
        assert by["docs", f"tokenize_number array range v{v}"]["error"] == "INVALID_ARGUMENT"
        assert by["docs", f"element definition v{v}"]["rows"] == [["E1", ["E"]]]
    # Refused at v1 with a message that asks for v6 or above, but accepted at v5.
    assert "version 6 or above" in by["docs", "tokenlist fulltext v1"]["message"]
    assert all(by["docs", f"tokenlist fulltext v{v}"]["rows"][0][0].endswith("(end_boundary)") for v in ("5", "default"))
    for v in ("1", "5", "8", "9"):
        for expr, unfiltered, filtered in (
            ("except N1-P1", [], [["-0", True]]),
            ("intersect N1-P1", [["-0", True]], []),
            ("union P1-N1", [["0", False]], [["-0", True]]),
            ("group PN", [["0", False], ["2", False]], [["-0", True]]),
        ):
            assert by["set", f"{expr} all v{v}"]["rows"] == unfiltered
            assert by["set", f"{expr} negative v{v}"]["rows"] == filtered
        for name in ("col x..nan", "expr", "ieee nan", "col bound", "finite", "in", "param"):
            # Check the specific rows in both forms, including the NOT filter.
            for form in ("short", "long"):
                null_is_false = form == "short" and (
                    (name == "in" and v in ("1", "5")) or
                    (target == "omni" and name in ("col x..nan", "expr", "col bound"))
                )
                value = False if null_is_false else None
                ids = [["1"], ["2"], ["3"]] if null_is_false else [["2"], ["3"]]
                assert by["nan", f"{name} {form} value v{v}"]["rows"] == [["1", value], ["2", False], ["3", False]]
                assert by["nan", f"{name} {form} not v{v}"]["rows"] == ids
    for (series, case), r in by.items():
        if series == "path" and case.startswith("path"):
            deep = "89 deep" not in case and "{1,100}" not in case
            if deep:
                assert r["error"] == "ABORTED" and "recursion depth (100)" in r["message"], r
            else:
                assert "rows" in r and "error" not in r, r
    for name in ("read-write transaction", "read-only trailers"):
        assert by["path", name]["error"] == "ABORTED"
    assert by["path", "read-write transaction"]["trailing"] == ["google.rpc.retryinfo-bin"]
    assert by["path", "read-only trailers"]["trailing"] == []
    return by


def main():
    capture = json.loads((HERE / "capture.json").read_text())
    assert set(capture["files"]) == {"results.jsonl", "differences.jsonl"}
    assert set(capture["sources"]) == {"examples.py", "fixtures.py", "follow_up.py", "limits.py", "tables.py", "variants.py"}
    assert set(capture["targets"]) == {"2026.r6.3", "2026.r5.2", "managed"}
    for name, digest in {**capture["files"], **capture["sources"]}.items():
        assert hashlib.sha256((HERE / name).read_bytes()).hexdigest() == digest, name
    rows, other = read("results.jsonl"), read("differences.jsonl")
    keyed = {(r["series"], r["case"]): r for r in rows}
    assert len(keyed) == len(rows)
    examples = [r for r in rows if r["series"] == "example"]
    counts = Counter(f"{r['result']}{' (printed)' if r['printed'] else ''}" for r in examples)
    failures = Counter(r["failure"] for r in examples if r["result"] == "error")
    assert len(examples) == 1405 and counts == {
        "match (printed)": 735, "match, other order (printed)": 23, "values (printed)": 71,
        "names (printed)": 13, "columns (printed)": 5, "error (printed)": 86, "ran": 135, "error": 337,
    }, counts
    assert failures == {"missing object": 202, "documented": 92, "other": 129}, failures
    variants = [r for r in rows if r["series"] == "variant"]
    assert capture["variants"] == {"examples": len(examples) - sum(failures.values()), "changed": len(variants)}
    assert len(variants) == 7 and all(("example", r["case"]) in keyed for r in variants)
    assert {r["case"]: r["settings"] for r in variants if r["stable"]} == {
        "aggregate_functions:893.0": ["v5"], "search_functions:73.0": ["v1"]}
    # Only three of the five unstable variants differ in the compact cross-build archive.
    volatile = {r["case"] for r in other}
    assert len(volatile) == len(other) == 3 and volatile <= {r["case"] for r in variants if not r["stable"]}
    for r in other:
        base = keyed["example", r["case"]]
        assert r["returned"] != base["returned"] and {**r, "returned": base["returned"]} == base, r
    limits(rows)
    values = [r for r in rows if r["series"] == "value table"]
    types = [r for r in rows if r["series"] == "type table"]
    assert len(values) == 198 and len(types) == 148
    assert all(r["ok"] == [True, True] for r in values)
    assert sorted(r["case"] for r in types if not r["ok"]) == ["CEIL OUTPUT FLOAT32", "FLOOR OUTPUT FLOAT32", "ROUND OUTPUT FLOAT32", "TRUNC OUTPUT FLOAT32"]
    managed, omni = shared(rows, "managed"), shared(rows, "omni")
    assert managed.keys() == omni.keys()
    for build, target in capture["targets"].items():
        if build == "managed":
            assert target["observations"] == len(managed) == 397
        else:
            assert target["observations"] == len(rows) - len(managed) - len(variants) == 2213
            assert target["runtime"]["image"].endswith(":" + build) and target["runtime"]["platform"] == "linux/arm64"
    # Compare the complete retained records apart from the target prefix.
    differ = sorted(k for k in managed if {**managed[k], "series": omni[k]["series"]} != omni[k])
    # The refusal of a range over an array is worded differently, with the same code.
    worded = sorted(("docs", f"tokenize_number array range v{v}") for v in ("1", "5", "default"))
    for k in worded:
        assert k in differ and {**managed[k], "series": "omni docs", "message": omni[k]["message"]} == omni[k], k
    differ = [k for k in differ if k not in worded]
    # Omni alone turns NULL into FALSE when a literal NaN bounds BETWEEN.
    assert differ == sorted(("nan", f"{n} short {k} v{v}") for n in ("col x..nan", "expr", "col bound") for k in ("value", "not") for v in "1589"), differ
    for key in differ:
        assert managed[key]["rows"] != omni[key]["rows"]
        assert {**managed[key], "series": "omni nan", "rows": omni[key]["rows"]} == omni[key], key
    print(json.dumps({"examples": counts, "failures": failures, "volatile": sorted(volatile),
                      "values": len(values), "types": len(types), "follow_up": len(managed), "managed_differences": len(differ),
                      "variants": capture["variants"]}, indent=1))


if __name__ == "__main__":
    main()
