"""Offline comparison of per-commit effects, final rows, and optional estimator output."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import cases
import controls

HERE = Path(__file__).resolve().parent
if not __debug__:
    raise SystemExit("Run without -O to keep the checks enabled.")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def row_digest(rows):
    return digest(json.dumps(rows, separators=(",", ":")).encode())


def entry(row, index):
    keys, stored, filtered = index
    if filtered and any(row[k] is None for k in keys):
        return None
    return tuple(row[k] for k in keys + stored)


def transition(indexes, row, patch):
    after = {**row, **patch}
    total = 0
    for index in indexes:
        keys, stored, _ = index
        before, end = entry(row, index), entry(after, index)
        if set(patch).intersection(keys):
            if before != end:
                total += int(before is not None)
                if end is not None:
                    total += 1 + len(stored)
        elif before is not None:
            written = set(patch).intersection(stored)
            if written:
                total += 1 + len(written)
    return total


def evaluate(indexes, rows, steps, cut):
    # Count each literal UPDATE separately against the base table. For
    # buffered index effects collapse only the suffix, by primary key.
    total = 0
    pending = {}
    for pos, (key, patch) in enumerate(steps):
        total += 2 + len(patch)
        if pos < cut:
            total += transition(indexes, rows[key], patch)
            rows[key].update(patch)
        else:
            pending.setdefault(key, {}).update(patch)
    for key, patch in pending.items():
        total += transition(indexes, rows[key], patch)
        rows[key].update(patch)
    return total


def readbacks(table, rows):
    for read in cases.reads(table):
        index = read["label"].split("-", 2)[-1]
        desc = cases.INDEXES[table].get(index)
        columns = "KVW" if table.startswith("T") else "KJVWX"
        if read["profile"] and desc:
            columns = desc[0] + desc[1]
        result = [[str(i), *(row[k] for k in columns)] for i, row in rows.items()
                  if desc is None or entry(row, desc) is not None]
        tags = ["9", index if desc else table] if read["profile"] else []
        yield read["label"], [len(result), row_digest(result), *tags]


def check_matrix(data):
    measured = {}
    seeds, reads, mix, errors = Counter(), {}, Counter(), Counter()
    focus = {}
    affected = 0
    baseline = data["baseline"]["effective"]
    assert data["baseline"]["revision"] == "f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a"
    assert set(baseline) == set(cases.INDEXES)
    for table, indexes in cases.INDEXES.items():
        rows, counts = {}, []
        for c in cases.cases(table):
            i, label = c["id"], c["label"]
            assert i == len(rows) and label not in measured
            seed = "seed-T" if table.startswith("T") else "seed-" + table
            initial = c["initial"]
            seeds[seed] += 2 + len(initial)
            for index in indexes.values():
                if entry(initial, index) is not None:
                    seeds[seed] += 1 + len(index[1])
            rows[i] = initial.copy()
            cut, steps = c["cut"], c["steps"]
            affected += cut
            group = "buffered" if not cut else "dml" if cut == len(steps) else "mixed"
            mix[group] += 1
            total = evaluate(indexes.values(), rows, [(i, s) for s in steps], cut)
            counts.append(total)
            estimated = baseline[table][i]
            assert (estimated is None) == (group == "mixed")
            if estimated != total:
                errors[group] += 1
            if table.startswith("B") and not cut and len(steps) == 1:
                focus[label] = (initial["K"], steps[0].get("V"), estimated, total)
            measured[label] = total
        assert len(counts) == len(baseline[table]) == (112 if table.startswith("T") else 116)
        for runtime, facts in data["runtimes"].items():
            assert facts["counts"][table] == counts, (runtime, table)
        reads.update(readbacks(table, rows))
    assert mix == {"buffered": 306, "dml": 306, "mixed": 412}
    assert errors == {"buffered": 64, "dml": 10, "mixed": 412}
    assert affected == 1324 and len(reads) == 18 and len(seeds) == 5
    assert set(data["runtimes"]) == {"managed", "lts", "r62"}
    for runtime, facts in data["runtimes"].items():
        assert set(facts["counts"]) == set(cases.INDEXES)
        assert facts["seeds"] == dict(seeds) and facts["affected_rows"] == {"1": affected}
        assert facts["readbacks"] == reads, runtime
    assert len(focus) == 32
    misses = sorted([k, old or "NULL", v, str(pred), *([str(n)] * 3)]
                    for k, (old, v, pred, n) in focus.items() if pred != n)
    with (HERE / "misses.tsv").open() as f:
        header, *labels = csv.reader(f, delimiter="\t")
    assert header == ["case", "initial_K", "new_V", "baseline_effective", "managed", "lts", "r62"]
    assert labels == misses and len(misses) == 10
    assert Counter(r[-1] for r in misses) == {"4": 5, "7": 2, "8": 3}
    for family, start, wanted in [("Regular", 6, [6, 10, 10]), ("Covered", 41, [8, 14, 14])]:
        assert [measured[f"{family}-{start+i}"] for i in range(3)] == wanted
    assert measured["Covered-35"] == 8
    return measured


def check_reports(path, expected, measured):
    reports = list(map(json.loads, path.read_bytes().splitlines()))
    assert len(reports) == len(expected) and {r["label"] for r in reports} == set(expected)
    for report in reports:
        label = report["label"]
        bounds, n = report["bounds"], measured[label]
        assert not report["disagreements"] and bounds["lower"] <= n
        assert bounds["upper"] is None or n <= bounds["upper"], label
        value = expected[label]
        assert report["effective"] == {"lower": value or 0, "upper": value}, label


def check_multiple():
    """Independent LTS control using three composite PKs and overlapping indexes."""
    data = json.loads((HERE / "multiple.json").read_bytes())
    indexes = [("K", "VW", False), ("KJ", "WX", True), ("J", "V", False)]
    fields = {"base": "KJVWX", "I1": "KVW", "I2": "KJWX", "I3": "JV"}
    assert len(data["starts"]) == 8 and len(data["series"]) == 96
    reads = {}
    affected, commits = 0, 0
    for group, (ops, totals) in data["series"].items():
        start, seq = group.split("/")
        assert len(totals) == len(ops) + 1
        for cut, count in enumerate(totals):
            rows = {k: v.copy() for k, v in data["starts"][start].items()}
            assert evaluate(indexes, rows, ops, cut) == count, (group, cut)
            affected += cut
            commits += 1
            for key, row in rows.items():
                for path, columns in fields.items():
                    # This export uses the string "NULL" for a null value.
                    # The fixture contains no literal with that spelling.
                    values = [[row[k] if row[k] is not None else "NULL" for k in columns]]
                    if path == "I2" and entry(row, indexes[1]) is None:
                        values = None
                    reads[f"{start}-{seq}-split{cut}-{key}-{path}"] = values
    assert commits == 592 and data["affected_rows"] == {"1": affected}
    assert len(reads) == data["readbacks"] == 7104
    assert digest(json.dumps(reads, sort_keys=True, separators=(",", ":")).encode()) == data["rows_sha256"]


def check_reads():
    """Compare no read, point read, and forced index read after the DML prefix."""
    data = json.loads((HERE / "reads.json").read_bytes())
    assert data["modes"] == ["none", "pk", "index"]
    assert len(data["commits"]) == 112 and len(data["plans"]) == 4
    for plan in data["plans"].values():
        assert plan["optimizer_version"] == "9" and len(plan["plan_fingerprint"]) == 64
    reads = {}
    affected, hidden = 0, 0
    for group, totals in data["commits"].items():
        table, start, seq = group.split("/")
        index = data["indexes"][table]
        dml, buffered = data["steps"][f"{start}/{seq}"]
        rows = {0: data["starts"][start].copy()}
        after_dml = rows[0].copy()
        for step in dml:
            after_dml.update(step)
        predicted = evaluate([index], rows, [(0, p) for p in dml + buffered], len(dml))
        assert totals == [predicted] * 3, group
        for mode in data["modes"]:
            affected += len(dml)
            visible = mode != "none"
            if mode == "index" and entry(after_dml, index) is None:
                hidden += 1
                visible = False
            reads[f"{group}/{mode}"] = [after_dml if visible else None, rows[0]]
    assert affected == 432 and data["affected_rows"] == {"1": affected} and hidden == 12
    assert digest(json.dumps(reads, sort_keys=True, separators=(",", ":")).encode()) == data["rows_sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--estimates", type=Path, help="JSONL produced by estimate.go.txt on the revised checkout")
    parser.add_argument("--baseline", type=Path, help="JSONL produced on the recorded baseline")
    args = parser.parse_args()
    data = json.loads((HERE / "observations.json").read_bytes())
    assert digest((HERE / "probe.go.txt").read_bytes()) == data["probe_source_sha256"]
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable, "-B", str(HERE / "cases.py"), folder], check=True)
        for key, name in [("schema", "schema.json"), ("requests", "requests.jsonl")]:
            assert digest((Path(folder) / name).read_bytes()) == data[key + "_sha256"]
    measured = check_matrix(data)
    check_multiple()
    check_reads()
    controls.check(evaluate)
    if args.baseline:
        previous = {c["label"]: data["baseline"]["effective"][t][c["id"]]
                    for t in cases.INDEXES for c in cases.cases(t)}
        check_reports(args.baseline, previous, measured)
    if args.estimates:
        check_reports(args.estimates, measured, measured)
    print("Checked 560 + 464 commits per runtime, 18 reads and 10 baseline misses among 32 cases. Omni-only controls also passed.")


if __name__ == "__main__":
    main()
