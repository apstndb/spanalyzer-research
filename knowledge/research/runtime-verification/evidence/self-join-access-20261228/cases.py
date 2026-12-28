"""Deterministic inputs and an independent check for the aggregate row."""
from collections import defaultdict
from functools import cache
import hashlib
import json

TABLE = "CREATE TABLE Visit (Id INT64 NOT NULL, Tenant INT64 NOT NULL, Tick INT64 NOT NULL, Score INT64 NOT NULL) PRIMARY KEY(Id)"
INDEX = "CREATE INDEX ByTenantTick ON Visit(Tenant, Tick) STORING (Score)"
COLUMNS = ["Id", "Tenant", "Tick", "Score"]
N = 8192
HOT = 2048
METHODS = {"auto": "", "hash": "@{JOIN_METHOD=HASH_JOIN}", "apply": "@{JOIN_METHOD=APPLY_JOIN}"}
PREDICATES = {
    "residual": "b.Score > a.Score",
    "window": "b.Tick > a.Tick AND b.Tick <= a.Tick + 4",
    "left": "b.Score > a.Score",
    "delta": "b.Tick - a.Tick BETWEEN 1 AND 4",
}


def seed():
    return [(i, 0 if i < HOT else 1 + (i - HOT) // 4, i, i * 47 % 113) for i in range(N)]


def seed_digest():
    return hashlib.sha256(json.dumps(seed(), separators=(",", ":")).encode()).hexdigest()


def statement(kind, start, size, method):
    assert kind in PREDICATES and 0 <= start < start + size <= N
    join = "LEFT JOIN" if kind == "left" else "JOIN"
    return f"""SELECT COUNT(*) AS Pairs, COALESCE(SUM(a.Id), 0) AS Lhs, COALESCE(SUM(b.Id), 0) AS Rhs
FROM Visit AS a
{join}{METHODS[method]} Visit AS b ON a.Tenant = b.Tenant AND {PREDICATES[kind]}
WHERE a.Id >= {start} AND a.Id < {start + size}"""


@cache
def expected(kind, start, size):
    data = seed()
    buckets = defaultdict(list)
    for row in data:
        buckets[row[1]].append(row)
    count = left = right = 0
    for a, tenant, t, x in data[start:start + size]:
        matched = False
        for b, _, u, y in buckets[tenant]:
            keep = y > x if kind in ("residual", "left") else t < u <= t + 4
            if keep:
                matched = True
                count += 1
                left += a
                right += b
        if kind == "left" and not matched:
            count += 1
            left += a
    return [[count, left, right]]


def matrix(phase):
    """Apply the same 108 conditions to each schema."""
    assert phase in (0, 1)
    for version in range(3, 10):
        for kind in ("residual", "left"):
            for start, size in ((0, 82), (0, 104), (0, 188), (HOT, 104)):
                yield kind, start, size, "auto", version
        for size in (24, 44):
            yield "residual", 0, size, "auto", version
        for kind in ("window", "delta"):
            yield kind, 0, 104, "auto", version
    for version in (4, 6, 9):
        for kind in ("residual", "left", "window", "delta"):
            for method in ("hash", "apply"):
                yield kind, 0, 104, method, version
