"""Check the retained subsets of nine previous experiments without a database."""

from collections import Counter
from datetime import datetime, timedelta
from itertools import product
import json
from pathlib import Path
import statistics


def load(name):
    return json.loads(Path(__file__).with_name(name + ".json").read_bytes())


def matrix(block, keys, axes):
    data = block["data"]
    assert all(len(r) == len(block["columns"]) for r in data)
    actual = [tuple(r[k] for k in keys) for r in data]
    assert len(actual) == len(set(actual)) and set(actual) == set(product(*axes))
    return data


def labelled(block, *axes):
    names = ["-".join(seq) for seq in product(*axes)]
    return matrix(block, [0], [names])


def check_seek():
    seek = load("seek")
    q1 = seek["Q1"]
    rows = labelled(q1, ["q1"], ["34", "35", "36"], ["eq", *"0123"], ["base", "miss", "other"], "12")
    for case, prefixes, pos, read, seeks in rows:
        _, cut, p, miss, _ = case.split("-")
        assert q1["cuts"]["Steps" + cut] == [[2, int(cut), 0], [2, 100, 0], [2, 200, 0]]
        assert prefixes == [2] + q1["q1_prefixes"][:int(p) if p != "eq" else 0]
        assert pos == sorted(q1["q1_ps_base"] + {"base": [], "miss": [35], "other": [36]}[miss])
        assert read == 8 and seeks == len(prefixes) * len(pos) + int(int(cut) in pos)
    q2 = seek["Q2"]
    assert len(q2["auto"]) == 10 and q2["widths"] == ["auto", *"01234"]
    for form, width, display, read, outcome, error in matrix(q2, [0, 1], [q2["auto"], q2["widths"]]):
        ceiling = 1 if form in ("param", "unit", "unnest") else 3
        if width == "auto" or int(width) <= ceiling:
            assert outcome == "accepted" and error is None and read is not None
            if width == "auto":
                assert display == ("2" if form in ("derived", "inside") else "0")
                if form in ("pre", "inside"):
                    assert read == 10
        else:
            assert (outcome, error, read) == ("rejected", "InvalidArgument", None)
    q3 = seek["Q3"]
    counts = Counter()
    for table, layout, _, start, read, returned in matrix(
            q3, range(4), [q3["tables"], ["plain", "cut"], ["or", "in"], q3["s"]]):
        # A cut at the second interval's first position behaved differently
        # when a trailing key existed, even with the same value as the cut.
        inside = start + 3 < 200 < start + 100
        edge = start + 100 == 200 and table == "Two"
        assert returned == 8 and read == (8 if layout == "cut" and (inside or edge) else 104)
        counts[read] += 1
    assert counts == {8: 34, 104: 110}
    print("Q1-Q3: 90 position lists, 60 width requests, 144 interval pairs")


def check_union():
    d = load("union")
    previous = {}
    multi = 0
    for case, parent, offset, reported, execs, local, n, remote, ids in labelled(
            d, d["orders"], d["hints"], map(str, d["offsets"]), "12"):
        order, _, pos, _ = case.split("-")
        assert int(pos) == offset and remote == f"{n}/9"
        assert len(ids) == 3 and previous.setdefault((order, pos), ids) == ids
        assert execs in (1, n + 1)
        # This is a fit to one page size and nine offsets, not a transport rule.
        extra = {"Limit": offset + 3, "Sort Limit": local,
                 "Minor Sort Limit": 11 if offset <= 7 else offset + 11}
        assert reported == extra[parent] + (0 if execs == 1 else local)
        multi += execs > 1
    assert multi == 54 and len(d["data"]) == 270
    print("Q4-Q6: 216 single and 54 multiple Distributed Union execution counts")


def timestamp(s):
    # All nine-digit fixtures have microsecond precision. Reject nonzero
    # nanoseconds instead of silently truncating them in a boundary check.
    assert len(s) == 30 and s.endswith("000Z")
    return datetime.strptime(s[:-4], "%Y-%m-%dT%H:%M:%S.%f")


def check_plans():
    d = load("version")
    versions = Counter()
    for case, version, minimum, rows in labelled(d, d["families"], "123456", ["api5", "hint5"]):
        family, size, mode = case.split("-")
        expected = family == "cte" or int(size) + (family == "unused") >= 5
        assert version == ("4" if expected and mode == "api5" else "5")
        assert minimum == 1 and int(rows) > 0
        versions[mode, version] += 1
    assert versions == {("api5", "4"): 19, ("api5", "5"): 23, ("hint5", "5"): 42}
    d = load("timestamp")
    for case, cutoff, condition, matched, rows in labelled(
            d, ["Mid", "Stripe", "Tail"], ["pre", "post"], ["t1m", "t1", "t2m", "t2"], ["on", "off"]):
        table, stage, bound, flag = case.split("-")
        stamp = d["stamps"][table][bound[:2]]
        actual = timestamp(cutoff)
        assert timestamp(stamp) - actual == timedelta(microseconds=bound.endswith("m"))
        assert condition == (flag == "on")
        assert matched == {"t1m": 8192, "t1": 1024, "t2m": 1024, "t2": 0}[bound]
        assert rows == (matched if condition and (stage == "pre" or not matched) else 8192)
    print("Q8-Q9: 84 version comparisons and 48 timestamp filters")


def check_sql():
    d = load("auto")
    names = "all leading short medium prefix narrow exact any escpct escunder inner sys arr sysparam".split()
    result = {}
    for case, sql, recorded, outcome, matched, rows in labelled(d, names, ["OFF", "AUTO", "ON"]):
        group, mode = case.split("-")
        rejected = (group == "sys" and mode != "ON") or (group == "arr" and mode == "ON")
        assert rejected == (outcome == "rejected") == (recorded is None)
        if rejected:
            continue
        if group == "sysparam" or mode != "ON":
            assert recorded == sql
        elif group == "sys":
            assert "LIMIT @_auto_p0_int64" in recorded
        else:
            assert "LIKE @_auto_p0_string" in recorded and rows == 10002
        if group in names[:11]:
            assert result.setdefault(group, matched) == matched
            if group == "prefix":
                assert matched == 102 and rows == (10002 if mode == "ON" else 102)
    d = load("advice")
    for case, package, counts, reads, advice in labelled(
            d, ["orig", "both", "replaced"], "01234", ["pass1", "pass2"]):
        phase, n, _ = case.split("-")
        assert package.startswith("analyze_")
        key, stored = {"orig": (48, 24), "both": (84, 48), "replaced": (60, 48)}[phase]
        assert counts == [key] * (2 * int(n)) + [stored] * (8 - 2 * int(n))
        assert reads == {"orig": [12000, 24, 12000], "both": [12, 24, 12], "replaced": [12, 12, 12]}[phase] * 2
        ddl = ["ALTER INDEX BigByK ADD STORED COLUMN V;"] if phase == "orig" else []
        assert advice == [ddl, [], ddl] * 2
    print("Q12-Q13: 42 SQL attempts, 30 mixes with 240 commits and 180 profiles")


def check_buckets():
    d = load("buckets")
    for case, package, edits, size, total, mean, sd, buckets in labelled(
            d, ["Concentrated", "Spread", "Short"], ["pre", "delta", "final"], ["old", "now"]):
        table, stage, stamp = case.split("-")
        assert len(set(d["edit_keys"][table])) == 4
        assert package.startswith("analyze_") and size == 8000 * 64
        assert edits == (4 if stage != "pre" and stamp == "now" else 0)
        affected = {"Concentrated": 1, "Spread": 4, "Short": 0}[table] if (stage, stamp) == ("final", "old") else 0
        # A feasible set of samples. The intervals do not identify individual observations.
        sample = [0] * (6 + affected) + [999] * 4 + [1000, 1] * (4 - affected) + [1001] * affected
        assert len(sample) == sum(int(b[2]) for b in buckets) == 18 and int(total) == sum(sample)
        assert abs(float(mean) - statistics.mean(sample)) < 0.0051
        assert abs(float(sd) - statistics.pstdev(sample)) < 0.0051
        for lo, hi, count in buckets:
            assert sum(int(lo) <= n < int(hi) for n in sample) == int(count)
    print("Q17: 18 historical and current histograms")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_seek()
    check_union()
    check_plans()
    check_sql()
    check_buckets()
