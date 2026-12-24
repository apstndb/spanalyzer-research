"""Replay the pinned GoogleSQL observations offline. Run with python3 -B verify.py."""

from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

import inputs
import participants
import writes

HERE = Path(__file__).resolve().parent
PAIRED = {"managed", "arm_paired"}
TARGETS = PAIRED | {"arm_single", "amd_single"}


def digest(x):
    # SQL uses its original UTF-8 bytes, as in the grouped-access dataset.
    if isinstance(x, str):
        return hashlib.sha256(x.encode("utf-8")).hexdigest()
    return hashlib.sha256(json.dumps(x, separators=(",", ":"), sort_keys=True,
                                     allow_nan=False, default=lambda dt: dt.isoformat()).encode("ascii")).hexdigest()


def at(s):
    instant = datetime.fromisoformat(s.replace("Z", "+00:00"))
    assert instant.utcoffset() is not None
    return instant


def verify_package(row, engine, kind):
    name, visible, frozen, allow_gc = row
    assert re.fullmatch(r"analyze_\d{8}_\d\d_\d\d_\d\dUTC", name) and allow_gc is False
    assert (frozen is None) == (engine == "amd_single" and kind == "hard")
    if frozen:
        assert at(frozen) >= at(visible)
    return name


def common(row, case, sql, version, pin, result, shapes):
    (key, issued, sql_digest, requested, reported, selected, effective, plan, profile,
     total, deleted, length, result_digest, scans) = row
    assert key == case and digest(sql) == sql_digest and requested == version
    assert reported == (4 if version == 5 else version)
    if pin:
        name, visible, frozen, _ = pin
        assert selected == effective == name
        assert (at(issued) - at(visible)).total_seconds() >= 180
        assert not frozen or at(issued) >= at(frozen)
    else:
        assert selected is None
    assert length == len(result) and result_digest == digest(sorted(result))
    # Equality here is for the retained relational projection, not the full plan.
    assert plan == profile
    nodes = shapes[plan]
    indices = [n[0] for n in nodes]
    assert indices == sorted(set(indices)) and indices[0] == 0
    storage = [(i, m["scan_type"], m["scan_target"]) for i, _, m, _ in nodes
               if m.get("scan_type") in ("IndexScan", "TableScan")]
    assert [s[0] for s in scans] == [s[0] for s in storage]
    assert total == sum(s[1] for s in scans) and deleted == sum(s[2] for s in scans)
    return nodes, [(typ, table, *v[1:]) for (_, typ, table), v in zip(storage, scans, strict=True)]


def distinct(engine, kind, group, shapes):
    paired_hard = kind == "hard" and engine in PAIRED
    names = [verify_package(pkg, engine, kind) for pkg in group["packages"]]
    assert len(names) == len(set(names)) == 2
    committed, mutations, affected, sql_digest = group["write"]
    assert mutations == {"soft": 4800, "hard": 2400}[kind] and affected == 800
    assert sql_digest == digest(inputs.physical(inputs.CHANGE[kind], paired_hard))
    assert at(committed).date() == at(group["packages"][0][1]).date()
    rows = group["rows"]
    assert len(rows) == len(inputs.STAGES) * len(inputs.PATHS)
    times = [at(r[1]) for r in rows]
    # Keep the service commit timestamp distinct from the caller clock.
    # Three local cases issued the next read up to 32.037 ms "before" the
    # commit. Completion and post-write result digests define this boundary.
    assert times == sorted(times)
    assert times[3] < at(group["packages"][0][1])
    assert times[15] < at(group["packages"][1][1])
    for n, row in enumerate(rows):
        stage, path = divmod(n, len(inputs.PATHS))
        variant = list(inputs.PATHS)[path]
        key = f"{inputs.STAGES[stage]}-{variant}"
        pin = inputs.PINS[stage]
        expected = [[i] for i in range(40)]
        if stage < 2:
            expected.extend([i] for i in range(200, 1000))
        nodes, scans = common(row, key, inputs.distinct(variant, paired_hard), 9,
                              None if pin is None else group["packages"][pin], expected, shapes)
        if stage == 0:
            assert row[6] == ""
        elif stage == 2:
            assert row[6] in ("", names[0])
        base = variant == "base"
        table = "Events" if base else "ByActive" if variant == "filtered" else "ByDeleted"
        scan_count = 1000 if stage < 2 or (base and kind == "soft") else 200
        seeks = 1 if table == "ByDeleted" else None
        assert scans == [("TableScan" if base else "IndexScan", inputs.physical(table, paired_hard),
                          scan_count, 1000 - scan_count, seeks, 1000 if stage < 2 else 200)]
        assert [m["iterator_type"] for _, name, m, _ in nodes if name == "Aggregate"] == [
            "Hash" if base else "Stream"] * 2
    return Counter("S1" if r[6] == names[0] else "empty" for r in rows[8:12])


def joins(engine, data, tables, shapes):
    verify_package(data["first"], engine, "entries")
    if engine in PAIRED:
        assert data["first"] == tables["soft"]["packages"][0]
        assert tables["hard"]["packages"] == tables["soft"]["packages"]
    samples = data["samples"]
    assert set(samples) == ({"initial", "before", "after"} if engine in PAIRED else {"before"})
    for when, rows in samples.items():
        pin = None if when == "initial" else data["first"]
        if when == "after":
            pin = tables["soft"]["packages"][1]
        for (case, version, sql), row in zip(inputs.queries(), rows, strict=True):
            _, _, method, op = case.split("-")
            nodes, scans = common(row, case, sql, version, pin, inputs.ENTRIES["expected"]("base"), shapes)
            if when == "initial":
                assert row[6] == "" and at(row[1]) < at(data["first"][1])
            hashed = method == "hash" or (
                method == "auto" and op == "ne" and version >= 6 and when != "initial")
            ops = Counter(n[1] for n in nodes)
            assert ops["Hash Join"] == int(hashed)
            assert ops["Distributed Cross Apply"] == int(not hashed)
            assert scans == [("IndexScan", "EntriesByBucketValidUntil", 124, 0, 2, 124),
                             ("TableScan", "Entries", 900 if hashed else 62, 0, None, 62)]


def validate(data):
    assert data["sample_columns"] == [
        "case", "issued", "sql_sha256", "version_requested", "version_reported",
        "package_requested", "package_reported", "plan", "profile", "rows_scanned",
        "deleted_rows_scanned", "result_rows", "result_sha256", "storage_scans"]
    assert data["scan_columns"] == ["node_index", "scanned_rows", "deleted_rows", "Seek Count", "rows"]
    assert data["node_columns"] == ["index", "displayName", "metadata", "child_type_and_index"]
    assert data["package_columns"] == ["name", "visible", "freeze_confirmed", "allow_gc"]
    assert data["change_columns"] == ["committed", "mutations", "affected", "sql_sha256"]
    assert data["input_hashes"] == {
        "entries": digest([inputs.ENTRY_DDL, list(inputs.ENTRIES["seed"]("base")),
                           inputs.ENTRIES["COLUMNS"], inputs.ENTRIES["PARAMS"]]),
        "events": digest([inputs.EVENT_DDL, inputs.COLUMNS, inputs.seed()]),
    }
    assert set(data["tables"]) == TARGETS and set(data["joins"]) == TARGETS - {"amd_single"}
    tables = [v["rows"] for t in data["tables"].values() for v in t.values()]
    join_groups = [v for d in data["joins"].values() for v in d["samples"].values()]
    shapes = data["shapes"]
    assert {r[7] for group in tables + join_groups for r in group} == set(shapes)
    assert all(digest(v)[:16] == k for k, v in shapes.items())
    assert sum(map(len, tables)) == 192 and sum(map(len, join_groups)) == 252
    for engine, histories in data["tables"].items():
        assert set(histories) == {"soft", "hard"}
        seen = Counter()
        for kind, history in histories.items():
            seen.update(distinct(engine, kind, history, shapes))
        expected_defaults = {"managed": {"empty": 3, "S1": 5}, "amd_single": {"S1": 8},
                             "arm_single": {"empty": 8}, "arm_paired": {"empty": 8}}
        assert seen == expected_defaults[engine]
        print(engine, "default package after changes", dict(seen))
        if engine in data["joins"]:
            joins(engine, data["joins"][engine], histories, shapes)


def unique(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    validate(json.loads((HERE / "measurements.json").read_bytes(), object_pairs_hook=unique))
    writes.validate(json.loads((HERE / "writes.json").read_bytes(), object_pairs_hook=unique))
    participants.validate(json.loads((HERE / "participants.json").read_bytes(), object_pairs_hook=unique))
    print("Validated 192 DISTINCT and 252 join PLAN/PROFILE pairs, 1440 standalone writes, "
          "228 overlaps with restorations, 90 single-row transaction statistics rows, "
          "and 960 additional participant-control commits")
