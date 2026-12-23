"""Synthetic GoogleSQL inputs. Times c, u, d, p are observed commit timestamps."""

TABLES = {"EventsForward": ("CreatedAt", "UpdatedAt", "DeletedAt"),
          "EventsReverse": ("DeletedAt", "UpdatedAt", "CreatedAt")}
COLUMNS = ("Id", "CreatedAt", "UpdatedAt", "DeletedAt", "PlainAt", "Payload")
SIZE = 4096
HINTS = ("auto", "true", "false")
PHASES = ("fresh", "compacted", "touched", "recompacted")
CASES = {
    "created": "CreatedAt > @c",
    "updated": "UpdatedAt > @c",
    "deleted": "DeletedAt > @u",
    "updated_exact": "UpdatedAt >= @u",
    "updated_none": "UpdatedAt > @u",
    "created_latest": "CreatedAt > @d",
    "updated_latest": "UpdatedAt > @d",
    "deleted_latest": "DeletedAt > @d",
    "deletion_incl": "DeletedAt >= @d",
    "deletion_plus": "DeletedAt >= @plus",
    "updated_plus": "UpdatedAt >= @plus",
    "plain": "PlainAt > @d",
    "deleted_upper": "DeletedAt <= @d",
    "live": "DeletedAt IS NULL",
    "live_updated": "UpdatedAt > @c AND DeletedAt IS NULL",
    "changed_deleted": "UpdatedAt > @c AND DeletedAt > @u",
    "deleted_changed": "DeletedAt > @u AND UpdatedAt > @c",
    "older_first": "UpdatedAt > @c AND DeletedAt > @d",
    "newer_first": "DeletedAt > @d AND UpdatedAt > @c",
    "older_first_swapped": "DeletedAt > @c AND UpdatedAt > @d",
    "newer_first_swapped": "UpdatedAt > @d AND DeletedAt > @c",
    "all_three": "CreatedAt > @c AND UpdatedAt > @u AND DeletedAt > @d",
    "all_reversed": "DeletedAt > @d AND UpdatedAt > @u AND CreatedAt > @c",
    "shared": "UpdatedAt > @c AND DeletedAt > @c",
    "duplicate": "UpdatedAt > @c AND UpdatedAt > @d",
    "or": "UpdatedAt > @c OR DeletedAt > @u",
    "or_none": "UpdatedAt > @d OR DeletedAt > @d",
    "or_guarded": "UpdatedAt > @d AND (DeletedAt IS NULL OR CreatedAt > @c)",
    "plain_last": "UpdatedAt > @c AND PlainAt > @d",
    "plain_first": "PlainAt > @d AND UpdatedAt > @c",
    "upper_lower": "DeletedAt <= @d AND UpdatedAt > @c",
    "mixed": "UpdatedAt >= @u AND DeletedAt > @d",
    "mixed_reverse": "DeletedAt > @d AND UpdatedAt >= @u",
    "before_payload": "CreatedAt > @p",
    "updated_payload": "UpdatedAt > @p",
    "deleted_payload": "DeletedAt > @p",
    "payload_inclusive": "UpdatedAt >= @p",
}


def ddl(table):
    columns = [name + " TIMESTAMP" + ("" if name == "DeletedAt" else " NOT NULL")
               + " OPTIONS (allow_commit_timestamp=true)" for name in TABLES[table]]
    return (f"CREATE TABLE {table} (Id INT64 NOT NULL, " + ", ".join(columns)
            + ", PlainAt TIMESTAMP NOT NULL, Payload BYTES(64) NOT NULL) PRIMARY KEY (Id)")


def sql(table, case, hint):
    header = "" if hint == "auto" else "@{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=" + hint.upper() + "} "
    return (header + "SELECT COUNT(*), COALESCE(SUM(Id), 0), COALESCE(SUM(BYTE_LENGTH(Payload)), 0) FROM "
            + table + " WHERE " + CASES[case])


def expected(case):
    # Id runs from 0 through 4095. Enumerate the matching residues modulo four.
    groups = {
        "updated": (0, 1), "updated_exact": (0, 1), "deleted": (1, 2),
        "deletion_incl": (1, 2), "deleted_upper": (1, 2), "live": (0, 3),
        "live_updated": (0,), "changed_deleted": (1,), "deleted_changed": (1,),
        "shared": (1,), "or": (0, 1, 2), "upper_lower": (1,),
    }
    ids = [i for i in range(SIZE) if i % 4 in groups.get(case, ())]
    return [len(ids), sum(ids), 48 * len(ids)]
