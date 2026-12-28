"""Recheck the retained Omni observations without contacting a database."""
import csv
import hashlib
import json
import random
import string
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations, product
from pathlib import Path

if not __debug__:
    raise SystemExit("Run with assertions enabled")

HERE = Path(__file__).resolve().parent
FIX = json.loads((HERE / "fixtures.json").read_bytes())
DDL = "ALTER INDEX BigByK ADD STORED COLUMN V;"
PASSES = (1, 2, 3)


def keyed(file, *keys):
    with (HERE / file).open(encoding="utf-8", newline="") as src:
        rows = list(csv.DictReader(src))
    indexed = {tuple(r[k] for k in keys): r for r in rows}
    assert len(indexed) == len(rows), file
    return indexed


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sort_runs():
    cfg = FIX["q6"]
    cuts = [(p["K"], p["Id"]) for p in cfg["split_cuts"]]
    sizes = Counter(bisect_right(cuts, (i % 1000, i)) for i in range(10000))
    ceiling = sum(min(n, 69) for n in sizes.values())
    winner = sorted(range(10000), key=lambda i: (7 * i % 10000, i))[68]
    assert (len(sizes), ceiling, winner) == (9, 145, 5724)
    assert len(set(cfg["packages"].values())) == 2
    for run, pkg in cfg["packages"].items():
        for side in ("before", "after"):
            samples = cfg["calibration"][run][side]
            assert samples == [dict(scan_exec=9, scanned=10000, rows=[["10000"]],
                                    version="9", package=pkg)] * 2
    pad = "".join(random.Random(2606).choices(string.ascii_letters + string.digits, k=32768))
    assert sha(pad) == cfg["pad_random_sha256"]
    assert sha("x" * 32768) == cfg["pad_repeat_sha256"]
    data = keyed("sort.csv", "series", "case")
    assert Counter(s for s, _ in data) == {"sweep": 198, "bracket": 12, "matched": 72}
    modes = ("more", "offMore")
    widths = cfg["widths"]
    assert widths == [1, 256, 512, 1024, 2048, 4096, 8192, 12288, 16384, 24576, 32768]
    short = Counter()
    digits = defaultdict(list)
    brackets = Counter()
    for (series, case), r in data.items():
        mode, expr, size, rep = case.split("-")
        assert (mode, expr, size, rep) == (r["mode"], r["expression"], r["size"], r["pass"])
        assert mode in modes and int(rep) in PASSES
        assert (r["scanned"], r["scan_exec"], r["local_exec"]) == ("10000", "9", "9")
        assert (int(r["id"]), r["frames"], r["global_rows"]) == (winner, "1", "1")
        n, width = int(r["local_rows"]), int(size)
        assert 0 < n <= ceiling and (mode == "more" or n == ceiling)
        matched = series == "matched"
        assert r["version"] == "9" and r["package"] == cfg["packages"]["matched" if matched else "original"]
        if matched:
            data_bytes = "4" * width if expr.startswith("digit") else "4" + "x" * (width - 1)
            assert r["payload_sha256"] == sha(data_bytes)
        else:
            assert int(r["length"]) == width and int(r["zlib"]) > 0
            assert expr in ("digit", "repeat", "random")
            if series == "bracket":
                assert mode == "more" and expr != "digit" and width not in widths
                brackets[expr] += n < ceiling
                continue
            assert width in widths
            if n < ceiling:
                short[expr] += 1
            if mode == "more" and expr == "digit":
                digits[width].append(n)
                assert (n < ceiling) == (width >= 8192)
    assert brackets == {"random": 2, "repeat": 0}
    assert short == {"digit": 15, "repeat": 4, "random": 4}
    assert sorted(digits[32768]) == [93, 97, 99]
    for mode in modes:
        across, within = [], []
        for family, size in product(("digit", "repeat"), (4096, 8192, 32768)):
            pair = [[data["matched", f"{mode}-{expr}-{size}-{p}"] for p in PASSES]
                    for expr in (family, family + "Concat")]
            for a, b in zip(*pair):
                assert a["payload_sha256"] == b["payload_sha256"]
                across.append(a["local_rows"] != b["local_rows"])
            for group in pair:
                within.extend(a["local_rows"] != b["local_rows"] for a, b in combinations(group, 2))
        assert (sum(across), sum(within)) == ((7, 16) if mode == "more" else (0, 0))
        print(f"Q6 {mode}  expression {sum(across)}/{len(across)}, repeat {sum(within)}/{len(within)}")
    return data


def check_history(cfg):
    rows = keyed("commits.csv", "pair", "arm", "direction")
    checkpoints = {r["checkpoint"]: r["at"] for r in cfg["checkpoints"]}
    assert list(checkpoints) == [0, 4, 32, 128]
    assert len(rows) == 512
    for arm, cost in (("K", "48"), ("V", "24")):
        finished = []
        for i, direction in product(range(1, 129), ("forward", "restore")):
            tx = rows[str(i), arm, direction]
            assert tx["affected"] == "12" and tx["mutation_count"] == cost
            assert datetime.fromisoformat(tx["commit_timestamp"]).tzinfo
            finished.append(tx["finished_at"])
        assert sorted(finished) == finished
        for point, at in checkpoints.items():
            assert sum(t <= at for t in finished) == 2 * point
    return checkpoints


def advice_runs():
    cfg = FIX["q13"]
    checkpoints = check_history(cfg)
    seed = [[i, 1 + (i - 1) % 1000, 0] for i in range(1, 12001)]
    state = sha(json.dumps(seed, separators=(",", ":")))
    assert state == cfg["seed_sha256"] and len(set(cfg["packages"].values())) == 4
    data = keyed("advice.csv", "case")
    expected = {f"{a}-{c}-{q}-{p}" for a, c, q, p in
                product(("idle", "K", "V"), checkpoints, ("auto", "forced", "dml"), (1, 2))}
    expected |= {f"idle-layout-{q}-{p}" for q, p in product(("auto", "dml"), (1, 2))}
    assert {key for key, in data} == expected
    factors = defaultdict(set)
    for (case,), row in data.items():
        arm, stage, query, _ = case.split("-")
        layout = stage == "layout"
        assert row["state_sha256"] == state and row["result_count"] == "12"
        assert row["package"] == cfg["packages"]["layout" if layout else arm]
        assert row["version"] == "5"
        if layout:
            assert row["sampled_at"] >= cfg["layout_start"]
        else:
            times = [*checkpoints.values(), cfg["layout_start"]]
            i = list(checkpoints).index(int(stage))
            assert times[i] <= row["sampled_at"] < times[i + 1]
        scans = json.loads(row["scans"])
        raw = json.loads(row["queryAdvice"])
        assert json.loads(row["advice_present"]) is (raw is not None)
        if layout or query == "forced":
            assert raw is None and json.loads(row["ddl"]) == []
            assert scans == ([["BigByKV", 12]] if layout else
                             [["BigByK", 12], ["$v2", None], ["BigT", 12]])
        else:
            assert isinstance(raw, dict) and len(raw.get("indexAdvice", [])) == 1, case
            advice = raw["indexAdvice"][0]
            assert advice["ddl"] == [DDL] == json.loads(row["ddl"])
            assert scans == [["BigT", 12000]]
            factors[arm, query].add(advice["improvementFactor"])
        assert int(row["scanned"]) == sum(n for _, n in scans if n is not None)
    for query in ("auto", "dml"):
        assert all(len(factors[arm, query]) == 1 for arm in ("idle", "K", "V"))
        assert factors["idle", query] == factors["V", query] != factors["K", query]
    for key, values in sorted(factors.items()):
        print("Q13", *key, f"{next(iter(values)):.6f}")
    print("Q13  72 main, 4 layout, 512 history commits, 48 suggestions")
    return data


def nan_runs():
    cfg = FIX["nan"]
    data = keyed("nan.csv", "mode", "case")
    assert cfg["seed"] == [[1, None], [2, 1.5], [3, -2.5]]
    versions, hints = ("v1", "v5", "v8", "v9"), ("default", "ON", "OFF")
    grid = product(versions, hints, ("lower", "upper"), ("lit", "bind", "div"), ("between", "and"))
    assert Counter(mode for mode, _ in data) == {"PROFILE": 144, "NORMAL": 32}
    changed = Counter()
    for version, hint, side, expr, form in grid:
        case = "-".join((version, hint, side, expr, form))
        row = data["PROFILE", case]
        assert row["version"] == row["not_version"] == version[1:]
        assert row["package"] == row["not_package"] == cfg["package"]
        assert row["scanned"] == row["not_scanned"] == "3"
        bind = dict(name="n", type="FLOAT64", python="NaN", wire="NaN")
        assert json.loads(row["bind"]) == (bind if expr == "bind" else None)
        # Test the archived exception, not a general rule for evaluating BETWEEN.
        folded = hint != "ON" and expr == "lit" and form == "between"
        values = json.loads(row["values"])
        assert len(values) == 3 and values[0] is (False if folded else None)
        assert all(x is False for x in values[1:])  # Numeric zero is not a Boolean.
        assert json.loads(row["kept"]) == [i for i, x in enumerate(values, 1) if x is False]
        projection, predicate = map(json.loads, (row["plan_project"], row["plan_not"]))
        assert ("false" in projection) == folded
        assert ("$F" in projection) == ("$F" in predicate) == (not folded)
        assert any("@_auto_" in term for term in projection) == (hint == "ON")
        if folded:
            changed[hint] += 1
        if hint == "default" and expr != "div":
            normal = data["NORMAL", case]
            assert all(normal[k] == row[k] for k in ("values", "kept", "bind"))
            assert not any(v for k, v in normal.items() if k not in ("case", "mode", "values", "kept", "bind"))
    assert changed == {"default": 8, "OFF": 8}
    print("Q22  16/144 PROFILE pairs kept ID 1, 32 matching NORMAL pairs")
    return data


def check_reference(nan):
    # The two execute_query builds used temporary tables and no Spanner options.
    ref = json.loads((HERE / "reference.json").read_bytes())
    assert set(ref["sha256"]) == {"2026.12.1", "2026.12.3"}
    assert len(set(ref["sha256"].values())) == 2
    expected = {key[3:] for mode, key in nan if mode == "PROFILE" and key.startswith("v9-default-")}
    assert len(ref["cases"]) == 12 and set(ref["cases"]) == expected
    assert ref["project"] == [["1", "NULL"], ["2", "false"], ["3", "false"]]
    assert ref["kept"] == [["2"], ["3"]]
    differences = set()
    for case in ref["cases"]:
        row = nan["PROFILE", "v9-" + case]
        if json.loads(row["values"])[0] is not None or json.loads(row["kept"]) != [2, 3]:
            differences.add(case)
    assert differences == {"default-lower-lit-between", "default-upper-lit-between"}
    print("Q22  12 unhinted pairs on each reference build, two differences from Omni v9")


def check_profiles(sorts, advice, nan):
    seen = defaultdict(set)
    rejected = FIX["q13"]["rejected_summaries"]
    for line in (HERE / "profiles.jsonl").read_text(encoding="utf-8").splitlines():
        sample = json.loads(line)
        group, case = sample["group"], sample["case"]
        assert case not in seen[group]
        seen[group].add(case)
        nodes, stats = sample["nodes"], sample["queryStats"]
        assert [n["index"] for n in nodes] == list(range(len(nodes)))
        scan, = [n for n in nodes if n["name"] == "Scan"]
        assert scan["scanned"] == stats["rows_scanned"]
        if group == "rejected":
            # A correct case count and file hash cannot detect this extraction error.
            assert rejected[case] is None and sample["queryAdvice"]["indexAdvice"][0]["ddl"] == [DDL]
            continue
        if group in ("sweep", "matched"):
            row = sorts[group, case]
            assert [n["name"] for n in nodes[:8]] == FIX["q6"]["first_nodes"][row["mode"]]
            local = [n for n in nodes if n["name"] == "Sort Limit"][-1]
            assert local["rows"] == row["local_rows"] and nodes[0]["rows"] == row["global_rows"]
            assert local["exec"] == row["local_exec"] and scan["exec"] == row["scan_exec"]
        elif group in ("advice", "layout"):
            row = advice[case,]
            assert ("-layout-" in case) == (group == "layout")
            assert ("queryAdvice" in sample) == (group == "advice")
            assert sample.get("queryAdvice") == json.loads(row["queryAdvice"])
            assert [[scan["scan_target"], int(scan["scanned"])]] == json.loads(row["scans"])
        else:
            row = nan["PROFILE", case]
            key = "plan_not" if group == "filter" else "plan_project"
            assert [n["description"] for n in nodes if "description" in n] == json.loads(row[key])
        assert stats["rows_scanned"] == row["scanned"]
        assert stats["optimizer_version"] == row["version"]
        assert stats["optimizer_statistics_package"] == row["package"]
    assert {k: len(v) for k, v in seen.items()} == {
        "sweep": 4, "matched": 4, "rejected": 3, "advice": 3,
        "layout": 4, "projection": 5, "filter": 5,
    }
    assert seen["projection"] == seen["filter"]
    assert seen["rejected"] == seen["advice"] == set(rejected)
    print("28 PROFILE excerpts, including 3 contradictory summaries excluded from Q13")


if __name__ == "__main__":
    nan = nan_runs()
    check_reference(nan)
    check_profiles(sort_runs(), advice_runs(), nan)
