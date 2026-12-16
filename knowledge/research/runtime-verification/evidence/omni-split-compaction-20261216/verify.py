"""Check the archived observations without making RPCs."""
import csv
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def check_plans(fingerprints, key, cell, n):
    plans = cell.split("/")
    assert len(plans) == n
    assert all(len(s) == 12 and int(s, 16) >= 0 for s in plans)
    assert fingerprints.setdefault(key, plans) == plans


SERIES = [
    ("range-runs", "range-scans", "range-windows"),
    ("move-runs", "move-scans"),
    ("index-runs", "index-cuts"),
    ("index-restarts", "index-order"),
    ("sample-runs", "sample-counts"),
    ("shape-runs", "shape-scans"),
    ("mix-runs", "mix-scans"),
    ("bands-runs", "bands-scans"),
    ("edge-runs", "edge-scans"),
    ("projection-runs", "projection-scans"),
    ("rank-runs", "rank-scans"),
    ("expiry-runs", "expiry-keys"),
]


def digest(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_csv(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_measurements():
    # A shared row must belong to a recorded run. Each run has its own
    # digest calculated from its independently collected measurements.
    files = {}
    for name, *parts in SERIES:
        files[name] = read_csv(name)
        observations = {k: read_csv(k) for k in parts}
        for part in parts:
            files[part] = []
        orders = {run.get("order") for run in files[name]}
        for entries in observations.values():
            assert {r.get("order") for r in entries} == orders
        for run in files[name]:
            selected = {}
            for part, entries in observations.items():
                same = [r for r in entries if r.get("order") == run.get("order")]
                selected[part] = same
                for r in same:
                    assert not {"build", "width"}.intersection(r)
                    files[part].append({**r, "build": run["build"], "width": run.get("width")})
            assert digest(selected) == run["measurements_sha256"]
    files["admin-keys"] = read_csv("admin-keys")
    files["admin-expiry"] = read_csv("admin-expiry")
    return files


def rows(name):
    return archive[name]


def values(r, names):
    return tuple(int(r[k]) for k in names.split())


def numbers(cell):
    return tuple(int(n) for n in cell.split("/"))


def time(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def stamps(r, *fields):
    return tuple(time(r[k]) for k in fields)


LAYOUT_TRIALS = [(64, "forward"), (512, "forward"), (4096, "forward"), (512, "reverse")]


def trial_totals():
    # Only the workload runs carry profiles. The two empty-table series
    # have separate per-build catalog records.
    completions = {"base_done", "packed_done", "repeat_done", "done", "compact_done",
                   "initial_done", "final_done", "packed", "repack", "final", "again"}
    for build in ("lts", "r61"):
        runs = [r for name, *_ in SERIES for r in rows(name) if r["build"] == build]
        assert len(runs) == 16
        assert sum(int(r["profiles"]) for r in runs) == 9190
        assert sum(int(r.get("exact_reads", 0)) for r in runs) == 60
        finished = [time(t) for r in runs for field in completions.intersection(r)
                    for t in r[field].split("/")]
        assert len(finished) == len(set(finished)) == 39
    print("Verified 32 workload runs, 18,380 profiles, 120 historical reads and 78 compactions")


def split_widths():
    tables = {"WholeT": 1, "EarlyT": 8, "LateT": 8, "DenseT": 32}
    phases = ("raw", "packed", "repeat")
    expected = {(b, w, o) for b in ("lts", "r61") for w, o in LAYOUT_TRIALS}

    def trial(r):
        return r["build"], int(r["width"]), r["order"]

    runs = rows("range-runs")
    for r in runs:
        expected.remove(trial(r))
        first, last, t1, t2 = stamps(r, "first", "last", "t1", "t2")
        assert first < last < t1 < t2 - timedelta(microseconds=1)
        # Timestamp predicates use the database clock. Check the order of
        # RPCs separately with the client's completion times.
        seed, write1, write2 = map(time, r["write_acks"].split("/"))
        base, cut, packed, repeated = stamps(r, "base_done", "late_split", "packed_done", "repeat_done")
        assert seed < base < write1 < cut < write2 < packed < repeated
        assert r["package"].startswith("analyze_")
        assert values(r, "profiles fence_triples") == (896, 3 * (7 + 7 + 31))
    assert not expected

    # Compare operator summaries with the sums of 32 independent narrow queries.
    # Only the two empty-result thresholds were localized this way.
    scans = {(trial(r), p, t) for r in runs for p in phases for t in tables}
    windows = {}
    plans = {}
    zero = (0,) * 8
    for r in rows("range-scans"):
        ident, phase, table = trial(r), r["stage"], r["table"]
        scans.remove((ident, phase, table))
        assert r["scan_method"] == "Automatic"
        count = tables[table]
        assert int(r["execs"]) == count
        assert numbers(r["matched"]) == (128,) + zero[1:]
        assert values(r, "off_count off_sum off_count_deleted off_sum_deleted") == (33792, 33792, 0, 0)
        check_plans(plans, table, r["plans12"], 8)
        unit = 33792 // count
        late = table in ("WholeT", "LateT")
        if phase == "raw":
            want = (33792 if late else unit,) + zero[1:]
            d = 2 if count == 1 else 1
            deleted = (0 if late else 1, 2, 2, d, d, d, 0, 0)
        else:
            both = min(33792, unit * 2)
            want = (both, both, both, unit, unit, unit, 0, 0)
            deleted = zero
            for label, slot in (("initial", 1), ("between", 3)):
                windows[ident, phase, table, label] = want[slot]
        assert numbers(r["on_count"]) == numbers(r["on_sum"]) == want
        assert r["on_count_deleted"] == "0"
        assert r["on_sum_deleted"] == ("0" if deleted == zero else "/".join(map(str, deleted)))

    assert not scans
    for r in rows("range-windows"):
        ident, table, label = trial(r), r["table"], r["threshold"]
        want = windows.pop((ident, r["stage"], table, label))
        assert r["scan_method"] == "Row"
        span = 32 // tables[table]
        low, high = set(range(span)), set(range(32 - span, 32))
        active = low | high if label == "initial" else high if ident[2] == "forward" else low
        assert r["nonzero"] == "/".join(f"{j}=1056" for j in sorted(active))
        assert 1056 * len(active) == int(r["rows"]) == want
    assert not windows
    print("Verified", len(runs) * 896, "Omni profiles with one, eight or 32 ranges")


def index_cuts():
    indices = ("ReplayTByA", "ReplayTByAId", "ReplayTByB", "ReplayTByBId")
    stages = ("initial", "explicit", "both", "packed", "repeat")
    builds = {"lts", "r61"}
    expected = {(b, s, idx) for b in builds for s in stages for idx in indices}
    fingerprints = {}
    for r in rows("index-runs"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_")
        seed, moved, packed, repeat = stamps(r, "seed", "moved", "packed_done", "repeat_done")
        assert seed < moved and time(r["moved_at"]) < packed < repeat
        assert values(r, "profiles exact_reads old_count") == (280, 25, 5000)
    assert not builds
    for r in rows("index-cuts"):
        idx, stage = r["index"], r["stage"]
        expected.remove((r["build"], stage, idx))
        explicit = idx.endswith("Id")
        cut = stage != "initial" and (explicit or stage != "explicit")
        a = "ByA" in idx
        assert r["registered"] == (("5000/10000/15000" if explicit else "15000") if cut else "")
        assert numbers(r["execs"]) == ((4 if cut else 1),) * 3 + (1,) * 4
        assert numbers(r["live"]) == (20, 20, 20000, 5, 5, 5, 5)
        old, full = (4980, 19920) if a else (5000, 20000)
        deleted = (old, old, full) + (old // 4,) * 4
        assert numbers(r["deleted"]) == ((0,) * 7 if stage in ("packed", "repeat") else deleted)
        check_plans(fingerprints, idx, r["plans12"], 7)
    assert not expected
    print("Verified 560 index profiles and 50 historical reads")


def index_order():
    stages = ("clean", "first", "second", "third", "boot", "compact", "again")
    indices = ("ReplayTByA", "ReplayTByAId", "ReplayTByB", "ReplayTByBId")
    builds = {"lts", "r61"}
    expected = {(b, s, idx) for b in builds for s in stages for idx in indices}
    plans = {}
    single = {}
    for r in rows("index-restarts"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_")
        seed, moved = stamps(r, "seed", "moved")
        assert seed < moved
        times = stamps(r, "started", "seed_at", "moved_at", "first_boot", "compact_done", "second_boot")
        assert all(a < b for a, b in zip(times, times[1:]))
        assert values(r, "profiles exact_reads old_count") == (112, 35, 5000)
    assert not builds
    for r in rows("index-order"):
        stage, idx = r["stage"], r["index"]
        expected.remove((r["build"], stage, idx))
        i = stages.index(stage)
        assert int(r["generation"]) == (0, 0, 0, 0, 1, 1, 2)[i]
        a = "ByA" in idx
        order = (15000, 5000, 10000) if a else (10000, 15000, 5000)
        sent = order[:i]
        registered = sorted(sent) if idx.endswith("Id") else sent[-1:]
        assert r["registered"] == "/".join(map(str, registered))
        ex = tuple(1 + int(p in sent) for p in (5000, 10000, 15000))
        assert numbers(r["execs"]) == (1 + len(sent),) + ex
        assert numbers(r["live"]) == (20,) + (int(a),) * 3
        old = 4980 if a else 5000
        assert numbers(r["deleted"]) == ((old, 0, 0, 0) if i < 5 else (0, 0, 0, 0))
        # Only the equality plan changed a COUNT_FINAL variable after a restart.
        assert r["binding"] == ("v1" if stage == "again" else "v2")
        check_plans(plans, (idx, r["binding"]), r["plans12"], 4)
        probes = r["plans12"].split("/")[1:]
        assert single.setdefault(idx, probes) == probes
    assert not expected
    print("Verified 224 index boundary profiles and 70 historical reads across four restarts")


MOVE_ORDERS = ("forward", "reverse")


def split_timing():
    phases = ("base", "split", "repack", "rewrite", "packed", "repeat")
    tables = ("ControlT", "MoveT", "PriorT")
    widths = (14, 1, 4209, 12672, 12672, 4096, 113, 1, 14)
    assert sum(widths) == 33792
    expected = {(b, order) for b in ("lts", "r61") for order in MOVE_ORDERS}
    scans = {(run, phase, t) for run in expected for phase in phases for t in tables}
    plans = {}
    for r in rows("move-runs"):
        expected.remove((r["build"], r["order"]))
        assert values(r, "width profiles fence_triples") == (512, 1404, 144)
        assert r["package"].startswith("analyze_")
        seed, a, b, split, c = stamps(r, "last", "t1", "t2", "split_at", "t3")
        initial, base, repack, packed, repeat = map(time, r["done"].split("/"))
        assert seed < a < b - timedelta(microseconds=1) and b < c - timedelta(microseconds=1)
        last, write1, write2, write3 = map(time, r["write_acks"].split("/"))
        assert last < initial < write1 < write2 < base < split < repack < write3 < packed < repeat
    assert not expected
    for r in rows("move-scans"):
        run, table, stage = (r["build"], r["order"]), r["table"], r["stage"]
        scans.remove((run, stage, table))
        divided = table == "PriorT" or (table == "MoveT" and stage != "base")
        assert values(r, "width execs") == (512, 9 if divided else 1)
        assert values(r, "off_count off_sum off_count_deleted off_sum_deleted") == (33792, 33792, 0, 0)
        check_plans(plans, table, r["plans12"], 8)
        regions = r["intervals"].split("/")
        n = 5 if phases.index(stage) < 3 else 7
        assert len(regions) == n
        assert r["on_count_deleted"] == "0"
        effective = table == "PriorT" or (table == "MoveT" and stage not in ("base", "split"))
        later = "8" if run[1] == "forward" else "2"
        both = "28" if effective else "123456789"
        newest = later if effective else both
        target = ["2789" if effective else both, both, newest, newest, "-"]
        if stage == "rewrite":
            target += ["-", "-"]
        elif stage in ("packed", "repeat"):
            target[4:] = [newest, newest, "-"]
        assert regions == target
        counts = tuple(sum(widths[int(k) - 1] for k in s if k != "-") for s in regions)
        assert numbers(r["on_sum"]) == numbers(r["on_count"]) == counts
        assert r["on_sum_deleted"] == ("0/0/0/0/1/1/0" if stage == "rewrite" else "0")
    assert not scans
    print("Verified", len(rows("move-runs")) * 1404, "profiles across the same-table interventions")


def scan_samples():
    runs = {"lts", "r61"}
    expected = set()
    sizes = [1, 2, 4, 8, 16, 32]
    methods = {"default": "Automatic", "ROW": "Row", "BATCH": "Batch"}
    cases = {"sumid": 33792 * 33791 // 2, "count": 33792, "empty": 0, "all": 33792}
    for suffix in ("TRUE", "FALSE"):
        cases.update({"early" + suffix: 33792, "late" + suffix: 128, "miss" + suffix: 0})
    for r in rows("sample-runs"):
        runs.remove(r["build"])
        assert r["package"].startswith("analyze_") and r["profiles"] == "420"
        first, last, initial, final = stamps(r, "first", "last", "initial_done", "final_done")
        assert first < last and time(r["seed_at"]) < initial < final
        for phase in ("split", "packed"):
            for n in sizes if phase == "split" else [32]:
                for method in methods:
                    for case in cases:
                        expected.add((r["build"], phase, n, method, case))
    assert not runs
    plans = {}
    for r in rows("sample-counts"):
        n, mode, case = int(r["ranges"]), r["hint"], r["case"]
        expected.remove((r["build"], r["stage"], n, mode, case))
        check_plans(plans, (mode, case), r["plan12"], 1)
        assert r["scan"] == methods[mode] and r["execution"] == "Row"
        assert r["remote"] == ("0/0" if n == 1 else f"{n}/{n}")
        active = 0 if case == "missTRUE" else n
        if r["stage"] == "packed" and case == "lateTRUE":
            active = 1
        width = 33792 // n
        total = width * active
        assert values(r, "execs total result") == (n, total, cases[case])
        samples = (1 if n == 1 else n + 1) * (2 if mode == "default" else 1)
        if samples == 1:
            assert r["mean"] == r["sd"] == r["histogram"] == ""
            continue
        mean = total / samples
        sd = (width * total / samples - mean**2)**0.5
        assert abs(float(r["mean"]) - mean) <= 0.00501
        assert abs(float(r["sd"]) - sd) <= 0.00501
        if not total:
            assert not r["histogram"]
            continue
        lo = 16384 if n <= 2 else 4096 if n <= 8 else 1024
        assert r["histogram"] == f"0..1={samples-active}/{lo}..{lo*4}={active}"
    assert not expected
    print("Verified 840 profiles across 7 stages, 10 queries, 3 scan methods and 2 orders")


def expiry_controls():
    stages = ("clean", "batch", "first", "second", "third", "other", "expirefirst",
              "expirelast", "readd", "expireall", "compact", "restart")
    expected = set()
    builds = {"lts", "r61"}
    for r in rows("expiry-runs"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_") and r["profiles"] == "192"
        time(r["seed"])
        ts = stamps(r, "seed_at", "batch", "last", "packed", "restart")
        assert all(a < b for a, b in zip(ts, ts[1:]))
        for stage in stages:
            for idx in ("ReplayTByA", "ReplayTByAId"):
                expected.add((r["build"], stage, idx))
    assert not builds
    plans = {}
    for r in rows("expiry-keys"):
        idx, stage = r["index"], r["stage"]
        expected.remove((r["build"], stage, idx))
        i = stages.index(stage)
        explicit = idx.endswith("Id")
        status = "" if i in (0, 10, 11) else "OK"
        if i == 1 and not explicit:
            status = "INVALID_ARGUMENT"
        if i == 9:
            status = "OK/OK/OK/OK"
        assert r["outcomes"] == status
        all_ids = "5000/10000/15000"
        if explicit:
            listed = ("", all_ids, all_ids, all_ids, all_ids, all_ids,
                      "5000/10000", "5000", "5000/10000", "", "", "")
        else:
            listed = ("", "", "15000", "5000", "10000", "10000", "", "", "10000", "", "", "")
        assert r["listed0"] == listed[i]
        assert r["listed1"] == ("5000" if 5 <= i <= 8 else "")
        sides = ("1/1/1/1", "1/1/1/1", "2/1/1/2", "3/2/1/2")
        want = sides[i] if i < 4 and (not explicit or not i) else "4/2/2/2"
        assert r["execs0"] == want
        assert r["execs1"] == ("1/1/1/1" if i < 5 else "2/2/1/1")
        assert r["live0"] == "5000/1/1/1" and r["live1"] == "5000/0/0/0"
        for prefix in ("plans0", "plans1"):
            check_plans(plans, (idx, prefix, stage == "restart"), r[prefix], 4)
    assert not expected
    print("Verified 384 index profiles spanning registration, expiry, compaction and restart")


def rank_controls():
    stages = ("seed", "cuts", "packed", "other", "again")
    tables = ("Ranked", "StaticRanked")
    builds = {"lts", "r61"}
    methods = {"default": "Automatic", "ROW": "Row", "BATCH": "Batch"}
    cases = {"sumid": 49995000, "count": 10000, "hit": 10000, "zero": 0}
    expected = {(b, s, t, m, k) for b in builds for s in stages
                for t in tables for m in methods for k in cases}
    for r in rows("rank-runs"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_") and r["profiles"] == "240"
        time(r["seed"])
        ts = stamps(r, "seed_at", "first_cut", "packed", "second_cut", "again")
        assert all(a < b for a, b in zip(ts, ts[1:]))
    assert not builds
    plans = {}
    for r in rows("rank-scans"):
        stage, table, mode, case = (r[k] for k in ("stage", "table", "hint", "case"))
        expected.remove((r["build"], stage, table, mode, case))
        check_plans(plans, (table, mode, case), r["plan12"], 1)
        split = stages.index(stage) > 2 * tables.index(table)
        assert r["scan"] == methods[mode] and r["execution"] == "Row"
        assert r["remote"] == ("8/8" if split else "0/0")
        assert values(r, "execs total result") == (8 if split else 1, 10000, cases[case])
        distribution = r["mean"], r["sd"], r["histogram"]
        if split:
            if mode == "default":
                assert distribution == ("555.56", "404.45", "0..1=2/64..256=8/256..1024=8")
            else:
                assert distribution == ("1111.11", "392.84", "0..1=1/1024..4096=8")
        elif mode == "default":
            assert distribution == ("5000", "4000", "256..1024=1/4096..16384=1")
        else:
            assert distribution == ("", "", "")
    assert not expected
    print("Verified 480 Ranked profiles across insertion, split and compaction stages")


def controlled_distributions(group, large):
    # One record covers both aggregates (SUM, COUNT), each run in both
    # orders. Large gives the number of ranges with the 1,250 + 0 pattern.
    methods = ("default", "ROW", "BATCH")
    stages = ("seed", "split", "compact")
    builds = {"lts", "r61"}
    expected = {(b, s, t, m) for b in builds for s in stages for t in large for m in methods}
    for r in rows(group + "-runs"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_")
        assert values(r, "size profiles") == (10000, 288)
        time(r["seed"])
        ts = stamps(r, "seed_at", "first_cut", "last_cut", "packed")
        assert all(a < b for a, b in zip(ts, ts[1:]))
    assert not builds
    plans = {}
    for r in rows(group + "-scans"):
        stage, table, mode = (r[k] for k in ("stage", "table", "hint"))
        expected.remove((r["build"], stage, table, mode))
        check_plans(plans, (table, mode), r["plans12"], 2)
        assert values(r, "size total execs") == (10000, 10000, 1 if stage == "seed" else 8)
        observed = r["mean"], r["sd"], r["histogram"]
        if stage == "seed":
            if mode == "default":
                assert observed == ("5000", "4000", "256..1024=1/4096..16384=1")
            else:
                assert observed == ("", "", "")
        elif mode != "default":
            assert observed == ("1111.11", "392.84", "0..1=1/1024..4096=8")
        else:
            w = large[table]
            samples = [0, 0] + [0, 1250] * w + [250, 1000] * (8 - w)
            mean = sum(samples) / len(samples)
            sd = (sum((x - mean) ** 2 for x in samples) / len(samples)) ** 0.5
            bins = [(0, 1), (64, 256), (256, 1024), (1024, 4096)]
            counts = [(l, h, sum(l <= x < h for x in samples)) for l, h in bins]
            hist = "/".join(f"{l}..{h}={n}" for l, h, n in counts if n)
            assert observed == (f"{mean:.2f}", f"{sd:.2f}", hist)
    assert not expected
    print("Verified 576 aggregate profiles with controlled", group, "variation")


def shape_controls():
    controlled_distributions("shape", {
        "PairedT": 0, "SingleT": 0, "BytesT": 8, "FixedT": 8,
        "OptionT": 8, "WideT": 8, "ShortT": 0, "EmptyT": 0,
    })


def mix_controls():
    controlled_distributions("mix", {
        "SlimT": 0, "BroadT": 8, "FirstT": 1, "LevelT": 0,
        "OddT": 4, "EvenT": 4, "StripeT": 0, "MeanT": 0,
    })


def band_model(sizes, widths, automatic):
    # This is a falsifiable model for the full scan of these fixtures.
    # A range query using the Row scan method is checked separately.
    groups = [0, 0] if automatic else [0]
    for n, w in zip(sizes, widths):
        if not automatic:
            groups.append(n)
        elif w == 64:
            groups.extend([min(n, 1000), max(n - 1000, 0)])
        else:
            groups.extend([n, 0])
    mean = sum(groups) / len(groups)
    sd = (sum((z - mean) ** 2 for z in groups) / len(groups)) ** 0.5
    edges = (0, 1, 4, 16, 64, 256, 1024, 4096, 16384, 65536)
    bins = [(a, b, sum(a <= z < b for z in groups)) for a, b in zip(edges, edges[1:])]
    assert sum(n for _, _, n in bins) == len(groups)

    def rounded(x):
        return f"{x:.2f}".rstrip("0").rstrip(".")

    return rounded(mean), rounded(sd), "/".join(f"{a}..{b}={n}" for a, b, n in bins if n)


def bands_controls():
    bounds = []
    end = 0
    for n in (999, 1000, 1001, 1023, 1024, 1025, 1250, 2048):
        for width in (64, 512):
            bounds.append((end, end + n, width))
            end += n
    assert end == 18740
    sizes = [hi - lo for lo, hi, w in bounds]
    widths = [w for lo, hi, w in bounds]
    methods = ("default", "ROW", "BATCH")
    stages = ("seed", "cuts", "packed")
    builds = {"lts", "r61"}
    expected = {(b, s, l, h, w, m) for b in builds for s in stages
                for l, h, w in [(0, end, 0)] + bounds for m in methods}
    for r in rows("bands-runs"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_") and r["profiles"] == "306"
        time(r["seed"])
        first, split, done = stamps(r, "seed_at", "cuts", "packed")
        assert first < split < done
    assert not builds
    plans = {}
    for r in rows("bands-scans"):
        lo, hi, width = values(r, "lo hi bytes")
        stage, mode = r["stage"], r["hint"]
        expected.remove((r["build"], stage, lo, hi, width, mode))
        check_plans(plans, (mode, bool(width)), r["plan12"], 1)
        assert values(r, "total result") == (hi - lo, (hi - lo) * (lo + hi - 1) // 2)
        many = stage != "seed" and not width
        assert int(r["execs"]) == (16 if many else 1)
        assert r["remote"] == ("16/16" if many else "0/0")
        automatic = mode == "default" and not width
        assert r["scan"] == ("Automatic" if automatic else "Batch" if mode == "BATCH" else "Row")
        obs = r["mean"], r["sd"], r["histogram"]
        if many:
            assert obs == band_model(sizes, widths, automatic)
        elif automatic:
            assert obs == ("9370", "8370", "256..1024=1/16384..65536=1")
        else:
            assert obs == ("", "", "")
    assert not expected
    print("Verified 612 profiles over 16 aligned bands and the full table")


def edge_controls():
    shifts = {"UniformT": 0, "LeftT": -1, "RightT": 1, "UncutT": None}
    widths = {"seed": 64, "split": 64, "compact": 64, "wide": 512,
              "repack": 512, "thin": 64, "final": 64}
    methods = ("default", "ROW", "BATCH")
    builds = {"lts", "r61"}
    expected = {(b, s, t, m) for b in builds for s in widths for t in shifts for m in methods}
    for r in rows("edge-runs"):
        builds.remove(r["build"])
        assert r["package"].startswith("analyze_") and r["profiles"] == "168"
        seed, wide, thin = stamps(r, "seed", "wide", "thin")
        assert seed < wide < thin
        ts = stamps(r, "seed_at", "cuts", "packed", "wide_at", "repack", "thin_at", "final")
        assert all(a < b for a, b in zip(ts, ts[1:]))
    assert not builds
    plans = {}
    for r in rows("edge-scans"):
        stage, table, mode = (r[k] for k in ("stage", "table", "hint"))
        expected.remove((r["build"], stage, table, mode))
        check_plans(plans, (table, mode), r["plan12"], 1)
        shift = shifts[table]
        split = stage != "seed" and shift is not None
        assert values(r, "bytes total deleted result") == (widths[stage], 8000, 0, 31996000)
        assert int(r["execs"]) == (8 if split else 1)
        assert r["remote"] == ("8/8" if split else "0/0")
        observed = r["mean"], r["sd"], r["histogram"]
        # The pattern follows the most recently compacted version during
        # the two rewrites. This is a check of this data, not a general rule.
        large = stage in ("repack", "thin")
        if split:
            sizes = [1000 + shift, 1000 - shift] * 4
            assert observed == band_model(sizes, [512 if large else 64] * 8, mode == "default")
        elif mode != "default":
            assert observed == ("", "", "")
        elif large:
            assert observed == ("4000", "4000", "0..1=1/4096..16384=1")
        else:
            assert observed == ("4000", "3000", "256..1024=1/4096..16384=1")
    assert not expected
    print("Verified 336 profiles with shifted boundaries and reversible payload rewrites")


def projection_controls():
    # The two additional queries share the live-row distribution of the
    # matching edge-scans case. Each order was compared before retaining one row.
    builds = {"lts", "r61"}
    edge_runs = {r["build"]: r for r in rows("edge-runs")}
    for r in rows("projection-runs"):
        builds.remove(r["build"])
        assert r["profiles"] == "504" and r["package"].startswith("analyze_")
        assert r["package"] != edge_runs[r["build"]]["package"]
        seed, wide, thin = stamps(r, "seed", "wide", "thin")
        assert seed < wide < thin
        ts = stamps(r, "seed_at", "cuts", "packed", "wide_at", "repack", "thin_at", "final")
        assert all(a < b for a, b in zip(ts, ts[1:]))
    assert not builds

    def key(r):
        return r["build"], r["stage"], r["table"], r["hint"]

    controls = {key(r): r for r in rows("edge-scans")}
    plans = {}
    for r in rows("projection-scans"):
        ref = controls.pop(key(r))
        check_plans(plans, (r["table"], r["hint"]), r["plans12"], 3)
        assert r["plans12"].split("/")[0] == ref["plan12"]
        assert len(set(r["plans12"].split("/"))) == 3
        fields = "execs remote total mean sd histogram".split()
        assert r["scan12"].split("/") == [digest([ref[k] for k in fields])[:12]] * 3
        assert r["total"] == ref["total"]
        assert int(r["length"]) == int(ref["bytes"]) * int(ref["total"])
        assert r["hits"] == ("1/0" if ref["bytes"] == "64" else "0/1")
        assert numbers(r["deleted"]) == (0, 0, 0)
    assert not controls
    print("Verified 1008 profiles with three projection choices in two orders")


def admin_controls():
    # Each response has exactly one immediate catalog sample. Transient keys
    # in that sample are observations specific to these individual runs.
    requests = (
        ("same-prefix", "I7-11/I7-22"), ("same-point", "I8-11/I8-11"),
        ("different-prefix", "I1-11/I2-11"), ("explicit", "E7-11/E7-22"),
        ("two-indexes", "I9-33/E9-33"), ("single-key", "F5-11"),
        ("separate-11", "I3-11"), ("separate-22", "I3-22"),
        ("unknown-id", "I3-99"), ("unknown-explicit", "E7-99"),
        ("unknown-prefix", "I4-11"), ("reactivate", "I3-22"), ("reversed", "I3-11"),
    )
    data = rows("admin-keys")
    assert len(data) == 2 * len(requests)
    for build in ("lts", "r61"):
        records = [r for r in data if r["build"] == build]
        assert [(r["step"], r["request"]) for r in records] == list(requests)
        expected = {}
        for i, r in enumerate(records):
            past = r["step"].startswith("unknown-")
            assert int(r["ttl_seconds"]) == (-60 if past else 7200)
            if i in (0, 1, 5):
                assert r["outcome"] == "INVALID_ARGUMENT"
                reason = "Wrong number of key parts" if i == 5 else "Duplicate split point"
                assert r["message"].startswith(reason)
            else:
                assert r["outcome"] == "OK" and not r["message"]
                # In these catalog reads the implicit suffix does not
                # distinguish registrations. Explicit suffixes do.
                for point in r["request"].split("/"):
                    key = point.split("-")[0] if point.startswith("I") else point
                    if past:
                        expected.pop(key, None)
                    else:
                        expected[key] = point
            visible = set(expected.values())
            if past and build == "r61":
                visible.add(r["request"])
            assert r["visible"] == "/".join(sorted(visible))
    print("Verified 26 empty-table split requests")


def settled_expiry():
    seen = rows("admin-expiry")
    assert len(seen) == 24
    for build in ("lts", "r61"):
        data = [r for r in seen if r["build"] == build]
        assert len(data) == 12
        active = set()
        for k in (3, 5, 7):
            same = [f"I{k}-22", f"E{k}-22"]
            seed = same + [f"I{k+1}-22", f"E{k+1}-22"]
            unknown = [f"I{k}-99", f"E{k}-99"]
            for step, request in (("seed", seed), ("unknown", unknown),
                                  ("restore", same[:1]), ("known", same)):
                r = data.pop(0)
                assert r["step"] == step + str(k) and r["request"] == "/".join(request)
                first, last = stamps(r, "first_at", "last_at")
                assert last - first >= timedelta(milliseconds=740)
                past = step in ("unknown", "known")
                assert int(r["ttl_seconds"]) == (-60 if past else 7200)
                if step == "unknown":
                    active.remove(same[0])
                elif step == "known":
                    active.difference_update(same)
                else:
                    active.update(request)
                assert r["confirmed"] == "/".join(sorted(active))
                transient = step == "unknown" and k == 5
                initial = active | (set(unknown) if transient else set())
                assert r["start"] == "/".join(sorted(initial))
                assert int(r["polls"]) == (5 if transient else 4)
    print("Verified 24 requests and four consecutive matching catalog reads per step")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled")
    archive = load_measurements()
    trial_totals()
    split_widths()
    index_cuts()
    index_order()
    split_timing()
    scan_samples()
    expiry_controls()
    rank_controls()
    shape_controls()
    mix_controls()
    bands_controls()
    edge_controls()
    projection_controls()
    admin_controls()
    settled_expiry()
