"""Check the archived observations offline. Usage: python3 -B verify.py"""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")
HERE = Path(__file__).resolve().parent
RUNS = {"nine": [9], "gaps": [1] * 9, "eight_one": [8, 1], "four_five": [4, 5], "triples": [3] * 3, "pairs": [2] * 4 + [1],
        "one_pair": [2] + [1] * 7}
STARTS = {"nine": [10], "gaps": range(10, 27, 2), "eight_one": [10, 30], "four_five": [10, 20], "triples": [10, 20, 30],
          "pairs": [10, 20, 30, 40, 50], "one_pair": [10, 20, 22, 24, 26, 28, 30, 32]}


def read(name):
    return [json.loads(line) for line in (HERE / name).read_text().splitlines()]


def adjacent(rows):
    """An isolated value costs 1 seek and a run costs 2 * stored values + 1. STRING has no adjacent values."""
    short = Counter()
    outside = Counter()
    for r in rows:
        kind, stored, name, form, version = r["case"].split()
        chunks = [range(s, s + n) for s, n in zip(STARTS[name], RUNS[name])]
        there = {"dense": lambda k: True, "third": lambda k: k % 3 == 0, "none": lambda k: k >= 60}[stored]
        want = sum(map(len, chunks)) if kind == "STRING" else sum(
            1 if len(c) == 1 else 2 * sum(map(there, c)) + 1 for c in chunks)
        assert r["predicted"] == want and r["version"] == version[1:] and r["executions"] == 1
        if kind != "STRING" and form == "absent" and name != "gaps":
            outside[stored, want - r["seeks"]] += 1
        if r["seeks"] != want:
            assert want - r["seeks"] == 2, r
            short[kind, stored, form, name] += 1
    assert outside == {("dense", 2): 24, ("third", 0): 24, ("none", 0): 24}, outside
    assert len(rows) == 378 and short == Counter({(k, "dense", "absent", n): 2 for k in ("INT64", "DATE") for n in RUNS if n != "gaps"}), short


def tail(rows):
    """Two seeks fewer exactly when the trailing key lies outside the stored values of every group."""
    assert {r["case"] for r in rows} == {
        f"m{m} n{n} {pos}" for m in (1, 4, 16, 64) for n in (2, 3, 5, 9, 17)
        for pos in ("first", "last", "above", "below", "inside")
    }
    for r in rows:
        m, n, name = r["case"].split()
        m, n = int(m[1:]), int(n[1:])
        target = {"first": 0, "last": 10 * (m - 1), "above": 9999, "below": -1, "inside": 5}[name]
        outside = not 0 <= target <= 10 * (m - 1)
        assert r["seeks"] == 2 * n + 1 - 2 * outside, r
        assert r["rows"] == (n if target % 10 == 0 and not outside else 0), r


def pairs(rows):
    need = {"paper": 2, "apart": 2, "cross": 4, "same": 2, "four": 4, "mixed": 3, "mixed_miss": 3, "struct": 2}
    wide = {"paper": 10, "apart": 10, "cross": 10, "same": 9, "four": 31, "mixed": 10, "mixed_miss": 10, "struct": 2}
    assert {r["case"] for r in rows} == {
        f"{name} size={size} v{v}" for name in need for size in ("auto", 1, 2) for v in (1, 4, 5, 6, 7, 9)
    }
    for r in rows:
        name, size, version = r["case"].split()
        broad = size == "size=1" or (name == "cross" and size == "size=auto" and version in ("v7", "v9"))
        assert r["version"] == version[1:] and r["scanned"] == (wide if broad else need)[name], r
        # One key candidate fails a residual predicate in mixed_miss.
        assert len(r["rows"]) == need[name] - (name == "mixed_miss"), r


def dispatch(rows):
    """Compare the scan count with the requested layout. No split locations were captured."""
    assert len(rows) == 432
    seen = 0
    top = defaultdict(set)
    for r in rows:
        table, _, where, shape, _ = r["case"].split()
        if shape == "sum":
            splits = int(table[1:]) - (table == "W32" and where == "drop_range")
            assert [e for e, _ in r["scan"]] == [splits], r
            seen += 1
        else:
            assert shape == "top"
            top[r["case"].rsplit(" ", 1)[0]].add(r["scan"][0][0])
    assert seen == 216 and len(top) == 72 and any(len(counts) > 1 for counts in top.values())


def generated(rows):
    total = next(r for r in rows if r["case"] == "total")
    filters, joins = ([r for r in rows if r["case"].startswith(k)] for k in ("filter", "join"))
    assert (len(filters), len(joins), total["checked"]) == (500, 150, 500 * 11 + 150 * 12)
    causes = Counter()
    for r in filters:
        base = [c for c in r["wrong"] if c.startswith("_BASE_TABLE")]
        if base:
            # The scan of the base table is wrong too, and the filter holds BETWEEN with a literal NaN bound.
            assert "BETWEEN" in r["sql"] and "nan" in r["sql"] and len(r["wrong"]) == 11 and not r["signed"], r
            causes["nan"] += 1
        elif r["wrong"]:
            # Only indexes that hold F as a key part, and only filters that test its sign.
            assert r["signed"] and {c.split()[0] for c in r["wrong"]} <= {"MF", "MIF", "MFI"}, r
            causes["index sign"] += 1
    for r in joins:
        if r["wrong"]:
            assert r["signed"] and all(c.split()[0] in ("semi", "anti") and c.split()[1] != "APPLY_JOIN" for c in r["wrong"]), r
            causes["join sign"] += 1
    assert causes == {"nan": 2, "index sign": 93, "join sign": 7}, causes
    return causes


def nan(rows):
    wrong = defaultdict(set)
    for r in rows:
        same = r["short"] == r["expanded"] and r.get("not_short") == r.get("not_expanded")
        assert same is r["ok"]
        if not same:
            name, version = r["case"].rsplit(" ", 1)
            wrong[name].add(version)
    every = {"v1", "v5", "v9"}
    by = {r["case"]: r for r in rows}
    for v in every:
        # A stored NULL and a literal NULL do not give the same short-form result.
        for form in ("col x..nan", "expr", "col bound", "null bound"):
            r = by[f"{form} {v}"]
            assert r["short"]["rows"][0] == ["1", False] and r["expanded"]["rows"][0] == ["1", None], r
            assert r["not_short"]["rows"] == [["1"], ["2"], ["3"]] and r["not_expanded"]["rows"] == [["2"], ["3"]], r
        literal = by[f"literal null {v}"]
        assert literal["short"]["rows"] == [[str(i), None] for i in (1, 2, 3)] and literal["not_short"]["rows"] == [], literal
        if v != "v1":
            assert by[f"left join {v}"]["short"] == {"rows": []}
    assert wrong == {**{n: every for n in ("col x..nan", "not between", "expr", "col bound", "null bound")}, "in": {"v1", "v5"}}, wrong
    return wrong


def sets(rows):
    by = {r["case"]: r for r in rows}
    # Four alias-shadowed ANY_VALUE queries failed analysis. They supply no sign evidence.
    invalid = {f"any_value {t} v{v}" for t in ("PN", "NP") for v in (5, 9)}
    for field in ("all", "negative"):
        errors = {case for case, r in by.items() if isinstance(r.get(field), str)}
        assert errors == invalid and all(by[c][field].startswith("INVALID_ARGUMENT: Column F contains an aggregation") for c in errors)
    for v in ("v5", "v9"):
        r = by[f"except N1-P1 {v}"]
        assert (r["all"], r["negative"]) == ([], [["-0", True]])
        r = by[f"intersect N1-P1 {v}"]
        assert (r["all"], r["negative"]) == ([["-0", True]], [])
        r = by[f"union P1-N1 {v}"]
        assert (r["all"], r["negative"]) == ([["0", False]], [["-0", True]])
        r = by[f"group PN {v}"]
        assert (r["all"], r["negative"]) == ([["0", False], ["2", False]], [["-0", True]])


def keys(rows):
    for r in rows:
        if r["case"].startswith(("pk P", "unique")):
            assert r["states"] == ["OK", "ALREADY_EXISTS"], r
        if r["case"].startswith("pk P"):
            assert r["rows"] == [["0", False, "1"]] and r["lookup"] == {"0.0": [["0", "1"]], "-0.0": [["-0", "1"]]}, r
        if r["case"].startswith("index"):
            flipped = r["case"].endswith("flip")
            assert [x[1:] for x in r["base"][:2]] == ([["-0", "-0"], ["0", "0"]] if flipped else [["0", "0"], ["-0", "-0"]]), r
            assert [x[1:] for x in r["index"][:2]] == [["0", "0"], ["0", "-0"]], r


def partitioning(rows, maximum):
    # Compare like-for-like scans on the two copies, then before and after compaction.
    calls = {}
    for r in rows:
        phase, width, size, expr, trial = r["case"].split()
        copy, repeat = trial.split(".")
        assert r["scanned"] == (int(size) << 20) // int(width), r
        calls[phase, width, size, expr, copy, repeat] = r["executions"]
    assert len(calls) == 96 and (min(calls.values()), max(calls.values())) == (1, maximum)
    assert any(n != calls[p, w, s, e, "2", rep] for (p, w, s, e, c, rep), n in calls.items() if c == "1")
    assert any(n != calls["compacted", w, s, e, c, rep] for (p, w, s, e, c, rep), n in calls.items() if p == "loaded")


def main():
    capture = json.loads((HERE / "capture.json").read_text())
    assert set(capture["files"]) == {"results.jsonl", "differences.jsonl"}
    assert set(capture["targets"]) == {"2026.r6.3", "2026.r5.2"}
    for name, digest in capture["files"].items():
        assert hashlib.sha256((HERE / name).read_bytes()).hexdigest() == digest, name
    scripts = sorted(hashlib.sha256((HERE / n).read_bytes()).hexdigest() for n in ("paper.py", "signs.py"))
    assert all(t["sources"] == scripts for t in capture["targets"].values())

    def keyed(filename, count):
        raw = read(filename)
        by = {(r["series"], r["case"]): r for r in raw}
        assert len(by) == len(raw) == count, filename
        return by

    first = keyed("results.jsonl", 1894)
    changed = keyed("differences.jsonl", 172)
    for build, info in capture["targets"].items():
        assert info["observations"] == len(first)
        assert info["runtime"]["image"].endswith(":" + build) and info["runtime"]["platform"] == "linux/arm64"
    assert Counter(s for s, _ in changed) == {"whole": 124, "bytes": 48}
    for key, row in changed.items():
        original = first[key]
        # Only counters under LIMIT or in the partitioning test differed.
        fields = {k for k in original if original[k] != row[k]}
        assert original.keys() == row.keys() and fields, key
        if key[0] == "whole":
            assert " top " in key[1] and fields <= {"unions", "scan", "server_calls"}, key
        else:
            assert fields == {"executions"}, key
    causes = None
    for rows, maximum in ((first, 5), ({**first, **changed}, 4)):
        series = defaultdict(list)
        for (name, _), r in rows.items():
            series[name].append(r)
        assert set(series) == {"runs", "tail", "pairs", "whole", "random", "nan", "group", "keys", "bytes"}
        adjacent(series["runs"]), tail(series["tail"]), pairs(series["pairs"]), dispatch(series["whole"])
        partitioning(series["bytes"], maximum)
        causes = generated(series["random"])
        sets(series["group"]), keys(series["keys"])
        wrong = nan(series["nan"])
    print(json.dumps({"observations": len(first), "differences": len(changed), "generated": causes, "nan": {k: sorted(v) for k, v in wrong.items()}}))


if __name__ == "__main__":
    main()
