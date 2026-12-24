"""Replay the optimizer comparison offline using the retained projections."""
from collections import Counter
import csv
from datetime import datetime
import json
import math
from pathlib import Path
from statistics import median

from cases import LOADS, cases, seed
from project import ENGINES, REPEATED, canonical, digest

HERE = Path(__file__).resolve().parent
SQL = {name: (sql, args) for name, sql, args in cases()}
CTE = {"single", "shared", "shared_pipe", "join", "left_apply", "right_apply"}
LOOKUP = {"apply", "bound_item", "same_scheme", "absent_scheme"}


def expected(load):
    """Derive the expected multiset before checking either engine."""
    groups, depth, items, _ = LOADS[load]
    selected = [g for g in range(groups) if g % 8 >= 3]
    result = {}
    for case in LOOKUP:
        rows = []
        for g in selected:
            order = f"o{g:05}"
            if case == "absent_scheme":
                rows.append([order, None])
            else:
                for i in range(1 if case == "bound_item" else items):
                    rows.extend([[order, f"i{i:05}"]] * (1 if case == "same_scheme" else 2))
        result[case] = rows
    # Last version is in the future, previous creation time is NULL.
    # After choosing the latest, drop expired and soft-deleted rows.
    latest = [[f"t{g%4}", f"g{g:05}", f"p{g}:{depth-3}"] for g in range(groups) if g % 8 not in (3, 4)]
    for case in ("array", "any", "correlated"):
        result[case] = latest
    result["subset"] = [[f"o{g:05}", f"p{g}:{depth-3}"] for g in selected]
    top = [[f"o{g:05}"] for g in selected[:5]]
    for case in ("ordered", "ordered_pipe", "single", "join", "left_apply", "right_apply"):
        result[case] = top
    for case in ("shared", "shared_pipe", "duplicate"):
        result[case] = top * 2
    return {k: (len(v), digest(sorted(v, key=canonical))) for k, v in result.items()}


def structural(graph):
    # Keep edge roles, exclude scalar condition text only from this comparison.
    return [(name, meta, [(role, dest if isinstance(dest, int) else None) for role, dest in links])
            for name, meta, links in graph]


def check_graph(sql, load, version, graph, row):
    names = Counter(node[0] for node in graph)
    spools = (1, 2) if sql in ("shared", "shared_pipe") else (1, 1) if sql == "right_apply" else (0, 0)
    assert (names["SpoolBuild"], names["SpoolScan"]) == spools
    if sql in LOOKUP:
        groups, _, items, schemes = LOADS[load]
        selected = groups * 5 // 8
        use_gap = version >= 7 and load in ("s32", "wide")
        seeks = ""
        reads = selected * items * schemes
        if sql == "bound_item":
            reads, seeks = 2 * selected, str(2 * selected)
        elif use_gap:
            reads = {"apply": 640, "absent_scheme": 0, "same_scheme": 320}[sql]
            seeks = "645" if sql == "same_scheme" else "965"
        assert (int(row["details_scanned"]), row["details_seeks"]) == (reads, seeks)
        idx, = [n for n, (_, meta, _) in enumerate(graph) if meta.get("scan_target") == "Details"]
        seek = [t for role, t in graph[idx][2] if role == "Seek Condition"]
        assert len(seek) == 1 and ("Scheme" in seek[0]) == (use_gap or sql == "bound_item")
        if sql != "bound_item":
            residual = [t for name, _, links in graph if name == "Filter Scan"
                        and any(dest == idx for _, dest in links)
                        for role, t in links if role == "Residual Condition" and "Scheme" in t]
            assert bool(residual) != use_gap
    else:
        assert not row["details_seeks"] and not row["details_scanned"]
    if version == 9:
        if sql in ("array", "any"):
            assert (names["Sort Limit"] > 0) == (sql == "array")
            if sql == "array":
                assert any(n == "Sort Limit" and m.get("call_type") == "Global" for n, m, _ in graph)
                assert any(n == "Aggregate" and m.get("iterator_type") == "Stream" for n, m, _ in graph)
        if sql == "any" and load == "deep":
            assert names["Sort"] > 0
            assert any(n == "Aggregate" and m.get("iterator_type") == "Stream"
                       and m.get("call_type") == "Local" for n, m, _ in graph)
        if sql == "correlated":
            assert not names["Hash Join"]
            assert any(m.get("scan_target") == "Orders" and m.get("Full scan") == "true" for _, m, _ in graph)


def verify():
    graphs = json.loads((HERE / "plans.json").read_text())
    results = json.loads((HERE / "results.json").read_text())
    loads = json.loads((HERE / "loads.json").read_text())
    assert len(loads) == len(ENGINES) * len(LOADS) == 18 and len(SQL) == 19
    assert {(r["engine"], r["load"]) for r in loads} == {(e, l) for e in ENGINES for l in LOADS}
    for r in loads:
        data = seed(r["load"])
        assert r["counts"] == {k: len(v) for k, v in data.items()}
        # Orders is keyed by OrderId, so the one-driver-per-group property
        # needed by the correlated form is a fixture condition only.
        groups = {(tenant, key) for tenant, key, *_ in data["Versions"]}
        assert Counter((row[1], row[2]) for row in data["Orders"]) == Counter(groups)
        assert r["package"].startswith("analyze_") and datetime.fromisoformat(r["first"]) < datetime.fromisoformat(r["last"])
    with (HERE / "matrix.csv").open() as f:
        raw = list(csv.DictReader(f))
    rows = {(r["engine"], r["load"], r["sql"], int(r["request"]), int(r["sample"])): r for r in raw}
    assert len(raw) == len(rows) == 3528
    assert {int(r["profile"]) for r in raw} == set(range(len(graphs)))
    assert {int(r["result"]) for r in raw} == set(range(len(results)))
    seen = Counter()
    for load in LOADS:
        wanted = expected(load)
        for sql in SQL:
            for v in range(1, 10):
                samples = range(6 if v == 9 and sql in REPEATED else 1)
                ref = rows["omni", load, sql, v, 0]
                for engine in ENGINES:
                    for i in samples:
                        r = rows[engine, load, sql, v, i]
                        seen["PROFILE"] += 1
                        if i == 0:
                            seen["PLAN"] += 1
                            assert r["plan"] == r["profile"]
                        else:
                            assert r["plan"] == ""
                        assert int(r["effective"]) == (4 if sql in CTE and v == 5 else v)
                        assert int(r["rows_scanned"]) >= 0
                        assert math.isfinite(float(r["cpu_ms"])) and float(r["cpu_ms"]) >= 0
                        for key in ("rows_returned", "result", "rows_scanned", "details_scanned", "details_seeks"):
                            assert r[key] == ref[key], (key, engine, load, sql, v, i)
                        if sql in wanted:
                            assert (int(r["rows_returned"]), results[int(r["result"])]) == wanted[sql]
                        else:
                            assert sql in ("unordered", "unordered_pipe") and int(r["rows_returned"]) == 5
                        graph = graphs[int(r["profile"])]
                        check_graph(sql, load, v, graph, r)
                        assert structural(graph) == structural(graphs[int(ref["profile"])])
                        delta = sql == "unordered_pipe" and engine == "managed"
                        assert (r["profile"] != ref["profile"]) == delta
                        if delta:
                            assert "@_auto_p" in canonical(graph) and "@_auto_p" not in canonical(graphs[int(ref["profile"])])
                        if sql in ("ordered_pipe", "shared_pipe", "unordered_pipe"):
                            plain = rows[engine, load, sql.removesuffix("_pipe"), v, 0]
                            assert structural(graphs[int(plain["profile"])]) == structural(graph)
                            assert (plain["result"], plain["rows_scanned"]) == (r["result"], r["rows_scanned"])
        for engine in ENGINES:
            scans = [int(rows[engine, load, q, 9, 0]["rows_scanned"]) for q in ("array", "any", "correlated")]
            assert scans[0] == scans[1] > scans[2]
            cpu = [median(float(rows[engine, load, q, 9, i]["cpu_ms"]) for i in range(1, 6))
                   for q in ("array", "any", "correlated")]
            print(engine, load, "v9 array/any/correlated scans", scans, "median cpu_ms", cpu)
    assert seen == {"PLAN": 3078, "PROFILE": 3528}
    print("Verified", dict(seen), "across both engines")


if __name__ == "__main__":
    verify()
