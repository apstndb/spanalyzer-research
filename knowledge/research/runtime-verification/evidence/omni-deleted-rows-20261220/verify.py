"""Replay the compacted-range observations offline with the standard library."""
import csv
import json
import re
from collections import Counter
from datetime import datetime
from itertools import product
from pathlib import Path

if not __debug__:
    raise RuntimeError("Assertions must be enabled")

HERE = Path(__file__).resolve().parent
TAGS = {"lts": "2026.r4-lts.3", "r62": "2026.r6.2"}
COMPACTIONS = dict(asof=3, tasks7=2, cross=2, groups=5, clocks3=2,
                   paired=2, later=3, family=2, wide=2)


def rows(name, *keys):
    """Index each measurement once. Unconsumed keys are errors too."""
    result = {}
    with (HERE / name).open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            key = tuple(row[k] for k in keys)
            assert None not in row and None not in row.values() and key not in result, key
            result[key] = row
    return result


def ns(stamp):
    assert stamp.endswith("Z")
    sec, _, fraction = stamp[:-1].partition(".")
    assert len(fraction) <= 9
    return int(datetime.fromisoformat(sec + "+00:00").timestamp()) * 10**9 + int(fraction.ljust(9, "0"))


def same(mapping, key, value):
    assert mapping.setdefault(key, value) == value, (key, value)


def digests(row):
    for key in ("result", "plan"):
        assert re.fullmatch("[0-9a-f]{16}", row[key])


def fixed_time(engine, data):
    plans, results, times = {}, {}, {}
    for stage in ("before", "after", "delta", "twice"):
        changed = stage in ("delta", "twice")
        labels = ["seed", "half", "current", "strong", "stale1"]
        if stage != "before":
            labels.append("earlier-strong")
        if changed:
            labels.append("prior-end")
        for path, point in product(("index", "base"), labels):
            row = data.pop((engine, path, stage, point))
            first = {"seed": 0, "half": 20000, "prior-end": 40000, "earlier-strong": 40000}.get(
                point, 40100 if changed else 40000
            )
            # Group by visible keys. The earlier snapshot remains available
            # after the last 100 changes even though its scan count changes.
            deleted = {0: 0, 20000: 20000, 40000: 40000 if stage in ("before", "twice") else 0,
                       40100: 100 if stage == "delta" else 0}[first]
            assert (int(row["first_id"]), int(row["last_id"])) == (first, first + 99)
            assert int(row["deleted_rows_scanned"]) == deleted, row
            assert row["reps"] == "3" and row["rows_scanned"] == "100"
            if point in ("strong", "stale1"):
                assert row["actual_time"] == "dynamic"
            else:
                same(times, first, ns(row["actual_time"]))
            digests(row)
            same(plans, path, row["plan"])
            same(results, (path, first), row["result"])
    assert times[0] < times[20000] < times[40000] < times[40100]


def pending(engine, data):
    plans, results = {}, set()
    for stage, cursor, hint in product(("prior", "post"), (False, True), ("default", "TRUE", "FALSE")):
        row = data.pop((engine, stage, str(cursor), hint))
        assert row["timestamp_condition"] == str(cursor and hint != "FALSE")
        assert row["seek_condition"] == "True"
        assert row["reps"] == "3" and row["rows_scanned"] == "100"
        assert int(row["deleted_rows_scanned"]) == (1000000 if stage == "prior" and not cursor else 0)
        digests(row)
        same(plans, (cursor, hint), row["plan"])
        results.add(row["result"])
    assert len(results) == 1


def retention(engine, data):
    first = "30d" if engine == "lts" else "1h"
    cases = ("sql-even", "keyset-even", "move-even", "unchanged", "sql-middle", "payload-only")
    for period, case, path in product(("1h", "30d"), cases, ("_BASE_TABLE", "ItemsByA")):
        moves = case == "move-even"
        hard = case in ("sql-even", "keyset-even", "sql-middle")
        lost = hard or (moves and path == "ItemsByA")
        for stage in ("initial", "just-before", "step1", "step2"):
            row = data.pop((engine, period, case, path, stage))
            done = stage == "step2" or (stage == "step1" and period == first)
            assert int(row["reps"]) == (1 if stage == "just-before" else 3)
            assert int(row["matches"]) == (2048 if moves or hard else 4096)
            assert int(row["rows_scanned"]) == (2048 if lost else 4096)
            assert int(row["deleted_rows_scanned"]) == (2048 if lost and not done else 0), row


def schedule(trial):
    if trial == "groups":
        changes = ("anchor", "minus", "at", "plus", "strong")
        return {"raw": (2, ("anchor",)), "first": (2, ("anchor",)), "repeated": (2, ("anchor",)),
                "unrelated": (2, ("anchor", "other")), "delta": (2, changes), "packed": (3, changes)}
    names = {"family": ("parent", "second", "first"), "wide": ("5", "18")}.get(
        trial, ("payload", "move", "erase")
    )
    points = ["anchor"]
    for name in names:
        points.extend([name + "-1us", name])
    points.append("strong")
    stages = {"initial": (1, ("anchor",)), "clean": (2, ("anchor",)), "delta": (2, ("anchor", "strong"))}
    if trial == "later":
        for stage in ("compacted", "after-split", "repacked"):
            stages[stage] = (2, points)
    elif trial in ("wide", "family"):
        stages["packed"] = (2 if trial == "wide" else 3, points)
    else:
        stages["compacted"] = (3, points)
    return stages


def executions(trial, stage, name):
    # A band query can straddle a split when its ID range has no lower bound.
    per_band = [1] * 6
    if name == "Cuts":
        per_band = [1, 2, 2, 2, 2, 2]
    if name == "SeparateEntries" or (trial == "clocks3" and name != "Ledger"):
        per_band = [1, 1, 2, 1, 2, 1]
    if name in ("Pack", "PackByK", "CutsByK", "Ledger", "Spread"):
        sweep = 1
    elif trial == "later":
        sweep = 6 if stage in ("after-split", "repacked") else 1
    else:
        sweep = 6 if name == "Cuts" or name.endswith("Six") else 3
    return sweep, per_band


def cutoff(trial, stage, name, band):
    """Observed last contributing commit per range in the final sweeps."""
    if trial == "groups":
        return None if name == "Cuts" and band in (0, 5) else "at"
    if trial == "family":
        if name == "EntryA" and band in (4, 5):
            return "first"
        if name == "EntryB" and band in (2, 3):
            return "second"
        return None
    if trial == "wide":
        return "18"
    if name == "Ledger" or (trial == "later" and stage != "repacked"):
        return "erase"
    if (name.endswith("Six") or stage == "repacked") and band % 2 == 0:
        return None
    if band < 2 and name.startswith("Ordinary"):
        return None
    return ("payload", "move", "erase")[band // 2]


def banded(engine, trial, data):
    objects = {
        "groups": ("Pack", "PackByK", "Cuts", "CutsByK"),
        "family": ("EntryA", "EntryB", "SeparateEntries"),
        "wide": ("Spread",),
        "paired": ("Ledger", "Ordinary", "Covered", "OrdinarySix", "CoveredSix"),
    }.get(trial, ("Ledger", "Ordinary", "Covered"))
    times = {}
    for stage, (reps, points) in schedule(trial).items():
        for name, point in product(objects, points):
            if trial == "wide":
                row = data.pop((engine, stage, point))
            else:
                row = data.pop((trial, engine, stage, name, point))
            if point == "strong":
                assert row["exact_time"] == "dynamic"
            else:
                same(times, point, ns(row["exact_time"]))
            sweep, per_band = executions(trial, stage, name)
            assert int(row["whole_scan_executions"]) == sweep and int(row["reps_per_band"]) == reps
            # Compare the observed counts with the named snapshots in chronological order.
            deleted = []
            new_key = trial == "groups" and point in ("at", "plus", "strong")
            for band in range(24 if trial == "wide" else 6):
                count = 0
                if stage in ("initial", "raw"):
                    count = 4096
                elif stage == "delta":
                    count = int(new_key and band == 4)
                elif stage in ("compacted", "after-split", "repacked", "packed"):
                    last = cutoff(trial, stage, name, band)
                    if last and points.index(point) < points.index(last):
                        count = 4096
                deleted.append(count)
            if trial == "wide":
                assert row["bands"] == "24" and int(row["min_deleted"]) == int(row["max_deleted"]) == deleted[0]
            else:
                assert row["rows_scanned"] == "100"
                assert [int(row[f"band_{i}"]) for i in range(6)] == deleted, row
                assert list(map(int, row["scan_executions"].split())) == per_band, row
                assert list(map(int, row["first_ids"].split())) == [4096 + int(new_key and i == 4) for i in range(6)]
    # Timestamps are local to each run. Check ordering and single-microsecond controls.
    assert all(a < b for a, b in zip(times.values(), list(times.values())[1:]))
    for name, stamp in times.items():
        if name.endswith("-1us"):
            assert times[name[:-4]] - stamp == 1000
    if trial == "groups":
        assert times["at"] - times["minus"] == times["plus"] - times["at"] == 1000


def history(trial, snapshots):
    if trial not in ("cross", "tasks7"):
        assert not snapshots
        return 0
    before, after = snapshots
    assert before["point"] == "before" and after["point"] == "after"
    assert ns(before["time"]) < ns(after["time"])
    if trial == "cross":
        full, odd, outer = [4096, 8386560], [2048, 4194304], [2048, 4193280]
        assert before["count_sum"] == [full] * 6
        assert after["count_sum"] == [odd, odd, odd, full, outer, full]
        assert before["checks"] == after["checks"] == 48
    else:
        assert (before["matches"], before["first_id"]) == (1000100, 0)
        assert (after["matches"], after["first_id"]) == (100, 1000000)
        assert before["checks"] == after["checks"] == 4
    return before["checks"] + after["checks"]


def main():
    profiles, exact, history_checks = Counter(), Counter(), Counter()
    fixed = rows("fixed-time.csv", "engine", "path", "stage", "snapshot")
    tasks = rows("pending.csv", "engine", "stage", "has_cursor", "pushdown")
    cross = rows("deletes.csv", "engine", "retention", "case", "path", "stage")
    bands = rows("bands.csv", "trial", "engine", "stage", "object", "snapshot")
    wide = rows("wide.csv", "engine", "stage", "snapshot")
    for name, table, width in (("asof", fixed, 1), ("tasks7", tasks, 1), ("cross", cross, 1),
                               (None, bands, 6), ("wide", wide, 24)):
        for row in table.values():
            key = name or row["trial"], row["engine"]
            n = width * int(row["reps" if width == 1 else "reps_per_band"])
            profiles[key] += n
            if row.get("actual_time", row.get("exact_time", "dynamic")) != "dynamic":
                exact[key] += n
    for engine in TAGS:
        fixed_time(engine, fixed)
        pending(engine, tasks)
        retention(engine, cross)
        for trial in ("groups", "paired", "clocks3", "family", "later", "wide"):
            banded(engine, trial, wide if trial == "wide" else bands)
    assert not any((fixed, tasks, cross, bands, wide))

    meta = json.loads((HERE / "runtimes.json").read_text(encoding="utf-8"))
    assert set(meta["images"]) == TAGS.keys()
    for engine, tag in TAGS.items():
        image = meta["images"][engine]
        assert image["tag"] == tag and image["arch"] == "arm64"
        assert re.fullmatch("sha256:[0-9a-f]{64}", image["ImageID"])
    runs = rows("runs.csv", "trial", "engine")
    assert set(runs) == set(profiles) == set(product(COMPACTIONS, TAGS))
    for entry in meta["runs"]:
        key = trial, engine = entry["trial"], entry["engine"]
        run = runs.pop(key)
        settings = entry["settings"]
        periods = {"cross": ["1h", "30d"], "wide": ["1h"]}.get(trial, ["7d"])
        assert sorted(item["retention"] for item in settings) == periods
        for item in settings:
            assert item["version"] == "9" and item["package"].startswith("analyze_")
            assert item["matching_package"] == item["profiles"] == profiles[key] // len(settings)
            history_checks[key] += history(trial, item.get("snapshots"))
        assert int(run["profiles"]) == profiles[key] and int(run["exact_profile_reads"]) == exact[key]
        assert int(run["extra_snapshots"]) == history_checks[key]
        assert int(run["completed_compactions"]) == COMPACTIONS[trial]
        assert run["clean_exit"] == run["removed"] == "True"
    assert not runs
    for counts, total in ((profiles, 4758), (exact, 3744), (history_checks, 200)):
        assert sum(counts.values()) == total * 2
        for trial in COMPACTIONS:
            assert counts[trial, "lts"] == counts[trial, "r62"]
    assert sum(COMPACTIONS.values()) * len(TAGS) == 46
    print("Checked 4,758 PROFILE pairs (3,744 exact), 400 other snapshot checks and 46 compactions.")


if __name__ == "__main__":
    main()
