"""Recompute the main comparisons from the retained files. No RPCs."""
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILDS = ("lts", "r61")
FILES = {
    "batches": ("prime7", "refresh7", "age7"),
    "first-use": ("text7",),
    "exposure": ("arm7", "pred7"),
    "timestamps": ("one9", "band9"),
    "projections": ("touch9", "differ9"),
    "indexes": ("ind16", "cycle16"),
    "histograms": ("snap17", "triple17", "hold17", "spot17"),
}


def read(name, base=HERE):
    with (base / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def keyed(records, *keys):
    result = {}
    for row in records:
        key = tuple(row[k] for k in keys)
        assert key not in result, key
        result[key] = row
    return result


def integers(row, fields):
    return tuple(int(row[k]) for k in fields.split())


def check_runs():
    runs = keyed(read("runs"), "experiment", "build")
    hashes = keyed(read("summary-hashes"), "experiment", "build")
    pairs = keyed(read("paired"), "experiment")
    cases = {x for series in FILES.values() for x in series}
    assert set(runs) == set(hashes) == {(x, b) for x in cases for b in BUILDS}
    assert set(pairs) == {(x,) for x in cases}
    for file, experiments in FILES.items():
        data = read(file)
        assert {r["experiment"] for r in data} == set(experiments)
        for exp in experiments:
            n, matched, diff = integers(pairs[exp,], "per_build matched differing_counters")
            assert n - matched == {"prime7": 4, "age7": 12}.get(exp, 0)
            assert diff == {"prime7": 48, "age7": 48}.get(exp, 0)
            for build in BUILDS:
                run = runs[exp, build]
                assert int(run["profiles"]) == n
                assert 0 <= int(run["exact_reads"]) <= n
                rows = [r for r in data if r["experiment"] == exp and r.get("build", build) == build]
                # Both builds were reduced independently. Ordering and the build
                # label are excluded so that equal tables can share one copy.
                lines = sorted(",".join(v for k, v in r.items() if k != "build") + "\n" for r in rows)
                digest = hashes[exp, build]
                assert len(lines) == int(digest["summaries"])
                assert hashlib.sha256("".join(lines).encode()).hexdigest() == digest["sha256"], (exp, build)
                scale = {"first-use": 1, "timestamps": 4, "projections": 12}.get(file)
                assert n == (len(rows) * scale if scale else sum(int(r["profiles"]) for r in rows))
    return runs


def check_batches():
    batches = keyed(read("batches"), "experiment", "build", "phase", "package")
    order = keyed(read("batch-order"), "experiment", "build", "restarts", "phase")
    for (exp, build, phase, pkg), r in batches.items():
        assert integers(r, "unbatched_hit unbatched_miss") == (16, 13600)
        step = order[exp, build, r["restarts"], "matrix" if exp == "prime7" else phase]
        assert pkg in step["package_order"].split("/") and step["sessions"] == "2"
    for b in BUILDS:
        def hits(exp, phase, pkg):
            return int(batches[exp, b, str(phase), str(pkg)]["ids_hit"].split("/")[-1])

        first = [batches["prime7", b, str(i), "1"]["first_reads"] for i in range(1, 5)]
        assert first == ["Wide." + p + "+SouthRows.ids" for p in (
            ["ids", "pad", "pad", "ids"] if b == "lts" else ["pad", "ids", "ids", "pad"])]
        assert [hits("prime7", i, 1) for i in range(6)] == [13600] + [726] * 5
        assert [batches["prime7", b, str(i), "1"]["ids_miss_batches"].split("/")[-1]
                for i in range(6)] == ["1"] + ["5"] * 5
        assert all(hits("prime7", i, p) == 726 for i in range(2, 6) for p in (1, 2, 3))
        assert [hits("refresh7", s, 1) for s in ("birth", "untouched", "restart1")] == [13600, 13600, 726]
        for stage in ("plus1", "plus2", "rested"):
            assert (hits("refresh7", stage, 1), hits("refresh7", stage, 4)) == (726, 13600)
        assert hits("refresh7", "restart2", 4) == 726 and hits("refresh7", "restart3", 6) == 13600
        assert hits("prime7", 1, 2) == (726 if b == "lts" else 13600)
        assert hits("prime7", 1, 3) == 13600
        delayed = 3 if b == "lts" else 2
        start = datetime.fromisoformat(order["age7", b, "0", "early"]["last_utc"])
        later = datetime.fromisoformat(order["age7", b, "0", "held"]["first_utc"])
        assert (later - start).total_seconds() >= 121
        for i in (1, 2, 3):
            assert hits("age7", "held", i) == hits("age7", "ddl", i) == (726 if i == delayed else 13600)
        assert [hits("age7", s, 4) for s in ("new", "quick", "settled", "alter", "reopen")] == [
            13600, 13600, 13600, 13600, 726]

    text = keyed(read("first-use"), "build", "phase", "package", "shape")
    variants = [r for r in text.values() if r["shape"] in ("target", "spaced", "comment")]
    assert len({(r["plan12"], r["ordered16"]) for r in variants}) == 1
    for b in BUILDS:
        for phase in ("late0", "late1", "ddl0", "ddl1"):
            for p in ("1", "2", "3", "4"):
                ids = {text[b, phase, p, variant]["rows"] for variant in ("target", "spaced", "comment")}
                assert ids == ({"13600"} if p in ("1", "2") else {"726"})
        for variant in ("comment", "spaced"):
            assert text[b, "late0", "1", variant]["plan_cached"] == "absent"
        assert text[b, "late0", "1", "target"]["plan_cached"] == "true"

    exposure = keyed(read("exposure"), "experiment", "build", "exposure")
    assert {(r["target_plan12"], r["ordered16"]) for r in exposure.values()} == {
        (r["plan12"], r["ordered16"]) for r in variants
    }
    names = {
        "arm7": "target count filter sum child single wide idle",
        "pred7": "filter other miss literal range modulo prefix lookup compute idle",
    }
    high = {
        "arm7": {"target", "filter", "single", "wide"},
        "pred7": {"filter", "other", "miss", "literal", "range"},
    }
    assert len(exposure) == len(BUILDS) * sum(len(s.split()) for s in names.values())
    for exp, labels in names.items():
        seq = labels.split()
        for b in BUILDS:
            for n, label in enumerate(seq if b == "lts" else reversed(seq), 1):
                r = exposure[exp, b, label]
                assert int(r["package"]) == n
                assert integers(r, "rows batches") == (13600 if label in high[exp] else 726, 1)
                created = datetime.fromisoformat(r["creation_complete"])
                first = datetime.fromisoformat(r["read_utc"])
                assert (first - created).total_seconds() >= 121
                if label == "idle":
                    assert not r["early_utc"] and r["profiles"] == "2"
                else:
                    early = datetime.fromisoformat(r["early_utc"])
                    assert created <= early < first and r["profiles"] == "3"
                if exp == "pred7" and label != "idle":
                    assert int(r["pred7_result"]) == {"miss": 0, "lookup": 1}.get(label, 32)
                else:
                    assert not r["pred7_result"]


def check_timestamps():
    data = keyed(read("timestamps"), "experiment", "table", "stage", "bound")
    for row in data.values():
        hits, live, disabled = integers(row, "hits live disabled_live")
        assert 0 <= hits <= live <= disabled
    for name in ("LagEdge", "LagMiddle", "LagStripe", "NewEdge", "NewStripe"):
        for stage, live in (("fill", 1024), ("mixed", 8192)):
            r = data["one9", name, stage, "last"]
            assert integers(r, "hits live disabled_live") == (1024 if name.startswith("New") else 0, live, 8192)
    for name in {t for tag, t, _, _ in data if tag == "one9"}:
        for stage in ("written", "packed", "repacked"):
            for label in ("below", "edge", "incl"):
                r = data["one9", name, stage, label]
                assert r["op"] == (">=" if label == "incl" else ">")
                live, dead = (0, 2) if stage == "written" else (8192, 0)
                if label == "edge":
                    live, dead = 0, 0
                assert integers(r, "hits live deleted_with_payload") == (0, live, dead)
    for i, keys in enumerate((1, 17, 257, 1024), 1):
        for name in ("AppendBack", "AppendReal", "Paint", "Restamp", "PendingTs", "ReplaceT", "BothCols"):
            r = data["band9", name, f"add{i}", "base"]
            assert int(r["hits"]) == (keys if name in ("AppendReal", "PendingTs") else 0)
            assert integers(r, "live deleted_with_payload") == ((0, keys) if name == "Paint" else (keys, 0))
    assert integers(data["band9", "AppendReal", "add4", "3"], "hits live") == (767, 1024)
    cols = keyed(read("projections"), "experiment", "stage", "table", "view", "bound")
    fields = "live count_deleted id_deleted x_deleted y_deleted xy_deleted z_deleted"
    for name, live, dead in (("KeepStamp", 0, 150), ("WriteStamp", 150, 0)):
        for bound in ("base", "x1", "y1"):
            assert integers(cols["touch9", "x2", name, "current", bound], fields) == (live, 0, 0, dead, dead, dead, 0)
        for stage, reads in (("x2", 0), ("packed", 4096), ("repacked", 4096)):
            assert integers(cols["touch9", stage, name, "prior", "initial"], fields) == (reads,) + (0,) * 6

    for table, start in (("Identical", 0), ("Overlap", 50), ("Disjoint", 100), ("FarT", 3900)):
        n = len(set(range(100)) | set(range(start, start + 100)))
        r = cols["differ9", "y1", table, "current", "base"]
        assert integers(r, fields) == (0, 0, 0, n, n, n, 0)
    for table, live in (("MixedT", 100), ("ReverseT", 100), ("BothT", 200)):
        r = cols["differ9", "y1", table, "current", "base"]
        assert integers(r, fields) == (live,) + (200 - live,) * 6
        old = cols["differ9", "packed", table, "prior", "initial"]
        assert integers(old, fields) == (4096 - live,) + (live,) * 6


# Each letter denotes one complete assignment of A and B. After a compaction,
# restart the candidate set at the visible assignment immediately before it.
MOVES = {
    "forward1": "OF", "forward2": "OF", "forward3": "OF", "reverse": "OF",
    "direct": "F", "seedpack": "OF", "simple": "OF", "via": "ODF",
    "same": "ODODF", "finaltwice": "OFOF", "prior": "DF", "cycle": "DODF",
}


def predictions():
    entries = {
        "O": [(i % 4, i % 4) for i in range(20000)],
        "D": [((i + 1) % 4, (i + 1) % 4) for i in range(20000)],
        "F": [(i % 1000, (7 * i + 3) % 1000) for i in range(20000)],
    }
    counts = {}
    for case, path in MOVES.items():
        # The primary key is the final index key. Count distinct obsolete
        # entries separately for each primary key, including repeated moves.
        a = b = full = 0
        for i, (final_a, final_b) in enumerate(entries["F"]):
            da = {entries[s][i][0] for s in path} - {final_a}
            db = {entries[s][i][1] for s in path} - {final_b}
            a += 0 in da
            b += 2 in db
            full += len(da)
        counts[case] = (a, b, full, a + b)
    return counts


def check_indexes():
    expected = predictions()
    idx = keyed(read("indexes"), "experiment", "load", "stage")
    assert len({(tag, name) for tag, name, _ in idx}) == 13
    for (tag, name, stage), r in idx.items():
        assert integers(r, "a_live b_live full_live page_live") == (20, 20, 20000, 40)
        assert int(r["old_hits"]) == (20 if name == "direct" else 5000)
        dead = expected[name] if stage in ("first", "delayed", "pre") else (0,) * 4
        assert integers(r, "a_deleted b_deleted full_deleted page_deleted") == dead, (tag, name, stage)
    for r in read("load-windows"):
        first, pre, post = (datetime.fromisoformat(r[k]) for k in ("first_profile", "pre_profile", "post_profile"))
        # Only compare times from the same clock. The commit timestamp
        # on the server can be later than the client's first PROFILE log.
        logged = datetime.fromisoformat(r["commit_logged"])
        assert logged <= first <= pre < post
        original, last = (datetime.fromisoformat(r[k].replace("Z", "+00:00"))
                          for k in ("original_snapshot", "last_commit"))
        assert original <= last
        if r["experiment"] == "ind16":
            assert (pre - logged).total_seconds() >= 6
        else:
            assert int(r["version_checks"]) >= 4
    baseline = HERE.parent / "major-compaction-20261216"
    old = {r["predicate"]: r for r in read("history", baseline)
           if (r["run"], r["db"], r["stage"], r["table"]) == ("managed", "A", "start", "HistoryT")}
    pages = {r["bound"]: r for r in read("page", baseline)
             if (r["run"], r["db"], r["stage"]) == ("managed", "A", "start")}
    digests = keyed(read("index-digests"), "experiment", "build", "predicate", "bound")
    assert len(digests) == 32
    for (tag, _, predicate, bind), r in digests.items():
        row = idx[tag, "simple" if tag == "cycle16" else "forward1", "first"]
        source = pages[str(bool(int(bind)))] if predicate == "page" else old[predicate]
        assert r["result16"] == source["result16"]
        assert r["plan12"] in (source.get("plans12") or source["plan12"]).split("/")
        assert row[predicate + "_live"] == source["rows_scanned"]
        assert row[predicate + "_deleted"] == source["deleted_rows_scanned"]


def check_histograms():
    hist = keyed(read("histograms"), "experiment", "table", "stage", "view")
    narrow = "0=6/1=4/256=8"
    wide = "0=10/256=8"
    for key, r in hist.items():
        name = key[1]
        if name == "UncutT":
            assert (r["executions"], r["forced"]) == ("1", "absent")
            continue
        assert (r["executions"], r["mean"], r["forced"]) == ("8", "444.44", "0=1/256=8")
        counts = dict(pair.split("=") for pair in r["automatic"].split("/"))
        n = int(counts.get("1", 0))
        assert 0 <= n <= 4
        assert counts == {"0": str(10 - n), "256": "8", **({"1": str(n)} if n else {})}
        # One possible distribution, checked against the population SD. We
        # cannot invert the histogram to identify individual storage calls.
        squares = 4 * 999**2 + (4 - n) * 1001**2 + n * (1000**2 + 1)
        assert float(r["sd"]) == round((squares / 18 - (8000 / 18)**2)**0.5, 2)
        if name == "EvenT":
            assert r["automatic"] == wide

    def lookup(tag, name, stage, view):
        r = hist[tag, name, stage, view]
        return int(r["bytes"]), r["automatic"]

    assert lookup("snap17", "WidePastThin", "written", "old") == (64, narrow)
    assert lookup("snap17", "WidePastThin", "packed", "old") == (64, wide)
    assert lookup("snap17", "ThinPastWide", "packed", "old") == (512, wide)
    assert lookup("snap17", "ThinPastWide", "packed", "new") == (64, narrow)
    stages = ("written1", "packed1", "written2", "packed2", "repeat")
    middle = [lookup("triple17", "TrailWNN", s, "1") for s in stages]
    assert middle == [(64, h) for h in (wide, narrow, narrow, wide, wide)]
    for name in ("NNN", "NNW", "NWN", "NWW", "WNN", "WNW", "WWN", "WWW"):
        for view in (0, 1, 2):
            width = 64 if name[view] == "N" else 512
            dist = narrow if (name == "NNN" or view == 2 and width == 64) else wide
            assert lookup("triple17", "Trail" + name, "repeat", str(view)) == (width, dist)

    for name in ("RewriteV", "FreshV", "RewriteC", "NoWrite"):
        assert lookup("hold17", name, "written2", "1") == (64, narrow)
        dist = narrow if name == "NoWrite" else wide
        for stage in ("packed2", "repeat"):
            assert lookup("hold17", name, stage, "1") == (64, dist)
            assert lookup("hold17", name, stage, "now") == (64, narrow)

    for name, touched in {"NoChangeT": 0, "ShortT": 0, "FirstT": 1, "MidT": 1,
                          "LastT": 1, "PairT": 2, "ThreeT": 3, "FourT": 4, "RangeT": 1}.items():
        assert lookup("spot17", name, "written2", "1") == (64, narrow)
        for stage in ("packed2", "repeat"):
            assert lookup("spot17", name, stage, "now") == (64, narrow)
            width, pattern = lookup("spot17", name, stage, "1")
            bins = dict(pair.split("=") for pair in pattern.split("/"))
            assert width == 64 and int(bins.get("1", 0)) == 4 - touched


def timestamp_ns(stamp):
    # datetime alone truncates the nanosecond immediately below the bound.
    assert stamp.endswith("Z")
    seconds, _, fraction = stamp[:-1].partition(".")
    assert len(fraction) <= 9
    whole = datetime.fromisoformat(seconds + "+00:00")
    return int(whole.timestamp()) * 10**9 + int(fraction.ljust(9, "0"))


def check_excerpts(runs):
    samples = keyed(read("histograms"), "experiment", "table", "stage", "view")
    examples = json.loads((HERE / "profile-excerpts.json").read_text())
    assert set(examples) == {tag + "-" + b for tag, b in runs}
    fingerprints = {}
    anchors = {(r["experiment"], r["build"], r["reference"]): r["timestamp"] for r in read("anchors")}
    exposure = keyed(read("exposure"), "experiment", "build", "exposure")
    for (tag, build), run in runs.items():
        rows = examples[tag + "-" + build]
        assert rows
        if tag == "prime7":
            assert [r["gen"] for r in rows] == [0, 1]
        elif tag == "snap17":
            assert {r["meta"][3] for r in rows if r["meta"][0] == "packed"} == {"auto", "ROW", "BATCH"}
        elif tag == "one9":
            assert {r["meta"][2] for r in rows if r["meta"][0] == "packed"} == {"below", "edge", "incl"}
        for r in rows:
            stats = r["query_stats"]
            assert stats["optimizer_version"] == "9"
            assert stats["optimizer_statistics_package"] in run["packages"].split("/")
            assert fingerprints.setdefault(r["sql"], r["plan_sha256"]) == r["plan_sha256"]
            scans = [o for o in r["operators"] if o["displayName"] == "Scan"]
            assert sum(int(n["stats"]["scanned_rows"]["total"]) for n in scans) == int(stats["rows_scanned"])
            assert sum(int(n["stats"]["deleted_rows"]["total"]) for n in scans) == int(stats["deleted_rows_scanned"])
            if tag == "prime7":
                apply, = (op for op in r["operators"] if op["displayName"] == "Distributed Cross Apply")
                assert apply["stats"]["Number of Batches"]["total"] == "1"
                assert r["bind"] == {"k": 16, "val": 0} and r["rows"] == 16
                child, = (n for n in scans if n["metadata"]["scan_target"] == "SouthRows")
                assert int(child["stats"]["scanned_rows"]["total"]) == (13600 if r["gen"] == 0 else 726)
            elif tag in ("one9", "band9", "touch9", "differ9"):
                assert scans[0]["stats"]["num_executions"] == "1"
                assert "CommitTs" in scans[0]["timestamp_condition"]
                if tag == "one9" and r["meta"][0] == "packed":
                    label = r["meta"][2]
                    kind, bound = r["bind"]["x"]
                    assert kind == "TIMESTAMP"
                    delta = timestamp_ns(bound) - timestamp_ns(anchors[tag, build, "changed"])
                    assert delta == (-1 if label == "below" else 0)
                    op = ">=" if label == "incl" else ">"
                    assert f"CommitTs {op} @x" in r["sql"] and r["scalar_row"] == ["0"]
                    assert int(stats["rows_scanned"]) == (0 if label == "edge" else 8192)
                else:
                    ref = {"one9": "w7", "band9": "wave3"}.get(tag, "base")
                    assert r["bind"]["x"] == ["TIMESTAMP", anchors[tag, build, ref]]
            elif tag in ("arm7", "pred7"):
                row = exposure[tag, build, r["meta"][1]]
                child, = (n for n in scans if n["metadata"]["scan_target"] == "SouthRows")
                assert r["plan_sha256"][:12] == row["target_plan12"]
                assert child["stats"]["scanned_rows"]["total"] == row["rows"]
                assert r["bind"] == {"k": 16, "val": 0} and r["rows"] == 16
            elif tag in ("snap17", "triple17", "hold17", "spot17"):
                assert r["scalar_row"][0] == "31996000"
                assert scans[0]["stats"]["num_executions"] == "8"
                stage, view, table = r["meta"][:3]
                assert r["returned_ts"] == anchors[tag, build, view]
                row = samples[tag, table, stage, view]
                h = scans[0]["stats"]["scanned_rows"]["histogram"]
                mode = r["meta"][3]
                if mode != "auto":
                    assert mode in ("ROW", "BATCH") and f"SCAN_METHOD={mode}" in r["sql"]
                column = "automatic" if mode == "auto" else "forced"
                assert sum(int(bucket["count"]) for bucket in h) == (18 if mode == "auto" else 9)
                assert "/".join(x["lower_bound"] + "=" + x["count"] for x in h) == row[column]
                assert r["scalar_row"][2:] == [row["bytes"]] * 2


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enable assertions.")
    run_index = check_runs()
    check_batches()
    check_timestamps()
    check_indexes()
    check_histograms()
    check_excerpts(run_index)
    total = sum(int(row["profiles"]) for row in run_index.values())
    print(f"Checked the retained summaries and selected operators from {total:,} profiles.")
