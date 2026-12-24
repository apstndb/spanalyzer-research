"""Offline comparison of managed observations and the December 24 Omni controls."""

from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import struct

if not __debug__:
    raise SystemExit("Assertions must be enabled")

HERE = Path(__file__).resolve().parent
REF = HERE.parent / "omni-first-use-integrity-20261224"
m = json.loads((HERE / "measurements.json").read_bytes())
for key in ("inputs", "records"):
    assert sha256((REF / (key + ".json")).read_bytes()).hexdigest() == m["reference"][key]
inputs = json.loads((REF / "inputs.json").read_bytes())["experiments"]
o = json.loads((REF / "records.json").read_bytes())
timing = m["timing"]
shapes = m["plan_nodes_sha256"]
assert shapes and len(shapes) == len(set(shapes))
assert all(re.fullmatch("[0-9a-f]{64}", value) for value in shapes)


def lookup(items, i):
    assert type(i) is int and 0 <= i < len(items)
    return items[i]


def table(source, name, count):
    columns = source[name]["columns"]
    assert len(set(columns)) == len(columns)
    rows = {}
    for values in source[name]["rows"]:
        row = dict(zip(columns, values, strict=True))
        key = (row["series"], row["case"]) if "series" in row else row["case"]
        assert key not in rows, key
        if "result" in row and row["result"] is not None:
            row["data"] = lookup(source["results"], row["result"])
        if "shape" in row and source is m:
            lookup(shapes, row["shape"])
        rows[key] = row
    assert len(rows) == count, (name, len(rows))
    return rows


def compare(name, count):
    managed, omni = table(m, name, count), table(o, name, count)
    assert managed.keys() == omni.keys()
    for key, r in managed.items():
        assert r["version"] == omni[key]["version"], key
        yield key, r, omni[key]


def stamp(text):
    ts = datetime.fromisoformat(text.replace("Z", "+00:00"))
    assert ts.tzinfo is not None and ts.utcoffset().total_seconds() == 0
    return ts


def age(record, pkg):
    return (stamp(record["issued"]) - stamp(timing[pkg]["visible"])).total_seconds()


def packages():
    expected = {"stagger-" + c for c in "abc"} | {"freeze-" + c for c in "ab"}
    expected |= {"delayed-p" + str(i) for i in range(1, 7)}
    expected |= {"cross-" + arm + "-p" + n for arm, n in product("ab", "12")}
    expected |= {"indexed", "indexVersions", "unindexed"}
    expected |= {f"age-{load}-{phase}" for load, phase in product(("s32", "s16", "many"), ("early", "late"))}
    assert set(timing) == expected
    assert len({p["package"] for p in timing.values()}) == len(expected)
    for p in timing.values():
        assert re.fullmatch(r"analyze_\d{8}_\d{2}_\d{2}_\d{2}UTC", p["package"])
        assert stamp(p["requested"]) <= stamp(p["poll"]) <= stamp(p["visible"])
        if p["last_negative"]:
            assert stamp(p["last_negative"]) <= stamp(p["poll"])
        assert stamp(p["visible"]) <= stamp(p["pin_requested"])
        assert stamp(p["pin_requested"]) <= stamp(p["pinned"]) <= stamp(p["verified"])
        assert stamp(p["requested"]) <= stamp(p["ddl_commit"]) <= stamp(p["ddl_done"])


def child_scan(r):
    assert r["data"] == [[0, i] for i in range(16)]
    assert r["version"] == 9 and r["parent"] == 17 and r["deleted"] == 0
    assert r["child"] in (726, 13600) and r["scanned"] == r["child"] + r["parent"]
    assert r["batches"] == 1
    assert r["query_plan_cached"] in ("true", None)
    assert r["statistics_load_time"] == "0" and r["remote_server_calls"] == "0/0"


def first_use():
    primes = table(m, "primes", 50)
    assert Counter(p["code"] for p in primes.values()) == {"OK": 49, "INVALID_ARGUMENT": 1}
    for series, n in [("stagger", 66), ("freeze", 44)]:
        by_column, by_input = {}, defaultdict(list)
        counts = Counter()
        for key, r, ref in compare(series, n):
            pkg, when, trial = key.split("-")
            slot = series + "-" + pkg
            assert age(r, slot) >= (630 if trial == "630" else 180)
            child_scan(r)
            assert r["data"] == ref["data"]
            assert by_column.setdefault(ref["col"], r["shape"]) == r["shape"]
            by_input[pkg, when].append(r["child"])
            if when == "x":
                assert ref["prime"] is None and (series, pkg + "-x") not in primes
                bucket = "untouched"
            else:
                p = primes[series, pkg + "-" + when]
                assert p["mode"] == ref["mode"] and p["code"] == ref["code"]
                assert abs(age(p, slot) - int(when)) < 0.02
                assert stamp(p["issued"]) <= stamp(p["at"]) <= stamp(r["issued"])
                if p["code"] != "OK":
                    assert (series, pkg, when, p["code"]) == ("freeze", "b", "10", "INVALID_ARGUMENT")
                    assert stamp(p["issued"]) < stamp(timing[slot]["pin_requested"])
                    bucket = "rejected"
                else:
                    if p["mode"] == "PROFILE":
                        assert p["data"] == [[32]]
                    bucket = "early" if int(when) <= 57 else "late"
            assert ref["child"] == (13600 if bucket == "early" else 726)
            counts[bucket, r["child"]] += 1
        assert len(by_column) == 11 and all(len(values) == 2 for values in by_input.values())
        changed = {key for key, values in by_input.items() if values[0] != values[1]}
        if series == "stagger":
            assert changed == {("a", "10"), ("a", "56"), ("b", "56"), ("c", "50")}
            assert counts == {("early", 13600): 14, ("early", 726): 10,
                              ("late", 726): 36, ("untouched", 726): 6}
        else:
            assert changed == {("a", "53"), ("a", "55"), ("a", "56"), ("b", "53")}
            assert counts == {("early", 13600): 8, ("early", 726): 10, ("late", 726): 20,
                              ("untouched", 726): 4, ("rejected", 726): 2}
        print("Q7", series, dict(counts), "changed pairs", sorted(changed))


def same_timestamp():
    # The clock and input are common across the two treatments. Opening a new
    # transaction at that timestamp does not control backend routing.
    ts = stamp(m["fixed_read_timestamp"])
    runs = table(m, "repeat", 132)
    frozen = table(m, "freeze", 44)
    histogram = Counter()
    for mode, trial in product(("multi", "fixed"), range(1, 7)):
        for key, row in frozen.items():
            if not (key.startswith("b-") and key.endswith("-630")):
                continue
            r = runs[f"{mode}-{trial}-{key}"]
            assert age(r, "freeze-b") >= 630 and stamp(row["issued"]) <= ts <= stamp(r["issued"])
            child_scan(r)
            assert r["shape"] == row["shape"]
            assert r["plan_shape"] == r["shape"] and r["statistics_load_time"] == "0"
            histogram[mode, key, r["child"]] += 1
    cache = Counter((r["query_plan_cached"], r["child"]) for r in runs.values())
    assert cache == {("true", 13600): 17, ("true", 726): 95, (None, 13600): 4, (None, 726): 16}
    fragments = table(m, "fragment", 2)
    assert set(fragments) == {"multi-1-b-53-630", "multi-2-b-53-630"}
    for key, row in fragments.items():
        total = str(runs[key]["child"])
        assert runs[key]["query_plan_cached"] == "true"
        assert row["nodes"] == [
            [3, "Distributed Cross Apply", [4, 15], None, "16", None, "1"],
            [4, "Create Batch", [5], None, None, None, None],
            [5, "Distributed Union", [6], None, total, None, None],
            [6, "Compute Struct", [7], None, total, None, None],
            [7, "Scan", [], "SouthRows", total, total, None]]
    assert [runs[f"multi-{i}-b-53-630"]["child"] for i in (1, 2)] == [13600, 726]
    for mode in ("multi", "fixed"):
        heavy = {k: v for (group, k, n), v in histogram.items() if group == mode and n == 13600}
        counts = (3, 5, 2) if mode == "multi" else (4, 4, 3)
        assert heavy == dict(zip(("b-53-630", "b-55-630", "b-56-630"), counts))
        print("Q7", mode, heavy)


def audit():
    catalogs = table(m, "auditSetup", 3)
    for case, c in catalogs.items():
        assert c["rows"] == 47203 and c["verified"] == catalogs["delayed"]["verified"]
        assert set(c["verified"]) == {"AscAuditLogs", "DescAuditLogs"}
        for check in c["verified"].values():
            assert check["n"] == 1000 and re.fullmatch("[0-9a-f]{64}", check["sha256"])
        assert len(c["indexes"]) == 2
        assert all(index[2:6] == [True, "TypeCode", 1, "ASC"] for index in c["indexes"])
    for series, size in (("delayed", 288), ("cross", 216)):
        unforced, differences = Counter(), Counter()
        first = {}
        issued = defaultdict(list)
        for key, r, ref in compare(series, size):
            *arm, phase, version, table_id, order, forcing = key.split("-")
            fixture = "-".join([series] + arm)
            names = {line[0]: line[1] for line in catalogs[fixture]["indexes"]}
            name = ("Asc" if table_id == "a" else "Desc") + "AuditLogs"
            assert r["plan"] == r["target"] and r["target"] in {name, names[name]}
            assert r["event"] == ref["event"] == ("e00100" if order == "a" else "e01000")
            assert r["version"] == int(version) and r["deleted"] == ref["deleted"] == 0
            assert stamp(r["issued"]) <= stamp(r["profile_issued"])
            if series == "delayed":
                slot = {"last": "p6", "again": "p1"}.get(phase, phase)
                assert age(r, "delayed-p6") >= 180
            else:
                slot = "p1" if (arm == ["a"]) == (phase != "late") else "p2"
                if phase != "now":
                    assert age(r, fixture + "-p2") >= 180
            assert r["package"] == fixture + "-" + slot
            a = age(r, r["package"])
            issued[fixture, phase].append((stamp(r["issued"]), forcing))
            first[fixture, phase] = min(first.get((fixture, phase), a), a)
            path = "b" if r["target"] == name else "i"
            if table_id == order:
                assert r["scanned"] == (10 if path == "b" and order == "a" else 1)
            else:
                assert r["scanned"] == (100 if path == "b" else 10)
            if series == "cross":
                if phase == "now":
                    assert 10 <= a < 45
                elif phase in ("again", "late"):
                    assert a >= 180
                else:
                    raise AssertionError(phase)
            if forcing != "u":
                assert path == forcing
            else:
                unforced[phase, version, path] += 1
                base = series == "cross" and phase != "late" and version != "4"
                assert path == ("b" if base else "i")
            if (ref["target"] == name) != (path == "b") or r["scanned"] != ref["scanned"]:
                differences[forcing] += 1
        assert not differences
        if series == "cross":
            for calls in issued.values():
                assert [x[1] for x in sorted(calls)[:12]] == ["u"] * 12
            for arm in ("a", "b"):
                labels = ["cross-" + arm + "-p" + n for n in "12"]
                assert stamp(timing[labels[0]]["visible"]) < stamp(timing[labels[1]]["visible"])
            assert round(first["cross-a", "now"], 2) == 29.14
            assert round(first["cross-b", "now"], 2) == 10.51
        print("Q7", series, size, "accesses agree,", sum(unforced.values()), "unforced")


def validation():
    reversals, wrong_counts = set(), set()
    added_indexes = Counter()
    for key, row, ref in compare("add", 32):
        parent, = row["parent"]
        child, = row["child"]
        assert parent == [1, 2, 3, 4, 100] and child == ref["child"] + [101]
        # Compare independently read cells by the declared pairs. The physical
        # child key and the result of the join never determine this expectation.
        statements = inputs["add"]["statements"][key]
        p, c = (q.split()[2] for q in statements[:2])
        lhs, rhs = re.search(
            rf"FOREIGN KEY \((.*?)\) REFERENCES {p} \((.*?)\)$", statements[4]
        ).groups()
        parent_by_name = dict(zip("ABCD", parent[:4], strict=True))
        child_by_name = dict(zip(("CA", "CB", "CC", "CD"), child[:4], strict=True))
        pairs = dict(zip(lhs.split(", "), rhs.split(", "), strict=True))
        assert set(pairs) == set(child_by_name) and set(pairs.values()) == set(parent_by_name)
        match = all(child_by_name[a] == parent_by_name[b] for a, b in pairs.items())
        assert row["status"] == ref["status"] and row["status"] in ("OK", "FAILED_PRECONDITION")
        assert row["violation"] == (row["status"] != "OK")
        if (row["status"] == "OK") != (match or None in child[:4]):
            reversals.add(key)
        assert row["pairs"] == ref["pairs"] == ([[101, 100]] if match else [])
        assert row["count"] == ref["count"]
        if row["count"] != len(row["pairs"]):
            wrong_counts.add(key)
        assert (p in row["count_targets"]) == (p in ref["targets"])
        assert {p, c} <= set(row["pair_targets"])
        cols = defaultdict(list)
        for tab, index, managed, col, n, order, unique, filtered in row["secondary"]:
            assert tab == c and managed and n == len(cols[index]) + 1
            assert order == ("DESC" if key == "desc-p-l" and col == "CB" else "ASC")
            assert not unique and filtered == key.startswith("null-")
            cols[index].append(col)
        assert list(cols.values()) == ref["backing"], key
        assert row["omni_directions"] == [x[5] for x in row["secondary"]]
        if cols:
            added_indexes[key.startswith("null-")] += len(cols)
            assert list(cols.values()) == [["CD", "CA", "CB", "CC"]]
    assert added_indexes == {False: 4, True: 4}
    assert reversals == {"pk-f-l", "pk-f-p", "desc-f-l", "desc-f-p"}
    assert wrong_counts == {"pk-f-p", "desc-f-p"}
    stages = table(m, "stages", 8)
    for phase, s in stages.items():
        kind, action = phase.split("-")
        assert s["parent"] == [[1, 2, 3, 100]] and s["child"] == [[3, 1, 2, 101]]
        if action in ("on", "hint"):
            assert s["fk"] == [["F", "YES" if kind == "e" else "NO"]]
        else:
            assert s["fk"] == []
    anti = 0
    for key, r, ref in compare("orphan", 64):
        kind, stage, form = key.split("-")
        assert r["data"] == ref["data"]
        assert stages[kind + "-" + stage]["child"] == ref["base_child"]
        assert stages[kind + "-" + stage]["parent"] == ref["base_parent"]
        if form == "join":
            masked = stage == "on" or (kind == "e" and stage == "hint")
            assert r["data"] == [[int(masked)]]
            assert ("P" not in r["target"]) == ("P" not in r["plan"]) == masked
        if form in ("exists", "cast"):
            assert r["data"] == [[0]]
        if form == "pair":
            assert r["data"] == []
        if form in ("left", "leftid", "anti"):
            assert r["data"] == [[1]]
            anti += 1
    assert anti == 24
    print("Q20: 32 ADD outcomes, 4 reversals, 2 count discrepancies, 24/24 anti-joins")


def flips():
    counts = Counter()
    differences = Counter()
    for key, r, ref in compare("writes", 96):
        layout, kind, direction, op = key.split("-")
        assert r["id"] == ref["id"] and r["mutations"] > 0
        assert r["mutations"] == r["omni_mutations"]
        assert r["seed_mutations"] == r["omni_seed"] == (8 if layout == "st" else 7)
        assert stamp(r["seed_commit"]) <= stamp(r["pre"]) < stamp(r["commit"]) <= stamp(r["post"])
        suffix = layout.title() + kind.upper()
        assert r["base_target"] == "Z" + suffix and r["index_target"] == "I" + suffix
        for prefix, sign in zip(("pre_", ""), direction):
            for route in ["base", "index"]:
                v, reciprocal, w = r[prefix + route]
                assert w == int(op == "kw" and not prefix)
                assert reciprocal == {"-0.0": "-Infinity", "+0.0": "Infinity"}[v]
                assert reciprocal == ref[prefix + route]
                if route == "base":
                    assert v == ("-0.0" if sign == "n" else "+0.0")
                if not prefix:
                    ids = r[route + "_ids"]
                    assert ids == ref[route + "_ids"] == ([r["id"]] if v == "-0.0" else [])
            if r[prefix + "base"] != r[prefix + "index"]:
                counts[layout == "st", prefix] += 1
        if r["base_ids"] != r["index_ids"]:
            differences[layout, op] += 1
        if key in ("st-p-pn-v", "st-p-pn-kj"):
            assert r["mutations"] == 4
            assert r["base_ids"] == ([1] if op == "v" else [4])
            assert r["index_ids"] == ([1] if op == "v" else [])
    assert {op: n for (layout, op), n in differences.items() if layout == "st"} == {
        "k": 4, "j": 4, "kj": 4, "kw": 2, "upsert": 4, "dml": 4}
    assert counts == {(True, ""): 22, (False, "pre_"): 32, (False, ""): 32}
    print("Q21: 22/32 stored mismatches after writes, 32/64 key mismatches before and after")


def bits(value):
    return struct.pack(">d", float(value)).hex()


def projections():
    controls = table(m, "controls", 18)
    for series, versions in [("unindexed", (1, 4, 5, 9)), ("indexVersions", (9,))]:
        for v, sign in product(versions, "pn"):
            r = controls[series, sign + str(v)]
            assert bits(r["args"]["z"]) == ("8000000000000000" if sign == "n" else "0000000000000000")
            assert r["data"] == [["-Infinity" if sign == "n" else "Infinity"]]
    assert sorted(controls["unindexed", "array"]["data"]) == sorted(
        [["-0.0", "-Infinity"], ["+0.0", "Infinity"]])
    for route, expected in inputs["indexVersions"]["readbacks"].items():
        rows = controls["indexVersions", route]["data"]
        assert [[i, bits(x), bits(inv)] for i, x, inv in rows] == expected
    for setup in ("pre-base", "post-base", "pk"):
        values = controls["indexed", setup]["data"]
        signs = [v for i, v, _ in values if i in (1, 2, 5)]
        assert signs == (["+0.0"] * 3 if setup == "pk" else ["-0.0", "+0.0", "-0.0"])
    cases = {}
    for key, r, ref in compare("unindexed", 64):
        sign, test, version = key.split("-")
        assert r["snapshot"] == controls["unindexed", sign + version]["snapshot"]
        assert sorted(r["data"]) == sorted(ref["data"])
        assert r["scanned"] == ref["scanned"]
        assert r["plan"] == r["target"] == [ref["target"]] == ["Z"]
        if test in ("both", "swap"):
            assert r["scanned"] == (0 if sign == "p" else 5)
            tests = dict(r["conditions"])
            assert "IEEE_DIVIDE(1, @z)" in tests["Seek Condition"]
            assert "$V = @z" in tests["Residual Condition"]
        cases[key] = r["data"]
    for sign, version in product("pn", ("1", "4", "5", "9")):
        values = {q: cases[f"{sign}-{q}-{version}"] for q in
                  ("all", "project", "eq", "neg", "both", "swap", "abs", "case")}
        assert [row[1] for row in values["all"] if row[0] in (1, 2, 5)] == ["-0.0", "+0.0", "-0.0"]
        assert [row[1] for row in values["project"]] == ["-0.0" if sign == "n" else "+0.0"] * 3
        common = [row for row in values["eq"] if row in values["neg"]]
        assert common == [[1], [5]] == values["abs"] == values["case"]
        assert values["both"] == values["swap"] == ([] if sign == "p" else [[1], [2], [5]])
    diffs = Counter()
    for series, n in [("indexed", 80), ("indexVersions", 135)]:
        for key, r, ref in compare(series, n):
            *stage, path, form, version = key.split("-")
            arm = stage[0] if stage else ""
            control = arm + "-base" if arm else "scan-base"
            assert r["snapshot"] == controls[series, control]["snapshot"]
            assert r["plan"] == r["target"]
            assert r["scanned"] == ref["scanned"]
            if series == "indexed":
                assert r["data"] == sorted(ref["data"])
                if path == "u" and form in ("neg", "proj"):
                    assert r["target"] == [("SI" if version == "4" else "AI") + arm.title()]
            target, = r["target"]
            forced = {"a": "AI", "d": "DI", "s": "SI", "b": "Z"}
            if path != "u":
                assert target == forced[path] + arm.title()
            if series == "indexVersions" and path == "u" and form == "neg":
                assert target == "AI" and r["data"] == [[3]]
            if target != ref["target"]:
                diffs[series, "path"] += 1
            if sorted(r["data"]) != sorted(ref["data"]):
                diffs[series, "result"] += 1
            is_key = target.startswith(("AI", "DI"))
            if form == "proj":
                assert [v for i, v, _ in r["data"] if i in (1, 2, 5)] == (
                    ["+0.0"] * 3 if is_key else ["-0.0", "+0.0", "-0.0"])
            if form == "neg":
                assert r["data"] == ([[3]] if is_key else [[1], [3], [5]])
    assert not diffs, diffs
    print("Q21: 64 unindexed, 80 indexed and 135 version controls", dict(diffs))


def expected_rows(load, query):
    # Derive the result independently from the seed arithmetic. For Apply
    # the digest stores multiplicities in a third column.
    g, history, items = (256, 16, 8) if load == "many" else (8, 32, 64)
    passing = [i for i in range(g) if i % 8 >= 3]
    if query == "apply":
        rows = [[f"o{i:05}", f"i{j:05}", 2] for i in passing for j in range(items)]
    elif query == "subset":
        rows = [[f"o{i:05}", f"p{i}:{history-3}"] for i in passing]
    elif query == "any":
        rows = [[f"t{i%4}", f"g{i:05}", f"p{i}:{history-3}"] for i in range(g) if i % 8 not in (3, 4)]
    else:
        assert query == "left_apply"
        rows = [[f"o{i:05}"] for i in passing[:5]]

    def compact(values):
        return json.dumps(values, separators=(",", ":"), allow_nan=False)

    count = len(rows) * (2 if query == "apply" else 1)
    return count, sha256(compact(sorted(rows, key=compact)).encode()).hexdigest()


def first_paths():
    spec = inputs["age"]
    assert sha256((REF.parent / spec["fixture"]).read_bytes()).hexdigest() == spec["sha256"]
    setups = table(m, "ageSetup", 6)
    heads = Counter()
    by_query = defaultdict(dict)
    for key, r, ref in compare("age", 72):
        load, phase, query, version = key.split("-")
        slot = "age-" + load + ("-late" if phase == "late" else "-early")
        assert r["package"] == slot
        assert r["version"] == int(version)
        setup = setups[slot]
        seed = ({"s32": (8, 256, 16384), "s16": (8, 256, 8192), "many": (256, 4096, 16384)})[load]
        assert setup["counts"] == dict(zip(["Orders", "Versions", "Details"], seed))
        assert stamp(setup["seed_at"]) < stamp(timing[slot]["requested"])
        assert stamp(r["issued"]) <= stamp(r["profile_issued"]) < stamp(setup["verified_at"])
        if phase == "now":
            assert 10 <= age(r, slot) < 55
        else:
            assert phase in ("early", "late") and age(r, slot) >= 180
        n, digest = expected_rows(load, query)
        assert r["result_digest"] == ref["result_digest"] == digest
        assert r["returned"] == ref["returned"] == n
        for field in ("detail_rows", "seeks"):
            value = ref[field]
            assert r[field] == (None if value is None else int(value)), (key, field)
        assert r["scanned"] == ref["rows"], key
        # QueryStats reported this counter even on the insert-only seed.
        # Do not infer user deletes from its name.
        reported = {"subset": 160 if load == "many" else 5, "any": seed[0]}
        assert r["deleted"] == reported.get(query, 0), key
        assert r["versions_deleted"] == reported.get(query)
        assert r["plan"] == r["head"] and r["plan_shape"] == r["shape"]
        heads[r["head"] == ref["head"]] += 1
        by_query[load, query, version][phase] = r
        lookup(shapes, r["plan_shape"])
    assert heads[True] == 72
    assert len(by_query) == 24
    for (load, query, version), triplet in by_query.items():
        assert set(triplet) == {"now", "early", "late"}
        now, early, late = (triplet[p] for p in ("now", "early", "late"))
        for field in ("scanned", "detail_rows", "seeks", "returned", "deleted", "versions_deleted", "result_digest"):
            assert now[field] == early[field] == late[field], (load, query, version, field)
        moved = load == "many" and query == "apply" and version in ("6", "9")
        for field in ("head", "shape", "plan", "plan_shape"):
            assert now[field] == early[field]
            assert (now[field] != late[field]) == moved, (load, query, version, field)
        if moved:
            assert now["head"] == ["Distributed Union", "Serialize Result", "Distributed Outer Apply",
                                   "Create Batch", "Compute Struct"]
            assert late["head"] == now["head"][1:] + ["Distributed Union"]
    print("First-use path controls: 72 matched result digests and scans, matching prefixes", heads[True])


def intake():
    checks = m["intake"]
    assert re.fullmatch("[0-9a-f]{64}", checks["checker_sha256"])
    assert checks["columns"] == ["group", "pairs", "graph_differences", "expected_fallbacks", "missing_seeks"]
    expected = {"repeat-multi": 66, "repeat-fixed": 66, "indexed-pre": 40, "indexed-post": 40,
                "unindexed": 64, "indexVersions": 135}
    expected.update({"delayed-" + phase: 36 for phase in
                     ("p1", "p2", "p3", "p4", "p5", "p6", "again", "last")})
    expected.update({f"cross-{arm}-{phase}": 36 for arm, phase in product("ab", ("now", "again", "late"))})
    expected.update({f"age-{load}-{phase}": 8 for load, phase in
                     product(("s32", "s16", "many"), ("now", "early", "late"))})
    assert len(checks["rows"]) == len(expected)
    assert {row[0]: row[1] for row in checks["rows"]} == expected
    assert [sum(row[i] for row in checks["rows"]) for i in range(1, 5)] == [987, 0, 0, 1135]
    for name, n, graphs, fallback, missing in checks["rows"]:
        assert fallback == 0 and 0 <= graphs <= n and missing >= 0
    print("Intake: 987 paired captures across 29 groups, including 132 additional pairs")


if __name__ == "__main__":
    packages()
    validation()
    flips()
    projections()
    first_use()
    same_timestamp()
    audit()
    first_paths()
    intake()
