"""Replay the December 24 Omni controls against compact measurements, offline."""
import csv
from collections import Counter
from datetime import datetime
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

if not __debug__:
    raise SystemExit("Assertions must be enabled")

HERE = Path(__file__).resolve().parent
meta = json.loads((HERE / "inputs.json").read_bytes())
inputs = meta["experiments"]
records = json.loads((HERE / "records.json").read_bytes())
results = records.pop("results")
sizes = dict(add=32, orphan=64, writes=96, indexed=80, indexVersions=135,
             unindexed=64, stagger=66, freeze=44, delayed=288, cross=216,
             age=72, scheme=92, fallback=52, syntax=66, special=54,
             extrema=72, joins=48)


def at(pool, index):
    assert type(index) is int and 0 <= index < len(pool)
    return pool[index]


def unpack(label):
    spec, table = inputs[label], records[label]
    cols = table["columns"]
    assert len(set(cols)) == len(cols)
    assert spec["image"] in meta["images"]
    if "fixture" in spec:
        path, hashes = HERE.parent / spec["fixture"], spec["sha256"]
        files = {path: hashes} if isinstance(hashes, str) else {path / k: v for k, v in hashes.items()}
        for file, digest in files.items():
            assert file.resolve().is_relative_to(HERE.parent)
            assert sha256(file.read_bytes()).hexdigest() == digest, file
    data = {}
    for row in table["rows"]:
        rec = dict(zip(cols, row, strict=True))
        key = rec["case"]
        if label in {"add", "orphan", "writes", "stagger", "freeze", "extrema"}:
            assert rec["version"] == 9, (label, key)
        assert key not in data, (label, key)
        if rec["package"] is not None:
            rec["pkg"] = at(spec["packages"], rec["package"])
        else:
            assert label in ("add", "orphan", "writes")
        if "sql" in rec:
            assert at(spec["sql"], rec["sql"])
        if "result" in rec:
            rec["out"] = at(results, rec["result"])
        data[key] = rec
    assert len(data) == sizes[label], label
    return data


def foreign_keys():
    errors, counts = set(), set()
    assert data["add"].keys() == inputs["add"]["statements"].keys()
    for key, p in data["add"].items():
        logical = [2, 1, 4, 3] if key.startswith("swap-") else [2, 3, 4, 1]
        match = p["child"] == logical
        assert p["status"] in ("OK", "FAILED_PRECONDITION")
        if (match or None in p["child"]) != (p["status"] == "OK"):
            errors.add(key)
        assert p["pairs"] == ([[101, 100]] if match else [])
        if p["count"] != len(p["pairs"]):
            assert p["count"] == 1
            counts.add(key)
    assert errors == {"pk-f-l", "pk-f-p", "desc-f-l", "desc-f-p"}
    assert counts == {"pk-f-p", "desc-f-p"}
    for key in ("id-f-l", "id-p-l", "pk-p-l", "desc-p-l"):
        assert data["add"][key]["backing"] == [["CD", "CA", "CB", "CC"]]
    for key in counts:
        assert data["add"][key]["backing"] == []
    checks = ["join", "independent", "anti", "left", "leftid", "exists", "pair", "cast"]
    for kind, stage, query in product("ei", ("pre", "on", "hint", "off"), checks):
        p = data["orphan"][f"{kind}-{stage}-{query}"]
        assert p["base_parent"] == [[1, 2, 3, 100]] and p["base_child"] == [[3, 1, 2, 101]]
        if query == "join":
            masked = stage == "on" or (kind == "e" and stage == "hint")
            assert ("P" not in p["targets"]) == masked
            assert p["out"] == [[int(masked)]]
        elif query == "independent":
            assert p["out"] == p["base_child"]
        elif query == "pair":
            assert p["out"] == []
        else:
            assert p["out"] == [[int(query in ("anti", "left", "leftid"))]]
    print("Q20: 4 validation reversals, 2 count discrepancies, 24/24 anti-join detections")


def signed_writes():
    diffs = Counter()
    for key, p in data["writes"].items():
        layout, kind, direction, op = key.split("-")
        st = layout == "st"
        assert (p["seed"], p["write"]) == (("+0.0", "-0.0") if direction == "pn" else ("-0.0", "+0.0"))
        for prefix, sign in zip(("", "pre_"), reversed(direction)):
            assert p[prefix + "base"] == ("-Infinity" if sign == "n" else "Infinity")
            mismatch = p[prefix + "base"] != p[prefix + "index"]
            if mismatch:
                diffs[st, prefix] += 1
            if st:
                risk = op in ("k", "j", "kj", "upsert", "dml") or (op == "kw" and kind == "u")
                assert mismatch == (not prefix and risk), key
        for source in ("base", "index"):
            assert p[source + "_ids"] == ([p["id"]] if p[source] == "-Infinity" else [])
    assert diffs == {(True, ""): 22, (False, "pre_"): 32, (False, ""): 32}


def signed_reads():
    zeros, negatives = [[1], [2], [5]], [[1], [3], [5]]
    signed = [[1, "-0.0", "-Infinity"], [2, "+0.0", "Infinity"], [3, "-2.0", "-0.5"],
              [4, "2.0", "0.5"], [5, "-0.0", "-Infinity"]]
    positive = [[row[0], "+0.0", "Infinity"] if row[0] in (1, 5) else row for row in signed]
    projections = 0
    snapshots = {}
    for series in ("indexed", "indexVersions"):
        for key, p in data[series].items():
            *timing, path, test, version = key.split("-")
            assert snapshots.setdefault(tuple(timing), p["snapshot"]) == p["snapshot"]
            assert p["version"] == int(version)
            expected = {"a": "AI", "s": "SI", "b": "Z", "d": "DI",
                        "u": "SI" if timing and version == "4" and test in ("neg", "proj") else "AI"}[path]
            assert p["target"] == expected + "".join(timing).title(), key
            if test == "proj":
                assert sorted(p["out"]) == (positive if expected in ("AI", "DI") else signed), key
                projections += 1
            if test == "neg":
                assert p["out"] == ([[3]] if expected in ("AI", "DI") else negatives)
            if test in ("zero", "minus", "pos", "recip"):
                assert p["out"] == ([] if test in ("pos", "recip") else zeros)
    assert projections == 20 and snapshots[("pre",)] != snapshots[("post",)]
    controls = inputs["unindexed"]["server_controls"]
    assert len(controls) == 8
    for p in controls:
        assert p["value"] == ("Infinity" if p["sign"] == "p" else "-Infinity")
    unindexed = data["unindexed"]
    assert len({p["snapshot"] for p in unindexed.values()}) == 1
    for sign, version in product("pn", (1, 4, 5, 9)):
        reads = {test: unindexed[f"{sign}-{test}-{version}"] for test in
                 ("all", "neg", "eq", "both", "swap", "abs", "case", "project")}
        assert reads["neg"]["out"] == negatives and reads["eq"]["out"] == zeros
        assert sorted(row[:3] for row in reads["all"]["out"]) == signed
        # The equality projection itself can repeat the sign of the parameter.
        bound, reciprocal = ("+0.0", "Infinity") if sign == "p" else ("-0.0", "-Infinity")
        projection = reads["project"]
        assert projection["params"]["z"] == bound and projection["target"] == "Z"
        assert sorted(projection["out"]) == [[i, bound, reciprocal] for i in (1, 2, 5)]
        both = sorted([row[0]] for row in reads["all"]["out"] if row[3] and row[4])
        assert both == reads["abs"]["out"] == reads["case"]["out"] == [[1], [5]]
        for test in ("both", "swap"):
            p = reads[test]
            assert p["params"]["z"] == ("+0.0" if sign == "p" else "-0.0")
            assert p["out"] == ([] if sign == "p" else zeros)
            assert p["scanned"] == (0 if sign == "p" else 5)
            assert "IEEE_DIVIDE(1, @z)" in dict(p["conditions"])["Seek Condition"]
    print("Q21: 22/32 stored-column differences, 32/64 index-key differences before and after")
    print("Checked 20 indexed projections and 8 unindexed equality projections against unfiltered signs")
    print("Unindexed conjunction: +0 gives [], -0 gives [1,2,5], predicate intersection [1,5]")


def delta(a, b):
    def stamp(s):
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (stamp(b) - stamp(a)).total_seconds()


def first_use():
    for label in ("stagger", "freeze"):
        timing = inputs[label]["timing"]
        if label == "freeze":
            assert [round(delta(p["visible_utc"], p["pin_requested_utc"])) for p in timing.values()] == [0, 30]
        else:
            assert [round(delta(timing[a]["visible_utc"], timing[b]["visible_utc"]), 1)
                    for a, b in ("ab", "bc")] == [24.6, 24.9]
        shapes, early, late = {}, [], []
        primes = {}
        for key, p in data[label].items():
            name, sec, attempt = key.split("-")
            assert timing[name]["name"] == p["pkg"] and not timing[name]["allow_gc"]
            assert p["out"] == [[0, i] for i in range(16)]
            assert p["parent"] == 17 and p["rows"] == 17 + p["child"]
            assert p["join_s"] >= (630 if attempt == "630" else 180)
            assert shapes.setdefault(p["col"], p["shape"]) == p["shape"]
            if sec != "x":
                assert p["mode"] in ("PLAN", "PROFILE")
                assert at(inputs[label]["sql"], p["prime"]).endswith(p["col"] + "=@val")
            prime = p["col"], p["mode"], p["code"], p["child"]
            assert primes.setdefault((name, sec), prime) == prime
            if sec == "x":
                assert p["age_s"] is None and p["code"] is None and p["child"] == 726
            elif label == "freeze" and name == "b" and sec == "10":
                assert p["code"] == "INVALID_ARGUMENT"  # One failed prime, two later reads.
            else:
                assert p["code"] == "OK" and round(p["age_s"]) == int(sec)
                assert p["child"] in (726, 13600)
                (early if p["child"] == 13600 else late).append(int(sec))
        assert (max(early), min(late)) == ((56, 58) if label == "stagger" else (57, 58))
    print("Q7: last large / first small scan at sampled prime ages 56/58 s and 57/58 s")


def csv_rows(relative):
    with (HERE.parent / relative).open(newline="") as f:
        return list(csv.DictReader(f))


def audit():
    for label in ("delayed", "cross"):
        spec = inputs[label]
        for key, p in data[label].items():
            *db, stage, ver, direction, order, mode = key.split("-")
            table = {"a": "AscAuditLogs", "d": "DescAuditLogs"}[direction]
            access = spec["access"][db[0]] if db else spec["access"]
            assert p["version"] == int(ver) and access[table]["managed"]
            if db:
                early = stage != "late"
                ordinal = "p1" if (db[0] == "a") == early else "p2"
                assert p["pkg"] == spec["timing"][db[0]][ordinal]["name"]
                assert (10 <= p["age_s"] < 15) if stage == "now" else (p["age_s"] >= 180)
            else:
                early = False
                assert p["age_s"] >= 190
            fk = mode == "i" or (mode == "u" and (ver == "4" or not early))
            if not db and stage.startswith("p"):
                assert spec["timing"][stage]["name"] == p["pkg"]
            assert p["target"] == (access[table]["index"] if fk else table)
            scans = 1 if fk or direction == "d" else 10
            if direction != order:
                scans = 10 if fk else 100
            assert p["scanned"] == scans and p["deleted"] == 0
            assert p["event"] == ("e00100" if order == "a" else "e01000")
    # Compare only the six package passes with earlier runs. Extra reads are replays.
    changes = Counter()
    for old in csv_rows("omni-scan-rechecks-20261222/lts.csv"):
        key = old["case"]
        if key not in data["delayed"] or not key.startswith("p"):
            continue
        new = data["delayed"][key]
        assert old["version"] == str(new["version"]) and json.loads(old["result"]) == [new["event"]]
        changed = old["target"].startswith("fk_") != new["target"].startswith("IDX_")
        if not changed:
            assert int(old["scanned"]) == new["scanned"]
        changes[key.endswith("-u"), changed] += 1
    assert changes == {(False, False): 864, (True, True): 123, (True, False): 309}, changes
    print("Audit: 123/432 earlier unforced choices differed, 0/864 forced paths differed")


def paths():
    old = {(row["load"], row["sql"], row["request"]): row
           for row in csv_rows("optimizer-paths-20261224/matrix.csv")
           if row["engine"] == "omni" and row["sample"] == "0"}
    for key, p in data["age"].items():
        load, stage, query, ver = key.split("-")
        prior = old[load, query, ver]
        assert int(prior["effective"]) == p["version"] == int(ver)
        assert (p["age_s"] < 12) if stage == "now" else (p["age_s"] >= 180)
        for field, column in (("rows", "rows_scanned"), ("detail_rows", "details_scanned"),
                              ("seeks", "details_seeks"), ("returned", "rows_returned")):
            assert prior[column] == ("" if p[field] is None else str(p[field])), key
        first = data["age"][f"{load}-now-{query}-{ver}"]
        assert (p["pkg"] == first["pkg"]) == (stage != "late")
        assert p["result_digest"] == first["result_digest"]
        if load == "many" and query == "apply":
            assert p["head"][0] == ("Serialize Result" if stage == "late" else "Distributed Union")
    print("Paths: 72/72 matched prior counts and available Details seeks")


def scheme():
    spec = inputs["scheme"]
    emitted = 0
    for key, p in data["scheme"].items():
        load, clause, ver, *_ = key.split("-")
        _, _, items, schemes = spec["loads"][load]
        width = 2 if clause == "or" else int(clause[1:])
        assert p["version"] == int(ver)
        assert len(p["params"]) == width + 1
        pushed = (int(ver) >= 7 and schemes >= 24) or key.endswith("-seek5")
        assert any("$Scheme" in expr for expr in p["seek"]) == pushed, key
        n = 5 * items * (width if pushed else schemes)
        assert p["details"] == n and p["rows"] == n + 10 and p["returned"] == 5 * items * width
        rows = [[f"o{g:05d}", f"i{i:05d}", width] for g in range(3, 8) for i in range(items)]
        digest = sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
        assert p["result_digest"] == digest and p["initial"] == [n, digest]
        assert p["pkg"] != at(spec["packages"], p["first_package"])
        assert p["seeks"] == (n + 5 * (items + 1) if pushed else None), key
        if key not in spec["controls"] and p["seeks"] is not None:
            emitted += 1
    assert emitted == 50 and len(spec["controls"]) == 2
    assert len(spec["samples"]) == 8
    for key, samples in spec["samples"].items():
        p = data["scheme"][key]
        assert len(samples) == 2
        for scan in samples:
            assert int(scan["scanned_rows"]["total"]) == p["details"]
            total = scan.get("Seek Count", {}).get("total")
            assert (int(total) if total is not None else None) == p["seeks"]
    print("Scheme: 90 repeated + 2 forced controls, Seek Count present in 50/90 and 1/2")


def syntax():
    for key, p in data["fallback"].items():
        family, n, mode = key.split("-")
        limit = 3 if family in ("single", "two", "repeat") else 5
        constant = family in ("const", "unnest")
        falls = mode == "api" and (constant or int(n) >= limit)
        assert p["version"] == (4 if falls else 5) and p["out"] == [[1]]
        if constant:
            assert p["scanned"] == 0
    hits = Counter()
    for key, p in data["syntax"].items():
        assert p["out"] == [f"o{i:05d}" for i in range(3, 8)]
        if key.startswith("spool-"):
            _, source, join, version = key.split("-")
            assert p["version"] == int(version)
            if join == "a":
                spool = int(source == "c")
                assert p["scan"] == p["build"] == spool
                assert p["rows"] == (12 if spool else 42)
            if join == "h":
                assert p["rows"] == 12
        else:
            shape, order, form, size, mode = key.split("-")
            auto = order == "n" and (size == "a" or (shape == "s" and form == "f"))
            assert p["version"] == 9
            assert bool(p["auto"]) == (mode == "on" or (mode == "auto" and auto)), key
            hits[mode] += bool(p["auto"])
    assert hits == {"on": 16, "auto": 5, "off": 0}
    print("Q8/Q12: 26 v5 request pairs, visible parameters 16/5/0, 18 spool controls")


def grouping():
    probes = inputs["special"]["key_probes"]
    for path, count in (("probes", 14), ("dml_controls", 6)):
        assert len(probes[path]) == count
        for p in probes[path]:
            rejected = p["table"] == "Probe" and p["label"] == "nan"
            assert p["status"] == ("FAILED_PRECONDITION" if rejected else "OK")
    groups = inputs["special"]["group_cycles"]
    for key, p in data["special"].items():
        agg = key.split("-")[1]
        assert p["rows"] == 2500
        for n, group in enumerate(groups, 1):
            values = [x for x in group if x is not None]
            bounds = [min(values, default=None), max(values, default=None)]
            expect = bounds if agg == "both" else [bounds[int(agg == "max")]]
            assert p["out"][n - 1] == [n, *expect]
    for key, p in data["extrema"].items():
        typ, layout, order, agg, hint = key.split("-")
        aligned = (order, agg) in (("a", "min"), ("d", "max"))
        skip = layout == "n" and aligned and hint != "f"
        assert p["rows"] == (8 if skip else 4000), key
        value = 499 if agg == "max" else int(layout == "m")
        if typ == "f" and value == 0:
            value = "+0"  # The compact projection preserves floating-point zero signs.
        assert p["out"] == [[g, None if g == 2 and layout == "m" else value] for g in range(1, 9)]
    for key, p in data["joins"].items():
        agg = key.split("-")[1]
        ids = [[1], [4], [5]]
        expected = ids if agg in ("ids", "selfids") else [r * 2 for r in ids]
        assert p["out"] == ([[3]] if agg in ("count", "self") else expected)
    print("Grouping: 20 writes, 54 nullable reads, 72 extrema checks, 48 join controls")


if __name__ == "__main__":
    assert inputs.keys() == records.keys() == sizes.keys()
    data = {label: unpack(label) for label in sizes}
    foreign_keys()
    signed_writes()
    signed_reads()
    first_use()
    audit()
    paths()
    scheme()
    syntax()
    grouping()
