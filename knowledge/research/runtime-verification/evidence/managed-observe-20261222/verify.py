"""Check the managed projections against the two archived Omni suites, offline."""
from collections import Counter
import csv
from datetime import datetime, timedelta
import hashlib
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
STORAGE = ROOT.parent / "storage-probes-20261222"
LEDGER = ROOT.parent / "group-plan-20261222"
sys.path.insert(0, str(LEDGER))
from cases import METHODS, seed


def load(name, base=ROOT):
    return json.loads((base / (name + ".json")).read_bytes())


def rows(name, base=ROOT):
    with (base / (name + ".csv")).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def strip(records, *keys):
    return [{k: v for k, v in r.items() if k not in keys} for r in records]


def compare(name, data):
    assert MATCHES[name] == {"count": len(data), "sha256": digest(data)}, name
    checked.add(name)


def check_storage():
    for key in ("keys", "updates", "relations", "queries", "catalog", "seed",
                "boundary-cases", "boundary-hints", "ordered-reads"):
        compare(key, load(key, STORAGE))
    paired = {}
    for engine in ("lts", "r6"):
        data = load(engine + "-actors", STORAGE)
        compare("actors", strip(data, "release_request_ms", "release_response_ms", "contender_finish_ms"))
        paired = {r["case"]: r for r in data if "outstanding" in r}
    trials = rows("contention")
    assert {r["case"] for r in trials} == paired.keys() and len(trials) == len(paired) == 42
    for t in trials:
        original = paired[t["case"]]
        pending = bool(int(t["outstanding"]))
        start, end, done = (float(t[k]) for k in ("release_request_ms", "release_response_ms", "contender_finish_ms"))
        assert 550 <= start <= end and 0 < done
        assert pending == original["outstanding"] == (done >= start)
        assert t["pending_stage"] == (original["pending_stage"] or "") == ("commit" if pending else "")
        assert t["code"] == original["contender"]["code"] == ("ABORTED" if pending else "OK")
    assert Counter(t["code"] for t in trials) == {"OK": 33, "ABORTED": 9}
    samples = load("lts-measurements", STORAGE)
    assert len(samples) == 265
    compare("measurements", strip(samples, "package"))
    assert RUN["disjunction"]["without_force_index"] == {str(v): "INVALID_ARGUMENT" for v in range(4, 10)}
    first, second = RUN["storage"]["compactions"]
    history = RUN["storage"]["history_recorded"]
    assert first["done"] and second["done"]
    assert first["finished"] < history["before"][0] <= history["before"][1] < history["writes"][0]
    assert history["writes"][0] < history["partial"][0] <= history["partial"][1] < history["writes"][1]
    assert history["writes"][1] < history["after"][0] <= history["after"][1] < second["submitted"]
    assert second["finished"] < history["compacted"][0] <= history["compacted"][1]
    return {r["case"]: r for r in samples}


def check_switch(baseline):
    # The extra v6 to v8 cells have no original version-matched Omni pair.
    # Use the measured access alternatives at v9 as structural references only.
    delta = {r["case"]: r for r in load("r6-delta", STORAGE)}
    assert len(delta) == 8
    assert sum(r["scanned"] != baseline[k]["scanned"] for k, r in delta.items()) == 6
    assert all(r["result"] == baseline[k]["result"] and r["plan"] != baseline[k]["plan"]
               for k, r in delta.items())
    expected = {(f"{t}AuditLogs-free-{direction}-{v}", str(step))
                for t, direction, v in product(("Asc", "Desc"), ("ASC", "DESC"), range(4, 10))
                for step in range(4 if v in (4, 5, 9) else 2)}
    switches = rows("package-switch")
    assert len(switches) == len(expected) == 72
    assert {(r["case"], r["step"]) for r in switches} == expected
    for r in switches:
        prefix, version = r["case"].rsplit("-", 1)
        assert version == r["effective"] == r["requested"]
        label = "ABAB"[int(r["step"])]
        assert r["package"] == label
        source = delta if label == "B" and version != "4" else baseline
        ref = source[prefix + "-" + (version if version in ("4", "5", "9") else "9")]
        assert r["plan"] == r["profile"] == ref["plan"] == ref["profile"]
        assert r["access"] == ref["scans"][0][1] and int(r["scanned"]) == ref["scanned"]
        assert r["top"] == ref["sample"][0][0] and r["query"] == ref["query"]
    assert RUN["storage"]["pkg"] != RUN["reanalysis"]["pkg"]
    assert RUN["storage"]["last_pair"] < RUN["reanalysis"]["at"] < RUN["reanalysis"]["repeat_window"][0]
    return switches


def check_ledger():
    compare("trees", load("trees", LEDGER))
    compare("roles", load("roles", LEDGER))
    memory = rows("group-memory")
    assert digest(memory) == RUN["ledger"]["memory_sha256"]
    metrics = ["memory_peak_usage_bytes", "total_memory_peak_usage_byte"]
    for tag in ("lts", "r6"):
        for name, count in (("groups", 270), ("statements", 186), ("go-plans", 54)):
            data = [r for r in rows(name, LEDGER) if r["runtime"] == tag]
            assert len(data) == count
            if name == "groups":
                compare(name, strip(data, "runtime", "effective_package", *metrics))
                assert [r["case"] for r in data] == [r["case"] for r in memory]
                for key in metrics:
                    assert sum(a[key] != b[key] for a, b in zip(data, memory)) == 257
            else:
                compare(name, strip(data, "runtime"))
    values = {r["case"]: [int(r[k]) for k in metrics] for r in memory}
    assert values["unordered-auto-HASH_GROUP-9"] == [56, 139816]
    assert values["unordered-auto-STREAM_GROUP-9"] == [32, 589984]
    assert RUN["go"]["package"] == RUN["ledger"]["pkg"] and RUN["go"]["calls"] == 54


def check_coverage():
    controls = rows("cover")
    expected = set(product(("initial", "plain", "restored"), ("covered", "range"), ("sum", "count"), METHODS))
    assert len(controls) == len(expected) == 36
    assert {tuple(r["case"].split("-")) for r in controls} == expected
    trees = load("cover-trees")
    assert all(digest(tree) == key for key, tree in trees.items())
    assert set(trees) == {r["relational_sha256"] for r in controls}
    shapes = {}
    for r in controls:
        step, scope, op, method = r["case"].split("-")
        tally = Counter()
        for tenant, shard, seq, bucket, amount in seed():
            if scope == "range" and tenant != 7:
                continue
            key = (bucket,) if scope == "range" else (tenant, bucket)
            tally[key] += amount if op == "sum" else 1
        result = sorted([*k, v] for k, v in tally.items())
        assert digest(result) == r["sorted_result_sha256"] and len(result) == int(r["rows"])
        base = step == "plain" and op == "sum"
        n = 500 if scope == "range" else 10000
        assert r["index_rows"] == str(n) and r["base_rows"] == (str(n) if base else "")
        assert int(r["scanned"]) == n * (2 if base else 1)
        shape = r["relational_sha256"]
        scans = [(n[2], n[3]) for n in trees[shape] if n[1] == "Scan"]
        assert scans[0] == ("LedgerByBucket", "IndexScan")
        assert [entry[1] for entry in scans[1:]] == (["BatchScan", "TableScan"] if base else [])
        if base:
            assert scans[-1][0] == "Ledger"
        assert shapes.setdefault((scope, op, method, base), shape) == shape
        for k in ("scanned", "rows"):
            r[k] = int(r[k])
    for environment in ("managed", "lts", "r6"):
        run = RUN["cover"][environment]
        assert digest(controls) == run["measurements_sha256"]
        assert run["pkg"].startswith("analyze_")
        assert set(run["catalog"]) == {"initial", "plain", "restored"}
        for step, fields in run["catalog"].items():
            cols = [["TenantId", 1], ["Bucket", 2]]
            assert fields["columns"] == (cols if step == "plain" else [["Amount", None], *cols])
    return shapes


def check_cli(switches, shapes):
    o = load("observe")
    capture, plan = o["capture"], o["plan"]
    assert o["command"] == o["module"].split("@")[0] + "/spanalyzer"
    assert o["module"].endswith("-" + o["revision"][:12])
    assert RUN["ledger"]["pkg"] == RUN["cover"]["managed"]["pkg"]

    def observed_second(s):
        # Go emits up to nine fractional digits. The lower bound is an
        # exact UTC second, so rounding down preserves the comparison.
        assert s.endswith("Z")
        seconds, dot, fraction = s[:-1].partition(".")
        if dot:
            assert fraction.isascii() and fraction.isdigit() and len(fraction) <= 9
        return datetime.strptime(seconds, "%Y-%m-%dT%H:%M:%S")

    role_cases = ("fixed-full", "fixed-monitor", "group-capture-viewer")
    for name in role_cases:
        r = capture[name]
        assert r["interval"] == "MINUTE" and r["through"] == "2026-12-22T14:06:00Z"
        assert r["index"] == RUN["cover"]["managed"]["catalog"]["initial"]["columns"]
        through = datetime.strptime(r["through"], "%Y-%m-%dT%H:%M:%SZ")
        after = datetime.strptime(r["after"], "%Y-%m-%dT%H:%M:%SZ")
        assert observed_second(r["observed_at"]) >= through
        assert through - after == timedelta(minutes=6)
        assert r["index_columns"] == {"rows": 6, "status": "ok"}
        if name == "group-capture-viewer":
            assert r["exit"] == 1
            assert r["query_profiles"] == r["query_stats"] == {
                "rows": 0, "status": "denied", "code": "PermissionDenied"}
            continue
        assert r["exit"] == 0 and r["query_stats"] == {"rows": 100, "status": "limited"}
        assert r["query_profiles"] == {"rows": 0, "status": "empty"}
        markers = r["synthetic_tags"]
        assert len(markers) == 3
        assert sorted(t["sent_bytes"] for t in markers) == [143, 21724, 86524]
        for t in markers:
            assert t["stats_bytes"] == min(t["sent_bytes"], 65536)
            assert t["raw_contains_marker"] and t["incomplete"] == t["text_truncated"] == (t["sent_bytes"] > 65536)
            assert "'" not in t["masked_sql"] and t["masked_sql"].endswith("?")
            assert ("LIMIT ?" in t["masked_sql"]) == (not t["incomplete"])
    assert capture["storage-stats"]["query_profiles"] == {"rows": 2, "status": "ok"}
    assert o["offline_profile"]["from"] == "storage-stats" and o["offline_profile"]["nodes"] == 4
    for label in ("A", "B"):
        s = next(t for t in switches if t["case"] == "AscAuditLogs-free-DESC-9" and t["package"] == label)
        p = plan["audit-" + label.lower() + "-ok"]
        assert p["targets"] == [s["access"]] and p["projection"] == s["plan"]
    for step in ("initial", "plain", "restored"):
        assert capture["cover-" + step]["index"] == RUN["cover"]["managed"]["catalog"][step]["columns"]
        p = plan["cover-plan-" + step]
        assert p["relational"] == (17 if step == "plain" else 6)
        # The mask omits the internal batch variable. Preserve the physical targets.
        raw = load("cover-trees")[shapes["covered", "sum", "STREAM_GROUP", step == "plain"]]
        variables = [node for node in raw if node[3] == "BatchScan"]
        assert [n[2] for n in variables] == (["$v4"] if step == "plain" else [])
        for node in variables:
            node[2] = None
        assert p["projection"] == digest(raw)[:16]
        assert [n[2] for n in raw if n[2]] == p["targets"]
    for who in ("full", "viewer", "monitor"):
        assert plan["group-plan-" + who] == plan["cover-plan-initial"]
    checks = load("mask-checks")
    assert len(checks) == 9
    assert set(checks) == {k for k in plan if k.startswith(("audit-", "cover-plan-", "time-")) and k != "audit-a"}
    for values in checks.values():
        assert len(bytes.fromhex(values["live_observe_plan_sha256"])) == 32
        assert values["offline_mask_sha256"] == values["live_observe_plan_sha256"]
    for name in ("group-reject", "audit-a"):
        assert plan[name]["exit"] == 1 and plan[name]["bytes"] == 0
    assert all(p["exit"] == 0 for name, p in plan.items() if name not in ("group-reject", "audit-a"))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    RUN = load("runtime")
    MATCHES = load("matching-projections")
    checked = set()
    switches = check_switch(check_storage())
    check_ledger()
    check_cli(switches, check_coverage())
    assert checked == MATCHES.keys()
    assert RUN["created"] < RUN["storage"]["at"] < RUN["ledger"]["at"] < RUN["disjunction"]["at"] < RUN["ordered"]["at"]
    assert RUN["ordered"]["at"] < RUN["drop_not_found_inventory_equal_at"] < RUN["verify_not_found_inventory_equal_at"]
    print("Checked 649 storage pairs + 24 extension, 270 groups, 186 statements, 54 Go calls, 36 coverage cases and CLI outputs")
