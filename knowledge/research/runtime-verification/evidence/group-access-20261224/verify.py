"""Verify the archived projections and compare engines without a database."""

from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

import entries
import items

HERE = Path(__file__).resolve().parent
FAMILIES = {"entries": entries.LOADS, "items": items.LOADS,
            "fixed": entries.FIXED, "inactive": items.INACTIVE}
TARGETS = {"managed": 423, "omni_amd64": 423, "omni_arm64": 218}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda dt: dt.isoformat()).encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def timestamp(text):
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    assert t.utcoffset() is not None
    return t


def validate_join(engine, load, method, version, nodes, scans):
    # Distributed Cross Apply is the lookup. A Cross Apply for UNNEST
    # also occurs under Hash Join, so a substring test would be ambiguous.
    fixed = load in entries.FIXED
    total, pairs = (900, 62) if fixed else entries.LOADS[load]
    qualifying = entries.FIXED.get(load, pairs * 2)
    hashed = method == "hash" or (
        method == "auto" and engine != "managed" and version >= 6 and total == 9000)
    names = Counter(name for name, _, _ in nodes)
    assert names["Hash Join"] == int(hashed)
    assert names["Distributed Cross Apply"] == int(not hashed)
    assert names["Cross Apply"] >= 1 and names["Array Unnest"] == 1
    aggregates = [m["iterator_type"] for name, m, _ in nodes if name == "Aggregate"]
    assert aggregates == (["Stream"] if method == "hint" else ["Hash", "Hash"])
    accesses = [m for _, m, _ in nodes if m.get("scan_type") in ("TableScan", "IndexScan")]
    assert [m["scan_target"] for m in accesses] == ["EntriesByBucketValid", "Entries"]
    assert (accesses[1].get("Full scan") == "true") == hashed
    # Scan output precedes the residual filter. In the larger 620-pair
    # input the base scan emitted 694 rows for the hash path.
    emitted = 694 if hashed and load == "scale" else pairs
    assert scans == [[qualifying, 0, 2, qualifying],
                     [total if hashed else pairs, 0, None, emitted]], scans


def validate_distinct(load, method, nodes, scans):
    filtered = method.split("-")[0] in ("filtered", "active")
    destination = "ItemsByActiveRef" if filtered else "ItemsByDeletedRef"
    assert [m["scan_target"] for _, m, _ in nodes if "scan_target" in m] == [destination]
    assert [m["iterator_type"] for k, m, _ in nodes if k == "Aggregate"] == ["Stream", "Stream"]
    if load in items.INACTIVE:
        active, distinct = 200, 40
        inactive, _ = items.INACTIVE[load]
        mode = method.split("-")[1]
        skip = mode == "true" or (mode == "default" and not filtered and inactive == 40)
    else:
        _, active, distinct, _, _ = items.LOADS[load]
        skip = load in ("few", "dense") if filtered else load != "unique"
    work = distinct if skip else active
    deleted = 800 if filtered and load == "purge" else 0
    # A missing Seek Count is retained as null. A single seek is a
    # different observation even if the number of rows scanned agrees.
    seek = distinct + 1 if skip else (None if filtered else 1)
    assert scans == [[work, deleted, seek, work]], scans


def validate_load(archive, engine, stem, capture):
    family, load = stem.split("-", 1)
    source = entries if family in ("entries", "fixed") else items
    queries = list(source.queries(load))
    expectation = source.expected(load)
    inputs = archive["inputs"][stem]
    assert inputs["seed_sha256"] == digest(canonical(list(source.seed(load))))
    assert inputs["sql_sha256"] == [digest(q.encode()) for q in dict.fromkeys(q for _, _, q in queries)]
    assert re.fullmatch("analyze_[0-9A-Za-z_]+", capture["package"])
    visible, pinned, first = capture["clock"]
    if pinned is None:
        assert engine == "omni_amd64" and family == "items"
    else:
        assert timestamp(visible) <= timestamp(pinned) <= timestamp(first)
    delay = (timestamp(first) - timestamp(visible)).total_seconds()
    assert delay >= 180
    rows = capture["profiles"]
    assert len(rows) == len(queries)
    ages = [row[2] for row in rows]
    assert ages == sorted(ages)
    # Different clients recorded the request and the clock on adjacent calls.
    assert abs(ages[0] - delay * 1000) < 2000
    expected_digest = digest(canonical(sorted(expectation)))
    observed = {}
    for (method, requested, _), row in zip(queries, rows):
        case, version, age, plan, profile, scanned, deleted, count, result, scans = row
        assert case == f"{load}-{method}-{requested}"
        assert all(type(n) is int and n >= 0 for n in (version, age, scanned, deleted, count))
        assert all(type(n) is int and n >= 0 or n is None for scan in scans for n in scan)
        assert age >= 180000 and plan == profile
        fallback = source is entries and requested == 5 and method != "hint"
        assert version == (4 if fallback else requested)
        assert (count, result) == (len(expectation), expected_digest)
        assert sum(scan[0] for scan in scans) == scanned
        assert sum(scan[1] for scan in scans) == deleted
        nodes = archive["shapes"][profile]
        try:
            if source is entries:
                validate_join(engine, load, method, version, nodes, scans)
            else:
                validate_distinct(load, method, nodes, scans)
        except AssertionError as e:
            raise AssertionError((engine, stem, case)) from e
        observed[case] = row
    return observed


def recipe_hashes():
    # Bind schema, values and changes to the archived inputs. The query and
    # seed hashes below are per load. None of these are server fingerprints.
    controls = {
        "entries": [entries.DDL, entries.COLUMNS, entries.PARAMS],
        "items": [[items.TABLE, items.ORDINARY, items.FILTERED], items.COLUMNS],
        "updates": [items.TABLE, items.LAYOUTS, items.UPDATE, items.CHECK,
                    ["ItemId", "DeletedAt"], "i000000", list(items.writes())],
        "history": {load: list(items.changes(load)) for load in items.LOADS},
    }
    return {name: digest(canonical(value)) for name, value in controls.items()}


def validate_writes(archive):
    observed = archive["writes"]
    assert set(observed) == set(TARGETS)
    wanted = []
    for key, value in items.writes():
        _, layout, api, _ = key.split("-")
        count = {"base": 3, "ordinary": 5, "filtered": 4, "both": 6}[layout]
        if api == "mutation":
            count += 1
        wanted.append([key, count, value is not None, None if value else True])
    for name, rows in observed.items():
        # Distinguish JSON booleans from integers in the post-commit reads.
        assert canonical(rows) == canonical(wanted), name


def validate(archive):
    assert archive["profile_columns"] == [
        "case", "effective_version", "package_age_ms", "plan", "profile",
        "rows_scanned", "deleted_rows_scanned", "result_rows", "result_sha256", "storage_scans"]
    assert archive["scan_columns"] == ["scanned_rows", "deleted_rows", "Seek Count", "rows"]
    assert archive["write_columns"] == ["case", "mutation_count", "deleted", "IsActive"]
    assert archive["node_columns"] == ["displayName", "metadata", "child_type_and_raw_index"]
    assert archive["clock_columns"] == ["visible", "pinned", "first_plan"]
    assert archive["fixture_sha256"] == recipe_hashes()
    for key, nodes in archive["shapes"].items():
        assert digest(canonical(nodes))[:12] == key
    assert set(archive["reads"]) == set(TARGETS)
    both = {f"{series}-{load}" for series, names in FAMILIES.items() for load in names}
    assert set(archive["inputs"]) == both
    used, by_engine = set(), {}
    for engine, groups in archive["reads"].items():
        expected = both
        if engine == "omni_arm64":
            expected = {s for s in both if s.startswith(("entries-", "items-"))}
        assert set(groups) == expected
        assert len({g["package"] for g in groups.values()}) == len(groups)
        cases = {}
        for stem, capture in groups.items():
            for name, row in validate_load(archive, engine, stem, capture).items():
                cases[stem, name] = row
                used.add(row[3])
        assert len(cases) == TARGETS[engine]
        by_engine[engine] = cases
    assert used == set(archive["shapes"])
    samples = archive["amd64_raw_check"]
    assert samples == sorted(set(samples))
    by_series = Counter(key.split("-", 1)[0] for key in samples)
    assert by_series == {"entries": 10, "fixed": 8, "items": 7, "inactive": 24}
    assert set(samples) <= {f"{stem.split('-')[0]}-{case}"
                            for stem, case in by_engine["omni_amd64"]}
    # Only the automatic final join on two inputs diverged. The comparison
    # excludes the package name, wall clock and time since publication.
    for engine in ("omni_amd64", "omni_arm64"):
        changed = set()
        for key, other in by_engine[engine].items():
            managed = by_engine["managed"][key]
            assert managed[1] == other[1] and managed[7:9] == other[7:9]
            if managed[3:] != other[3:]:
                changed.add(key)
        assert changed == {(f"entries-{load}", f"{load}-auto-{v}")
                           for load in ("large", "scale") for v in (6, 7, 8, 9)}, changed
    validate_writes(archive)


def unique(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    measurements = json.loads((HERE / "measurements.json").read_bytes(), object_pairs_hook=unique)
    validate(measurements)
    print("Validated 423 managed, 423 amd64 Omni and 218 arm64 Omni PLAN/PROFILE pairs")
    print("Eight automatic join differences per matched Omni subset and 16 matching writes per target")
