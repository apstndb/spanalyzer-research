"""GoogleSQL fixtures for the optimizer path comparisons."""
from datetime import datetime, timedelta, timezone

DDL = [
    "CREATE TABLE Orders (OrderId STRING(36) NOT NULL, TenantId STRING(32) NOT NULL, GroupId STRING(32) NOT NULL, FlagA STRING(1) NOT NULL, FlagB STRING(1) NOT NULL, Done STRING(1) NOT NULL, CreatedAt TIMESTAMP NOT NULL) PRIMARY KEY (OrderId)",
    "CREATE INDEX OrdersByFlags ON Orders(FlagA, FlagB, Done, CreatedAt)",
    "CREATE TABLE Versions (TenantId STRING(32) NOT NULL, GroupId STRING(32) NOT NULL, StartAt TIMESTAMP NOT NULL, EndAt TIMESTAMP NOT NULL, CreatedAt TIMESTAMP, DeletedAt TIMESTAMP, Payload STRING(64) NOT NULL) PRIMARY KEY (TenantId, GroupId, StartAt)",
    "CREATE INDEX VersionsByStartAt ON Versions(StartAt)",
    "CREATE TABLE Details (TenantId STRING(32) NOT NULL, GroupId STRING(32) NOT NULL, StartAt TIMESTAMP NOT NULL, ItemCode STRING(8) NOT NULL, Scheme STRING(2) NOT NULL, Note STRING(64)) PRIMARY KEY (TenantId, GroupId, StartAt, ItemCode, Scheme), INTERLEAVE IN PARENT Versions ON DELETE NO ACTION",
]
COLUMNS = {
    "Orders": "OrderId TenantId GroupId FlagA FlagB Done CreatedAt".split(),
    "Versions": "TenantId GroupId StartAt EndAt CreatedAt DeletedAt Payload".split(),
    "Details": "TenantId GroupId StartAt ItemCode Scheme Note".split(),
}
# Groups, versions per group, items at the first version, schemes per item.
LOADS = {"tiny": (8, 5, 4, 8), "many": (256, 16, 8, 8),
         "deep": (16, 256, 128, 8), "dense": (256, 16, 32, 2),
         "wide": (8, 32, 64, 64), "s08": (8, 32, 64, 8),
         "s16": (8, 32, 64, 16), "s32": (8, 32, 64, 32),
         "balanced": (8, 32, 1024, 4)}
START = datetime(2020, 1, 1, tzinfo=timezone.utc)
FUTURE = datetime(2099, 1, 1, tzinfo=timezone.utc)


def seed(load):
    groups, history, items, schemes = LOADS[load]
    tables = {t: [] for t in COLUMNS}
    for g in range(groups):
        tenant, key = f"t{g % 4}", f"g{g:05}"
        tables["Orders"].append([f"o{g:05}", tenant, key, "0" if g % 8 == 0 else "1",
                                 "0" if g % 8 == 1 else "1", "1" if g % 8 == 2 else "0",
                                 START + timedelta(hours=g // 4)])
        for v in range(history):
            at = START + timedelta(hours=v)
            start = at if v != history-1 else FUTURE
            created = None if v == history-2 else at
            last = v == history-3
            end = at + timedelta(days=1) if last and g % 8 == 3 else FUTURE + timedelta(days=100)
            deleted = at if last and g % 8 == 4 else None
            tables["Versions"].append([tenant, key, start, end, created, deleted, f"p{g}:{v}"])
        for item in range(items):
            for scheme in range(schemes):
                tables["Details"].append([tenant, key, START, f"i{item:05}", f"{scheme:02}", "payload"])
    return tables


APPLY = """SELECT o.OrderId, d.ItemCode
FROM Orders@{FORCE_INDEX=OrdersByFlags} AS o LEFT JOIN@{JOIN_METHOD=APPLY_JOIN} Details AS d
ON d.TenantId = o.TenantId AND d.GroupId = o.GroupId AND d.StartAt = @start_at
AND ((d.Scheme = @s1 AND o.FlagA = '1') OR (d.Scheme = @s2 AND o.FlagB = '1'))
WHERE o.FlagA = '1' AND o.FlagB = '1' AND o.Done = '0'"""
FLAGS = "FlagA = '1' AND FlagB = '1' AND Done = '0'"
SOURCE = "Orders@{FORCE_INDEX=OrdersByFlags}"
TOP = f"SELECT OrderId, CreatedAt FROM {SOURCE} WHERE {FLAGS} ORDER BY CreatedAt, OrderId LIMIT @lim"
PIPE = f"FROM {SOURCE} |> WHERE {FLAGS} |> ORDER BY CreatedAt, OrderId |> LIMIT @lim |> SELECT OrderId, CreatedAt"
REUSE = "SELECT t.OrderId FROM TopKeys AS t UNION ALL SELECT o.OrderId FROM TopKeys AS t JOIN Orders AS o ON o.OrderId = t.OrderId WHERE o.FlagA = '1'"
JOIN = "SELECT o.OrderId FROM TopKeys AS t JOIN Orders AS o ON o.OrderId = t.OrderId WHERE o.FlagA = '1'"
STRUCT = "STRUCT(TenantId, GroupId, Payload, EndAt, DeletedAt)"
GROUP = """SELECT latest.TenantId, latest.GroupId, latest.Payload FROM (
  SELECT %s AS latest FROM Versions WHERE StartAt <= CURRENT_TIMESTAMP() AND CreatedAt IS NOT NULL
  GROUP BY TenantId, GroupId)
WHERE latest.EndAt > CURRENT_TIMESTAMP() AND latest.DeletedAt IS NULL"""
SUB = """SELECT AS STRUCT v.StartAt, v.Payload, v.EndAt, v.DeletedAt FROM Versions AS v
    WHERE v.TenantId = o.TenantId AND v.GroupId = o.GroupId
      AND v.StartAt <= CURRENT_TIMESTAMP() AND v.CreatedAt IS NOT NULL ORDER BY v.CreatedAt DESC LIMIT 1"""


def cases():
    args = dict(start_at=START, s1="00", s2="01")
    yield "apply", APPLY, args
    yield "bound_item", APPLY.replace("AND ((", "AND d.ItemCode='i00000' AND (("), args
    yield "same_scheme", APPLY, dict(args, s2="00")
    yield "absent_scheme", APPLY, dict(args, s1="98", s2="99")
    yield "array", GROUP % f"ARRAY_AGG({STRUCT} ORDER BY CreatedAt DESC LIMIT 1)[SAFE_OFFSET(0)]", {}
    yield "any", GROUP % f"ANY_VALUE({STRUCT} HAVING MAX CreatedAt)", {}
    yield "correlated", f"""SELECT TenantId, GroupId, latest.Payload FROM (
        SELECT o.TenantId, o.GroupId, ({SUB}) AS latest FROM Orders AS o)
        WHERE latest.EndAt > CURRENT_TIMESTAMP() AND latest.DeletedAt IS NULL""", {}
    # Separate workload. The matching orders skip some groups and have no validity filter.
    yield "subset", f"""SELECT o.OrderId, ({SUB.replace(', v.EndAt, v.DeletedAt', '')}).Payload AS LatestPayload
        FROM {SOURCE} AS o WHERE o.FlagA = '1' AND o.FlagB = '1' AND o.Done = '0'""", {}
    lim = {"lim": 5}
    yield "ordered", f"SELECT OrderId FROM ({TOP})", lim
    yield "ordered_pipe", PIPE + " |> SELECT OrderId", lim
    yield "unordered", f"SELECT OrderId FROM {SOURCE} WHERE {FLAGS} LIMIT @lim", lim
    yield "unordered_pipe", f"FROM {SOURCE} |> WHERE {FLAGS} |> LIMIT @lim |> SELECT OrderId", lim
    yield "single", f"WITH TopKeys AS ({TOP}) SELECT OrderId FROM TopKeys", lim
    yield "shared", f"WITH TopKeys AS ({TOP}) {REUSE}", lim
    yield "shared_pipe", f"WITH TopKeys AS ({PIPE}) {REUSE}", lim
    yield "duplicate", REUSE.replace("TopKeys AS t", f"({TOP}) AS t"), lim
    yield "join", f"WITH TopKeys AS ({TOP}) {JOIN}", lim
    yield "left_apply", f"WITH TopKeys AS ({TOP}) " + JOIN.replace("JOIN ", "JOIN@{JOIN_METHOD=APPLY_JOIN} "), lim
    yield "right_apply", f"""WITH TopKeys AS ({TOP}) SELECT o.OrderId FROM Orders AS o
        JOIN@{{JOIN_METHOD=APPLY_JOIN}} TopKeys AS t ON o.OrderId=t.OrderId WHERE o.FlagA='1'""", lim
