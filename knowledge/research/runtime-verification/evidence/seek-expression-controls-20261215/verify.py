"""Check the retained projections and replay inputs offline."""

import csv
import json
from pathlib import Path
import re

from seed import batches

root = Path(__file__).parent
spec = json.loads((root / "inputs.json").read_text())
assert {name: len(rows) for name, _, rows in batches()} == {
    "GroupsT": 20, "Entries": 400, "RangesT": 100, "Labels": 20, "Routes": 50, "Jobs": 300,
}
assert set(spec["images"]) == {"2026.r4-lts.3", "2026.r5.2"}
for info in spec["images"].values():
    assert re.search(r"@sha256:[0-9a-f]{64}$", info["image"])
    assert set(info["analyzed"]) == {"plain", "cover"}
    assert len(set(info["analyzed"].values())) == 2
for case in spec["cases"].values():
    bindings = case["params"] or {}
    assert set(re.findall(r"@(\w+)", case["sql"])) == set(bindings)
    assert bindings.keys() <= spec["parameter_types"].keys()

with (root / "observations.csv").open(newline="") as stream:
    records = list(csv.DictReader(stream))
rows = {(r["stage"], r["case"], int(r["version"])): r for r in records}
assert len(records) == len(rows) == 114
assert set(rows) == {
    (stage, case, version)
    for stage, cases in [("plain", spec["cases"]), ("cover", spec["repeat_after_alter"])]
    for case in cases for version in (4, 5, 9)
}


def check(case, width, seeks, reads, returned, stage="plain"):
    row = rows[stage, case, version]
    fields = ("width", "seek_count", "scan_rows", "returned")
    assert [row[k] for k in fields] == list(map(str, (width, seeks, reads, returned))), row
    assert int(row["query_rows_scanned"]) >= reads
    return row


for version in (4, 5, 9):
    for case, count in [("routes0", 49), ("routes48", 1), ("exclude", 49)]:
        plain = check(case, 2 if version == 9 else 0, count if version == 9 else "-",
                      count * 100, count * 2)
        cover = check(case, 0 if version == 4 else 3, "-" if version == 4 else count,
                      count * 2, count * 2, "cover")
        assert (plain["target"], cover["target"]) == ("Jobs", "ByRoute")
    for suffix in ("TRUE", "FALSE"):
        for case in ("direct", "cast"):
            check(case + suffix, 0, "-", 20, 20)
        for case in ("plus0", "length", "plus1"):
            matches = 19 if case == "plus1" else 20
            check(case + suffix, 3, 20, matches, matches)
    for prefix, per_group in [(1, 20), (2, 2), (3, 1)]:
        for guards, groups in enumerate([20, 10, 9]):
            width = min(prefix + 1, 3) if guards else 0
            seeks = groups if guards and prefix < 3 else "-"
            check(f"prefix{prefix}guards{guards}", width, seeks, per_group * groups, 20)
    if version == 9:
        check("skipnone", 0, "-", 20, 18)
        check("span0", 0, "-", 70, 70)
        check("span1", 1, 1, 70, 70)
        check("span3", 1, 1, 31, 6)
    else:
        check("skipnone", 2, 2, 18, 18)
        for case in ("span0", "span1"):
            check(case, 2, 141, 70, 70)
        check("span3", 2, 63, 6, 6)
    for bounds, count in [("low", 14), ("high", 14), ("both", 10)]:
        check("skip" + bounds, 2, 2, count, count)
    check("span2", 0, "-", 100, 6)
    eq = check("null0", 0, "-", 2, 0)
    assert "IS_NOT_DISTINCT_FROM" in eq["seek"] and "= @s" in eq["residual"]
    check("null1", 0, "-", 2, 2)
    check("null2", 1, 1, 2, 2)
    literal = check("null3", 0, "-", 1, 1)
    assert "IS_NOT_DISTINCT_FROM" in literal["seek"] and not literal["residual"]
    check("filtered", 0, "-", 0, 0)
