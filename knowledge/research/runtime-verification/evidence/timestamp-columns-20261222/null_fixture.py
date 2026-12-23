"""One insert, no updates. The commit timestamp is represented by c."""
from datetime import datetime, timezone

SIZE = 4096
OLD = datetime(2026, 1, 1, tzinfo=timezone.utc)
RATES = ("D0", "D1", "D2", "D3", "D4", "Opposite", "Mixed", "Earlier")
COLUMNS = ("Id", "CreatedAt", "UpdatedAt", *RATES, "Payload")


def ddl():
    timestamps = [n + " TIMESTAMP" + (" NOT NULL" if n in ("CreatedAt", "UpdatedAt") else "")
                  + " OPTIONS (allow_commit_timestamp=true)" for n in COLUMNS[1:-1]]
    return ("CREATE TABLE Density (Id INT64 NOT NULL, " + ", ".join(timestamps)
            + ", Payload BYTES(64) NOT NULL) PRIMARY KEY (Id)")


def seed(i, c):
    values = [c if i % 4 < k else None for k in range(5)]
    return [i, c, c, *values, c if i % 4 >= 2 else None,
            c if i % 4 < 2 else OLD, OLD, b"a" * 64]


def cases():
    for col in RATES:
        k = int(col[1:]) if col.startswith("D") else {"Opposite": 2, "Mixed": 2, "Earlier": 0}[col]
        groups = (2, 3) if col == "Opposite" else tuple(range(k))
        occupied = (0, 1, 2, 3) if col in ("Earlier", "Mixed") else groups
        lower = col + " >= @c"
        yield col, "single", lower, groups
        yield col, "first", lower + " AND UpdatedAt >= @c", groups
        yield col, "last", "UpdatedAt >= @c AND " + lower, groups
        yield col, "strict", col + " > @c", ()
        yield col, "nonnull", col + " IS NOT NULL", occupied
    yield "D2", "disjoint", "D2 >= @c AND Opposite >= @c", ()
    yield "D2", "reverse", "Opposite >= @c AND D2 >= @c", ()
    yield "D2", "either", "D2 >= @c OR Opposite >= @c", (0, 1, 2, 3)


def sql(expr, mode):
    prefix = "" if mode == "auto" else "@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=" + mode.upper() + "} "
    return (prefix + "SELECT COUNT(*), COALESCE(SUM(Id), 0), "
            "COALESCE(SUM(BYTE_LENGTH(Payload)), 0) FROM Density WHERE " + expr)
