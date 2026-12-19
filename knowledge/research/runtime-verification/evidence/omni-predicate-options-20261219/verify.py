"""Check the archived SELECT results and PROFILE projections without opening a database."""
import argparse
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
CASES = json.loads((ROOT / "cases.json").read_bytes())
if not __debug__:
    raise SystemExit("Run without -O so all assertions execute")

# These digests were fixed before the queries ran. H/K share a separate fixed v9 request.
GROUPS = {
    "N": (48, "ff67807442a7ddd6af207966c11150e8daa4731166da6ae3c378f7cf6acc9343"),
    "V": (15, "1fe079144643dc079ad819cd763ff60410fabc01f9b720948f941c9c695ec62f"),
    "HK": (22, "f22d57e8619018392bd5de7c41e7642defb68e963b8b8b7d50bd53e6e2eef1b2"),
}
PINS = {
    "linux/amd64": {
        "omni": "sha256:d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab",
        "emulator": "sha256:f9212d99a52ee9bf39b6e4b397eab09b90d87327dca7a985110801456b40dc9d",
    },
    "linux/arm64": {
        "omni": "sha256:e1ee15b1b1f9e2f32ce9b9935998ce96f584ef60d3abe550d67dbc2a5eca521b",
        "emulator": "sha256:969af6a9349948fbfb4a826c18e160e258a4005f7c759f8e7f2dcec369cccba8",
    },
}
FIELDS = ("id", "sql", "params", "request_options")
STATS = ("optimizer_version", "optimizer_statistics_package", "rows_returned", "rows_scanned")


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def cases(group):
    return [c for c in CASES if c["id"][0] in group]


def check_inputs():
    assert len(CASES) == len({c["id"] for c in CASES}) == 85
    for group, (count, sha) in GROUPS.items():
        batch = cases(group)
        assert len(batch) == count
        assert digest([[c[key] for key in FIELDS] for c in batch]) == sha, group


def project(row):
    """Keep all plan nodes but only the Scan and Filter Scan counters used here."""
    key = row["id"]
    assert row.get("error") is None, key
    out = {"id": key, "rows": sorted(row["rows"])}
    if key.startswith("N"):
        return out
    stats = row["query_stats"]
    assert stats["query_text"] == row["sql"], key
    out["query_stats"] = {name: stats[name] for name in STATS}
    out["package_requested"] = row["package_requested"]
    out["version_requested"] = row.get("optimizer_version_requested", row.get("version_requested")) or None
    nodes, counters = [], {}
    for pos, node in enumerate(row["plan"]["plan_nodes"]):
        assert node.get("index", 0) == pos
        nodes.append({k: v for k, v in node.items() if k != "execution_stats"})
        if node["display_name"] not in ("Scan", "Filter Scan") or "execution_stats" not in node:
            continue
        stats = node["execution_stats"]
        kept = {k: stats[k]["total"] for k in ("Seek Count", "rows", "scanned_rows") if k in stats}
        summary = stats.get("execution_summary", {})
        if "num_executions" in summary:
            kept["num_executions"] = summary["num_executions"]
        counters[str(pos)] = kept
    out.update(plan_nodes=nodes, counters=counters)
    return out


def capture(engine, group, rows):
    expected = cases(group)
    assert len(rows) == len(expected)
    for case, row in zip(expected, rows):
        assert engine == row["engine"] and canonical(case) == canonical({k: row[k] for k in FIELDS}), case
    return [project(row) for row in rows]


def local_replay(directory):
    run = {"images": {}, "samples": {}}
    for name in ("omni-N", "emulator-N", "omni-V", "omni-HK"):
        engine, group = name.split("-")
        raw = json.loads((directory / (name + ".json")).read_bytes())
        img = raw["image"]
        assert img["ObservedByThisProcess"] and img["Source"] == "container_inspect"
        platform = img["Platform"]
        assert run.setdefault("platform", platform) == platform
        pin = PINS[platform][engine]
        assert img["RequestedImage"].endswith("@" + pin) and pin in (img["ImageID"], img["ManifestDigest"])
        run["images"][engine] = pin
        run["samples"][name] = capture(engine, group, raw["observations"])
        if group == "V":
            run["rejected_before_freeze"] = raw["rejected_before_freeze"]
    return run


def truth(case):
    # Empty set, definite match, unknown comparison, no match. Preserve SQL NULL.
    value = case["params"]["needle"]
    a = case["params"]["haystack"]
    if not a:
        return True
    if value is not None and value in a:
        return False
    if value is None or None in a:
        return None
    return True


def assert_membership(rows):
    expected = [truth(c) for c in cases("N") if c["params"]]
    values = [x for val in expected for x in (val, val)]
    assert [values.count(v) for v in (True, False, None)] == [14, 6, 28]
    assert canonical([r["rows"] for r in rows]) == canonical([[[v]] for v in values])


def links(nodes, label):
    return [nodes[link["child_index"]]["short_representation"]["description"]
            for n in nodes for link in n.get("child_links", []) if link.get("type") == label]


def access(row):
    """Pair each storage Scan with its actual parent Filter Scan by child link."""
    nodes = row["plan_nodes"]
    scans = {}
    for idx, node in enumerate(nodes):
        if node["display_name"] != "Scan" or node["metadata"]["scan_type"] == "BatchScan":
            continue
        parent, = [f for f in nodes if f["display_name"] == "Filter Scan"
                   and any(l["child_index"] == idx for l in f["child_links"])]
        target = node["metadata"]["scan_target"]
        assert target not in scans
        scans[target] = (parent["metadata"]["seekable_key_size"], row["counters"].get(str(idx)),
                         row["counters"].get(str(parent["index"])))
    return scans


def check_profile(row, case):
    key = row["id"]
    prefix, n = key[0], int(key[1:]) - 1
    nodes, qs = row["plan_nodes"], row["query_stats"]
    scans = access(row)
    operators = [node["display_name"] for node in nodes]
    expected = case["request_options"].get("optimizer_version") if prefix == "V" else "9"
    assert row["version_requested"] == expected, key
    assert qs["optimizer_version"] == ("8" if expected == "8" else "9"), key
    assert re.fullmatch(r"analyze_\w+", row["package_requested"])
    assert row["package_requested"] == qs["optimizer_statistics_package"]
    assert int(qs["rows_returned"]) == len(row["rows"])
    seek, residual = links(nodes, "Seek Condition"), links(nodes, "Residual Condition")
    split = links(nodes, "Split Range")
    if prefix == "V":
        shape = n // 5
        target = ("T", "TByS", "TByS")[shape]
        assert row["rows"] == ([[991]], [[4]], [[4, "term0004"]])[shape]
        assert set(scans) == {target}
        assert not any("Join" in op or "Apply" in op for op in operators)
        assert scans[target][1]["scanned_rows"] == ("991" if shape == 0 else "1")
    elif prefix == "H":
        computed, batch, active = n < 8, n % 8 >= 4, n % 4 < 2
        pairs = [[i, j] for i in (1, 3, 4) for j in (15, 25)]
        assert row["rows"] == (pairs if active else [])
        assert set(scans) == {"HashedEntries", "GuardProbes"}
        assert ("Create Batch" in operators) == batch
        # BATCH_MODE controls the join. The BatchScan can still report a Row scan.
        methods = [node["metadata"]["scan_method"] for node in nodes
                   if node.get("metadata", {}).get("scan_type") == "BatchScan"]
        assert methods == (["Batch" if key == "H13" else "Row"] if batch else []), key
        assert ("KeyRangeAccumulator" in operators) == (batch and not computed)
        assert ("@enabled" in split) == (n % 4 != 0)
        assert len(seek) == 1 and ("SHA256" in seek[0]) == computed
        assert ("$batched_" in seek[0]) == batch
        width, inner, _ = scans["HashedEntries"]
        outer = scans["GuardProbes"][1]
        assert width == ("2" if computed else "0")
        if active:
            assert outer["scanned_rows"] == "4" and inner["scanned_rows"] == "6"
            assert inner["num_executions"] == "3"
            if computed:
                assert inner["Seek Count"] == "3"
            else:
                assert "Seek Count" not in inner
        else:
            assert inner is None and outer is None
    else:
        assert prefix == "K"
        target = "OptionalRecordsByMetric" if n < 3 else "MetricPK"
        assert set(scans) == {target}
        width, scan, parent = scans[target]
        assert width == "0" and "Seek Count" not in scan
        rhs = "20" if n % 3 == 0 else "@metric"
        assert seek == [f"IS_NOT_DISTINCT_FROM($Metric, {rhs})"]
        assert split == [f"($Metric = {rhs})"]
        assert residual == ([] if rhs == "20" else split)
        null = n % 3 == 2
        assert row["rows"] == ([] if null else [[4]])
        assert scan["scanned_rows"] == scan["rows"] == ("2" if null else "1")
        if null:
            assert parent["rows"] == "0"
    assert sum(int(s["scanned_rows"]) for _, s, _ in scans.values() if s is not None) == int(qs["rows_scanned"])


def verify(run):
    samples = run["samples"]
    assert run["images"] == PINS[run["platform"]]
    assert set(samples) == {"omni-N", "emulator-N", "omni-V", "omni-HK"}
    assert run["rejected_before_freeze"] == [c["id"] for c in cases("V")]
    for name, rows in samples.items():
        group = name.split("-")[1]
        inputs = cases(group)
        assert [r["id"] for r in rows] == [c["id"] for c in inputs]
        if group == "N":
            assert_membership(rows)
            continue
        assert len({r["package_requested"] for r in rows}) == 1
        for row, case in zip(rows, inputs):
            check_profile(row, case)
    by_id = {r["id"]: r for batch in samples.values() for r in batch}
    # An execution counter may change with the bind while the plan stays the same.
    for first, size in (("V01", 5), ("V06", 5), ("V11", 5), ("H02", 3), ("H06", 3),
                        ("H10", 3), ("H14", 3), ("K02", 2), ("K05", 2)):
        ids = [first[0] + f"{int(first[1:]) + i:02}" for i in range(size)]
        assert len({digest(by_id[k]["plan_nodes"]) for k in ids}) == 1, ids
    for key, via_struct in (("H13", False), ("H14", True)):
        plan = by_id[key]["plan_nodes"]
        batch_scan, = [n for n in plan if n.get("metadata", {}).get("scan_type") == "BatchScan"]
        assert any(n["display_name"] == "Compute Struct" for n in plan) == via_struct
        producer, = [n for n in plan if n["display_name"] == "Create Batch"]
        variables = [link["variable"] for link in producer["child_links"] if "variable" in link]
        target = batch_scan["metadata"]["scan_target"].removeprefix("$")
        if not via_struct:
            assert target == "v5" and "v5.Batch.PartDigest" in variables
        else:
            assert target == "v2" and variables == ["v2.Batch"]
            assert plan[producer["child_links"][-1]["child_index"]]["short_representation"]["description"] == "$v1"
            assert any(link.get("variable") == "v1.PartDigest" for node in plan
                       if node["display_name"] == "Compute Struct" for link in node["child_links"])


def compare(left, right):
    # The platform, image and timestamped package names necessarily differ.
    # Normalize the names only after verifying each request against its response.
    def normalized(row):
        if "query_stats" not in row:
            return row
        stats = {k: v for k, v in row["query_stats"].items() if k != "optimizer_statistics_package"}
        return dict(row, query_stats=stats, package_requested="<manual>")

    for group, rows in left["samples"].items():
        for a, b in zip(rows, right["samples"][group], strict=True):
            assert canonical(normalized(a)) == canonical(normalized(b)), (group, a["id"])


def report(runs):
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter="\t", lineterminator="\n")
    writer.writerow(["platform", "engine", "id", "rows_json", "requested", "effective", "package",
                     "query_reads", "storage_scan", "width", "executions", "scan_reads", "seek_count",
                     "plan_sha256"])
    for run in runs:
        for name in ("omni-N", "emulator-N", "omni-V", "omni-HK"):
            for row in run["samples"][name]:
                cells = [run["platform"], name.split("-")[0], row["id"], canonical(row["rows"])]
                if "query_stats" not in row:
                    writer.writerow(cells + ["-"] * 10)
                    continue
                qs = row["query_stats"]
                cells += [row["version_requested"] or "omitted", qs["optimizer_version"],
                          row["package_requested"], qs["rows_scanned"]]
                for target, (width, stats, _) in access(row).items():
                    counters = ["no stats"] * 3 if stats is None else [
                        stats.get(field, "absent") for field in ("num_executions", "scanned_rows", "Seek Count")]
                    writer.writerow(cells + [target, width] + counters + [digest(row["plan_nodes"])])
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-dir", type=Path, help="also compare the four files from a new local run")
    args = parser.parse_args()
    check_inputs()
    with gzip.open(ROOT / "captures.json.gz", "rt") as f:
        runs = json.load(f)
    assert [r["platform"] for r in runs] == list(PINS)
    for run in runs:
        verify(run)
    compare(*runs)
    assert report(runs) == (ROOT / "summary.tsv").read_text()
    print("Verified 85 cases and 133 successful requests per platform, plus 15 rejected requests each.")
    if args.replay_dir:
        fresh = local_replay(args.replay_dir)
        verify(fresh)
        compare(runs[0], fresh)
        print("Replay matched the saved results, plan nodes and retained counters on", fresh["platform"])


if __name__ == "__main__":
    main()
