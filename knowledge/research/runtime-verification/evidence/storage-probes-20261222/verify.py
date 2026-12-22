"""Recompute fixture results and compare two retained Omni runs without a client."""

from collections import Counter
from datetime import datetime, timedelta
import hashlib
from itertools import product
import json
from pathlib import Path

import fixture

ROOT = Path(__file__).resolve().parent
VERSIONS = (4, 5, 9)
LAYOUTS = ("AscAuditLogs", "DescAuditLogs")
CHILDREN = ("StrictChildren", "LooseChildren")


def load(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


def sha(value):
    raw = json.dumps(value, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def indexed(rows, count):
    cases = {r["case"]: r for r in rows}
    assert len(cases) == len(rows) == count
    return cases


def check_projections(sql, trees, *, statements, shapes):
    assert len(sql) == statements and len(trees) == shapes
    assert all(sha(stmt)[:16] == key for key, stmt in sql.items())
    for key, nodes in trees.items():
        numbers = {n[0] for n in nodes}
        assert nodes and sha(nodes)[:16] == key and len(numbers) == len(nodes)
        assert all(c in numbers for n in nodes for c in n[-1])


def check_inputs():
    batches = list(fixture.batches())
    seed = load("seed")
    assert len(seed) == len(batches) == 55
    for batch, record in zip(batches, seed):
        assert record["table"] == batch["table"] and record["offset"] == batch["offset"]
        assert record["rows"] == len(batch["values"])
        assert all(len(r) == len(batch["columns"]) for r in batch["values"])
    check_projections(load("queries"), load("relations"), statements=75, shapes=29)

    meta = load("runtime")
    schema = hashlib.sha256((ROOT / "schema.sql").read_bytes()).hexdigest()
    for build, tag in (("lts", "2026.r4-lts.3"), ("r6", "2026.r6.2")):
        m = meta[build]
        assert m["requested_image"].endswith(":" + tag)
        assert m["platform"] == "linux/arm64" and m["schema_sha256"] == schema
        assert m["pkg"].startswith("analyze_") and m["sdk"] == "3.72.3" and m["python"] == "3.13.7"
        assert m["inputs"] == {n: sha(load(n)) for n in (
            "queries", "relations", "seed", "keys", "catalog", "updates")}
        seed_op, final_op = m["compactions"]
        assert [seed_op["stage"], final_op["stage"]] == ["seed", "changed"]
        assert seed_op["finished"] < final_op["submitted"]
        assert m["actors_sha256"] == sha(load(build + "-actors"))
        # These are local record times, not server execution timestamps.
        times = m["history_recorded"]
        a, b = times["writes"]
        ordered = [seed_op["finished"], *times["before"], a, *times["partial"], b,
                   *times["after"], final_op["submitted"], final_op["finished"], *times["compacted"]]
        assert len(ordered) == 13 and all(x < y for x, y in zip(ordered, ordered[1:]))
        for op in m["compactions"]:
            assert op["metadata"].endswith(".CompactDatabaseMetadata") and op["done"]
            assert op["submitted"] < op["finished"]
    return meta


def check_catalog():
    indexes, columns, _, _, refs = load("catalog")["rows"]
    actual = [(t, n) for t, n, _, managed, _, _ in indexes if managed]
    assert sorted(t for t, _ in actual) == ["AscAuditLogs", "DescAuditLogs", "RefDesc"]
    managed = dict(actual)
    assert [k for _, k in refs].count("PK_RefTypes") == 5
    assert [k for _, k in refs].count("PK_DescParent") == 1
    for t in LAYOUTS:
        assert [r[2:] for r in columns if r[:2] == [t, managed[t]]] == [["TypeCode", 1, "ASC"]]
        direction = "ASC" if t == "AscAuditLogs" else "DESC"
        assert [r[2:] for r in columns if r[:2] == [t, "PRIMARY_KEY"]] == [
            ["TenantId", 1, "ASC"], ["CreatedAt", 2, direction], ["EventId", 3, "ASC"]]
    for t in ("AscFirst", "DescFirst", "DescTail"):
        assert [r[2] for r in columns if r[0] == t and r[3] == 1] == ["TypeCode"]
    return managed


def check_reads(build, records, managed):
    queries = load("queries")
    trees = load("relations")
    assert {r["query"] for r in records.values()} == queries.keys() and len(queries) == 75
    assert {r["plan"] for r in records.values()} == trees.keys() and len(trees) == 29
    unseen = set(records)

    def case(name, v, expected, targets, scanned, sort=None, deleted=0):
        unseen.remove(name)
        r = records[name]
        assert r["requested"] == r["effective"] == v and r["plan"] == r["profile"], name
        assert len(expected) == r["rows"] and sha(sorted(expected)) == r["result"], name
        if r["rows"] <= 1:
            assert r["sample"] == expected
        path = trees[r["plan"]]
        assert [(i, t) for i, op, t, _, _ in path if op == "Scan"] == [
            (i, t) for i, t, _ in r["scans"]]
        assert [t for _, t, _ in r["scans"]] == targets, name
        assert sum(int(s) for _, _, s in r["scans"]) == r["scanned"] == scanned, name
        assert r["deleted"] == deleted, name
        assert {n[1] for n in path if "Sort" in n[1]} == ({sort} if sort else set()), name
        return queries[r["query"]]

    ids = range(1, 10001)
    dates = {i: datetime.fromisoformat(fixture.stamp(i)) + timedelta(hours=9) for i in ids}
    expr = {
        "length": ("DocsByCodeLen", [max(i for i in ids if len(fixture.code(i)) == 6
                                          and fixture.code(i) <= "X05001")]),
        "day": ("DocsByDayJst", [i for i in ids if "2026-01-11" <= str(dates[i].date()) <= "2026-01-12"]),
        "mail": ("DocsByEmailLower", [i for i in ids if (fixture.email(i) or "").lower().startswith("aa")]),
        "eq": ("DocsByEmailLower", [i for i in ids if (fixture.email(i) or "").lower() == "aa00083@example.invalid"]),
    }
    assert [len(matches) for _, matches in expr.values()] == [1, 192, 117, 1]
    for v, key, form in product(range(4, 10), expr, ("expr", "col")):
        target, matches = expr[key]
        direct = form == "col" or v == 9
        total = len(matches) if direct else 10000
        sort = None
        if not direct and key == "length":
            total = 9900 if v >= 7 else 10000
            sort = "Sort Limit"
        elif not direct:
            target = "Docs"
        case(f"{key}-{form}-{v}", v, [[i] for i in matches], [target], total, sort)

    for v in VERSIONS:
        for name, seq, val, scanned in (
                ("all", 500, 10500, 10000), ("one", 500, 4000, 500), ("flag", 494, 3994, 500),
                ("desc", 494, 3994, 7), ("desc-one", 500, 4000, 1), ("forward", 1, 3501, 1)):
            target = "DescSeries" if name.startswith("desc") else "AscSeries"
            case(f"{name}-{v}", v, [[seq, val]], [target], scanned, "Sort Limit" if scanned >= 500 else None)

        def minor(key, expected, reads):
            return case(key, v, expected, ["AscSeries"], reads, "Minor Sort Limit")

        pairs = [[g, s] for g in (1, 2) for s in range(500, 0, -1)]
        for flag, per_group, first in ((0, 500, 1), (1, 38, 13)):
            rows = [p for p in pairs if not flag or p[1] % 13 == 0]
            for n in (1, per_group - 1, per_group, per_group + 1, 2 * per_group):
                minor(f"minor-{flag}-{n}-{v}", rows[:n], (500 if n <= per_group else 1000) + first)
        for bound, (limit, offset) in product((1, 7, 13, 103), ((1, 0), (1, 500), (1, 499), (3, 498))):
            rows = [p for p in pairs if p[0] == 1 or p[1] >= bound]
            top = offset + limit
            if v == 9:
                scanned = (500 if top <= 500 else 1000) + bound
            else:
                # The Seek Condition skips rows before the first qualifying Seq.
                scanned = 501 if top <= 500 else 500 + (501 - bound) + 1
            q = minor(f"boundary-{v}-{bound}-{limit}-{offset}", rows[offset:top], scanned)
            assert q["params"] == {"first": bound}
        for groups, limit in product((1, 2, 3), (1, 501)):
            q = minor(f"end-{v}-{groups}-{limit}", pairs[:min(groups * 500, limit)],
                      min(500 * groups, 501 if limit == 1 else 1001))
            assert q["params"] == {"groups": groups}
        for gap in (1, 2, 4, 9):
            q = minor(f"gap-{v}-{gap}", [[1, 500]], 513)
            assert q["params"] == {"gap": gap}

    for table in CHILDREN:
        name = "join-" + table
        case(name, 9, [["p", 2 * i] for i in range(1, 11)], ["Parents", table], 11)
        assert [int(s) for _, _, s in records[name]["scans"]] == [1, 10]
        assert "Cross Apply" in [n[1] for n in trees[records[name]["profile"]]]
    red = [i for i in range(1, 1001) if fixture.colour(i) == "red"]
    for table in (*LAYOUTS, "AscFirst", "DescFirst", "DescTail"):
        case("lookup-" + table, 9, [[f"e{i:05}" if table in LAYOUTS else i] for i in red],
             [managed.get(table, table)], 10)
    for table, access, direction, v in product(LAYOUTS, ("index", "base", "free"), ("ASC", "DESC"), VERSIONS):
        use_index = access == "index" or (access == "free" and (build == "lts" or v == 4))
        aligned = table == ("AscAuditLogs" if direction == "ASC" else "DescAuditLogs")
        scanned = (1 if aligned else 10) if use_index else (100 if not aligned else 10 if direction == "ASC" else 1)
        q = case(f"{table}-{access}-{direction}-{v}", v,
                 [["e00100" if direction == "ASC" else "e01000"]],
                 [managed[table] if use_index else table], scanned, None if aligned else "Sort Limit")
        assert ("FORCE_INDEX=" in q["sql"]) == (access != "free")
        assert q["params"] == {"code": "red", "tenant": "0"}

    for stage, rep, key, (label, start, end) in product(
            ("before", "partial", "after", "compacted"), (0, 1), ("DeletedAt", "ActiveToken"),
            (("all", 1, 10001), ("gone", 1, 9001), ("live", 9001, 10001))):
        token = key == "ActiveToken"
        moved = stage != "before" and (not token or stage != "partial")
        rows = [[i] for i in range(start, end) if not moved or i > 9000]
        target = "JobsByActiveToken" if token else "JobsByDeletedCreated"
        scanned = (1000 if moved else 10000) if token else len(rows)
        deleted = 9000 if moved and stage != "compacted" and (token or label != "live") else 0
        q = case(f"{stage}-{rep}-{key}-{label}", 9, rows, [target], scanned, deleted=deleted)
        assert q["params"] == {"fromTs": fixture.stamp(start), "toTs": fixture.stamp(end)}
    assert not unseen, unseen


def check_writes():
    deleted, token = load("updates")
    assert (deleted["n"], deleted["count"], deleted["params"]) == (
        9000, 36000, {"cutoff": 9000, "ts": fixture.stamp(10002)})
    assert (token["n"], token["count"], token["params"]) == (9000, 27000, {"cutoff": 9000})
    keys = load("keys")
    assert len(keys) == 24
    expected = set(product(("insert", "insert_or_update", "replace", "update"), ("omit", "null")))
    for t in ("NullableKeyItems", "HiddenKeyItems"):
        table = [r for r in keys if r["table"] == t]
        for method in ("buffer", "dml"):
            found = {(r["op"], r["form"]) for r in table if r["method"] == method}
            assert found == (expected if method == "buffer" else
                             {("insert", form) for form in ("omit", "null", "default")} | {("update", "null")})
        for r in table:
            assert r["code"] == "OK" and r["after"] == [[None, r["id"], 1]]
            assert r["count"] == (2 if r["form"] == "omit" else 3)
            assert ("Bucket" in r["columns"]) == (r["form"] != "omit")
            assert (r["sql"] is None) == (r["method"] == "buffer")
    layouts = {k: indexed(load(k + "-actors"), 46) for k in ("lts", "r6")}
    reference = {}
    for build, rows in layouts.items():
        counts = Counter()
        assert len({r["team"] for r in rows.values()}) == len(rows)
        for name, r in rows.items():
            facts = {k: v for k, v in r.items() if not k.endswith("_ms")}
            assert reference.setdefault(name, facts) == facts
            c = r["contender"]
            if r["holder"] is None:
                missing = name.endswith("-missing")
                rejected = missing and r["op"] == "StrictChildren"
                assert c["code"] == ("NOT_FOUND" if rejected else "OK")
                assert c["count"] == (None if rejected else 3)
                assert r["state"] == [[] if missing else [["p"]], [] if rejected else [[100]]]
                counts["single"] += 1
                continue
            owner = r["owner"]
            assert 550 <= r["release_request_ms"] <= r["release_response_ms"]
            assert owner["code"] == "OK" and owner["stage"] == r["holder_action"]
            assert all(row["requests"] for row in (owner, c))
            pending = r["op"] in ("max", "counter") or name.startswith("rmw-note-")
            assert r["outstanding"] is pending and r["pending_stage"] == ("commit" if pending else None)
            assert (r["contender_finish_ms"] > r["release_request_ms"]) == pending
            assert c["stage"] == "commit" and c["code"] == ("ABORTED" if pending else "OK")
            assert c["count"] == (None if pending else 2 if r["op"] == "note" else 3)
            if r["op"] in ("max", "counter"):
                assert owner["count"] == (2 if r["op"] == "max" else 4)
                assert r["state"] == [[1]] and owner["value"] == c["value"] == 1
            elif r["op"] == "note":
                assert r["state"] == [["px" if pending else "changed"]]
                assert owner["count"] == 2
            else:
                assert r["op"] in CHILDREN
                delete = r["holder"] == "delete"
                commit = r["holder_action"] == "commit"
                gone = delete and commit
                note = "p" if not commit else "px" if name.startswith("rmw-") else "changed"
                assert owner["count"] == (None if not commit else 1 if delete else 2)
                assert r["state"] == [[] if gone else [[note]],
                                      [] if gone and r["op"] == "StrictChildren" else [[100]]]
            counts[(r["op"], pending)] += 1
        assert counts == {"single": 4, ("StrictChildren", False): 15, ("LooseChildren", False): 15,
                          ("note", False): 3, ("note", True): 3, ("max", True): 3, ("counter", True): 3}
        print(build, "4 controls and 42 transaction pairs. 9 pending commits returned ABORTED.")
    assert len(reference) == 46


def check_orders(meta):
    """Validate results and actual work on identical order and filter scopes."""
    inputs, rows = load("ordered-inputs"), load("ordered-reads")
    trees, sql, runs = inputs["relations"], inputs["queries"], inputs["runs"]
    check_projections(sql, trees, statements=16, shapes=12)
    assert runs.keys() == meta.keys()
    for key, run in runs.items():
        check_run(meta[key], run, rows)
    assert set(trees) == {r["plan"] for r in rows}
    assert set(sql) == {r["query"] for r in rows}
    cases = indexed(rows, 96)
    for table, layout in (("AscSeries", "asc"), ("DescSeries", "desc")):
        for v, scope in product(range(4, 10), ("whole", "group", "flag")):
            whole, flag = scope == "whole", scope == "flag"
            where = "" if whole else " WHERE GroupId = @gid"
            if flag:
                where += " AND Flag = TRUE"
            for prefix, seq in product(("asc", "desc") if whole else ("fixed",), ("asc", "desc")):
                name = f"{table}-{scope}-{prefix}-{seq}-{v}"
                row = cases[name]
                order = ("GroupId " + prefix.upper() + ", " if whole else "") + "Seq " + seq.upper()
                assert sql[row["query"]] == {
                    "sql": f"SELECT Seq, Val FROM {table}{where} ORDER BY {order} LIMIT 1",
                    "params": {} if whole else {"gid": 7},
                }
                group = {"asc": 1, "desc": 20, "fixed": 7}[prefix]
                n = (13 if flag else 1) if seq == "asc" else (494 if flag else 500)
                assert row["result"] == [[n, 500 * group + n]], name
                assert row["requested"] == row["effective"] == v and row["deleted"] == 0
                assert row["plan"] == row["profile"]
                tree = trees[row["plan"]]
                assert [t[2:4] for t in tree if t[1] == "Scan"] == [[table, "TableScan"]]
                if prefix == "desc":
                    count, sorts = 10000, ["Sort Limit"]
                elif layout == seq:
                    count, sorts = (1 if not flag else 13 if seq == "asc" else 7), []
                elif whole:
                    count, sorts = 501, ["Minor Sort Limit"] * 2
                else:
                    count, sorts = 500, ["Sort Limit"] * (2 if flag and v == 5 else 1)
                assert row["scanned"] == count, name
                assert [t[1] for t in tree if "Sort" in t[1]] == sorts, name


def check_run(original, run, rows):
    for field in ("requested_image", "platform", "image_id", "manifest_digest", "python", "sdk"):
        assert run[field] == original[field]
    assert run["pkg"].startswith("analyze_") and run["pkg"] != original["pkg"]
    assert run["measurements_sha256"] == sha(rows)
    assert run["packages"] == {run["pkg"]: len(rows)}


def check_boundaries(meta, suite):
    """Cross-check the original subset and a fresh one-table, six-version run."""
    base, extra = load("boundary-cases"), load("boundary-hints")
    paths = load("boundary-paths")
    runs = load("boundary-runs")
    assert len(paths) == 4 and all(sha(p)[:16] == k for k, p in paths.items())
    assert runs.keys() == meta.keys()
    for key, run in runs.items():
        check_run(meta[key], run, extra)
        assert meta[key]["boundary_cases_sha256"] == sha(base)
        assert meta[key]["boundary_packages"] == {meta[key]["pkg"]: len(base)}
        assert run["queries_sha256"] == sha(load("boundary-sql"))

    expected = {}
    for mode, offset in product(("nohint", "base", "0", "1", "2"), (0, 500)):
        hint = "" if mode == "nohint" else "@{FORCE_INDEX=_BASE_TABLE}"
        if mode.isdigit():
            hint = "@{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=" + mode + "}"
        expected[f"{mode}-{offset}"] = (
            f"SELECT GroupId, Seq FROM AscSeries{hint} WHERE GroupId=1 OR Seq >= @first "
            f"ORDER BY GroupId, Seq DESC LIMIT 1 OFFSET {offset}")
    assert load("boundary-sql") == expected

    versions, starts = range(4, 10), (1, 7, 13, 103)
    errors = load("boundary-errors")
    assert errors["params"] == {"first": 1}
    assert errors["sql"] == ("SELECT GroupId, Seq FROM AscSeries@{SEEKABLE_KEY_SIZE=0} "
                             "WHERE GroupId=1 OR Seq >= @first ORDER BY GroupId, Seq DESC LIMIT 1 OFFSET 0")
    assert errors["codes"] == {k: {str(v): "INVALID_ARGUMENT" for v in versions} for k in runs}

    def check(row, v, variant, start, limit, offset):
        selected = "2" if v <= 6 else "0"
        width = selected if variant in ("nohint", "base") else variant
        seek = width == "2" or (width == "1" and v <= 6)
        expr = "(($GroupId = 1) OR ($Seq >= @first))"
        condition = ["Scan", "Seek Condition"] if seek else ["Filter Scan", "Residual Condition"]
        assert row["plan"] == row["profile"]
        assert paths[row["plan"]] == {
            "target": "AscSeries", "method": "Row", "width": width, "minor": 2,
            "full": None if seek else "true",
            "conditions": [["Distributed Union", "Split Range", expr], [*condition, expr]],
        }
        top = limit + offset
        before_next = top <= 500
        # Count one qualifying row in the following group, unless a range ends.
        eligible = 501 if before_next else 500 + (501 - start) + 1
        swept = (500 if before_next else 1000) + start
        assert row["scanned"] == (eligible if width == "2" else swept), row
        assert row["emitted"] == (swept if width == "1" and seek else eligible), row
        assert row["seeks"] == {"0": None, "1": "1", "2": "4" if before_next else "6"}[width]
        data = [[1, s] for s in range(500, 0, -1)] + [[2, s] for s in range(500, start - 1, -1)]
        assert row["requested"] == row["effective"] == v and row["result"] == data[offset:top]

    original = indexed(base, 48)
    queries = load("queries")
    for v, start, window in product(VERSIONS, starts, ((1, 0), (1, 500), (1, 499), (3, 498))):
        limit, offset = window
        key = f"boundary-{v}-{start}-{limit}-{offset}"
        row, actual = original[key], suite[key]
        check(row, v, "nohint", start, limit, offset)
        assert actual["result"] == sha(sorted(row["result"])) and actual["scanned"] == row["scanned"]
        assert queries[actual["query"]] == {
            "sql": ("SELECT GroupId, Seq FROM AscSeries WHERE GroupId=1 OR Seq >= @first "
                    f"ORDER BY GroupId, Seq DESC LIMIT {limit} OFFSET {offset}"),
            "params": {"first": start},
        }
    extended = indexed(extra, 240)
    for v, variant, start, offset in product(versions, ("nohint", "base", "0", "1", "2"), starts, (0, 500)):
        row = extended[f"{v}-{variant}-{start}-{offset}"]
        check(row, v, variant, start, 1, offset)
        if v in VERSIONS and variant in ("nohint", "base"):
            assert dict(row, case=None) == dict(original[f"boundary-{v}-{start}-1-{offset}"], case=None)


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable evidence assertions")
    meta = check_inputs()
    managed = check_catalog()
    rows = load("lts-measurements")
    delta = indexed(load("r6-delta"), 8)
    expected = {f"{table}-free-{direction}-{v}"
                for table, direction, v in product(LAYOUTS, ("ASC", "DESC"), (5, 9))}
    assert expected == delta.keys()
    r6 = [delta.get(r["case"], dict(r, package=meta["r6"]["pkg"])) for r in rows]
    for key, data in (("lts", rows), ("r6", r6)):
        assert sha(data) == meta[key]["measurements"]
        assert all(r["package"] == meta[key]["pkg"] for r in data)
        check_reads(key, indexed(data, 265), managed)
    assert sum(a["plan"] != b["plan"] for a, b in zip(rows, r6)) == 8
    assert sum(a["scanned"] != b["scanned"] for a, b in zip(rows, r6)) == 6
    assert all(a["result"] == b["result"] for a, b in zip(rows, r6))
    repeat = load("r6-repeat")
    b = indexed(r6, 265)
    free = {k for k in b if "-free-" in k}
    assert len(repeat) == 48 and {(r["step"], r["case"]) for r in repeat} == set(product(range(4), free))
    a_pkg, b_pkg = meta["r6"]["pkg"], repeat[12]["package"]
    assert b_pkg.startswith("analyze_") and b_pkg != a_pkg
    for i, r in enumerate(repeat):
        assert r["step"] == i // 12 and r["package"] == (b_pkg if r["step"] % 2 else a_pkg)
        assert r["measurement"] == sha(dict(b[r["case"]], package=r["package"]))
    print("265 paired PLAN/PROFILE cases. 8 path changes, 6 scan total changes, 0 result differences.")
    print("48 additional r6.2 runs reproduced the original unhinted choices under two packages.")
    check_boundaries(meta, indexed(rows, 265))
    print("240 extra pairs per build agreed. 12 unforced size hints returned INVALID_ARGUMENT.")
    check_orders(meta)
    print("96 matched-order controls per build covered both tables and six versions.")
    check_writes()
    print("Both builds agreed on 24 nullable key writes and two changes of index membership.")


if __name__ == "__main__":
    main()
