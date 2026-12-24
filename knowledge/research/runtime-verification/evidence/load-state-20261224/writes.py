"""Recreate the single-row writes and lock controls and check the recorded counters."""

from collections import Counter
from datetime import datetime
from statistics import median

DDL = [
    "CREATE TABLE Parents (Id INT64 NOT NULL) PRIMARY KEY (Id)",
    "CREATE TABLE Items (Id INT64 NOT NULL, Pid INT64 NOT NULL, RefKey INT64 NOT NULL, "
    "A STRING(50) NOT NULL, B STRING(50) NOT NULL, DeletedAt TIMESTAMP, "
    "IsActive BOOL AS (IF(DeletedAt IS NULL, TRUE, NULL)) STORED) PRIMARY KEY (Id)",
    "CREATE INDEX ByRef ON Items(RefKey) STORING (A, B)",
    "CREATE NULL_FILTERED INDEX ItemsByActive ON Items(IsActive, RefKey)",
    "ALTER TABLE Items ADD CONSTRAINT Link FOREIGN KEY (Pid) REFERENCES Parents(Id)",
]
LAYOUTS = {"base": 2, "stored": 3, "active": 4, "fk": 5}
FIELDS = ["Id", "Pid", "RefKey", "A", "B", "DeletedAt"]
DELETION = "2024-01-01T00:00:00Z"
UPDATES = {
    "partial": (["A"], ["v"]),
    "both": (["A", "B"], ["v", "v"]),
    "move": (["RefKey"], [5000]),
    "flag": (["DeletedAt"], [DELETION]),
    "link": (["Pid"], [2]),
    "all": (FIELDS[1:], [2, 5000, "v", "v", DELETION]),
}
DML = {"base": [2, 3, 2, 3, 2, 7], "stored": [4, 6, 6, 3, 2, 11],
       "active": [4, 6, 8, 4, 2, 12], "fk": [4, 6, 8, 4, 4, 14]}
READS = {
    "baseA": ("SELECT A FROM Items@{FORCE_INDEX=_BASE_TABLE} WHERE Id=1", "u", ["partial", "flag"]),
    "other": ("SELECT A FROM Items@{FORCE_INDEX=_BASE_TABLE} WHERE Id=2", "u", ["partial"]),
    "parent": ("SELECT Id FROM Parents WHERE Id=2", 2, ["link"]),
    "refA": ("SELECT A FROM Items@{FORCE_INDEX=ByRef} WHERE RefKey=1 AND Id=1", "u",
             ["partial", "both", "move", "flag"]),
    "refB": ("SELECT B FROM Items@{FORCE_INDEX=ByRef} WHERE RefKey=1 AND Id=1", "u",
             ["partial", "both"]),
    "active": ("SELECT Id FROM Items@{FORCE_INDEX=ItemsByActive} "
               "WHERE IsActive=TRUE AND RefKey=1 AND Id=1", 1, ["flag", "partial"]),
}
PENDING = {("baseA", "partial"), ("refA", "partial"), ("refA", "both"), ("refA", "move"),
           ("refB", "both"), ("active", "flag")}
COLUMNS = ["TRANSACTION_TAG", "INTERVAL_END", "ATTEMPT_COUNT", "COMMIT_ATTEMPT_COUNT",
           "COMMIT_ABORT_COUNT", "AVG_PARTICIPANTS", "AVG_TOTAL_LATENCY_SECONDS",
           "AVG_COMMIT_LATENCY_SECONDS", "AVG_BYTES"]
STATS_SQL = ("SELECT " + ",".join(COLUMNS) + " FROM SPANNER_SYS.TXN_STATS_TOP_MINUTE "
             "WHERE STARTS_WITH(TRANSACTION_TAG, 'work_')")
OMITTED = {"work_mutation_" + k for k in ["base_partial", "base_both", "base_move", "base_link",
                                          "stored_link", "active_link"]}


def seed(i):
    return [i, 1, i, "u", "u", None]


def image(key, direction):
    row = seed(1)
    if direction == "out":
        for col, value in zip(*UPDATES[key], strict=True):
            row[FIELDS.index(col)] = value
    return row + [True if row[-1] is None else None]


def statements(key, direction):
    """Return the parameterized DML, bound values and Mutation API column/value pairs."""
    columns = UPDATES[key][0]
    names = [f"p{i}" for i in range(len(columns))]
    values = [image(key, direction)[FIELDS.index(c)] for c in columns]
    assignments = ", ".join(f"{c}=@{p}" for c, p in zip(columns, names, strict=True))
    return ("UPDATE Items SET " + assignments + " WHERE Id=1", dict(zip(names, values, strict=True)),
            (["Id", *columns], [1, *values]))


def count(layout, api, key):
    return DML[layout][list(UPDATES).index(key)] + int(api == "mutation" and key in ("flag", "all"))


def lock_cases():
    for layout, length in LAYOUTS.items():
        for view, (_, _, keys) in READS.items():
            if (view in ("refA", "refB") and length < 3) or (view == "active" and length < 4):
                continue
            for key in keys:
                for trial in range(3):
                    yield layout, view, key, trial


def tags():
    return {f"work_{a}_{n}_{k}": (n, a, k)
            for n in LAYOUTS for k in UPDATES for a in ("dml", "mutation")}


def committed(timestamp):
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def check_commit(row, expected, times):
    at, units, total, commit = row
    t = committed(at)
    assert t.utcoffset() is not None and t not in times
    times.add(t)
    assert type(units) is int and units == expected
    assert type(total) is int and type(commit) is int and total >= commit > 0


def check_locks(data, times):
    assert len(data) == 114
    seen = set()
    waits = Counter()
    for layout, view, key, trial, read, after, out, back, pending, release, released, delta in data:
        seen.add((layout, view, key, trial))
        assert read == [READS[view][1]] and after == image(key, "out")
        for tx in (out, back):
            check_commit(tx, count(layout, "mutation", key), times)
        assert committed(out[0]) < committed(back[0])
        # Three elapsed times were rounded independently to the nearest microsecond.
        assert released >= release >= 550000 and abs(out[3] - release - delta) <= 1
        assert pending is ((view, key) in PENDING)
        assert pending is (delta > 0)
        waits[pending] += 1
    assert seen == set(lock_cases()) and waits == {True: 54, False: 60}


def check_stats(engine, data):
    observed = set()
    for tag, end, attempts, commits, aborts, parts, total, commit, size in data:
        assert tag not in observed and datetime.fromisoformat(end).utcoffset() is not None
        observed.add(tag)
        assert (attempts, commits, aborts) == (10, 10, 0)
        assert parts == 1 and total >= commit > 0
        # Six DML groups reported zero bytes. The corresponding Mutation API
        # tags had no row on this run, a different observation from zero.
        zero = engine == "arm64" and tag.replace("_dml_", "_mutation_") in OMITTED
        assert (size == 0 if zero else size > 0)
    assert observed == tags().keys() - (OMITTED if engine == "arm64" else set())


def validate(archive):
    assert archive["commit_columns"] == ["time", "mutations", "tx_us", "commit_us"]
    assert archive["stats_columns"] == COLUMNS
    assert archive["overlap_columns"] == [
        "layout", "read", "update", "trial", "selected", "after", "out", "back",
        "pending", "rollback_start_us", "rollback_end_us", "commit_end_minus_rollback_start_us"]
    assert set(archive["engines"]) == {"managed", "arm64", "amd64"}
    for engine, data in archive["engines"].items():
        times = set()
        assert data["aborts"] == 0
        assert data["indexes"] == archive["engines"]["managed"]["indexes"]
        assert set(data["indexes"]) == set(LAYOUTS)
        for layout, rows in data["indexes"].items():
            names = ["PRIMARY_KEY", "ByRef", "ItemsByActive", "IDX_Items_Pid_68C76712E25B249E"]
            assert rows == sorted(names[:LAYOUTS[layout] - 1])
        assert data["observed_managed_indexes"] == (
            None if engine == "amd64" else ["IDX_Items_Pid_68C76712E25B249E"])
        assert data["solo"].keys() == tags().keys()
        for tag, (layout, api, key) in tags().items():
            rows = data["solo"][tag]
            assert len(rows) == 10
            for i, row in enumerate(rows):
                check_commit(row, count(layout, api, key), times)
                if i % 2:
                    assert committed(rows[i - 1][0]) < committed(row[0])
        if engine == "amd64":
            # Each row image is indexed by the same trial and direction as its commit.
            assert data["readbacks"].keys() == tags().keys()
            for tag, (_, _, key) in tags().items():
                assert data["readbacks"][tag] == [image(key, d) for d in ("out", "back")] * 5
            assert len(times) == 480 and "stats" not in data and "overlap" not in data
        else:
            check_locks(data["overlap"], times)
            check_stats(engine, data["stats"])
            assert len(times) == 708
        for key in ("partial", "both"):
            for api in ("dml", "mutation"):
                rows = data["solo"][f"work_{api}_stored_{key}"]
                print(engine, "stored", key, api, "commit median ms", median(r[3] for r in rows) / 1000)
