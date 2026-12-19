"""Recompute the compact tables from the three recorded, synthetic runs."""
import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import gzip
import hashlib
import io
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
if not __debug__:
    raise SystemExit("Use plain python3 without -O")

SMALL = ["point", "by_k", "sort", "hash", "apply", "base"]
JOINS = [f"{method}_{width}" for width in [11, 12, 24] for method in ["multi", "one"]]
COLUMNS = ["run", "cell", "cpu", "GiB", "lanes", "loaded", "query", "n", "rows",
           "plans", "first_ms", "drain_ms", "drain_p95_ms", "server_ms", "cpu_ms",
           "queue_ms", "memory_peak_usage_bytes", "total_memory_peak_usage_byte",
           "plan_cache_true", "runtime_cache_true"]
WINDOW = ["run", "cell", "cpu", "GiB", "lanes", "loaded", "start_MiB", "end_MiB",
          "throttled_us", "cpu_some_us", "memory_some_us", "oom_kill", "max_events", "high_events"]


def read(name):
    expected = {
        "small": "f473d88610e550630b5555e51f5eee418d98ac3accdee20025757fa762e62823",
        "joins": "9199663ea02bd83f8b64511a844182c0a72dd0eb4f6083af4a3826f832cf0bad",
        "point": "55901324d41eac0046d68838cd76d43d949b85ff5048f8a862eb9822dd86e080",
    }
    raw = gzip.decompress((ROOT / (name + ".jsonl.gz")).read_bytes())
    assert hashlib.sha256(raw).hexdigest() == expected[name]
    data = [json.loads(line) for line in raw.splitlines()]
    assert data[0][0] == "v1" and data[-1] == ["closed"]
    assert len(data[0][3]) == 19
    return data


def duration(value):
    number, unit = value.split()
    return Decimal(number) * {"secs": 1000, "msecs": 1, "usecs": Decimal(".001")}[unit]


def ms(us):
    return Decimal(us) / 1000


def field(snapshot, index, key):
    if index in (7, 8):
        return int(snapshot[index].splitlines()[0].split("total=")[1])
    return int(dict(line.split() for line in snapshot[index].splitlines())[key])


def window(start, end, cpu, mem):
    for row in (start, end):
        assert row[:3] == [f"{100000 * cpu} 100000", str(mem << 30), "0"]
        assert int(row[5]) == 0
    delta = [field(end, i, key) - field(start, i, key) for i, key in [
        (3, "throttled_usec"), (7, "some"), (8, "some"), (6, "oom_kill"), (6, "max"), (6, "high")]]
    assert min(delta) >= 0
    assert delta[-3:] == [0, 0, 0]
    return [round(int(t[4]) / 2**20, 2) for t in (start, end)] + delta


def validate(row, k, kind, fields):
    start, first, drained, n, digest, values, raw = row
    assert start > 0 and 0 <= first <= drained and len(digest) == 64
    stats = dict(zip(fields, values, strict=True))
    assert stats["optimizer_version"] == "9"
    nodes = []
    for i, op, target, *rest in raw:
        assert len(rest) % 2 == 0
        nodes.append((i, op, target, dict(zip(rest[::2], rest[1::2], strict=True))))
    scans = [(t, int(d["scanned_rows"])) for _, op, t, d in nodes if op == "Scan"]
    assert sum(v for _, v in scans) == int(stats["rows_scanned"])
    if kind == "joins":
        assert n == 1
        extra = k // 2 if k % 2 == 0 else 0
        assert scans == [("Probes", 20000), ("Probes", 20000 * (extra + 1))]
        by_id = {idx: d for idx, _, _, d in nodes}
        assert by_id[9]["exec"] == by_id[11]["exec"] == str(1 + extra)
        join, = [d for _, op, _, d in nodes if op == "Hash Join"]
        assert int(join["HashJoin Extra Build Passes"]) == extra
        assert "Rows Spilled" not in join
        if k % 2 == 0:
            assert "Disk Usage (KBytes)" not in join and "Rows Spooled" not in join
        else:
            assert join["Disk Usage (KBytes)"] == ["0", "241111.1", "481111.1"][k // 2]
            assert int(join["Rows Spooled"]) == (0 if k == 1 else 59999)
    else:
        k = 0 if kind == "point" else k
        assert n == [1, 100, 50, 1, 1, 100][k]
        assert scans == [[("Items", 1)], [("ByK", 100)], [("Items", 1000)],
                         [("ByK", 1000)] * 2, [("ByK", 100), ("Items", 100)],
                         [("Items", 1000)]][k]
        if k == 4:
            assert [d["Seek Count"] for _, _, _, d in nodes if "Seek Count" in d] == ["100"]
            assert [d["Number of Batches"] for _, _, _, d in nodes if "Number of Batches" in d] == ["1"]
    return stats


def summarize(obs):
    drains = sorted(ms(r[2]) for r, _ in obs)
    n = len(obs)
    out = [n, obs[0][1]["rows_scanned"], len({r[4] for r, _ in obs}),
           median(ms(r[1]) for r, _ in obs), median(drains),
           drains[(95*n + 99)//100 - 1] if n >= 20 else ""]
    for key in ["elapsed_time", "cpu_time", "server_queue_delay"]:
        out.append(median(duration(stats[key]) for _, stats in obs))
    for key in ["memory_peak_usage_bytes", "total_memory_peak_usage_byte"]:
        out.append(median(int(stats[key]) for _, stats in obs))
    for key in ["query_plan_cached", "runtime_cached"]:
        out.append(sum(s[key] == "true" for _, s in obs))
    return out


def collect(name, table, windows):
    data = read(name)
    names, size, warmup, samples = {
        "small": (SMALL, 19, 2, 24), "joins": (JOINS, 8, 1, 4),
        "point": (["default", "on", "off", "auto", "bind"], 1, 2, 100)
    }[name]
    assert len(data[0][4]) == len(names)
    assert data[0][1] == ("linux/arm64" if name == "point" else "linux/amd64")
    fields = data[0][3]
    plans = defaultdict(Counter)
    pkg = set()
    slots = set()
    dbs = cell = measured = warm = 0
    active = None
    for t in data[1:-1]:
        if t[0] == "db":
            dbs += 1
            assert active is None and t[1] == dbs and t[2] > 0
        elif t[0] == "begin":
            assert active is None and t[1] == cell and dbs == t[2][3]
            active = t
            cpu, mem, lanes, loaded = t[2]
            rows = defaultdict(list)
        elif t[0] == "q":
            _, c, k, rep, lane, row = t
            assert active is not None and c == cell and 0 <= k < len(names)
            assert -warmup <= rep < samples // lanes and 0 <= lane < lanes
            assert (c, k, rep, lane) not in slots
            slots.add((c, k, rep, lane))
            stats = validate(row, k, name, fields)
            pkg.add(stats["optimizer_statistics_package"])
            if rep < 0:
                warm += 1
                continue
            measured += 1
            plans[k][row[4]] += 1
            rows[k].append((row, stats))
        elif t[0] == "end":
            assert active and t[1] == cell
            prefix = [name, cell, cpu, mem, lanes, loaded]
            for i, label in enumerate(names):
                assert len(rows[i]) == samples
                if name != "point":
                    table.append(prefix + [label] + summarize(rows[i]))
            if name != "point":
                windows.append(prefix + window(active[3], t[2], cpu, mem))
            cell += 1
            active = None
        else:
            assert name == "point" and t[0] in ("text", "plan")
    assert len(pkg) == 1 and cell == size and active is None
    if name == "joins":
        assert next(iter(pkg)).startswith("analyze_")
    else:
        assert pkg == {""}
    assert measured == size * len(names) * samples
    assert warm == sum(t[2][2] for t in data if t[0] == "begin") * len(names) * warmup
    print(name, "measured", measured, "warmup", warm, "cells", cell)
    return plans


def check_csv(filename, rows, update):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    path = ROOT / filename
    if update:
        path.write_text(buf.getvalue())
    assert path.read_text() == buf.getvalue(), path


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("--write", action="store_true", help="regenerate the two summary CSV files")
    args = arg.parse_args()
    table, windows = [COLUMNS], [WINDOW]
    s = collect("small", table, windows)
    j = collect("joins", table, windows)
    p = collect("point", table, windows)
    for i in range(0, 6, 2):
        assert j[i] == j[i + 1] and len(j[i]) == 1
    assert len({key for ps in j.values() for key in ps}) == 3
    assert all(len(s[k]) == 1 for k in range(1, 6))
    on, = p[1]
    off, = p[2]
    bind, = p[4]
    assert len({on, off, bind}) == 3
    ref = {k: v for tag, k, v in [t for t in read("point") if t[0] == "plan"]}
    assert set(ref) == {on, off, bind}
    for key, token in [(on, "@_auto_p0_int64_"), (off, "Constant"), (bind, "@id")]:
        assert token in json.dumps(ref[key])
    print("default, ON, OFF, AUTO, bind and small point counts (parameterized, literal, explicit)")
    for control in [p[i] for i in range(5)] + [s[0]]:
        assert set(control) <= set(ref)
        print([control[key] for key in (on, off, bind)])
    assert p[0] == {on: 6, off: 94} and p[3] == {on: 7, off: 93}
    assert s[0] == {on: 30, off: 426}
    for column, count in [("cpu_some_us", 27), ("memory_some_us", 6), ("throttled_us", 7)]:
        i = WINDOW.index(column)
        assert sum(row[i] > 0 for row in windows[1:]) == count
    check_csv("cells.csv", table, args.write)
    check_csv("windows.csv", windows, args.write)


if __name__ == "__main__":
    main()
