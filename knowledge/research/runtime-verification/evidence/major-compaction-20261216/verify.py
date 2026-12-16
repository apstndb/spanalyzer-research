"""Check the archived observations without making RPCs."""
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def rows(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def matrix(name, dimensions, expected):
    """Check identities before totals. Equal counts alone can hide a missing comparison."""
    data = rows(name)
    fields = dimensions.split()
    actual = Counter(tuple(r[k] for k in fields) for r in data)
    want = Counter(expected)
    assert actual == want, (name, want - actual, actual - want)
    return data


def values(r, names):
    return tuple(int(r[k]) for k in names.split())


def numbers(cell):
    return tuple(int(n) for n in cell.split("/"))


def time(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def stamps(r, *fields):
    return tuple(time(r[k]) for k in fields)


def runtime_checks():
    # Totals verified during capture, including repeated queries. The packet
    # preserves these receipts rather than every original PROFILE response.
    runtime = json.loads((ROOT / "runtimes.json").read_text(encoding="utf-8"))
    assert runtime["optimizer_version"] == "9"
    counts = {"comparison-managed": 4709, "comparison-lts": 5512, "comparison-r61": 6544,
              "split-lts": 9190, "split-r61": 9190}
    assert runtime["workload_profile_checks"] == {
        name: {"responses": n, "version_9_with_requested_package": n} for name, n in counts.items()
    }


def timestamps():
    actions = {
        "micro": ("payload", "same", "self", "del", "stamp", "control"),
        "backdate": ("back", "insertOld", "writeDelete", "overwrite", "erase", "control"),
    }
    seen = {}
    anchors, packages = {}, {}
    groups = Counter()
    for r in rows("threshold"):
        run, series, stage, action, op = (r[k] for k in ("run", "series", "stage", "action", "op"))
        assert stage in ("before", "after", "repeat") and op in (">", ">=")
        assert action in actions[series]
        hit = (1, int(op == ">="), 0)
        zero = (0, 0, 0)
        deleted = action in ("del", "writeDelete", "erase")
        expected = zero
        if not deleted and action != "control":
            if stage != "before":
                expected = tuple(4224 * n for n in hit)
            elif action in ("stamp", "back", "insertOld", "overwrite"):
                expected = hit
        assert values(r, "minus_us exact plus_us") == expected, r
        assert values(r, "hits_minus hits_exact hits_plus") == (hit if action == "stamp" else zero)
        assert int(r["disabled"]) == 4224 - deleted
        assert r["package"].startswith("analyze_")
        # A delete-only write and a write followed by deletion had different counters.
        on = off = zero
        if stage == "before" and deleted:
            off = (1, 1, 1)
            if action != "del":
                on = off
        sum_on = hit if stage == "before" and action in ("payload", "same", "self") else on
        observed = tuple(numbers(r["deleted_" + k]) for k in ("on_count", "on_sum", "off_count", "off_sum"))
        assert observed == (on, sum_on, off, off), r
        assert packages.setdefault((run, series), r["package"]) == r["package"]
        assert anchors.setdefault((run, series, action), r["anchor_utc"]) == r["anchor_utc"]
        key = (run, series, action, op)
        assert seen.setdefault(key, r["plans12"]) == r["plans12"]
        groups[run, series, stage, action, op] += 1
    pairs = set()
    for series, variants in actions.items():
        pairs.add((series, "managed", "eight-managed"))
        for build in ("lts", "r61"):
            pairs.add((series, "managed", f"six-{series}-{build}"))
            pairs.add((series, "eight-managed", f"{series}-{build}"))
        runs = {"managed", "eight-managed", series + "-r61", "six-" + series + "-r61",
                "six-" + series + "-lts"}
        runs.add(series + "-lts")
        assert {k[0] for k in groups if k[1] == series} == runs
        for action in variants:
            for op in (">", ">="):
                assert len({seen[run, series, action, op] for run in runs}) == 1
                for stage in ("before", "after", "repeat"):
                    assert all(groups[run, series, stage, action, op] == 1 for run in runs)
    assert len(groups) == 432
    for r in matrix("matched", "series left_run right_run", pairs):
        assert values(r, "pairs same_rows_scanned same_deleted same_plan same_result same_condition") == (432,) * 6
    print("Verified", 12 * len(groups), "timestamp profiles from the six and eight range runs")


def history():
    # Count logically displaced index entries independently of PROFILE.
    ids = range(20000)
    old_a = {i for i in ids if i % 4 == 0}
    old_b = {i for i in ids if i % 4 == 2}
    new_a = {i for i in ids if i % 1000 == 0}
    new_b = {i for i in ids if (7 * i + 3) % 1000 == 2}
    assert len(old_a) == len(old_b) == 5000 and len(new_a) == len(new_b) == 20
    displaced = (len(old_a - new_a), len(old_b - new_b), sum(i % 4 != i % 1000 for i in ids))
    assert displaced == (4980, 5000, 19920)
    data = rows("history")
    keys = {}
    for row in data:
        key = tuple(row[k] for k in ("run", "db", "stage", "table", "predicate"))
        assert key not in keys
        keys[key] = row
    for pred, live, deleted in zip(("a", "b", "full"), (len(new_a), len(new_b), len(ids)), displaced):
        for run, db, table, stages, treated in [
            ("managed", side, "ReplayT", ("immediate", "pre_lro", "post_lro"), side == "B")
            for side in ("A", "B")
        ] + [
            ("fixed-" + build, db, "HistoryT", ("raw", "after"), db == "compactdb")
            for db in ("normaldb", "compactdb") for build in ("lts", "r61")
        ]:
            fixed = set()
            for stage in stages:
                r = keys[run, db, stage, table, pred]
                assert int(r["rows_scanned"]) == live
                assert int(r["deleted_rows_scanned"]) == (0 if treated and stage == stages[-1] else deleted)
                fixed.add((r["package"], r["result16"], r["plans12"]))
            assert len(fixed) == 1
        for side in ("A", "B"):
            base = keys["managed", side, "start", "HistoryT", pred]
            assert int(base["deleted_rows_scanned"]) == (deleted if side == "A" else 0)
            for table in ("DirectT", "RebuiltT"):
                assert keys["managed", side, "start", table, pred]["deleted_rows_scanned"] == "0"
    for stage in ("retained", "expired"):
        v = [x for x in rows("variation") if x["stage"] == stage and x["predicate"] == "a"]
        sample = keys["managed", "A", stage, "HistoryT", "a"]
        assert numbers(sample["deleted_rows_scanned"]) == (0, 0, 4980, 4980)
        for bound in ("True", "False"):
            pair = [x for x in v if x["bound"] == bound]
            assert [x["deleted_rows_scanned"] for x in pair] == ["0", "4980"]
            assert len({(x["plan12"], x["result16"], x["rows_scanned"]) for x in pair}) == 1


def projections():
    runs = ("managed", "nodelete-lts", "nodelete-r61")
    tables = ("ChangeP", "SameP", "SelfP", "PlainP")
    expected = product(runs, tables, (">", ">="), ("True", "False"), ("before", "after"))
    data = matrix("no-delete", "run table op count_only stage", expected)
    fingerprints = {}
    for r in data:
        table, op, count, stage = (r[k] for k in ("table", "op", "count_only", "stage"))
        assert values(r, "profiles off_read off_deleted") == (12, 4224, 0)
        active = table != "PlainP"
        hit = (int(active), int(active and op == ">="), 0)
        enabled = 4224 if stage == "after" else 0
        deleted = int(stage == "before" and count == "False")
        assert values(r, "read_minus read_exact read_plus") == tuple(n * enabled for n in hit)
        assert values(r, "deleted_minus deleted_exact deleted_plus") == tuple(n * deleted for n in hit)
        fingerprint = (r["plan12"], r["result16"])
        assert fingerprints.setdefault((table, op, count), fingerprint) == fingerprint
    print("Verified", len(data) * 12, "profiles on four tables with no deletes")


def precision():
    runs = ("managed", "precision-lts", "precision-r61")
    expected = product(runs, ("ChangeP", "PlainP"), (">", ">="), ("True", "False"), ("TRUE", "FALSE"))
    data = matrix("precision", "run table op count_only hint", expected)
    plans = {}
    for r in data:
        table, op, count, flag = (r[k] for k in ("table", "op", "count_only", "hint"))
        key = (table, op, count, flag)
        assert plans.setdefault(key, r["plan12"]) == r["plan12"]
        offsets = numbers(r["offsets_ns"])
        assert offsets == (-1000, -999, -501, -500, -499, -1, 0, 1, 499, 500, 501, 999, 1000)
        tick, high = stamps(r, "anchor_utc", "max_visible_utc")
        assert (tick == high if table == "PlainP" else tick - high > timedelta(microseconds=1))
        keep = tuple(x < 0 or x == 0 and op == ">=" for x in offsets)
        assert int(r["profiles"]) == 2 * len(offsets)
        assert numbers(r["scanned"]) == tuple(4224 * (k or flag == "FALSE") for k in keep)
        assert numbers(r["hits"]) == tuple(128 * (k and table == "PlainP") for k in keep)
        assert numbers(r["deleted"]) == (0,) * len(offsets)
    print("Verified", len(data) * 26, "profiles with nanosecond offsets")


def plan_excerpt():
    plans = json.loads((ROOT / "plan-excerpts.json").read_text(encoding="utf-8"))
    totals = {}
    for name, plan in plans.items():
        conditions = plan["conditions"]
        expression = conditions.get("6 Scan / Timestamp Condition")
        if name in ("index", "pushdown off"):
            assert expression is None
        elif name == "payload >=":
            assert expression == "($CommitTs >= @x)"
        else:
            assert "TIMESTAMP_ADD(@x, 1, NANOSECOND)" in expression
        for sample in plan["samples"]:
            data = sample["scan_totals"]
            assert data["Seek Count"] == 1
            totals[name, sample["stage"]] = values(data, "scanned_rows deleted_rows filtered_rows")
    assert totals["index", "pre_lro"] == (20, 4980, 0)
    assert totals["index", "post_lro"] == (20, 0, 0)
    assert totals["fresh count", "before"] == (0, 0, 0)
    for key in ("fresh sum", "payload >", "payload >="):
        assert totals[key, "before"] == (0, 1, 0)
        assert totals[key, "after"] == (4224, 0, 4224)


def retention():
    counts = defaultdict(dict)
    for r in rows("snapshots"):
        key = (r["db"], r["stage"], r["table"])
        identity = (r["point"], r["path"])
        assert identity not in counts[key]
        counts[key][identity] = r["outcome"]
        if r["outcome"].isdigit():
            assert r["requested"] == r["actual"]
            assert int(r["outcome"]) == (5000 if r["point"] == "before" else 20)
        else:
            assert r["actual"] == "" and r["outcome"] == "FAILED_PRECONDITION"

    def check(db, stage, readable, table="HistoryT", first_only=False):
        targets = [("before", "5000")]
        if not first_only:
            targets.append(("after", "20"))
        expected = {(point, path): value if readable else "FAILED_PRECONDITION"
                    for point, value in targets for path in ("_BASE_TABLE", table + "ByA")}
        assert counts[db, stage, table] == expected, (db, stage, table)

    for side in ("A", "B"):
        for stage in ("immediate", "pre_lro", "post_lro"):
            check(side, stage, True, "ReplayT", True)
        for stage in ("retained", "expired", "expired_compacted", "long_before", "long_after"):
            check(side, stage, True)
        check(side, "later_after", side == "B")
        for name in ("HistoryT", "ReplayT"):
            check(side, "ref", side == "B", name)
    check("A", "later_before", True)
    for stage in ("expiry", "compactOne", "compactLong", "compactTwo"):
        check("agingone", stage, stage == "expiry")
        check("agingtwo", stage, stage != "compactTwo")
        check("longer", stage, True)
    check("longer", "hour", True)
    times = {(r["db"], r["stage"]): r for r in rows("retention")}
    a = times["A", "expired"]
    begin, end, low = stamps(a, "before", "after", "earliest")
    assert begin < end < low
    assert time(times["A", "retained"]["earliest"]) <= begin
    ops = defaultdict(list)
    for r in rows("operations"):
        assert r["metadata"] == "CompactDatabaseMetadata" and float(r["seconds"]) > 0
        if r["received_utc"]:
            received, completed = stamps(r, "received_utc", "completed_utc")
            assert received < completed
            ops[r["db"]].append((received, completed))
    # Older Omni records only kept the end time and elapsed duration.
    completed = {r["db"].split("/")[1]: r for r in rows("operations") if r["db"].startswith("aging-r61/")}
    finishes = [time(completed[db]["completed_utc"]) for db in ("agingone", "longer", "agingtwo")]
    assert finishes[0] < finishes[1] < finishes[2]
    for db, seconds in (("agingone", 265), ("agingtwo", 140)):
        call = completed[db]
        start = time(call["completed_utc"]) - timedelta(seconds=float(call["seconds"]))
        expiry = time(times[db, "expiry"]["after"]) + timedelta(hours=1)
        assert abs((start - expiry).total_seconds() - seconds) < 2
    for finish, phase in zip(finishes, ("compactOne", "compactLong", "compactTwo")):
        assert finish < time(times["agingtwo", phase]["checked_utc"])
    first, second = ops["A"]
    expiry = end + timedelta(hours=1)
    assert 18 < (first[0] - expiry).total_seconds() < 20
    assert 988 < (second[0] - expiry).total_seconds() < 990
    for pair, before, after in ((first, "expired", "expired_compacted"),
                                (second, "later_before", "later_after")):
        assert time(times["A", before]["checked_utc"]) < pair[0] < pair[1] < time(times["A", after]["checked_utc"])
    assert time(times["B", "later_after"]["earliest"]) < time(times["B", "later_after"]["before"])

    def receipt(db, before, after):
        left = time(times[db, before]["checked_utc"])
        right = time(times[db, after]["checked_utc"])
        matches = [(start, done) for start, done in ops[db] if left < start < done < right]
        assert len(matches) == 1
        return matches[0]

    def read_point(db, stage, table, point):
        requested = {time(r["requested"]) for r in rows("snapshots")
                     if (r["db"], r["stage"], r["table"], r["point"]) == (db, stage, table, point)}
        assert len(requested) == 1
        return requested.pop()

    # One operation in B spanned two tables whose snapshots had different ages.
    b_stages = ("two_hours_before", "buffer_before", "buffer_after", "both_elapsed")
    b_start, b_finish = receipt("B", "buffer_before", "buffer_after")
    newer = read_point("B", "buffer_after", "ReplayT", "before")
    newer_end = read_point("B", "buffer_after", "ReplayT", "after")
    assert newer < newer_end
    for stage in b_stages:
        row = times["B", stage]
        assert row["retention"] == "2h"
        old, updated, cutoff = stamps(row, "before", "after", "earliest")
        assert old < updated < cutoff
        assert read_point("B", stage, "HistoryT", "before") == old
        assert read_point("B", stage, "HistoryT", "after") == updated
        assert read_point("B", stage, "ReplayT", "before") == newer
        assert read_point("B", stage, "ReplayT", "after") == newer_end
        if stage == "both_elapsed":
            assert newer_end < cutoff
        else:
            assert cutoff < newer
        check("B", stage, stage in ("two_hours_before", "buffer_before"))
        check("B", stage, True, "ReplayT")
    assert updated + timedelta(hours=2) < b_start < b_finish < newer + timedelta(hours=2)

    def positions(when, table):
        return {x["predicate"]: values(x, "rows_scanned deleted_rows_scanned")
                for x in rows("history") if (x["db"], x["table"], x["stage"]) == ("B", table, when)}

    for stage in b_stages:
        for name in ("HistoryT", "ReplayT"):
            assert positions(stage, name) == {"a": (20, 0), "b": (20, 0), "full": (20000, 0)}
    # The failed read preceded the next manual call.
    b_later, _ = receipt("B", "delayed_before", "delayed_after")
    last_hit = time(times["B", "both_elapsed"]["checked_utc"])
    first_failure = time(times["B", "delayed_before"]["checked_utc"])
    assert not any(last_hit < call < b_later for call, _ in ops["B"])
    assert 34 < (last_hit - newer_end).total_seconds() - 7200 < 37
    assert 773 < (first_failure - newer_end).total_seconds() - 7200 < 776
    assert b_finish < last_hit < first_failure < b_later
    for stage in ("delayed_before", "delayed_after"):
        for name in ("HistoryT", "ReplayT"):
            check("B", stage, False, name)
            assert positions(stage, name) == {"a": (20, 0), "b": (20, 0), "full": (20000, 0)}
            for point in ("before", "after"):
                assert read_point("B", stage, name, point) == read_point("B", "both_elapsed", name, point)
    early, again = ops["earlyage"]
    early_expiry = time(times["earlyage", "start"]["after"]) + timedelta(hours=1)
    assert 17 <= (early[0] - early_expiry).total_seconds() <= 20
    assert 987 <= (again[0] - early_expiry).total_seconds() <= 990
    assert receipt("earlyage", "first_before", "first_after") == early
    assert receipt("earlyage", "late_before", "late_after") == again
    for stage in ("first_before", "first_after", "four_minutes", "late_before", "late_after"):
        assert time(times["earlyage", stage]["earliest"]) > time(times["earlyage", stage]["after"])
    for stage in ("start", "first_before", "first_after", "four_minutes"):
        check("earlyage", stage, True)
    for stage in ("late_before", "late_after"):
        check("earlyage", stage, False)
    prior = time(times["earlyage", "four_minutes"]["checked_utc"])
    lost = time(times["earlyage", "late_before"]["checked_utc"])
    assert 259 < (prior - early_expiry).total_seconds() < 261
    assert 979 < (lost - early_expiry).total_seconds() < 981
    assert early[1] < prior < lost < again[0]
    fixed = {"a": 4980, "b": 5000, "full": 19920}
    for phase in ("start", "first_before", "first_after", "four_minutes", "late_before", "late_after"):
        data = {x["predicate"]: int(x["deleted_rows_scanned"]) for x in rows("history")
                if (x["db"], x["stage"], x["table"]) == ("earlyage", phase, "HistoryT")}
        assert data == (dict.fromkeys(fixed, 0) if phase not in ("start", "first_before") else fixed)
    for phase in ("expired_compacted", "later_before", "later_after"):
        data = {x["predicate"]: int(x["deleted_rows_scanned"]) for x in rows("history")
                if (x["db"], x["stage"], x["table"]) == ("A", phase, "HistoryT")}
        assert data == dict.fromkeys(fixed, 0)
    print("Checked exact reads through both access paths and completed operations")


def aged_timestamp():
    # Bound values are offsets from the payload write. Exact historical
    # reads use the final seed commit or the payload update commit itself.
    phases = ("within", "elapsed", "packed")
    runs = ("managed", "timedts-lts", "timedts-r61")
    stages = {(run, phase) for run in runs for phase in phases}
    snapshots = {}
    signatures = {}
    for r in rows("age-snapshots"):
        run, phase, edge = (r[k] for k in ("run", "stage", "edge"))
        assert (run, phase) in stages
        key = (run, phase, edge)
        assert key not in snapshots and r["retention"] == "2h"
        visible, prior, write, earliest, checked = stamps(
            r, "visible_utc", "prior_utc", "write_utc", "earliest_utc", "checked_utc")
        assert visible < prior < write < checked
        fixed = (visible, prior, write)
        assert signatures.setdefault(run, fixed) == fixed
        assert r["current_payload"] == "33806"
        if phase == "within":
            assert earliest <= prior
        else:
            assert write < earliest
        readable = phase == "within" or (phase == "elapsed" and run != "timedts-r61")
        for field, seed in (("prior", "14"), ("write", "33806")):
            result = r[field + "_payload"]
            echo = r[field + "_echo"]
            if readable:
                assert result == seed and echo == r[field + "_utc"]
            else:
                assert result == "FAILED_PRECONDITION" and echo == ""
        snapshots[key] = r
    assert set(snapshots) == {(*pair, edge) for pair in stages for edge in ("start", "end")}
    for run in runs:
        checks = [time(snapshots[run, phase, edge]["checked_utc"]) for phase in phases for edge in ("start", "end")]
        assert checks == sorted(checks)
        origin = signatures[run][2]
        assert 5849 <= (checks[0] - origin).total_seconds() <= 5864
        assert 989 < (checks[2] - origin).total_seconds() - 7200 < 1000
        # Seed-to-update delay includes ANALYZE and a completed compaction.
        assert timedelta(0) < origin - signatures[run][1] < timedelta(minutes=5)
        database = "B" if run == "managed" else run
        calls = [stamps(r, "received_utc", "completed_utc") for r in rows("operations")
                 if r["db"] == database and origin < time(r["received_utc"]) < checks[-1]]
        targets = (42, 1740, 4658, 5515)
        assert len(calls) == len(targets) + 1
        for (start, done), target in zip(calls[:-1], targets):
            assert abs((start - origin).total_seconds() - target) < 1
            assert start < done < checks[0]
        assert checks[3] < calls[-1][0] < calls[-1][1] < checks[4]
    tables = ("ChangeP", "SameP", "SelfP", "PlainP")
    remaining = {(*pair, table) for pair in stages for table in tables}
    pkg = {}
    plans = {}
    write_times = {}
    for r in rows("age-threshold"):
        run, phase, table = (r[k] for k in ("run", "stage", "table"))
        remaining.remove((run, phase, table))
        assert r["package"].startswith("analyze_")
        assert pkg.setdefault(run, r["package"]) == r["package"]
        tick = time(r["anchor_utc"])
        assert write_times.setdefault((run, table), tick) == tick
        if table in ("ChangeP", "PlainP"):
            assert tick == signatures[run][2]
        assert len(r["plans12"].split("/")) == 8
        assert plans.setdefault(table, r["plans12"]) == r["plans12"]
        assert values(r, "profiles disabled deleted") == (40, 4224, 0)
        n = 0 if table == "PlainP" else 4224
        assert numbers(r["strict"]) == (n, n, 0, 0, 0)
        assert numbers(r["inclusive"]) == (n, n, n, 0, 0)
    assert not remaining
    print("Checked", len(stages) * 160, "timestamp profiles paired with historical payload reads")


def split_controls():
    # Same queries on the two treated Omni databases. Each histogram row
    # groups three scan methods after checking the same execution counts.
    stops = (0, 257, 531, 822, 1130, 1455, 1797, 2156, 2532)
    engines = ("fixed-lts", "fixed-r61")
    phases = ("raw", "after")
    ranges = ((0, 8), (0, 1), (0, 2), (1, 4), (1, 8), (6, 8), (1, 6))
    hist = {(run, phase, lo, hi) for run in engines for phase in phases for lo, hi in ranges}
    plans = {}
    for r in rows("histogram"):
        lo, hi = values(r, "lo hi")
        hist.remove((r["run"], r["stage"], lo, hi))
        assert r["package"].startswith("analyze_")
        assert values(r, "executions rows_scanned") == (hi - lo, stops[hi] - stops[lo])
        want = "" if hi - lo == 1 else "0-1=1/256-1024=" + str(hi - lo)
        assert r["histogram"] == want
        pair = r["result16"], r["plans12"]
        assert plans.setdefault((lo, hi), pair) == pair
    assert not hist
    labels = ("hits", "initial", "prior", "late", "latest")
    tables = ("BeforeCuts", "AfterCuts")
    timing = {(a, b, c, d) for a in engines for b in phases for c in tables for d in labels}
    anchors = defaultdict(dict)
    for r in rows("timing"):
        run, stage, table, k = (r[key] for key in ("run", "stage", "table", "bound"))
        timing.remove((run, stage, table, k))
        assert r["package"].startswith("analyze_")
        moment = time(r["bind_utc"])
        assert anchors[run].setdefault(k, moment) == moment
        hit = k == "hits"
        i = labels.index(k)
        omit = table == "AfterCuts" and stage == "raw" and i < 3
        # Ranges 0, 2 and 3 were written after loading. Only 5 can match.
        units = (i < 4, 0, i < 2, i < 3 and not omit, 0, hit)
        assert numbers(r["per_range"]) == tuple(int(u) * 1000 for u in units)
        scanned = 1000 * sum(units)
        assert values(r, "pushdown disabled default") == (scanned, 6000, scanned)
        assert numbers(r["deleted"]) == (int(omit), 0, int(omit))
        assert plans.setdefault(table, r["plans12"]) == r["plans12"]
        assert plans.setdefault(hit, r["result16"]) == r["result16"]
    assert not timing
    for reads in anchors.values():
        moments = [reads[k] for k in labels]
        assert len(set(moments)) == 5 and moments == sorted(moments)
    print("Checked 360 split timing and 84 uneven-range histogram profiles")


def controls():
    phases = ("micro", "backdate", "Clustered", "Striped", "sequence")
    stages = ["six"] + [f"{phase}-{end}" for phase in phases for end in ("start", "end")]
    for r in matrix("boundaries", "stage", product(stages)):
        points = tuple(r[f"k{4224 * i}"] for i in range(1, 8))
        assert points == (("121",) * 5 + ("111",) * 2 if r["stage"] == "six" else ("121",) * 7)
        assert time(r["full_scan_checked_utc"]) < time(r["utc"])
        assert int(r["full_scan_execs"]) == (6 if r["stage"] == "six" else 8)
        if r["stage"] in ("backdate-end", "sequence-start", "sequence-end"):
            assert int(r["database_marks"]) == 0
    # Only the first payload set sometimes changed the scan before compaction.
    # The later sets stayed at the preceding total until the following call.
    scans = {}
    for run, dist in product(("managed", "extra-lts", "extra-r61"), ("Clustered", "Striped")):
        first = 0 if (run, dist) == ("managed", "Striped") else 12672
        stages = dict(base=0, dirty=first, packed=12672, again=12672, packed2=16896, write=16896, packed3=21120)
        if run != "managed":
            stages["restart"] = 16896
        for stage, total in stages.items():
            scans[run, dist, stage] = total
    for r in matrix("layout", "run distribution stage", scans.keys()):
        total = scans[r["run"], r["distribution"], r["stage"]]
        assert values(r, "zero default_zero") == (total, total)
        if r["stage"] == "base":
            assert int(r["hits1024"]) == (4224 if r["distribution"] == "Clustered" else 33792)
        assert values(r, "below closed") == (33792, 33792)
        assert r["below_condition"] == "False" and r["closed_condition"] == "True"
    repeats = [(str(i), layout, stage) for i, layout in enumerate(("Striped", "Clustered", "Striped"))
               for stage in ("base", "dirty", "wait", "after")]
    for r in matrix("retest", "order layout stage", repeats):
        assert (r["run"], r["db"]) == ("managed", "B")
        v = 0 if r["stage"] == "base" else 12672
        assert values(r, "enabled disabled default") == (v, 33792, v)
    # A point update only added reads in its own window, after compaction.
    windows = (1, 5, 2, 4)
    touched = {}
    for run, db in (("managed", "B"), ("dual-lts", "westdb"), ("dual-r61", "westdb")):
        touched[run, db, "seed"] = touched[run, db, "base"] = ()
        for i in range(len(windows)):
            for step in ("dirty", "wait"):
                touched[run, db, f"{i}-{step}"] = windows[:i]
            touched[run, db, f"{i}-both"] = windows[:i + 1]
            if run == "managed":
                touched[run, db, f"{i}-settled"] = windows[:i + 1]
    for r in matrix("crossover", "run db stage", touched.keys()):
        active = touched[r["run"], r["db"], r["stage"]]
        assert tuple(int(r[f"r{i}"]) for i in range(8)) == tuple(4224 * (i in active) for i in range(8))
        size = len(active) * 4224
        assert values(r, "zero hits disabled") == (size, size + 4224, 33792)
    omni = set(product(("fixed-lts", "fixed-r61"), ("normaldb", "compactdb"), ("raw", "after")))
    controls = omni | {("managed", "B", stage) for stage in ("flat", "raw", "after")}
    for r in matrix("controls", "run db stage", controls):
        assert values(r, "seeks_partial seeks_full gap0 gap2") == (9 if r["stage"] == "flat" else 12, 9, 424, 12)
        assert r["hist_unhinted_method"] == "Row"
        assert r["size3_without_m"] == "INVALID_ARGUMENT"
        batch = (726, 749) if r["db"] == "normaldb" else (13600, 13600)
        assert values(r, "batch16_child batch19_child nonbatch19_child") == (*batch, 427)
        if r["stage"] != "flat":
            assert values(r, "scan_exec histogram_samples") == ((4, 5) if r["run"] == "managed" else (8, 9))
    stages = ("start", "early_lro", "middle", "retained", "expired", "expired_compacted",
              "long_before", "long_after", "later_before", "later_after")
    measured = omni | set(product(("managed",), ("A", "B"), stages))
    measured.remove(("managed", "B", "later_before"))
    pages = matrix("page", "run db stage bound", ((*row, b) for row in measured for b in ("False", "True")))
    assert len({r["result16"] for r in pages}) == 1
    for r in pages:
        fast = r["run"] == "managed" or r["db"] == "normaldb" and r["bound"] == "False"
        assert int(r["rows_scanned"]) == (40 if fast else 4858)
    groups = {"large": "extra", "dual": "dual", "batch": "fixed", "hist": "fixed",
              "seek": "fixed", "gap": "fixed", "history": "fixed", "page": "fixed"}
    comparisons = {(series, f"{group}-{build}") for series, group in groups.items() for build in ("lts", "r61")}
    for r in matrix("comparisons", "series omni", comparisons):
        assert int(r["pairs"]) == int(r["same_result"])
        if r["series"] in {"page", "large", "dual"}:
            assert values(r, "same_rows_scanned pairs") == {
                "page": (12, 48), "large": (208, 210), "dual": (168, 168)
            }[r["series"]]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled")
    runtime_checks()
    timestamps()
    history()
    projections()
    plan_excerpt()
    retention()
    aged_timestamp()
    split_controls()
    controls()
    precision()
