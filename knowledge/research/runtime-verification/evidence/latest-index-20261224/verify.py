"""Offline replay of the GoogleSQL matrices. No clients or credentials needed."""
from collections import Counter
import csv
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path

from cases import COLUMNS, LOADS, START, ddl, seed
from project import ENGINES, digest, encode, inputs

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE / (name + ".json")).read_text())


def table_digest(rows):
    hashes = []
    for row in rows:
        cols = [v.strftime("%Y-%m-%dT%H:%M:%S.%fZ") if isinstance(v, datetime) else v for v in row]
        hashes.append(hashlib.sha256(encode(cols).encode()).digest())
    return [len(hashes), hashlib.sha256(b"".join(sorted(hashes))).hexdigest()]


def check_results(load, key, limit, row, result):
    _, groups, depth, future = LOADS[load]
    drivers = range(0, groups, 4)
    last = depth - future - 1
    if key.startswith("latest-"):
        expected = [[f"o{g:05}", f"p{g}:{last}" if g else None] for g in drivers]
    elif key.startswith("group-"):
        expected = [[f"t{g % 7}", f"g{g:05}", f"p{g}:{last}"] for g in drivers if g]
    else:
        ts = str(START + timedelta(minutes=last))
        expected = [[f"o{g:05}", ts if g else None, f"i{item:05}"]
                    for g in drivers for item in range(4) for _ in range(2)]
    assert int(row["returned"]) == min(limit, len(expected))
    if key.startswith("sorted-"):
        expected = expected[:limit]
        assert digest(expected) == result["ordered_sha256"]
    elif limit < len(expected):
        # No outer order. Check membership with multiplicity, not a fixed prefix.
        members = result["members"]
        assert len(members) == limit
        assert not Counter(map(tuple, members)) - Counter(map(tuple, expected))
        expected = members
    assert digest(sorted(expected, key=encode)) == result["bag_sha256"]


def check_group(graph, key):
    _, _, order, method = key.split("-")
    ordered = order in ("ordered", "serial")
    stream = method == "stream" or (method == "default" and ordered)
    assert graph[0][0] == "Serialize Result" and graph[0][2] == [["", 1]]
    assert graph[1][0] == "Aggregate"
    assert graph[1][1]["iterator_type"] == ("Stream" if stream else "Hash")
    node = graph[1][2][0][1]
    assert (graph[node][0] == "Sort") == (stream and not ordered)
    if graph[node][0] == "Sort":
        node = graph[node][2][0][1]
    apply = "Cross Apply" if order in ("serial", "unbatched") else "Distributed Cross Apply"
    assert graph[node][0] == apply
    # Follow the driver rather than counting sorts on either side of the join.
    path = []
    while graph[node][2]:
        node = graph[node][2][0][1]
        path.append(graph[node][0])
        assert len(path) <= len(graph)
    assert ("Sort" in path) == ordered
    if ordered:
        assert "Aggregate" in path[:path.index("Sort")]


def check_access(load, key, row, graph):
    _, groups, depth, future = LOADS[load]
    drivers = groups // 4
    targets = [m["scan_target"] for op, m, _ in graph
               if op == "Scan" and not m["scan_target"].startswith("$")]
    desc = "-desc-" in key
    v = "VersionsLatestDesc" if desc else "Versions"
    assert row["v_seeks"] == ("" if desc else row["v_exec"])
    # These counts matched the size and repetition of the all-NULL group.
    # The fixture was insert-only. Keep them separate from rows_scanned.
    repeats = 1 if key.startswith(("latest-", "group-")) else 8
    assert row["deleted"] == row["v_deleted"]
    assert int(row["deleted"]) == (0 if desc else (depth - future) * repeats)
    scans = int(row["versions"])
    assert int(row["scanned"]) == scans + sum(int(row[k] or 0) for k in ("orders", "flags", "details"))
    if key.startswith(("group-", "latest-")):
        assert targets == ["OrdersByFlags", "Orders", v]
        assert int(row["v_exec"]) == drivers
        assert not any(row[k] for k in ("details", "d_rows", "d_seeks", "d_exec"))
        observed = (drivers - 1) * (depth - future)
        if key.startswith("group-"):
            check_group(graph, key)
            assert scans == ((drivers - 1) * depth if desc else observed)
        elif desc:
            assert [m["iterator_type"] for op, m, _ in graph if op == "Aggregate"] == ["Stream"]
            assert "Limit" in [n[0] for n in graph]
            observed = drivers - 1
            assert scans == observed * (future + 1)
        else:
            assert scans == observed
        assert int(row["v_rows"]) == observed
        return

    base = key.startswith("both-") and key.split("-")[2] == "base"
    d = "Details" if base else "DetailsByScheme"
    assert targets == ["OrdersByFlags", "Orders", d, v]
    assert row["v_exec"] == row["returned"]
    if key.endswith("-full"):
        assert int(row["d_seeks"]) == (13 * drivers - 1 if base else 2 * drivers)
        assert int(row["details"]) == 8 * drivers
        assert scans == 8 * (drivers - 1) * ((future + 1) if desc else (depth - future))
    if load != "wide":
        return
    mode = "default" if key.startswith("both-") else key.split("-")[2]
    batched = mode == "true" or (mode == "default" and row["engine"] == "omni")
    op = "Distributed Outer Apply" if batched else "Outer Apply"
    assert [n[0] for n in graph if n[0].endswith("Outer Apply")] == [op]
    n = int(row["returned"])
    if key.startswith("sorted-"):
        totals = {50: (574, 910), 250: (1974, 3710), 400: (2868, 4460), 2000: (12460, 12460)}
        assert int(row["scanned"]) == totals[n][batched]
    else:
        assert int(row["orders"]) == (min(n, drivers) if batched else (n + 7) // 8)
        if key.startswith("limit-"):
            totals = {50: (317, 360), 250: (1742, 1960), 400: (2660, 2860), 2000: (12460, 12460)}
            assert int(row["scanned"]) == totals[n][batched]


def main():
    if not __debug__:
        raise SystemExit("Use Python without -O")
    runtime, plans, results = map(read, ("runtime", "plans", "results"))
    tables = {t + parts[0]: table_digest(seed(load, t))
              for load, parts in LOADS.items() for t in COLUMNS}
    assert len(tables) == 24 and sum(n for n, _ in tables.values()) == 555600
    assert set(runtime) == set(ENGINES)
    for info in runtime.values():
        assert tables == info["tables"]
        assert info["ddl_sha256"] == digest([q for load in LOADS for q in ddl(load)])
        assert info["inputs_sha256"] == digest(list(inputs()))
        assert info["pin"]["package"].startswith("analyze_")
    with (HERE / "matrix.csv").open() as f:
        data = list(csv.DictReader(f))
    rows = {(r["engine"], r["load"], r["case"]): r for r in data}
    assert len(rows) == len(data) == 696
    assert {int(r["plan"]) for r in data} == set(range(len(plans)))
    assert {int(r["result"]) for r in data} == set(range(len(results)))
    differences = Counter()
    for area, load, key, _, args in inputs():
        for engine in ENGINES:
            row = rows[engine, load, key]
            info = runtime[engine]
            pin = info["pin"]
            issued = datetime.fromisoformat(row["issued"])
            assert issued - datetime.fromisoformat(pin["visible"]) >= timedelta(seconds=180)
            end = {"raw": "after", "control": "final", "sorted": "done"}[area]
            assert pin["pinned"] < row["issued"] < info["verified_at"][end]
            assert row["package"] == pin["package"] and row["request"] == row["effective"] == "9"
            assert row["plan"] == row["profile"]
            check_results(load, key, args["lim"], row, results[int(row["result"])])
            check_access(load, key, row, plans[int(row["profile"])])
        a, b = (rows[e, load, key] for e in ENGINES)
        for col in ("profile", "scanned", "result"):
            if a[col] != b[col]:
                assert load == "wide" and (key.startswith("both-") or "-default" in key)
                differences[area, col] += 1
        assert a["versions"] == b["versions"]
    assert differences == {
        ("raw", "profile"): 12, ("raw", "scanned"): 6, ("raw", "result"): 6,
        ("control", "profile"): 12, ("control", "scanned"): 9, ("control", "result"): 9,
        ("sorted", "profile"): 4, ("sorted", "scanned"): 3,
    }
    print("Verified 348 PLAN and PROFILE pairs per engine and 555600 seed rows")


if __name__ == "__main__":
    main()
