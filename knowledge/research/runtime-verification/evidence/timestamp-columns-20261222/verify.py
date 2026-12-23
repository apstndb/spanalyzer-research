"""Offline consistency checks for this fixture. No access to Spanner."""
from collections import Counter
import csv
import hashlib
from itertools import product
import json
from pathlib import Path
import re

import null_fixture
import timeline
from ordercases import contrasts

ROOT = Path(__file__).resolve().parent
NUMBERS = ("requested", "effective", "scanned", "deleted", "filtered", "matched", "id_sum", "payload_bytes")
ROWS = 4096


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def read(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


def load_matrix(name, engines, counts, stages):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    sizes = {k: [int(r.pop(k + "_data_bytes_read")) for r in rows] for k in engines}
    for r in rows:
        for k in NUMBERS:
            r[k] = int(r[k])
        assert r["requested"] == r["effective"]
        assert r["scanned"] == r["filtered"] + r["matched"]
        assert r["payload_bytes"] == 48 * r["matched"]
    runtime = read("runtime")[name]
    assert set(engines) == runtime.keys()
    for engine, run in runtime.items():
        assert run["projection_sha256"] == digest(rows) and run["pairs"] == len(rows)
        assert run["data_bytes_read_sha256"] == digest(sizes[engine])
        assert run["pkg"].startswith("analyze_") and run["at"] < run["first"] < run["last"]
        assert {k: t["count"] for k, t in run["commits"].items()} == counts
        assert [op["stage"] for op in run["operations"]] == stages
        for op in run["operations"]:
            assert op["metadata"].endswith(".CompactDatabaseMetadata")
            assert run["first"] < op["submitted"] < op["finished"] < run["last"]
        if name == "density":
            assert run["commits"]["seed"]["when"] < run["at"]
        if name == "probes":
            c, u, d, p = (run["commits"][k]["when"] for k in "cudp")
            assert c < u < d < run["at"]
            assert run["operations"][0]["finished"] < p < run["operations"][1]["submitted"]
        if engine != "managed":
            tag = {"lts": "2026.r4-lts.3", "r6": "2026.r6.2"}[engine]
            assert run["image"]["requested_image"].endswith(":" + tag)
    return rows, sizes


def check_condition(r, expr):
    # The input grammar here is only the handful of expressions in the fixture.
    # A top-level OR has no independent lower bound. The guarded OR is nested.
    eligible = None
    if r["hint"] != "false" and " OR " not in expr.split(" AND ")[0]:
        first = re.search(r"\b(?!PlainAt\b)(\w+) >=? @(\w+)", expr)
        commuted = re.search(r"@(\w+) < (\w+)", expr)
        if first:
            eligible = first.groups()
        elif commuted:
            eligible = commuted.group(2), commuted.group(1)
    assert (r["chosen"], r["bound"]) == (eligible or ("", "")), r
    key = r["plan"]
    assert key == r["profile"]
    cond = PREDICATES[key]
    seen.add(key)
    assert key == digest(cond)[:16]
    assert cond[0] == ["Distributed Union", "Split Range", "true"]
    assert cond[1][:2] == ["Filter Scan", "Residual Condition"]
    assert len(cond) == (3 if eligible else 2)
    if eligible:
        assert cond[2][:2] == ["Scan", "Timestamp Condition"]
        raw = cond[2][2]
        col, binding = eligible
        assert re.findall(r"[$@](\w+)", raw)[:2] == [col, binding]
        assert raw.startswith("($" + col + " >= ")
        strict = f"{col} > @{binding}" in expr or f"@{binding} < {col}" in expr
        if strict:
            assert f"TIMESTAMP_ADD(@{binding}, 1, NANOSECOND)" in raw
        else:
            assert raw == "($" + col + " >= @" + binding + ")"
    if r["case"] in {"changed_deleted", "deleted_changed", "older_first", "newer_first"}:
        assert all("$" + col in cond[1][2] for col in ("UpdatedAt", "DeletedAt"))


def check_probes():
    commits = {"c": 49152, "u": 8192, "d": 8192, "p": 4}
    rows, sizes = load_matrix("probes", ("managed", "lts", "r6"), commits, ["d", "p"])
    matrix = {}
    for phase, table, case, hint in product(timeline.PHASES, timeline.TABLES, timeline.CASES, timeline.HINTS):
        expr = timeline.CASES[case]
        if "@p" in expr.split() and phase in ("fresh", "compacted"):
            continue
        matrix[phase, table, case, hint, 9] = (expr, timeline.expected(case))
    for v, (label, expr, _) in product(range(4, 10), contrasts()):
        matrix["contrast", "EventsForward", label, "auto", v] = (expr, [0, 0, 0])
    assert len(matrix) == len(rows) == 942
    by_case = {}
    selected = []
    for i, r in enumerate(rows):
        key = (r["phase"], r["table"], r["case"], r["hint"], r["requested"])
        expr, expected = matrix.pop(key)
        assert [r["matched"], r["id_sum"], r["payload_bytes"]] == expected
        check_condition(r, expr)
        if not r["chosen"]:
            assert (r["scanned"], r["deleted"]) == (ROWS, 0)
        # Compare both declarations and both pushdown-on forms, excluding byte readings.
        if r["hint"] != "false":
            sig = (r["plan"], r["scanned"], r["deleted"])
            assert by_case.setdefault((r["phase"], r["case"]), sig) == sig
        if key[:2] == ("compacted", "EventsForward") and key[2] in ("changed_deleted", "deleted_changed") and key[3] == "auto":
            selected.append((r["case"], [v[i] for v in sizes.values()]))
    assert dict(selected) == {"changed_deleted": [115245, 25374, 25478], "deleted_changed": [74000, 12687, 12739]}
    assert Counter((r["hint"], bool(r["chosen"])) for r in rows) == {
        ("false", False): 280, ("true", True): 240, ("true", False): 40,
        ("auto", True): 336, ("auto", False): 46,
    }
    for case, expected in {
        "changed_deleted": [(4096, 0)] * 4,
        "deleted_changed": [(2048, 2048)] * 4,
        "older_first": [(4096, 0)] * 4,
        "newer_first": [(0, 0), (0, 0), (0, 1), (2048, 2048)],
        "created_latest": [(0, 0), (0, 0), (0, 1), (4096, 0)],
        "deleted_latest": [(0, 0), (0, 0), (0, 1), (2048, 2048)],
        "payload_inclusive": [(0, 1), (4096, 0)],
        "updated_payload": [(0, 0)] * 2,
    }.items():
        assert [by_case[p, case][1:] for p in timeline.PHASES if (p, case) in by_case] == expected
    for case in ("same_column", "bind_cp"):
        assert by_case["contrast", case][1:] == (4096, 0)
    for case in ("same_reversed", "bind_pc"):
        assert by_case["contrast", case][1:] == (0, 0)
    calls = json.loads((ROOT.parent / "managed-observe-20261222" / "observe.json").read_bytes())["plan"]
    for case in ("changed_deleted", "deleted_changed", "older_first", "newer_first"):
        chosen = next(r["chosen"] for r in rows if r["case"] == case and r["hint"] == "auto")
        assert calls["time-" + case.replace("_", "-")]["timestamp"] == [f"(${chosen} >= ?)"]


def check_density():
    rows, _ = load_matrix("density", ("lts", "r6"), {"seed": 49152}, ["seed"])
    matrix = {(p, col, case, h): (expr, residues) for p, h in product(("initial", "compacted"), timeline.HINTS)
              for col, case, expr, residues in null_fixture.cases()}
    assert len(matrix) == len(rows) == 258
    nulls = {c: sum(null_fixture.seed(i, True)[idx] is None for i in range(ROWS))
             for idx, c in enumerate(null_fixture.COLUMNS)}
    for r in rows:
        col, case = r["column"], r["case"]
        expr, residues = matrix.pop((r["phase"], col, case, r["hint"]))
        check_condition(r, expr)
        ids = [i for i in range(ROWS) if i % 4 in residues]
        assert r["requested"] == 9 and (r["matched"], r["id_sum"]) == (len(ids), sum(ids))
        target = col if case == "nonnull" else r["chosen"]
        if case == "strict" and target:
            expected = (0, 0)
        else:
            deleted = nulls[target] if target else 0
            expected = (ROWS - deleted, deleted)
        assert (r["scanned"], r["deleted"]) == expected


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    PREDICATES = read("predicates")
    seen = set()
    check_probes()
    check_density()
    assert seen == PREDICATES.keys()
    print("Checked 942 pairs per engine, 258 extra pairs per Omni build and four managed CLI captures")
