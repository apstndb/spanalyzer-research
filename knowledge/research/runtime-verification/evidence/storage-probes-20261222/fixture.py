"""Print one replayable Mutation API insert batch per line. No database access."""

from datetime import datetime, timedelta, timezone
import json


def stamp(i):
    return str(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=15 * (i - 1)))


def email(i):
    if i % 37 == 0:
        return None
    return ("Aa" if i % 83 == 0 else "BB") + f"{i:05}@example.invalid"


def code(i):
    return ("X" if i % 50 == 0 else "Sample") + f"{i:05}"


def colour(i):
    return "red" if i % 100 == 0 else "blue"


def inputs():
    ids = range(1, 10001)
    yield "Jobs", "JobId DeletedAt ActiveToken CreatedAt", [
        [i, None, f"t{i:05}", stamp(i)] for i in ids]
    yield "Docs", "DocId Code CreatedAt Email", [
        [i, code(i), stamp(i), email(i)] for i in ids]
    for table in ("AscSeries", "DescSeries"):
        yield table, "GroupId Seq Flag Val", [
            [i, j, j % 13 == 0, 500 * i + j] for i in range(1, 21) for j in range(1, 501)]
    yield "Parents", "ParentId Note", [[i, "p"] for i in range(1, 101)]
    for table in ("StrictChildren", "LooseChildren"):
        yield table, "ParentId ChildId Val", [
            [i, j, j * 2] for i in range(1, 101) for j in range(1, 11)]
    yield "RefTypes", "TypeCode Label", [["red", "R"], ["blue", "B"]]
    for table in ("DescAuditLogs", "AscAuditLogs"):
        yield table, "TenantId CreatedAt EventId TypeCode", [
            [str(i % 10), stamp(i), f"e{i:05}", colour(i)] for i in range(1, 1001)]
    for table in ("AscFirst", "DescFirst", "DescTail"):
        yield table, "Id TypeCode", [[i, colour(i)] for i in range(1, 1001)]
    yield "DescParent", "Id", [[1]]
    yield "RefDesc", "Id PId", [[i, 1] for i in range(1, 101)]


def batches():
    groups = [("initial", table, columns, rows) for table, columns, rows in inputs()]
    # These batches precede their own contention controls, after the read sweeps.
    groups.extend([
        ("rollback", "Parents", "ParentId Note", [[i, "p"] for i in range(101, 141)]),
        ("rollback", "Counters", "Team LastSeq", [[i, 0] for i in range(300, 310)]),
        ("commit", "Parents", "ParentId Note", [[i, "p"] for i in range(141, 161)]),
        ("rmw", "Parents", "ParentId Note", [[i, "p"] for i in range(161, 171)]),
    ])
    for stage, table, columns, rows in groups:
        for start in range(0, len(rows), 1000):
            yield dict(stage=stage, table=table, columns=columns.split(),
                       offset=start, values=rows[start:start + 1000])


if __name__ == "__main__":
    for batch in batches():
        print(json.dumps(batch, separators=(",", ":")))
