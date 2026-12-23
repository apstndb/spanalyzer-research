"""Replay the Omni scan comparisons from projections, without a database."""

from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta
import hashlib
from itertools import product
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
RUNTIME = json.loads((ROOT / "runtime.json").read_bytes())
FIXTURES = json.loads((ROOT / "fixtures.json").read_bytes())
EXPRESSIONS = json.loads((ROOT / "expressions.json").read_bytes())
AUDITS = ("jobs1", "jobs2", "sham", "pause2", "serial", "pause1")
SIZES = {
    "null": 68, "omit": 60, "priority": 72, "ordinary": 96, "rewrite": 108,
    "overlap": 48, "uncompacted": 120, "intermediate": 120, "blocks": 52,
    "bounds": 112, "cover": 112, "gaps": 128, "ledger": 204,
    **dict.fromkeys(AUDITS, 252),
}


def statement(series, case):
    parts = case.split("-")
    if series in AUDITS:
        return "audit", "-".join(parts[2:])
    if series == "ledger":
        if parts[-1] == "z":
            parts[-1] = "u"
        return series, "-".join(parts[1:])
    if parts[-1] in ("t", "f"):
        parts.pop()
    if series in ("rewrite", "gaps"):
        parts.pop(2)
    elif series == "overlap":
        parts.pop(0)
    elif series in ("uncompacted", "intermediate"):
        parts.pop(1)
    return series, "-".join(parts)


def load(engine):
    sets = defaultdict(dict)
    used = set()
    with (ROOT / (engine + ".csv")).open(encoding="utf-8", newline="") as stream:
        for r in csv.DictReader(stream):
            series, case = r.pop("series"), r.pop("case")
            assert case not in sets[series]
            for field in ("version", "scanned", "deleted", "data_bytes"):
                r[field] = int(r[field])
                assert r[field] >= 0
            assert r["version"] == (int(case.split("-")[1]) if series in AUDITS else 9)
            group, key = statement(series, case)
            sql = FIXTURES["queries"][group][key]
            used.add((group, key))
            if series not in AUDITS and series != "ledger":
                assert "ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN={flag}" in sql
                if not case.endswith("-t"):
                    assert not r["timestamp"]
            assert r["target"]
            if series != "ledger":
                r["result"] = json.loads(r["result"])
            sets[series][case] = r

    assert used == {(g, k) for g, q in FIXTURES["queries"].items() for k in q}
    sizes = SIZES.copy()
    if engine == "r62":
        for series in ("jobs2", "sham", "pause1", "pause2"):
            del sizes[series]
    assert {k: len(v) for k, v in sets.items()} == sizes
    for series, cases in sets.items():
        meta = RUNTIME["series"][series][engine]
        packages = meta["packages"]
        assert set(packages) == {r["package"] for r in cases.values()}
        for key, name in packages.items():
            if key == "default":
                assert series == "ledger" and not name
            else:
                assert re.fullmatch(r"analyze_\d{8}_\d{2}_\d{2}_\d{2}UTC", name)
        mask = meta["mask"]
        if mask["cases"] == "all":
            assert engine == "r62" and mask["profiles"] == len(cases)
        else:
            assert engine == "lts" and len(set(mask["cases"])) == mask["profiles"]
            assert set(mask["cases"]) <= cases.keys()
        removed = set(mask["batch_alias_removed"])
        assert removed <= {k for k, r in cases.items() if "BatchScan" in r["target"]}
        assert len(removed) == ({"lts": 2, "r62": 12}[engine] if series == "ledger" else 0)
        if series in AUDITS:
            assert len(set(packages.values())) == 6
            assert list(packages.values()) == sorted(packages.values())
    return sets


def counts(r):
    return r["scanned"], r["deleted"]


def check_writes(data):
    for key, r in data["rewrite"].items():
        mode, n, phase, proj, hint = key.split("-")
        n = int(n)
        matches = n if mode == "c" and phase != "base" else 0
        assert r["result"][0] == matches
        assert r["timestamp"] == ("C" if hint == "t" else "")
        if hint == "f" or phase == "compact":
            expect = (4096, 0)
        elif phase == "base":
            expect = (0, 0)
        elif mode == "a":
            expect = (0, n if proj == "p" else 0)
        else:
            expect = (n, 0)
        assert counts(r) == expect, (key, r)

    for key, r in data["overlap"].items():
        phase, proj, hint = key.split("-")
        deleted = 0
        if phase == "first" and proj in ("p", "pq"):
            deleted = 64
        if phase == "overlap" and proj in ("p", "q", "pq"):
            deleted = 96
        assert not any(r["result"])
        assert counts(r) == ((4096, 0) if hint == "f" or phase == "compact" else (0, deleted))

    for series in ("uncompacted", "intermediate"):
        clock = {k: datetime.fromisoformat(v) for k, v in FIXTURES["params"][series].items()}
        assert clock["c"] < clock["pm"] < clock["p"] < clock["qm"] < clock["q"]
        for k in ("p", "q"):
            assert clock[k] - clock[k + "m"] == timedelta(microseconds=1)
        for key, r in data[series].items():
            table, bound, proj, hint = key.split("-")
            assert not any(r["result"])
            assert r["timestamp"] == ("C" if hint == "t" else "")
            if hint == "f":
                expect = (4096, 0)
            elif bound == "q":
                expect = (0, 0)
            elif series == "uncompacted":
                updated = 96 if table == "near" else 128
                expect = (0, updated if proj in ("p", "q", "pq") else 0)
            elif bound in ("c", "pm"):
                expect = (4096, 0)
            else:
                expect = (0, 64 if proj in ("q", "pq") else 0)
            assert counts(r) == expect, (series, key, r)


def check_predicates(data):
    for key, r in data["null"].items():
        fields = key.split("-")
        col, test = fields[:2]
        if col in ("all", "guard"):
            assert counts(r) == (4096, 0) and r["result"][0] == 4096
        elif col.startswith("H"):
            live = col == "H4"
            assert r["result"][0] == (4096 if live == (test == "nn") else 0)
            if key == "H1-nn-n":
                assert counts(r) == (0, 0)
            elif test == "nn" and not live:
                assert counts(r) == (0, 4096)
            else:
                assert counts(r) == (4096, 0)
        else:
            assert r["result"][0] == 2048
            assert counts(r) == ((2048, 2048) if test == "nn" else (4096, 0))

    for method, hint in product("arb", "tf"):
        for key, read in (("ns", 2048), ("sn", 1024), ("onlyN", 2048), ("onlyS", 1024),
                          ("neg", 2048), ("nne", 4096), ("eq", 4096)):
            r = data["ordinary"][f"{key}-{method}-{hint}"]
            assert counts(r) == (read, 4096 - read)
            assert r["result"][0] == (1024 if key in ("ns", "sn", "onlyS") else 2048)
    for proj in "np":
        for key, read in (("tight", 2048), ("wide", 1024)):
            for hint in "tf":
                r = data["priority"][f"{key}-{proj}-{hint}"]
                assert counts(r) == (read, 4096 - read) and r["result"][0] == 1024
        for order, hint in product(("du", "ud"), "tf"):
            r = data["priority"][f"{order}-{proj}-{hint}"]
            assert r["result"][0] == 2048
            assert r["timestamp"] == ("U" if hint == "t" else "")
            assert counts(r) == ((2048, 2048) if (order, hint) == ("du", "f") else (4096, 0))

    for form in ("bind", "on", "off", "auto"):
        for key, target, n in (("ud", "UpdatedAt", 4096), ("du", "DeletedAt", 0),
                               ("bd", "DeletedAt", 0), ("ed", "UpdatedAt", 4096),
                               ("dup", "UpdatedAt", 4096 if form in ("on", "bind") else 0)):
            r = data["bounds"][f"{key}-{form}-t"]
            assert r["timestamp"] == target and counts(r) == (n, 0) and r["result"] == [0, 0]
            assert counts(data["bounds"][f"{key}-{form}-f"]) == (4096, 0)
        for key in ("ub", "urel", "db"):
            assert not data["bounds"][f"{key}-{form}-t"]["timestamp"]
    for k in ("subud", "cteud", "view"):
        assert data["blocks"][k + "-t"]["timestamp"] == "UpdatedAt"
    for k in ("subdu", "ctedu", "fold"):
        assert data["blocks"][k + "-t"]["timestamp"] == "DeletedAt"
    assert not data["blocks"]["coladd-t"]["timestamp"]
    for path, target, n in (("i", "EventsByBucket", 512), ("b", "Events", 4096)):
        r = data["cover"][path + "-one-d-t"]
        assert r["target"] == target and r["timestamp"] == "DeletedAt"
        assert counts(r) == (0, 0)
        assert counts(data["cover"][path + "-one-d-f"]) == (n, 0)
    for phase in ("early", "late"):
        clock = {k: datetime.fromisoformat(FIXTURES["params"]["gaps"][phase + "." + k])
                 for k in ("t1", "t1m", "t2", "t2m")}
        assert clock["t2"] - clock["t1"] > timedelta(seconds=1)
        for k in ("t1", "t2"):
            assert clock[k] - clock[k + "m"] == timedelta(microseconds=1)
    for key, r in data["gaps"].items():
        phase, layout, time, bound, proj, hint = key.split("-")
        matched = {"t1m": 8192, "t1": 1024, "t2m": 1024, "t2": 0}[bound]
        assert r["result"] == ([matched, (128 * matched or None)] if proj == "p" else [matched])
        scanned = 8192
        if hint == "t" and (bound == "t2" or (phase == "early" and time == "pre")):
            scanned = matched
        assert counts(r) == (scanned, 0), (key, r)


def ledger_result(table, scope, fn):
    groups = defaultdict(int)
    tenants = [7] if scope == "one" else range(1, 21)
    for t, shard, seq in product(tenants, range(1, 11), range(1, 51)):
        bucket = (shard * 3 + seq) % 7
        key = (t, bucket) if scope == "full" else (bucket,)
        missing = table == "n" and seq % 5 == 0
        value = (17 * t + 5 * shard + seq) % 101
        if not missing or fn == "r":
            groups[key] += value if fn == "s" else 1
    rows = sorted([*key, n] for key, n in groups.items())
    return "sha256:" + hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def check_ledger(data):
    for key, r in data["ledger"].items():
        stage, table, scope, fn, path = key.split("-")
        alias = {"init": "p1", "drop": "p1", "dropfresh": "p2", "add": "p2", "addfresh": "p3"}
        assert r["package"] == ("default" if path == "z" else alias[stage])
        assert r["result"] == ledger_result(table, scope, fn)
        rows = 500 if scope == "one" else 10000
        needs_amount = fn == "s" or (fn == "c" and table == "n")
        uncovered = stage in ("drop", "dropfresh") and needs_amount
        back_join = path == "i" and uncovered
        assert counts(r) == (rows * (2 if back_join else 1), 0)
        assert ("BatchScan" in r["target"]) == back_join
        name = "Ledger" if table == "a" else "LedgerN"
        if path == "u" and fn == "s":
            assert r["target"] == (name if uncovered else name + "ByBucket")
    assert sum(r["package"] == "default" for r in data["ledger"].values()) == 24


def check_omissions(data, engine):
    for key, r in data["omit"].items():
        n, column, predicate, proj = key.split("-")
        assert column in ("D", "N")
        assert RUNTIME["series"]["omit"][engine]["insert_mutations"][n] == 8192 + 2 * int(n)
        matches = 4096 if predicate == "nil" else 0
        extra = {"n": [], "id": [sum(range(matches))], "p": [64 * matches]}[proj]
        assert r["result"] == [matches] + extra
        if predicate == "nil":
            assert counts(r) == (4096, 0)
        else:
            assert counts(r) == (0, 4096 if n != "0" or proj == "p" else 0)


def check_audit(data):
    p2 = Counter()
    for name in AUDITS:
        if name not in data:
            continue
        p2[name] = 0
        for key, r in data[name].items():
            stage, version, table, order, path = key.split("-")
            assert r["package"] == ("p1" if stage == "again" else stage)
            assert r["result"] == (["e00100"] if order == "a" else ["e01000"])
            tab = "AscAuditLogs" if table == "a" else "DescAuditLogs"
            index = r["target"] == "fk_" + tab
            assert index or r["target"] == tab
            if index:
                n = 1 if order == table else 10
            else:
                n = 100 if order != table else (10 if table == "a" else 1)
            assert counts(r) == (n, 0), (name, key)
            if path != "u":
                assert index == (path == "i")
            elif version == "4" or stage in ("p1", "again"):
                assert index
            elif stage in ("p5", "p6"):
                assert not index
            elif version == "9" or order == table:
                assert index
            elif stage == "p2":
                p2[name] += int(not index)
            else:
                assert stage in ("p3", "p4") and not index
    return dict(p2)


def main():
    if not __debug__:
        raise SystemExit("Run without -O or PYTHONOPTIMIZE to enable evidence checks")
    lts = load("lts")
    r62 = load("r62")
    for engine, data in (("lts", lts), ("r62", r62)):
        check_predicates(data)
        check_omissions(data, engine)
        check_writes(data)
        check_ledger(data)
        totals = check_audit(data)
        assert totals == ({"jobs1": 0, "jobs2": 1, "sham": 0, "pause2": 0, "serial": 2, "pause1": 0}
                          if engine == "lts" else {"jobs1": 0, "serial": 0})
        sample_count = sum(RUNTIME["series"][s][engine]["mask"]["profiles"] for s in data)
        assert sample_count == (140 if engine == "lts" else 1804)
        print(engine, sum(map(len, data.values())), "pairs,", sample_count, "masked profiles")

    for key, group in EXPRESSIONS.items():
        for case, expressions in group.items():
            selected = lts[key][case]["timestamp"]
            tests = expressions.get("Timestamp Condition", [])
            assert len(tests) == int(bool(selected))
            if selected:
                assert "$" + selected in tests[0]
    for form in ("bind", "on", "off", "auto"):
        entry = EXPRESSIONS["bounds"][f"dup-{form}-t"]
        text, = entry["Residual Condition"]
        condition, = entry["Timestamp Condition"]
        assert text.count("$UpdatedAt") == (2 if form in ("on", "bind") else 1)
        # The column stays the same. Identify the actual cutoff in the strict lower bound.
        arg = re.search(r"TIMESTAMP_ADD\((.+?), 1, NANOSECOND\)", condition)
        assert arg
        if form in ("bind", "on"):
            assert arg[1] == ("@c" if form == "bind" else "@_auto_p1_timestamp_")
        else:
            literal = re.fullmatch(r"timestamp \(([^)]+)\)", arg[1])
            assert literal and datetime.fromisoformat(literal[1]) == datetime.fromisoformat(
                FIXTURES["params"]["bounds"]["d"])
    assert EXPRESSIONS["ordinary"]["nne-a-t"]["Residual Condition"] == ["($N = 7)"]

    repeated = RUNTIME["series"]["ordinary"]["lts"]["repeat_data_bytes"]
    assert repeated.keys() == lts["ordinary"].keys()
    assert sum(n != lts["ordinary"][k]["data_bytes"] for k, n in repeated.items()) == 35
    for series in AUDITS:
        details = RUNTIME["series"][series]["lts"]
        assert details["unchanged_audit_rows"]
        expected = {"pause2": ["p4"], "pause1": [], "serial": []}
        assert details["completed_compactions_after"] == expected.get(series, ["p2", "p5"])
        if series in ("jobs1", "jobs2"):
            assert details["jobs_commit_counts"] == [
                {"rows": 9000, "mutations": 36000}, {"rows": 9000, "mutations": 27000}
            ]
    assert RUNTIME["series"]["pause2"]["lts"]["wait_after_p2_s"] == 90
    assert RUNTIME["series"]["pause1"]["lts"]["wait_after_p1_s"] == 180

    differences = set()
    byte_deltas = 0
    for name, right in r62.items():
        left = lts[name]
        assert left.keys() == right.keys()
        for case, r in right.items():
            l = left[case]
            byte_deltas += l["data_bytes"] != r["data_bytes"]
            fields = {k for k in r if k != "data_bytes" and l[k] != r[k]}
            if fields:
                assert fields == {"target", "scanned"}
                assert (l["scanned"], r["scanned"]) == (100, 10)
                differences.add((name, case))
    assert differences == {("serial", "p2-5-a-d-u"), ("serial", "p2-5-d-a-u")}
    print("Different scan targets and counts", sorted(differences))
    assert byte_deltas == 816
    print("Different data_bytes_read", byte_deltas)


if __name__ == "__main__":
    main()

