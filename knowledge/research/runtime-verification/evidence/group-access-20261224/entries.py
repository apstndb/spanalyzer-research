"""Input rows, parameter bindings and SQL for lookups after grouped UNNEST."""

from datetime import datetime, timezone

DDL = [
    "CREATE TABLE Entries (EntryId STRING(36) NOT NULL, Bucket STRING(16) NOT NULL, "
    "GroupKey STRING(32) NOT NULL, ValidUntil TIMESTAMP NOT NULL, UpdatedAt "
    "TIMESTAMP NOT NULL, Payload STRING(64) NOT NULL) PRIMARY KEY (EntryId)",
    "CREATE INDEX EntriesByBucketValid ON Entries(Bucket, ValidUntil) STORING (GroupKey, UpdatedAt)",
]
COLUMNS = ("EntryId", "Bucket", "GroupKey", "ValidUntil", "UpdatedAt", "Payload")
LOADS = {"base": (900, 62), "dense": (900, 405), "sparse": (900, 5),
         "large": (9000, 62), "scale": (9000, 620)}
# The second series holds the output cardinality at 62. Only singleton
# groups beyond the original 124 qualifying rows enter the subquery.
FIXED = {f"q{n}": n for n in (124, 200, 300, 450, 600, 750, 900)}
VERSIONS = (4, 5, 6, 7, 8, 9)
METHODS = {"auto": "", "apply": "@{JOIN_METHOD=APPLY_JOIN}", "hash": "@{JOIN_METHOD=HASH_JOIN}"}
PARAMS = {"s1": "A", "s2": "B", "ts": datetime(2024, 1, 1, tzinfo=timezone.utc)}


def sql(method):
    if method == "hint":
        return "@{OPTIMIZER_VERSION=5} " + sql("auto")
    return """WITH dup_ids AS (
  SELECT MAX(e.UpdatedAt) AS max_upd,
         ARRAY_AGG(STRUCT(e.EntryId, e.UpdatedAt)) AS items
  FROM Entries@{FORCE_INDEX=EntriesByBucketValid} AS e
  WHERE e.Bucket IN (@s1, @s2) AND e.ValidUntil > @ts
  GROUP BY e.GroupKey HAVING COUNT(*) > 1
)
SELECT e.EntryId, e.Payload
FROM dup_ids AS d, UNNEST(d.items) AS d_item
JOIN%s Entries AS e ON e.EntryId = d_item.EntryId
WHERE d_item.UpdatedAt < d.max_upd""" % METHODS[method]


def seed(load):
    fixed = load in FIXED
    n, pairs = (900, 62) if fixed else LOADS[load]
    qualifying = FIXED.get(load, pairs * 2)
    for i in range(n):
        yield (f"e{i:06d}", "AB"[i % 2] if i < qualifying else "C",
               f"s{i:06d}" if fixed and i >= pairs * 2 else f"g{i // 2:06d}",
               datetime(2025, 1, 1, tzinfo=timezone.utc),
               datetime(2023, 1, 1 + i % 2, tzinfo=timezone.utc), f"v{i:06d}")


def expected(load):
    pairs = 62 if load in FIXED else LOADS[load][1]
    return [[f"e{i:06d}", f"v{i:06d}"] for i in range(0, pairs * 2, 2)]


def queries(load):
    for method in METHODS:
        for version in VERSIONS:
            yield method, version, sql(method)
    if load in FIXED:
        yield "hint", 5, sql("hint")
