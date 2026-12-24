"""GoogleSQL fixtures for the two statistics histories and the predicate control."""

from pathlib import Path
import runpy

# Keep the original Entries rows, parameter types and bind values.
ENTRIES = runpy.run_path(str(Path(__file__).resolve().parent.parent /
                             "group-access-20261224" / "entries.py"))
ENTRY_DDL = [s.replace("EntriesByBucketValid", "EntriesByBucketValidUntil")
             for s in ENTRIES["DDL"]]
EVENT_DDL = [
    "CREATE TABLE Events (Id INT64 NOT NULL, RefKey INT64 NOT NULL, DeletedAt TIMESTAMP, "
    "IsActive BOOL AS (IF(DeletedAt IS NULL, TRUE, NULL)) STORED) PRIMARY KEY (Id)",
    "CREATE INDEX ByDeleted ON Events(DeletedAt, RefKey)",
    "CREATE NULL_FILTERED INDEX ByActive ON Events(IsActive, RefKey)",
]
COLUMNS = ("Id", "RefKey", "DeletedAt")
CHANGE = {
    "soft": "UPDATE Events SET DeletedAt = TIMESTAMP '2024-01-01T00:00:00Z' WHERE Id >= 200",
    "hard": "DELETE FROM Events WHERE Id >= 200",
}
STAGES = ("initial", "fresh", "changed-default", "stale", "changed-fresh", "old-again")
PINS = (None, 0, None, 0, 1, 0)
PATHS = {
    "auto": ("", "DeletedAt IS NULL"),
    "ordinary": ("@{FORCE_INDEX=ByDeleted}", "DeletedAt IS NULL"),
    "filtered": ("@{FORCE_INDEX=ByActive}", "IsActive=TRUE"),
    "base": ("@{FORCE_INDEX=_BASE_TABLE}", "DeletedAt IS NULL"),
}


def physical(sql, separate_name):
    # Side by side in one database, only the names for the hard-delete arm change.
    if separate_name:
        return (sql.replace("Events", "HardEvents").replace("ByDeleted", "HardByDeleted")
                .replace("ByActive", "HardByActive"))
    return sql


def seed():
    return [[i, i % 40 if i < 200 else i, None] for i in range(1000)]


def distinct(path, separate_name):
    index, predicate = PATHS[path]
    return physical(f"SELECT DISTINCT RefKey FROM Events{index} WHERE {predicate}", separate_name)


def grouped(method, operator):
    assert operator in ("<", "<>")
    sql = (ENTRIES["sql"](method).replace("EntriesByBucketValid", "EntriesByBucketValidUntil")
           .replace("d_item", "item"))
    return sql.replace("< d.max_upd", operator + " d.max_upd")


def queries():
    for version in ENTRIES["VERSIONS"]:
        for method in ("auto", "apply", "hash"):
            for name, op in (("lt", "<"), ("ne", "<>")):
                yield f"entries-{version}-{method}-{name}", version, grouped(method, op)
