"""Replay only the retained fields, with no imports from either live harness."""
import calendar
import csv
import datetime as dt
import hashlib
from itertools import product
import json
from pathlib import Path
import re

BASE = Path(__file__).resolve().parent
ARCHES = ("arm64", "amd64")


def retained(name, cases):
    with (BASE / (name + ".csv")).open(newline="") as f:
        rows = list(csv.DictReader(f))
    pairs = {(row["arch"], row["case"]): row for row in rows}
    assert len(rows) == len(pairs)
    assert set(pairs) == set(product(ARCHES, cases))
    return pairs


def q8():
    modes = ("api5", "hint5", "api9")
    negative = {"view", *(f"{name}-{mode}" for name, mode in product(("nested", "unused"), modes))}
    positive = {f"{source}{arms}-{mode}": (source, arms, mode)
                for source, arms, mode in product(("cte", "inline"), ("1", "4", "5", "5dead"), modes)}
    rows = retained("q8", negative | positive.keys())
    for (_, key), row in rows.items():
        if key in negative:
            assert row["error"] == "InvalidArgument"
            assert all(row[k] == "" for k in ("minimum", "version", "rows", "scans", "unit_relations"))
            continue
        source, arms, mode = positive[key]
        scans = 1 if source == "cte" else (4 if arms == "5dead" else int(arms))
        fallback = mode == "api5" and (source == "cte" or arms.startswith("5"))
        assert row["version"] == ("4" if fallback else mode[-1])
        assert row["error"] == "" and row["minimum"] == "1"
        assert int(row["scans"]) == scans and int(row["rows"]) == 5 * scans
        assert int(row["unit_relations"]) == int(arms == "5dead")


def stamp_ns(value):
    # Python 3.10 rejects nine fractional digits. Later releases can silently
    # discard the last three, hiding a different snapshot or cutoff.
    parts = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:[.]([0-9]{1,9}))?Z", value)
    assert parts, value
    seconds = dt.datetime.fromisoformat(parts[1])
    nanos = int((parts[2] or "").ljust(9, "0"))
    return calendar.timegm(seconds.timetuple()) * 1_000_000_000 + nanos


def q9():
    bounds = ("t1m", "t1", "t2m", "t2")
    matrix = product(("early", "late"), ("pre", "post"), bounds, ("count", "payload"), ("on", "off"))
    rows = retained("q9", ("-".join(parts) for parts in matrix))
    fixed = {}
    for (arch, key), row in rows.items():
        db, stage, bound, _, hint = key.split("-")
        t1, t2 = stamp_ns(row["t1"]), stamp_ns(row["t2"])
        assert t2 - t1 > 1_000_000_000
        control = (t1, t2, row["package"])
        assert row["package"].startswith("analyze_") and row["version"] == "9"
        assert fixed.setdefault((arch, db), control) == control
        cutoff = t1 if bound.startswith("t1") else t2
        if bound.endswith("m"):
            cutoff -= 1_000  # One microsecond.
        assert stamp_ns(row["cutoff"]) == cutoff
        matches = dict(t1m=8192, t1=1024, t2m=1024, t2=0)[bound]
        assert int(row["matches"]) == matches
        pruned = hint == "on" and (bound == "t2" or (db, stage) == ("early", "pre"))
        assert int(row["rows"]) == (matches if pruned else 8192)
        assert row["deleted"] == "0" and row["executions"] == "1"


def q11():
    cases = json.loads((BASE / "q11.json").read_bytes())
    assert len(cases) == 4 and {r["case"] for r in cases} == {"orig", "swap", "orig-cut", "swap-cut"}
    for row in cases:
        swap, cut = row["case"].startswith("swap"), row["case"].endswith("-cut")
        assert row["version"] == "9" and row["arm64"] == row["amd64"]
        columns = [("LeftEntries", [[115]] if cut else [[115], [125]]), ("RightEntries", [[215], [225]])]
        if swap:
            columns.reverse()
        assert row["values"] == [[i, columns[0][1], columns[1][1]] for i in (1, 3, 4)]
        raw = json.dumps(row["values"], separators=(",", ":")).encode()
        assert hashlib.sha256(raw).hexdigest() == row["digest"]
        bindings = row["arm64"]
        assert bindings["outer"] == ["ProbeId", "PartB", "Gate", "PartDigest"]
        assert len(bindings["branches"]) == 2
        for i, branch in enumerate(bindings["branches"], 1):
            stem = "struct" if i == 1 else "struct_1"
            source = "$PartC" if i == 1 else "$PartC_2"
            target = columns[i-1][0]
            seek = f"(($PartDigest_{i} = $PartDigest) AND ($PartB_{i} = $PartB))"
            if cut and target == "LeftEntries":
                seek += f" AND ({source} < 120)"
            assert branch == dict(array=f"$sv_{i}", ref="$"+stem, column=stem+".PartC",
                                  source=source, target=target, seek=seek)


def q17():
    cases = (f"r{r}-k{k}-{read}" for r, k, read in product((3, 4, 5), (0, 1, 4), ("old", "now")))
    rows = retained("q17", cases)
    packages, snapshots = {}, {}
    for (arch, key), row in rows.items():
        r, k, read = key.split("-")
        assert row["version"] == "9" and row["package"].startswith("analyze_")
        assert packages.setdefault(arch, row["package"]) == row["package"]
        old = read == "old"
        if old:
            point = stamp_ns(row["snapshot"])
            assert snapshots.setdefault(arch, point) == point
        else:
            assert row["snapshot"] == "strong"
        edits = int(k[1:])
        assert int(row["visible_edits"]) == (0 if old else edits)
        assert row["executions"] == "8" and row["rows"] == "8000"
        shifted = edits if old else 0
        expected = {0: 6 + shifted, 256: 8}
        if shifted < 4:
            expected[1 if r == "r3" else 4] = 4 - shifted
        buckets = {int(k[3:]): int(v) for k, v in row.items() if k.startswith("lo_") and v != ""}
        assert buckets == expected and sum(buckets.values()) == 18


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    assert stamp_ns("2026-12-20T14:52:58.511253621Z") - stamp_ns("2026-12-20T14:52:58.511253620Z") == 1
    q8()
    q9()
    q11()
    q17()
    print("Per architecture: Q8 24 reads and 7 rejections, Q9 64, Q11 4, Q17 18.")
