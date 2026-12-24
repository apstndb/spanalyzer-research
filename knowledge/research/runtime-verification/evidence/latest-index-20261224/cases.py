"""GoogleSQL inputs for latest rows, scheme lookups and grouped lookups."""
from datetime import datetime, timedelta, timezone

# Table suffix, orders, versions per group, future starts per group.
LOADS = {
    "base": ("", 200, 5, 0),
    "medium": ("M50", 200, 50, 0),
    "deep": ("D500", 200, 500, 0),
    "future50": ("F50", 200, 50, 45),
    "future500": ("F500", 200, 500, 450),
    "wide": ("W1000", 1000, 5, 0),
    "explicit": ("K50", 200, 50, 0),
    "global": ("G50", 200, 50, 0),
}
START = datetime(2020, 1, 1, tzinfo=timezone.utc)
FUTURE = datetime(2099, 1, 1, tzinfo=timezone.utc)
COLUMNS = {
    "Orders": "OrderId TenantId GroupId FlagA FlagB Done CreatedAt".split(),
    "Versions": "TenantId GroupId StartAt EndAt CreatedAt DeletedAt Payload".split(),
    "Details": "TenantId GroupId StartAt ItemCode Scheme Note".split(),
}


def ddl(load):
    s = LOADS[load][0]
    suffix = ", StartAt" if load == "explicit" else ""
    local = "" if load == "global" else f", INTERLEAVE IN Versions{s}"
    return [
        f"CREATE TABLE Orders{s} (OrderId STRING(36) NOT NULL, TenantId STRING(32) NOT NULL, GroupId STRING(32) NOT NULL, FlagA STRING(1) NOT NULL, FlagB STRING(1) NOT NULL, Done STRING(1) NOT NULL, CreatedAt TIMESTAMP NOT NULL) PRIMARY KEY (OrderId)",
        f"CREATE INDEX OrdersByFlags{s} ON Orders{s}(FlagA, FlagB, Done, CreatedAt)",
        f"CREATE TABLE Versions{s} (TenantId STRING(32) NOT NULL, GroupId STRING(32) NOT NULL, StartAt TIMESTAMP NOT NULL, EndAt TIMESTAMP NOT NULL, CreatedAt TIMESTAMP, DeletedAt TIMESTAMP, Payload STRING(64) NOT NULL) PRIMARY KEY (TenantId, GroupId, StartAt)",
        f"CREATE NULL_FILTERED INDEX VersionsLatestDesc{s} ON Versions{s}(TenantId, GroupId, CreatedAt DESC{suffix}) STORING (EndAt, DeletedAt, Payload)",
        f"CREATE TABLE Details{s} (TenantId STRING(32) NOT NULL, GroupId STRING(32) NOT NULL, StartAt TIMESTAMP NOT NULL, ItemCode STRING(8) NOT NULL, Scheme STRING(2) NOT NULL, Note STRING(64)) PRIMARY KEY (TenantId, GroupId, StartAt, ItemCode, Scheme), INTERLEAVE IN PARENT Versions{s} ON DELETE NO ACTION",
        f"CREATE INDEX DetailsByScheme{s} ON Details{s}(TenantId, GroupId, StartAt, Scheme, ItemCode) STORING (Note){local}",
    ]


def seed(load, table):
    _, groups, depth, later = LOADS[load]
    for g in range(groups):
        key = [f"t{g % 7}", f"g{g:05}"]
        if table == "Orders":
            yield [f"o{g:05}", *key, "1" if g % 4 == 0 else "0", "1", "0",
                   START + timedelta(minutes=(g * 37) % groups)]
        elif table == "Versions":
            for v in range(depth):
                time = START if v < depth - later else FUTURE
                yield [*key, time + timedelta(minutes=v), FUTURE + timedelta(days=10),
                       START + timedelta(minutes=v) if g else None, None, f"p{g}:{v}"]
        elif table == "Details":
            for item in range(4):
                for scheme in range(32):
                    yield [*key, START, f"i{item:05}", f"{scheme:02}", "payload"]
        else:
            raise ValueError(table)


def cases(load):
    s, groups, _, _ = LOADS[load]
    drivers = groups // 4
    orders = f"Orders{s}@{{FORCE_INDEX=OrdersByFlags{s}}}"
    flags = "o.FlagA = '1' AND o.FlagB = '1' AND o.Done = '0'"
    arg = dict(lim=drivers)
    filt = "v.StartAt <= CURRENT_TIMESTAMP() AND v.CreatedAt IS NOT NULL"
    value = "ANY_VALUE(STRUCT(v.StartAt, v.Payload) HAVING MAX v.CreatedAt)"
    version_paths = {"auto": "", "base": "@{FORCE_INDEX=_BASE_TABLE}",
                     "desc": f"@{{FORCE_INDEX=VersionsLatestDesc{s}}}"}
    detail_paths = {"auto": "", "base": "@{FORCE_INDEX=_BASE_TABLE}",
                    "scheme": f"@{{FORCE_INDEX=DetailsByScheme{s}}}"}

    def correlated(path, form):
        table = f"Versions{s}{version_paths[path]}"
        tail = (f"FROM {table} AS v WHERE v.TenantId = o.TenantId AND "
                f"v.GroupId = o.GroupId AND {filt}")
        if form == "top":
            return f"(SELECT AS STRUCT v.StartAt, v.Payload {tail} ORDER BY v.CreatedAt DESC LIMIT 1)"
        return f"(SELECT {value} {tail})"

    for path in version_paths:
        for form in ("top", "max"):
            yield f"latest-{path}-{form}", (
                f"SELECT o.OrderId, {correlated(path, form)}.Payload AS LatestPayload "
                f"FROM {orders} AS o WHERE {flags} LIMIT @lim"), arg
    for v, d in (("auto", "auto"), ("auto", "base"), ("auto", "scheme"),
                 ("base", "base"), ("desc", "scheme"), ("desc", "auto")):
        sql = (f"SELECT o.OrderId, {correlated(v, 'top')}.StartAt AS LatestStart, d.ItemCode "
               f"FROM {orders} AS o LEFT JOIN@{{JOIN_METHOD=APPLY_JOIN}} Details{s}{detail_paths[d]} AS d "
               "ON d.TenantId = o.TenantId AND d.GroupId = o.GroupId AND d.StartAt = @start_at "
               "AND ((d.Scheme = @s1 AND o.FlagA = '1') OR (d.Scheme = @s2 AND o.FlagB = '1')) "
               f"WHERE {flags} LIMIT @lim")
        for arm, n in (("cut", drivers), ("full", 8 * drivers)):
            yield f"both-{v}-{d}-{arm}", sql, dict(lim=n, start_at=START, s1="00", s2="01")
    for path in ("base", "desc"):
        for kind in ("plain", "ordered", "serial"):
            order = "" if kind == "plain" else " ORDER BY TenantId, GroupId"
            batch = ", BATCH_MODE=FALSE" if kind == "serial" else ""
            for method in ("default", "stream", "hash"):
                hint = "" if method == "default" else " @{GROUP_METHOD=" + method.upper() + "_GROUP}"
                yield f"group-{path}-{kind}-{method}", (
                    f"SELECT ck.TenantId, ck.GroupId, {value}.Payload AS LatestPayload "
                    f"FROM (SELECT DISTINCT TenantId, GroupId FROM {orders} AS o WHERE {flags}{order} LIMIT @lim) AS ck "
                    f"JOIN@{{JOIN_METHOD=APPLY_JOIN{batch}}} Versions{s}{version_paths[path]} AS v "
                    f"ON v.TenantId = ck.TenantId AND v.GroupId = ck.GroupId WHERE {filt} "
                    f"GROUP{hint} BY ck.TenantId, ck.GroupId"), arg
