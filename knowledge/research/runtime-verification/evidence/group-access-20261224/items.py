"""Synthetic GoogleSQL fixture for active DISTINCT keys and update costs."""

from datetime import datetime, timezone

TABLE = ("CREATE TABLE Items (ItemId STRING(36) NOT NULL, RefKey STRING(20) NOT NULL, "
         "DeletedAt TIMESTAMP, IsActive BOOL AS (IF(DeletedAt IS NULL, TRUE, NULL)) STORED) "
         "PRIMARY KEY (ItemId)")
ORDINARY = "CREATE INDEX ItemsByDeletedRef ON Items(DeletedAt, RefKey)"
FILTERED = "CREATE NULL_FILTERED INDEX ItemsByActiveRef ON Items(IsActive, RefKey)"
COLUMNS = ("ItemId", "RefKey", "DeletedAt")
DELETED = datetime(2024, 1, 1, tzinfo=timezone.utc)
SQL = {
    "auto": "SELECT DISTINCT RefKey FROM Items WHERE DeletedAt IS NULL",
    "ordinary": "SELECT DISTINCT RefKey FROM Items@{FORCE_INDEX=ItemsByDeletedRef} WHERE DeletedAt IS NULL",
    "filtered": "SELECT DISTINCT RefKey FROM Items@{FORCE_INDEX=ItemsByActiveRef} WHERE IsActive = TRUE",
    "active": "SELECT DISTINCT RefKey FROM Items WHERE IsActive = TRUE",
}
VERSIONS = (4, 5, 6, 9)
# Total rows, active rows, active distinct keys, soft-delete cycles, transient rows.
LOADS = {"base": (1000, 200, 40, 0, 0), "few": (1000, 200, 2, 0, 0),
         "unique": (1000, 200, 200, 0, 0), "dense": (1000, 900, 40, 0, 0),
         "sparse": (1000, 40, 40, 0, 0), "scale": (5000, 1000, 200, 0, 0),
         "churn": (1000, 200, 40, 4, 0), "purge": (1000, 200, 40, 0, 800)}
# The six inactive controls cross inactive key count with whether those keys
# include all 40 active RefKeys (prefix r) or none (prefix z).
INACTIVE = {"shared": (40, "r"), "middle": (200, "z"), "disjoint": (800, "z"),
            "separate": (40, "z"), "overlap": (200, "r"), "common": (800, "r")}
LAYOUTS = {"base": [], "ordinary": [ORDINARY], "filtered": [FILTERED],
           "both": [ORDINARY, FILTERED]}


def seed(load):
    if load in INACTIVE:
        distinct, prefix = INACTIVE[load]
        for i, (pk, ref, deleted) in enumerate(seed("base")):
            if deleted is not None:
                ref = f"{prefix}{(i - 200) % distinct:04d}"
            yield pk, ref, deleted
        return
    n, active, distinct, _, transient = LOADS[load]
    for i in range(n):
        yield (f"i{i:06d}", f"r{i % distinct:04d}", None if i < active else DELETED)
    for i in range(transient):
        yield (f"t{i:06d}", f"r{i % distinct:04d}", None)


def expected(load):
    count = 40 if load in INACTIVE else LOADS[load][2]
    return [[f"r{i:04d}"] for i in range(count)]


def queries(load):
    if load in INACTIVE:
        for name in ("ordinary", "filtered"):
            for mode in ("default", "true", "false"):
                sql = SQL[name]
                if mode != "default":
                    sql = sql.replace("}", ", GROUPBY_SCAN_OPTIMIZATION=" + mode.upper() + "}")
                for v in (4, 9):
                    yield name + "-" + mode, v, sql
        return
    for name, sql in SQL.items():
        for v in VERSIONS:
            yield name, v, sql


UPDATE = "UPDATE Items SET DeletedAt=@d WHERE ItemId='i000000'"
CHECK = ("SELECT DeletedAt, IsActive FROM Items@{FORCE_INDEX=_BASE_TABLE} "
         "WHERE ItemId='i000000'")


def changes(load):
    """Post-insert key operations, each in one separate commit before ANALYZE."""
    _, active, _, cycles, transient = LOADS[load]
    for _ in range(cycles):
        for ts in (DELETED, None):
            yield "update", [[f"i{i:06d}", ts] for i in range(active)]
    if transient:
        yield "delete", [[f"t{i:06d}"] for i in range(transient)]


def writes():
    for layout in LAYOUTS:
        for api in ("dml", "mutation"):
            for action, value in (("remove", DELETED), ("restore", None)):
                yield f"write-{layout}-{api}-{action}", value
