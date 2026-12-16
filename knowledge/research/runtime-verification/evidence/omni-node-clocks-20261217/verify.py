"""Check the retained clock measurements without contacting a database."""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
BUILDS = ("lts", "r61")
if not __debug__:
    raise SystemExit("Enable assertions to verify the measurements.")


def read(name, base=HERE):
    with (base / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def keyed(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[k] for k in columns)
        assert key not in result, key
        result[key] = row
    return result


def seq(row, field):
    return [int(x) for x in row[field].split()]


def counters(rows, fields):
    return tuple(sum(int(r[k]) for r in rows) for k in fields.split())


def endpoints(summary):
    def micros(which):
        s, frac = summary["execution_" + which + "_timestamp"].split(".")
        assert len(frac) == 6
        return int(s) * 1_000_000 + int(frac)

    start, end = micros("start"), micros("end")
    assert start <= end
    return start, end


def latency(row):
    assert row["latency"]["unit"] == "msecs"
    return Decimal(row["latency"]["total"]) * 1000


def result(rows):
    data = json.dumps(rows, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()[:12]


def previous():
    keys = ("experiment", "build")
    old = keyed(read("runs", HERE.parent / "omni-optimizer-counterprobes-20261217"), *keys)
    rows = keyed(read("previous"), *keys)
    assert len(rows) == 32 and rows.keys() == old.keys()
    gaps = defaultdict(list)
    for r in read("previous-gaps"):
        values = gaps[r["experiment"], r["build"]]
        assert 0 < int(r["links"]) <= 2328
        values.extend([int(r["delta_us"])] * int(r["links"]))
    assert gaps.keys() <= rows.keys()
    for k, row in rows.items():
        assert row["profiles"] == old[k]["profiles"]
        assert int(row["stats"]) == int(row["no_summary"]) + int(row["timed"])
        assert int(row["late"]) == len(gaps[k])
        if gaps[k]:
            assert min(gaps[k]) == int(row["min_us"]) and max(gaps[k]) == int(row["max_us"])
        assert sum(v > 10 for v in gaps[k]) == int(row["late_gt10"])
    a = list(rows.values())
    assert counters(a, "profiles stats timed asof links affected late late_Limit late_SR") == (
        25856, 197846, 185670, 45930, 132494, 1982, 2328, 1982, 346)
    assert not any(counters(a, "missing nonpositive early other_parent not_zero not_full"))
    assert counters(a, "scan_one_lat_lt scan_one_near scan_one_lat_gt") == (7871, 10530, 1)
    assert counters(a, "scan_many_lat_lt scan_many_near scan_many_lat_gt") == (7011, 588, 6893)
    late = sorted(d for g in gaps.values() for d in g)
    assert (late[0], median(late), late[(95 * len(late) - 1) // 100], late[-1]) == (3, 8, 24, 255)
    saved = json.loads((HERE / "previous-excerpts.json").read_bytes())
    renders = list(saved["render_check"].values())
    assert counters(renders, "captures summaries compared") == (1620, 9738, 9738)
    for x in saved["excerpts"].values():
        if "summary" in x:
            a, z = endpoints(x["summary"])
            assert z - a == x["interval_us"]
            if x["summary"]["execution_start_timestamp"] == "1797438491.447105":
                assert latency(x) - (z - a) == 14
        else:
            assert endpoints(x["child"][2])[1] - endpoints(x["parent"][2])[1] == 109


def archived_trees():
    base = HERE.parent / "optimizer-version-history-20261213" / "trees"
    seen, missing, late = Counter(), [], []
    for version in range(2, 10):
        doc = json.loads((base / f"v{version}.json").read_bytes())
        for x in doc["captures"]:
            tag = x["runtime"]
            seen[tag] += 1
            nodes = doc["plans"][x["plan"]]["planNodes"]
            times = {}
            for key, st in x["profile_stats"].items():
                s = st.get("execution_summary")
                if not s:
                    continue
                if "execution_start_timestamp" not in s:
                    assert "execution_end_timestamp" not in s and s["num_executions"] == "1"
                    missing.append((version, x["optimizer_version"], nodes[int(key)]["displayName"]))
                else:
                    times[int(key)] = endpoints(s)
            for i in times:
                for link in nodes[i].get("childLinks", []):
                    j = link["childIndex"]
                    if j in times and times[j][1] > times[i][1]:
                        late.append((tag, version, x["optimizer_version"], i, j, times[j][1] - times[i][1]))
    assert seen == {"managed": 14, "Omni 2026.r6.1": 6}
    assert missing == [(6, 5, "Apply Mutations"), (6, 6, "Apply Mutations")]
    assert [x for x in late if x[0] == "managed"] == [("managed", 9, 8, 1, 2, 7)]


def stops(rows):
    cases = keyed(rows, "family", "build", "ranges", "shape", "parallel", "n", "k", "offset_or_lo")
    # The example holds the page and its bindings fixed except for LIMIT.
    # The pooled table below also includes empty pages, other limits and joins.
    for build in BUILDS:
        for limit in ("64", "65"):
            page = cases["stop", build, "1", "page", "default", "64", limit, "0"]
            assert page["rows"] == "64" and set(seq(page, "remote_calls")) == {0}
            assert sum(d > 0 for d in seq(page, "end_delta_us")) == (8 if limit == "64" else 0)
    hit = Counter()
    limited = Counter()
    matched = defaultdict(set)
    for r in rows:
        b, size, family = r["build"], int(r["ranges"]), r["family"]
        shape, k, n = r["shape"], r["k"], r["n"]
        calls, gaps = seq(r, "remote_calls"), seq(r, "end_delta_us")
        assert len(calls) == len(gaps) == 8
        filled = k == r["rows"]
        if family == "stop":
            key = (b, size, "unlimited" if k == "-" else "filled" if filled else "short")
            limited[key] += 8
            if shape == "page" and n == "64" and k in ("64", "65"):
                assert r["result"] == result([[str(i)] for i in range(64)])
                matched["page"].add((r["plan"], r["result"], r["schema"]))
            for c, d in zip(calls, gaps):
                assert (d > 0) == (filled and c == 0)
                hit[b, size] += d > 0
        elif family == "transport":
            assert set(calls) == {0}
            lo = int(r["offset_or_lo"])
            assert r["result"] == result([[str(i)] for i in range(lo, lo + 64)])
            matched["transport", lo].add((r["plan"], r["result"], r["schema"]))
            assert all((d > 0) == (filled and c == 0) for c, d in zip(calls, gaps))
        else:
            assert family == "control"
            if size == 1:
                assert all((d > 0) == (shape in ("min", "yes")) for d in gaps)
            if shape in ("yes", "no"):
                matched["exists", b, r["parallel"]].add(r["plan"])
    for b in BUILDS:
        for size in (1, 8):
            assert [limited[b, size, k] for k in ("filled", "short", "unlimited")] == [232, 160, 48]
        assert hit[b, 1] == 232
    assert (hit["lts", 8], hit["r61", 8]) == (17, 18)
    assert len(matched) == 15 and all(len(v) == 1 for v in matched.values())


def work(rows):
    pairs = keyed(rows, "build", "ranges", "method", "parallel", "factor")
    crossed = extra = single = 0
    for (b, size, mode, hint, factor), r in pairs.items():
        n = int(size)
        multi = n > 1 and hint == "true"
        assert int(r["executions"]) == (n + 1 if multi else 1)
        assert r["result"] == result([["262144"]])
        for x, y in zip(seq(r, "du_us"), seq(r, "du_latency_us")):
            assert (y - x > 100) == multi
            extra += multi
            single += not multi and n > 1
        if factor != "1":
            continue
        alt = pairs[b, size, mode, hint, "32"]
        assert r["plan"] == alt["plan"] and r["schema"] == alt["schema"]
        spans = seq(r, "scan_us"), seq(alt, "scan_us")
        totals = seq(r, "scan_latency_us"), seq(alt, "scan_latency_us")
        for a, b_, x, y in zip(*spans, *totals):
            assert b_ > a
            switch = x - a > 100 and b_ - y > 100
            crossed += switch
            if (size, mode, hint) == ("8", "auto", "default"):
                assert switch
    assert (crossed, extra, single) == (171, 576, 1152)


def post(rows):
    indexed = keyed(rows, "build", "ranges", "shape", "positive", "k", "factor")
    delay = keyed(read("delay"), "build", "ranges", "case", "positive", "k", "factor")
    assert indexed.keys() == delay.keys()
    for b in BUILDS:
        for case in ("agg", "last"):
            matched = set()
            for k in ("64", "65"):
                for f in ("1", "131072"):
                    key = (b, "1", case, "1", k, f)
                    r = indexed[key]
                    matched.add((r["plan"], r["result"], r["schema"]))
                    assert r["child"] == "Limit" and r["result"] == result([["32"]])
                    assert set(seq(r, "remote_calls")) == {0}
                    gaps = seq(r, "end_delta_us")
                    if k == "65":
                        assert max(gaps) <= 0
                    elif f == "1":
                        assert min(gaps) > 0 and median(gaps) < 30
                    else:
                        assert min(gaps) > 500
                        if case == "agg":
                            assert float(delay[key]["child_latency_us"]) == 40
            assert len(matched) == 1


def skew(rows):
    keyed(rows, "build", "ranges", "shape", "parallel", "first", "factor")
    late = Counter()
    for r in rows:
        assert r["result"] == result([["0"]])
        for calls, servers, ex, scanned, gap in zip(
                seq(r, "remote_calls"), r["server_calls"].split(), seq(r, "child_exec"),
                seq(r, "reads"), seq(r, "end_delta_us")):
            a, b = map(int, servers.split("/"))
            assert calls > 0 and b == calls and a == ex
            if r["shape"] == "full":
                assert scanned == 8192 and gap <= 0
            else:
                late["trials"] += 1
                late["partial"] += a < b
                if gap > 0:
                    late[int(r["ranges"])] += 1
                    late["equal"] += a == b
    assert (late[8], late[32], late["equal"], late["trials"]) == (1, 23, 1, 1440)
    assert late["partial"] > late[32] + late[8]


def swaps(rows):
    by = keyed(rows, "build", "ranges", "k", "fi", "fo")
    assert len({(r["plan"], r["result"], r["schema"]) for r in rows}) == 1
    tail = []
    for b in BUILDS:
        for k in ("64", "65"):
            for f in ("4096", "32768", "131072", "393216"):
                before = by[b, "1", k, f, "1"]
                after = by[b, "1", k, "1", f]
                for v in (before, after):
                    assert v["result"] == result([["32"]]) and v["child"] == "Limit"
                    assert set(seq(v, "remote_calls")) == {0}
                    assert all((d > 0) == (k == "64") for d in seq(v, "end_delta_us"))
                if k == "64" and f == "393216":
                    for r in (before, after):
                        tail.extend(seq(r, "child_minus_root_us"))
                        assert set(seq(r, "next_minus_du_us")) == {0}
                    assert median(seq(after, "end_delta_us")) > 1000
                    assert median(seq(before, "end_delta_us")) < 100
                    assert max(median(seq(r, "child_latency_us")) for r in (before, after)) < 100
                    assert min(median(seq(r, "root_us")) for r in (before, after)) > 1000
    assert (len(tail), min(tail), max(tail)) == (48, 6, 41)


def wide(rows):
    keyed(rows, "build", "ranges", "rpc", "k")
    digest = result([[str(i), "x" * 512] for i in range(4096)])
    waits = Counter()
    requests = Counter()
    zeros = Counter()
    for r in rows:
        assert r["result"] == digest
        assert set(seq(r, "messages")) == ({3} if r["rpc"] == "stream" else {1})
        assert set(seq(r, "remote_calls")) == ({0} if r["ranges"] == "1" else {4})
        expected = r["ranges"] == "1" and r["k"] == "4096"
        assert all((d > 0) == expected for d in seq(r, "end_delta_us"))
        values = r["client_wait_ms"].split()
        assert len(values) == 4
        requests[r["rpc"]] += len(values)
        for value in values:
            if value == "-":
                continue
            ms = Decimal(value)
            assert ms.is_finite() and ms >= 0 and r["ranges"] == "8"
            waits[r["rpc"]] += 1
            if ms == 0:
                zeros[r["rpc"]] += 1
    assert requests == {"unary": 32, "stream": 32}
    assert waits == {"unary": 5, "stream": 6}
    assert zeros == {"stream": 1}


def coverage():
    runs = keyed(read("runs"), "run", "build")
    counts = {"matrix": 2248, "confirm": 992, "skew": 1080, "swap": 464}
    assert len(runs) == 8
    for (kind, b), r in runs.items():
        assert b in BUILDS and int(r["profiles"]) == counts[kind]
        assert datetime.fromisoformat(r["first_utc"]) < datetime.fromisoformat(r["last_utc"])
        assert r["package"].startswith("analyze_")
    coverage = read("coverage")
    hits = Counter()
    seen = Counter()
    for group, check in (("endings", stops), ("work", work), ("post", post),
                         ("skew", skew), ("swap", swaps), ("wide", wide)):
        rows = read(group)
        reps = 12 if group in ("work", "skew", "swap") else 4 if group == "wide" else 8
        check(rows)
        for r in rows:
            key = r["build"], r.get("family", group), r["ranges"]
            seen[key] += reps
            for col in r:
                if col.endswith("_us") or col in ("messages", "remote_calls", "child_exec", "reads", "server_calls"):
                    assert len(r[col].split()) == reps, (key, col)
            if "end_delta_us" in r:
                hits[key] += sum(d > 0 for d in seq(r, "end_delta_us"))
    grouped = keyed(coverage, "build", "family", "ranges")
    assert seen.keys() == grouped.keys()
    for k, row in grouped.items():
        assert seen[k] == int(row["profiles"]) and hits[k] == int(row["outer_late"])
        assert int(row["timed"]) + int(row["no_summary"]) == int(row["stats"])
    assert counters(coverage, "profiles stats timed edges late affected gt10 multi mean") == (
        9568, 65232, 64656, 51248, 1882, 1849, 494, 16353, 16353)
    assert not any(counters(coverage, "early equal one_over outside_rounding above_envelope_sum"))
    late = read("late")
    assert counters(late, "late gt10") == (1882, 494)
    assert counters([r for r in late if r["parent"] == "DU"], "late") == (1805,)
    assert all(int(r["max_us"]) == 1 for r in late if r["parent"] != "DU")


def excerpts():
    data = json.loads((HERE / "excerpts.json").read_bytes())
    for key, x in data.items():
        nodes = {n["id"]: n for n in x["nodes"]}
        windows = {i: endpoints(n["execution_summary"]) for i, n in nodes.items()}
        assert all(latency(n) >= 0 for n in nodes.values())
        if key.startswith(("swap-", "end-work-")):
            assert x["rows_scanned"] == "64"
            assert nodes[3]["links"] == [4] and nodes[4]["links"] == [5]
            assert nodes[4]["name"] == "Limit" and nodes[3]["remote_calls"] == "0"
            assert (windows[4][1] > windows[3][1]) == (x["parameters"]["k"] == 64)
            if key.startswith("swap-"):
                expr = {r["node"]: r["parameters"] for r in x["inputs"]}
                assert "@fo" in expr[0][0] and "@fi" in expr[1][0]
    for name, i, a, b, gap in (("nonzero-r61", 3, 6, 8, 33), ("all-32-r61", 1, 32, 32, 70)):
        x = data[name]
        nodes = {n["id"]: n for n in x["nodes"]}
        caller = nodes[i]
        child = nodes[int(caller["subquery_cluster_node"])]
        assert x["remote_server_calls"] == f"{a}/{b}"
        assert int(child["execution_summary"]["num_executions"]) == a
        assert int(caller["remote_calls"]) == b
        assert endpoints(child["execution_summary"])[1] - endpoints(caller["execution_summary"])[1] == gap


def dispatch(audit):
    """Reconstruct A/B and the wrong-caller counterexample from grouped node tuples."""
    observed = defaultdict(Counter)
    for row in read("dispatch"):
        a, b = map(int, row["server_calls"].split("/"))
        n = int(row["reports"])
        assert n > 0
        cols = ("callers", "own_exec", "remote_totals", "targets", "target_exec")
        parts = [[] if row[c] == "-" else row[c].split("|") for c in cols]
        callers, own, calls, targets, executions = parts
        assert all(len(xs) == len(callers) for xs in parts)
        assert all(int(x) > 0 for x in calls)
        assert (a, b) == (sum(map(int, executions)), sum(map(int, calls)))
        c = observed[row["corpus"]]
        c["q"] += n
        c["multi"] += n * (len(callers) > 1)
        c["b_pos"] += n * (b > 0)
        c["partial"] += n * (a < b)
        c["own_gap"] += n * (a != sum(map(int, own)))
    assert observed.keys() == {row["corpus"] for row in audit}
    for scope, counts in observed.items():
        rows = [r for r in audit if r["corpus"] == scope]
        for key, value in counts.items():
            assert sum(int(r[key]) for r in rows) == value


def field_audit():
    audit = read("audit")
    keyed(audit, "corpus", "run")
    dispatch(audit)
    assert counters(audit, "profiles q stats b_pos partial multi own_gap") == (
        36112, 36092, 266487, 15348, 1224, 136, 14006)
    assert not any(counters(audit, "num_gap den_gap missing ttfr_err filter_gap delete_gap fs_gap"))
    assert counters(audit, "checkpoints cp_num cp_repeat cache_mixed") == (10533, 10533, 4509, 14)
    assert counters(audit, "fs_pos plan_new runtime_new") == (89, 2386, 2400)
    assert counters(audit, "filter_check read_zero scan_gap scan_search no_scan_stat") == (
        40196, 5822, 233, 233, 233)
    fields = {r["field"]: r for r in read("fields")}
    assert Counter(k[0] for k in fields) == dict(q=33, e=21, s=5, m=5, h=4)
    assert fields["q.client_wait_time"]["new_present"] == "11"
    assert fields["q.client_wait_time"]["new_zero"] == "1"
    assert fields["e.local_parallel_execs"]["new_zero"] == "1120"
    hist = read("buckets")
    assert counters(hist, "vectors sum_not_100 positive_zero_pct not_floor") == (86455, 36635, 734, 0)
    for r in hist:
        scope = r["corpus"]
        def count(key, attr="present"):
            return int(fields[key][scope + "_" + attr])

        qr = [x for x in audit if x["corpus"] == scope]
        assert count("q.statistics_load_time") == count("q.statistics_load_time", "zero") == counters(qr, "q")[0]
        assert count("s.num_checkpoints") == count("s.checkpoint_time") == counters(qr, "checkpoints")[0]
        assert count("m.histogram") == int(r["vectors"])
        assert count("h.percentage", "zero") == int(r["positive_zero_pct"])
    examples = json.loads((HERE / "field-excerpts.json").read_bytes())
    for x in examples["new"].values():
        if "value" in x:
            a, b = map(int, x["value"].split("/"))
            assert b == sum(n[2] for n in x["nodes"])
            assert a == sum(int(n[5]) for n in x["nodes"] if n[2])
    for scope in ("previous", "new"):
        for x in examples[scope].values():
            if "buckets" in x:
                total = sum(int(v["count"]) for v in x["buckets"])
                assert all(int(v["percentage"]) == 100 * int(v["count"]) // total for v in x["buckets"])


if __name__ == "__main__":
    previous()
    archived_trees()
    coverage()
    excerpts()
    field_audit()
    print("Checked summaries for 9568 new profiles, 25856 earlier profiles and archived controls.")
