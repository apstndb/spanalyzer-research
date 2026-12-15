"""Check reported Spanner counters offline, without recreating any database."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import mean, pstdev


ROOT = Path(__file__).resolve().parent
if not __debug__:
    raise SystemExit("Assertions are required")


def read(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


def rows(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        yield from csv.DictReader(f)


def totals(row, *names):
    return tuple(int(row[name]) for name in names)


def previous_sorts():
    data = read("previous-fixture")
    n = 0
    seen = set()
    for r in rows("previous-sort"):
        run = data["runs"][r["run"]]
        cuts = data["layouts"][run["layouts"]][r["layout"]]
        ranks = [0, 10000]
        for cut in cuts:
            k, i = map(int, re.fullmatch(r"Ranked\((\d+),(\d+)\)", cut).groups())
            assert k == i % 1000
            ranks.append(10 * k + i // 1000)
        ranks.sort()
        sql = data["sql"][r["sql"]]
        match = re.search(r"K BETWEEN (\d+) AND (\d+)", sql)
        lo, hi = (10 * int(match[1]), 10 * (int(match[2]) + 1)) if match else (0, 10000)
        cap = sum(map(int, re.findall(r"(?:LIMIT|OFFSET) (\d+)", sql)))
        sizes = [min(b, hi) - max(a, lo) for a, b in zip(ranks, ranks[1:])
                 if a < hi and b > lo]
        assert totals(r, "local_exec", "local_rows") == (len(sizes), sum(min(cap, x) for x in sizes))
        group, = [g for g, names in run["groups"].items() if r["sql"] in names]
        assert int(r["n"]) == sum(data["version_hint_repeats"][group].values())
        key = r["run"], r["layout"], r["sql"]
        assert key not in seen
        seen.add(key)
        n += int(r["n"])
    assert n == 5076


def holdout():
    cells = Counter()
    plans = defaultdict(set)
    partial = Counter()
    for r in rows("sort"):
        cap, local, emitted, du = totals(r, "budget", "local_rows", "du_rows", "du_exec")
        cut = r["layout"]
        ranks = [0, 10000] if cut == "single" else [*range(int(cut[1:]) + 1), 5000, 10000]
        spans = list(zip(ranks, ranks[1:]))
        candidates = sum(min(cap, b - a) for a, b in spans)
        executions = int(r["local_exec"])
        if r["order"] == "full":
            assert local == candidates and executions == len(spans) and int(r["scanned"]) == 10000
            ordered = not r["hint"].startswith("off")
            assert r["upper"] == ("limit" if ordered else "sort")
            expected = cap if ordered else candidates
        else:
            assert r["order"] == r["upper"] == "minor"
            end = 10 * ((cap + 9) // 10)
            through = sum(min(cap, min(end, b) - a) for a, b in spans if a < end)
            expected = min(candidates, through + 1)
            assert len(spans) - executions in (0, 1)
        assert du in (1, executions + 1)
        assert (emitted if du == 1 else emitted - local) == expected
        remote = (0, 0) if cut == "single" else (executions, len(spans))
        assert totals(r, "calls_a", "calls_b") == remote
        for pin in ("lts", "r61"):
            count = int(r[pin])
            if count:
                cells[pin, r["order"], cap, r["hint"], cut] += count
                plans[pin, r["order"], cap, r["hint"]].add(r["nodes"])
                partial[pin] += count * (executions < len(spans))
    assert len(cells) == 900 and set(cells.values()) == {3}
    assert partial == {"lts": 45, "r61": 45}
    assert len(plans) == 100 and all(len(s) == 1 for s in plans.values())
    for pin in ("lts", "r61"):
        for cap in (10, 15, 17, 21, 28):
            assert plans[pin, "full", cap, "off"] == plans[pin, "full", cap, "offMore"]


def joins():
    plan = read("batch-plan")["planNodes"]
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    key = sha256(encoded).hexdigest()
    assert read("runs")["sha256_planNodes"][key[:12]] == key
    counts = Counter()
    seen = set()
    shapes = defaultdict(set)
    for r in rows("join"):
        v, k, val, child, parent = totals(r, "version", "k", "val", "child", "parent")
        batch = r["batch"] == "TRUE"
        fixture = r["fixture"]
        shapes[fixture, v, batch, k].add(r["nodes"])
        if fixture == "bound" and batch:
            assert r["nodes"] == key[:12]
        for package in r["packages"]:
            cell = fixture, v, batch, k, val, package
            assert cell not in seen
            seen.add(cell)
            counts[fixture] += 2
        if (k, val) == (16, 0):
            if batch:
                assert (int(r["batches"]), parent) == (1, 17)
                assert child in ((13600,) if v == 7 else (726, 13600))
                if v >= 8:
                    assert len(r["packages"]) == (5 if child == 726 else 4)
            else:
                assert child == parent == 16
        if val == 25:
            assert child == parent == 13600
            if batch:
                assert int(r["batches"]) == (5 if len(r["packages"]) == 5 else 1)
    assert counts == {"join": 540, "bound": 288}
    for example in read("batch-profile"):
        observed = {n.get("index", 0): n for n in example["nodes"]}
        for index, n in observed.items():
            assert n["displayName"] == plan[index]["displayName"]
            assert n.get("metadata") == plan[index].get("metadata")
        probes = [n["metrics"] for n in observed.values()]
        scans = sum(int(m["scanned_rows"]["total"]) for m in probes if "scanned_rows" in m)
        assert scans == int(example["rows_scanned"])
        batches, = [int(m["Number of Batches"]["total"]) for m in probes if "Number of Batches" in m]
        assert batches == (5 if example["val"] == 25 and example["package"] == 1 else 1)
    assert all(len(s) == 1 for s in shapes.values())


def chunks(first, factor):
    left = 13600
    while left:
        size = min(first, left)
        yield size
        left -= size
        first *= factor


def matches(r, factor):
    sizes = list(chunks(int(r["first_child"]), factor))
    if len(sizes) != int(r["batches"]):
        return False
    for name, stat in (("mean", mean), ("sd", pstdev)):
        if r[name] and abs(float(r[name]) - stat(sizes)) > 0.0051:
            return False
    if r["histogram"]:
        for bucket in r["histogram"].split("/"):
            lo, hi, n = map(int, re.split("[-:]", bucket))
            if sum(lo <= x < hi for x in sizes) != n:
                return False
    return True


def growth():
    cases = Counter()
    cells = set()
    for r in rows("growth"):
        for package in r["packages"]:
            cells.add((package, r["k"]))
        assert matches(r, 2)
        cases[matches(r, 1)] += len(r["packages"])
    assert len(cells) == 105 and cases == {False: 49, True: 56}


def position_tests():
    """Rebuild the chosen boundary probes from each calibration and the seed."""
    points = defaultdict(dict)
    for row in rows("position"):
        k, b, val = totals(row, "k", "first_child", "val")
        for seq in row["packages"]:
            group = points[row["pin"], k, seq]
            assert val not in group
            group[val] = (b, int(row["batches"]), int(row["child"]))
    scores = Counter()
    for (pin, k, seq), obs in points.items():
        b, initial_batches, read_rows = obs[0]
        assert initial_batches == 1 and b == read_rows
        expected = {0, 799, 800}
        cumulative = 0
        for size in chunks(b, 2):
            cumulative += size
            if cumulative < 13600:
                last = (cumulative - k) // 17
                expected.update(v for v in (last, last + 1) if 0 <= v < 800)
        assert set(obs) == expected
        for val in expected - {0}:
            target = min(17 * val + k, 13600)
            fits = []
            for factor in (1, 2):
                total = 0
                for count, size in enumerate(chunks(b, factor), 1):
                    total += size
                    if total >= target:
                        fits.append(obs[val] == (b, count, total))
                        break
            scores[pin, fits[0], fits[1]] += 1
    assert scores == {
        ("lts", True, True): 92, ("lts", False, True): 32,
        ("r61", True, True): 76, ("r61", False, True): 436,
    }
    verified = set()
    for row in rows("calibration"):
        for seq in row["packages"]:
            k = int(row["k"])
            assert int(row["before"]) == int(row["after"]) == points["r61", k, seq][0][0]
            verified.add((k, seq))
    assert len(verified) == 54


def histogram_controls():
    seen = Counter()
    for r in rows("samples"):
        seen[r["case"]] += int(r["n"])
        if r["case"] == "sum":
            assert totals(r, "exec", "scanned") == (1, 10000)
            if r["method"] == "Automatic":
                assert totals(r, "samples", "mean", "sd") == (2, 5000, 4000)
            else:
                assert r["method"] in ("Row", "Batch") and not r["histogram"] and not r["samples"]
        else:
            assert totals(r, "exec", "scanned") == (81, 81)
            assert int(r["samples"]) in ((3,) if r["batched"] == "TRUE" else (28, 55))
    assert seen == {"lookup": 72, "sum": 12}


def controls():
    counts = Counter()
    for r in rows("parallel"):
        a, b, n = totals(r, "calls_a", "calls_b", "n")
        counts[r["sql"], r["hint"]] += n
        if r["sql"] == "limit":
            assert b == (5 if r["hint"] == "default" else 32)
            assert totals(r, "scan_exec", "scanned_samples") == (a, a + 1)
        elif r["sql"] == "one":
            assert a == b == 0
        else:
            assert r["sql"] == "range" and a == b == 32
            assert int(r["du_exec"]) == (33 if r["hint"] == "TRUE" else 1)
    assert len(counts) == 9 and set(counts.values()) == {120}
    for example in read("aggregate"):
        first = example["runs"] == ["par-lts"]
        scan = example["scan"]
        hist = scan["metrics"]["scanned_rows"]["histogram"]
        assert sum(int(b["count"]) for b in hist) == (35 if first else 33)
        returned = scan["metrics"]["rows"]
        if first:
            assert sum(int(b["count"]) for b in returned["histogram"]) == scan["num_executions"] == 33
        else:
            assert "histogram" not in returned and scan["num_executions"] == 32
    for r in rows("boundaries"):
        assert totals(r, "scanned", "profiles") == (8, 50)
        on_edge = r["stage"] == "both" and (r["cuts"] == "hit" or r["array"] == "ghost-key")
        assert int(r["seek_count"]) == int(r["asked"]) + 2 * on_edge
    for r in rows("seek"):
        assert r["hint"] == r["width"] and int(r["profiles"]) == 24
        clipped = r["stage"] == "gap1" or r["hint"] == "2"
        assert int(r["scanned"]) == (8 if clipped and r["predicate"] != "opaque" else 230)
        assert bool(r["seek_count"]) == (r["hint"] == "2")


if __name__ == "__main__":
    previous_sorts()
    holdout()
    joins()
    growth()
    position_tests()
    histogram_controls()
    controls()
    print("Verified split candidates, batch observations and counter controls.")
