"""Check the retained Omni controls and print the wall-time comparisons offline."""

import gzip
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

if not __debug__:
    raise RuntimeError("Run without Python optimization to enable the checks")

HERE = Path(__file__).resolve().parent
inputs = json.loads((HERE / "inputs.json").read_text())
with gzip.open(HERE / "batches.json.gz", "rt") as stream:
    batches = json.load(stream)


def expected_rows():
    keys = range(32768)
    selected = [k for k in keys if k % 29 == inputs["binds"]["g"]]

    def v(k):
        return k * 37 % 99991

    def sums(rows):
        return [[len(rows), sum(rows), sum(map(v, rows))]]

    pk = inputs["binds"]["pk"]
    return {
        "all": sums(keys), "paron": sums(keys), "paroff": sums(keys),
        "base": sums(selected), "cover": sums(selected),
        "point": [[pk, v(pk)]], "ping": [[1]],
        "top": [[k, v(k)] for k in sorted(keys, key=lambda k: (-v(k), k))[:5]],
        "payload": [[len(keys), sum(keys)]],
        "upper": [[sum(128 + len(str(k)) for k in keys)]],
        "cut": [[len(inputs["manual_keys"])]],
    }


def check_setup():
    assert inputs["manual_keys"] == list(range(4096, 32768, 4096))
    assert inputs["optimizer_version_requested"] == 9 and inputs["package_requested"] == ""
    trials = inputs["trials"]
    for run in inputs["startup"] + list(trials.values()):
        assert 0 < run["launch"] <= run["zone_t"] <= run["db_t"] <= run["sql_t"]
        assert run["oom_kill_delta"] == 0
        assert all(not server["oom_killed"] and server["restarts"] == 0
                   for server in run["servers"].values())
    assert trials["roots"]["prejoin_available_kib"] < 3500000
    pair = trials["paired"]
    assert sum(pair["prejoin_headroom_kib"].values()) + 1792 * 1024 == pair["to_caps_kib"]
    assert min(pair["prejoin_available_kib"]) - pair["to_caps_kib"] == pair["reserve_kib"] >= 786432
    assert set(pair["servers"]) == {"A", "B"}
    assert len(inputs["startup"]) == 9
    for cap in [3250, 1000, 500]:
        starts = [r["sql_t"] for r in inputs["startup"] if r["milli"] == cap]
        assert len(starts) == 3
        print(f"startup {cap}m SQL seconds {min(starts)/1e6:.3f}..{max(starts)/1e6:.3f}, median {median(starts)/1e6:.3f}")


def check_budget(b):
    stage = b["stage"].removesuffix("-profile").split("-")
    nodes = b["nodes"]
    assert b["endpoint"] in nodes
    assert nodes["client"]["cpu_max"] == "150000 100000"
    assert nodes["client"]["nr_throttled"] == 0
    assert nodes["A"]["memory_mib"] == inputs["trials"][b["trial"]]["cap_MiB"]
    cap, period = 3250, 100000
    if stage[0] in {"load", "normal", "pro"}:
        cap = int(stage[-1])
    if stage[0] == "period":
        cap, period = 1000, int(stage[-1]) * 1000
    if stage[0] == "mask":
        cap = 1000
        assert b["allowed"] in ({"0-3"} if stage[-1] == "four" else {"1", "2", "3"})
    if stage[0] == "pair":
        cap = int(stage[-2])
    if "B" in nodes:
        assert b["trial"] == "paired" and nodes["B"]["memory_mib"] == 1792
        other = int(stage[-1]) if stage[0] == "pair" else 3250
        assert nodes["B"]["cpu_max"] == f"{other * 100} 100000"
    assert nodes["A"]["cpu_max"] == f"{period * cap // 1000} {period}"
    for node in nodes.values():
        assert all(node[f] >= 0 for f in ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec", "rx", "tx"))


def check_profiles():
    assert len(batches) == 598
    expected = expected_rows()
    assert expected.keys() == inputs["sql"].keys()
    plans = defaultdict(set)
    counts = Counter()
    for b in batches:
        check_budget(b)
        q, n = b["query"], len(b["wall_us"])
        assert b["data"] == expected[q] and n > 0 and min(b["wall_us"]) > 0 and b["batch_us"] > 0
        counts[b["mode"]] += n
        if b["mode"] == "NORMAL":
            assert "profile" not in b
            continue
        p = b["profile"]
        assert len(p["cpu"]) == len(p["elapsed"]) == n
        assert p["optimizer_version"] == "9" and p["optimizer_statistics_package"] == ""
        assert re.fullmatch("[0-9a-f]{64}", p["plan_sha256"])
        plans[q].add(p["plan_sha256"])
        split = b["stage"] != "plain"
        # The catalog probe has its own scans. Keep them out of the table comparison.
        rows, calls, execs = {
            "point": (1, "0/0", [1]), "cover": (1130, "0/0", [1]),
            "ping": (0, "0/0", []), "cut": (7, "9/9", [2]),
        }.get(q, (32768, "8/8", [8]) if split else (32768, "0/0", [1]))
        assert (int(p["rows_scanned"]), p["remote_server_calls"]) == (rows, calls)
        if "first_scan_executions" in p:
            assert p["first_scan_executions"] == execs
    assert counts == {"NORMAL": 28040, "PROFILE": 3455}
    assert set(plans) == set(expected) and all(len(s) == 1 for s in plans.values())
    print("Retained calls", dict(counts))


def timing():
    totals, slow = Counter(), {}
    groups = defaultdict(list)
    for b in batches:
        if b["mode"] != "NORMAL":
            continue
        assert b["lanes"] == 4
        totals[b["trial"]] += len(b["wall_us"])
        groups[b["trial"], b["stage"].split("-")[-1], b["query"]].append(b)
    assert totals == {"pressure": 12800, "periods": 13824, "measured": 648, "masks": 768}
    print("trial condition query n median_ms p95_ms ge50ms calls_per_s throttled_periods periods")
    for key, windows in sorted(groups.items()):
        trial, _, q = key
        xs = sorted(t for b in windows for t in b["wall_us"])
        n = len(xs)
        assert len(windows) == len({b["stage"] for b in windows})
        assert len(windows) == {"pressure": 4, "periods": 6, "masks": 4, "measured": 3}[trial]
        if trial == "pressure":
            assert n == (128 if q == "upper" else 1024)
        slow[key] = sum(t >= 50000 for t in xs)
        p95 = xs[math.ceil(n * 0.95) - 1]
        rate = n * 1e6 / sum(b["batch_us"] for b in windows)
        counters = [sum(b["nodes"]["A"][field] for b in windows)
                    for field in ("nr_throttled", "nr_periods")]
        print(*key, n, f"{median(xs)/1000:.3f}", f"{p95/1000:.3f}", slow[key], f"{rate:.3f}", *counters)
    assert slow["pressure", "2000", "base"] == 77
    assert slow["pressure", "2000", "cover"] == 0
    assert slow["pressure", "500", "point"] == 277

    # The long tail was concentrated in the first block at 500m.
    upper = sorted(groups["pressure", "500", "upper"], key=lambda b: b["stage"])
    assert [b["stage"].split("-")[1] for b in upper] == ["1", "2", "3", "4"]
    assert all(len(b["wall_us"]) == 32 for b in upper)
    tails = [sorted(us for us in b["wall_us"] if us > 1_000_000) for b in upper]
    assert [len(xs) for xs in tails] == [7, 0, 0, 0]
    ranges = [(round(xs[0] / 1e6, 3), round(xs[-1] / 1e6, 3))
              for xs in (tails[0][:3], tails[0][3:])]
    assert ranges == [(1.108, 1.191), (25.438, 26.522)]
    print("500m UPPER calls over one second by block", [len(xs) for xs in tails], "ranges in seconds", ranges)


def paired():
    for endpoint in "AB":
        reads = [b for b in batches if b["stage"].startswith("pair-")
                 and b["query"] == "payload" and b["endpoint"] == endpoint]
        assert len(reads) == 6 and all(len(b["wall_us"]) == 4 for b in reads)
        rx = [b["nodes"][endpoint]["rx"] / 4 for b in reads]
        print(f"receiving endpoint {endpoint}, bytes/read {min(rx)}..{max(rx)}")
        assert (min(rx), max(rx)) == {"A": (4254.5, 5903.5), "B": (4804819.25, 4807678.75)}[endpoint]


def check_interruptions(stops, tags):
    lts, mid, last = tags
    assert len(stops) == 8
    assert [(s["runtime"], s["phase"], s["root_memory_mib"], s["root_milli"],
             s.get("deadline_s"), s["failure"]) for s in stops[:5]] == [
        (lts, "deployment create", 2304, None, 300, "deadline"),
        (mid, "deployment create", 2304, None, 300, "deadline"),
        (lts, "deployment create", 2304, 3250, 115, "deadline"),
        (last, "database bootstrap before zone readiness check was added", 2304, None,
         None, "Unavailable, EOF"),
        (last, "splits add after completing both plain reads", 2304, None, None, "deadline"),
    ]
    assert stops[0]["observed_server_faults"] == 5
    for run in stops[5:]:
        assert run["phase"] == "AddSplitPoints before joining the peer"
        assert run["plain_reads_verified"] == 2
        assert (run["root_memory_mib"], run["launch_milli"]) == (2750, 3250)
    assert [(s["runtime"], s["deadline_s"], s["failure"]) for s in stops[5:]] == [
        (mid, 180, "context deadline exceeded"),
        (lts, 180, "context deadline exceeded"),
        (lts, 420, "Docker ExecInspect deadline exceeded"),
    ]
    assert stops[-1]["elapsed_s"] >= 420


def check_remote(remote, tags, local):
    """Check worker-reported CLI outcomes separately from the Go API trials."""
    lts, mid, last = tags
    assert remote["checkout"] != remote["requested_revision"]
    assert remote["root_servers"] == 1 and remote["reported_cleanup"] is True
    assert remote["platform"] == "linux/amd64" and local["platform"] == "linux/arm64"
    assert (remote["memory_mib"], remote["cpu_period_us"], remote["startup_quota_us"]) == (2750, 100000, 325000)
    assert remote["observed_descriptors"] == {lts: "index", mid: "platform manifest", last: "index"}
    assert set(remote["registry_platform_manifests"]) == set(tags)
    for tag, digest in remote["registry_platform_manifests"].items():
        assert re.fullmatch("sha256:[a-f0-9]{64}", digest) and digest != local["image_ids"][tag]
    probes = remote["empty_reads"]
    assert probes["runtime"] == lts and probes["host_timeout_s"] == 5
    assert probes["sql"] == ["SELECT 12345", "SELECT K FROM Ranked LIMIT 0", "SELECT K FROM Ranked WHERE K=1",
                             "SELECT COUNT(*) FROM Ranked", "SELECT 12345"]
    assert probes["answers"] == ["12345", "", "", "0", "12345"]
    assert len(probes["elapsed_ms"]) == len(set(probes["starts_utc"])) == 3
    assert all(len(row) == 5 for row in probes["elapsed_ms"])
    times = [ms for row in probes["elapsed_ms"] for ms in row]
    assert (min(times), max(times)) == (105, 137)

    split = remote["split_checks"]
    assert split["cpu_max_before_add"] == "max 100000" and split["ddl"] == inputs["ddl"]
    assert split["points"] == [f"TABLE Ranked ('{k}')" for k in inputs["manual_keys"]]
    assert split["columns"] == ["image", "indexed", "rows_before", "rows_after", "base", "cover",
                                "points_before", "points_after", "index_s", "add_s", "add_timeout_s"]
    empty = [0, None, None]
    result = expected_rows()["base"][0]
    assert split["results"] == [
        [mid, False, 0, 0, None, None, 0, 7, None, 1.830, 240],
        [lts, True, 0, 0, empty, empty, 0, 7, 52.450, 2.882, 180],
        [lts, True, 32768, 32768, result, result, 0, 7, 44.677, 2.682, 180],
    ]
    assert split["incomplete"] == [[mid, "copy deployment config", 127],
                                   [lts, "create index under a 70 s host deadline", 124]]
    assert split["other_failures"] == [
        [mid, "final servers list omitted the zone, after an earlier successful readiness check", 1]]
    quota = remote["quota"]
    assert quota["runtime"] == last and quota["id_and_start_unchanged"]
    assert quota["restart_count"] == 0 and quota["memory_max_bytes"] == remote["memory_mib"] << 20
    assert quota["columns"] == ["quota_us", "cpu.max", "value_before", "value_after", "rows_after"]
    assert quota["steps"] == [[q, f"{q if q > 0 else 'max'} 100000", 42, 42, 1]
                              for q in (100000, 50000, 100000, -1)]
    print("Separate amd64 CLI checks", len(times), "reads,", len(split["results"]), "split trials,",
          len(quota["steps"]), "quota changes")


def check_builds(live, tags):
    snapshots = live["local_sources"]
    sources = snapshots["source_sha256"]
    patches = snapshots["reviewed_patch_sha256"]
    assert set(sources) == {"build_3", "build_4", "build_6", "cpu_only", "zone_only", "reviewed"}
    assert set(patches) == {"cpu", "zone"}
    assert len(set(sources.values())) == 6
    for digest in [*sources.values(), *patches.values()]:
        assert re.fullmatch("[0-9a-f]{64}", digest)
    initial = (live["limits"] + live["joins"] + [live["canceled_join"]] +
               list(live["readiness_control"].values()) + live["incomplete"][:5])
    assert all(run["source_id"] == "earlier_unpinned" for run in initial)
    assert [run["source_id"] for run in live["combined"]] == ["build_3", "build_3", "build_4"]
    repeats = live["replays"] + live["incomplete"][5:]
    assert all(run["source_id"] == "build_6" for run in repeats)
    assert len({run["overlay_sha256"] for run in live["combined"]}) == 1
    revised = live["reviewed_trials"]
    # Each standalone check used only its own patch. The joint trials used both.
    assert "source_id" not in revised
    for name, source in (("quota_steps", "cpu_only"), ("standalone_join", "zone_only")):
        assert revised[name]["source_id"] == source
        assert re.fullmatch("[0-9a-f]{64}", revised[name]["alt_overlay_sha256"])
    assert all(run["source_id"] == "reviewed" for run in [revised["paired_join"], *revised["combined"]])
    assert all(run["overlay_sha256"] == revised["combined_overlay_sha256"] for run in repeats[:-1])
    assert repeats[-1]["overlay_sha256"] != revised["combined_overlay_sha256"]
    quota = revised["quota_steps"]
    assert quota["columns"] == ["runtime", "milli", "cpu_max", "cpu_quota", "nano_cpus"]
    assert quota["results"] == [[run["runtime"], *(step[c] for c in quota["columns"][1:])]
                                for run in live["limits"] for step in run["steps"]]
    solo = revised["standalone_join"]
    assert solo["completed"] == tags[1:] and solo["canceled_peer_removed"] == tags[2:]
    assert (solo["root_memory_mib"], solo["peer_memory_mib"], solo["launch_milli"]) == (2304, 1792, None)
    assert solo["incomplete"] == [{"runtime": tags[0], "phase": "deployment create", "deadline_s": 300,
                                  "failure": "Docker ExecInspect deadline exceeded"}]
    pairing = revised["paired_join"]
    assert pairing["memory_mib"] == [2750, 1536] and pairing["launch_nano_cpus"] == 3250000000
    assert pairing["columns"] == ["runtime", "root_and_data_s", "join_s"]
    assert [row[0] for row in pairing["results"]] == tags
    assert all(start > 0 and join > 0 for _, start, join in pairing["results"])
    assert pairing["readback_after_borrowed_close_milli"] == [1000, 500]
    assert pairing["same_root"] and pairing["no_restarts"] and pairing["cleanup_checked"]
    assert pairing["limits_rejected_after_close"] == 2 and pairing["peer_read"] == "before"
    assert pairing["root_and_peer_readback"] == ["after", "after"]
    for tag, start, join in pairing["results"]:
        print("Reviewed paired join", tag, "root and data s", start, "join s", join)
    print("Final CPU patch matched", len(quota["results"]), "ordered quota steps")


def check_lifecycle():
    live = json.loads((HERE / "lifecycle.json").read_text())
    lts, mid, last = "2026.r4-lts.5", "2026.r5.2", "2026.r6.3"
    assert live["image_ids"][mid] == inputs["image_id"]
    assert live["date_utc"] == inputs["date_utc"] and live["platform"] == inputs["platform"]
    assert [(s["runtime"], s["mode"]) for s in live["limits"]] == [
        (lts, "default"), (mid, "default"), (last, "default"),
        (last, "docker-cpus"), (last, "custom-period"),
    ]
    for case in live["limits"]:
        nano = case["mode"] == "docker-cpus"
        period = case["period_us"]
        assert period == (25000 if case["mode"] == "custom-period" else 100000)
        assert case["same_container_and_row"] and (not nano or case["clear_rejected"])
        assert [s["milli"] for s in case["steps"]] == ([500, 1000] if nano else [1000, 500, 1000, 0])
        for s in case["steps"]:
            quota = s["milli"] * period // 1000
            assert s["cpu_max"] == f"{quota or 'max'} {period}"
            assert s["nano_cpus"] == (s["milli"] * 1000000 if nano else 0)
            assert s["cpu_quota"] == (0 if nano else (quota or -1))

    root, peer = ["omni-a", "true", "READY"], ["omni-b", "false", "READY"]
    assert [run["runtime"] for run in live["joins"]] == [lts, mid, last]
    for run in live["joins"]:
        assert run["members_before"] == [root] and sorted(run["members_after"]) == [root, peer]
        assert run["peer_read"] == "before" and run["readback"] == [run["peer_update"]] * 2 == ["after"] * 2
        assert run["endpoints_distinct"] and run["loopback"] and run["cleanup_checked"] and not run["root_restarted"]
        print("Join", run["runtime"], "root and data s", run["root_and_data_s"], "join s", run["join_s"])
    cancel = live["canceled_join"]
    assert cancel["runtime"] == last and cancel["peer_removed"] and cancel["root_running"] and cancel["cleanup_checked"]

    # Compare every stage and endpoint. One-sided limits must leave the other server unchanged.
    cases = [
        ("plain", "max"), ("split", "max"), ("capped", "100000"),
        ("joined", "max", "max"), ("peer-limited", "max", "50000"),
        ("both-limited", "100000", "50000"), ("root-limited", "100000", "max"),
        ("restored", "max", "max"),
    ]
    expected = expected_rows()["base"][0]
    rows = []
    for stage, *limits in cases:
        for endpoint, quota in zip("AB", limits):
            for path in ("_BASE_TABLE", "RankedByG"):
                base = path == "_BASE_TABLE"
                multi = base and stage != "plain"
                rows.append(dict(Stage=stage, Endpoint=endpoint, Path=path,
                                 Limit=f"{quota} 100000", Result=expected,
                                 Scanned=str(32768 if base else expected[0]),
                                 Calls="8/8" if multi else "0/0", Optimizer="9", Package="",
                                 ScanExecutions=["8" if multi else "1"]))
    assert [run["tag"].split(":")[-1] for run in live["combined"]] == [mid, last, lts]
    for run in live["combined"]:
        assert run["image_id"] == live["image_ids"][run["tag"].split(":")[-1]]
        assert run["cleanup_checked"] and not run["root_restarted"]
        assert run["split_points"] == len(inputs["manual_keys"]) and run["profiles"] == rows
    tags = [lts, mid, last]
    check_interruptions(live["incomplete"], tags)
    check_remote(live["remote_controls"], tags, live)
    check_builds(live, tags)

    control = live["readiness_control"][mid]
    assert control["runtime"] == mid and control["zone_state"] == "READY" and control["timeout_s"] == 5
    constant = {"sql": "SELECT 12345", "value": 12345}
    table = live["combined_setup"]["preflight"]
    earlier = live["readiness_control"][lts]
    assert earlier["sequence_starts_utc"] == ["16:45:22", "16:46:43"]
    assert earlier["after_seeding"][-1] == {"sql": table, "value": 32768}
    assert earlier["runtime"] == lts and earlier["timeout_s"] == 5 and earlier["create_database_done"]
    assert earlier["zone_state"] == earlier["root_state"] == "READY"
    assert earlier["independent_cli_probes"] == control["independent_cli_probes"][:3]
    assert control["independent_cli_probes"] == [
        constant, {"sql": table, "error": "context deadline exceeded"},
        constant, {"sql": table, "value": 0}, constant,
    ]
    fresh = earlier["fresh_deployment"]
    assert fresh["zone_state"] == fresh["root_state"] == "READY" and fresh["create_database_done"]
    assert fresh["sequence_starts_utc"] == ["17:03:34", "17:04:15"] and fresh["timeout_s"] == 5
    assert fresh["independent_cli_probes"] == [
        [constant, {"sql": table, "error": "failed to generate output for select query", "exit": 1}, constant],
        [constant, {"sql": "SELECT K FROM Ranked LIMIT 0", "exit": 0},
         {"sql": "SELECT K FROM Ranked WHERE K = 1", "error": "context deadline exceeded", "exit": 1},
         {"sql": table, "error": "context deadline exceeded", "exit": 1}, constant],
    ]

    # Repeats retain the hash of the ordered observations and the platform
    # descriptors from both containers. The image ID alone matched the OCI index.
    fingerprint = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert [run["runtime"] for run in live["replays"]] == [last, mid]
    reviewed = live["reviewed_trials"]
    assert [run["runtime"] for run in reviewed["combined"]] == [last, lts, mid]
    assert reviewed["incomplete"] == []
    identities = {}
    for run in live["replays"] + reviewed["combined"]:
        tag = run["runtime"]
        assert run["split_deadline_s"] == 180
        assert run["image_id"] == live["image_ids"][tag] == live["oci_index_digests"][tag]
        descriptors = run["observed_platform_manifests"]
        assert descriptors["root"] == descriptors["peer"]
        platform, manifest = descriptors["root"]
        assert platform == live["platform"] and re.fullmatch("sha256:[0-9a-f]{64}", manifest)
        assert manifest == identities.setdefault(tag, manifest)
        assert manifest != run["image_id"] and run["profiles_sha256"] == fingerprint
        assert run["observations"] == len(rows) and run["cleanup_checked"] and not run["root_restarted"]
    print("Reviewed source matched", sum(r["observations"] for r in reviewed["combined"]), "ordered PROFILE observations")
    print("Earlier repeats matched", sum(r["observations"] for r in live["replays"]), "ordered PROFILE observations")
    print("Joint PROFILE checks", len(rows) * len(live["combined"]), "incomplete trials listed separately", len(live["incomplete"]))


if __name__ == "__main__":
    check_setup()
    check_profiles()
    timing()
    paired()
    check_lifecycle()
