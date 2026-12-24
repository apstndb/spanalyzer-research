"""Offline controls for participant counts and single-zone query routing."""

from collections import Counter
from datetime import datetime

DDL = ("CREATE TABLE Ranked (K INT64 NOT NULL, G INT64 NOT NULL, V INT64 NOT NULL, "
       "P STRING(256) NOT NULL) PRIMARY KEY(K)")
POINTS = list(range(4096, 32768, 4096))
FIXED = {"one": [7], "near": [7, 8], "far": [7, 24583],
         "local8": list(range(7, 15)), "spread8": [7 + i * 4096 for i in range(8)]}
SKEWED = {"firstseven": [*range(7, 14), 24583], "lastseven": [7, *range(24583, 24590)]}
CONTROL = "SELECT 1"
SCAN = "SELECT COUNT(*),SUM(K),SUM(V) FROM Ranked"
PAYLOAD = "SELECT K,P FROM Ranked"
SLICE = PAYLOAD + " WHERE K < 1024"
UPDATE = "UPDATE Ranked SET P=@p WHERE K IN UNNEST(@keys)"
READBACK = "SELECT K,P FROM Ranked WHERE K IN UNNEST(@keys) ORDER BY K"
STATS = ("SELECT TRANSACTION_TAG, INTERVAL_END, ATTEMPT_COUNT, COMMIT_ATTEMPT_COUNT, "
         "COMMIT_ABORT_COUNT, AVG_PARTICIPANTS, AVG_TOTAL_LATENCY_SECONDS, "
         "AVG_COMMIT_LATENCY_SECONDS, AVG_BYTES FROM SPANNER_SYS.TXN_STATS_TOP_MINUTE "
         "WHERE STARTS_WITH(TRANSACTION_TAG, 'pair_') ORDER BY TRANSACTION_TAG, INTERVAL_END")
STAGES = ["earlya", "divideda", "latea", "lateb"]
SUMMARY_FIELDS = ["finish", "attempts", "commits", "aborts", "participants",
                  "latency", "commit_seconds", "bytes"]
COMMIT_FIELDS = ["commit", "attempts", "mutations", "us", "readback"]


def seed():
    for k in range(32768):
        yield [k, k % 29, k * 37 % 99991, "s" * 128]


def keys(trial):
    if trial == "forward":
        return FIXED
    return FIXED | SKEWED


def validate_routing(data):
    # Raw queryStats string, node remote-call totals and Scan execution count.
    epochs = [(f"pair{i}", h) for i in range(3) for h in ("a", "b")]
    stages = [("plain", "a"), ("single", "a")] + epochs
    assert [tuple(r[:2]) for r in data["scans"]] == stages
    for stage, _, raw, calls, executions in data["scans"]:
        if stage == "plain":
            assert raw == "0/0" and sum(calls) == 0 and executions == [1]
        else:
            assert raw == "8/8" and sum(calls) == 8 and executions == [8]
    assert [tuple(r[:2]) for r in data["rx"]] == stages[1:]
    for _, server, rx in data["rx"]:
        assert set(rx) == {"control", "all", "slice", "payload"}
        assert all(len(v) == 3 and min(v) >= 0 for v in rx.values())
        if server == "b":
            assert max(rx["control"]) < min(rx["slice"])
            assert max(rx["slice"]) < min(rx["payload"])
        else:
            assert max(rx["payload"]) < 100000


def validate_commits(name, data):
    seen = set()
    for stage in STAGES:
        for label, ids in keys(name).items():
            times = []
            for api in ("dml", "mutation"):
                tag = f"pair_{stage}_{api}_{label}"
                rows = data["writes"][tag]
                assert len(rows) == 10
                seq = []
                for commit, attempts, units, elapsed, readback in rows:
                    t = datetime.fromisoformat(commit.replace("Z", "+00:00"))
                    assert t.utcoffset() is not None and t not in seen
                    seen.add(t)
                    assert attempts == 1 and units == 2 * len(ids) and readback is True
                    assert type(elapsed) is int and elapsed > 0
                    seq.append(t)
                times.append(seq)
            assert all(a < b for a, b in zip(*times, strict=True))
    assert len(seen) == 80 * len(keys(name)) == 10 * len(data["writes"])


def validate_stats(name, data):
    stats = data["stats"]
    assert set(stats) == ({"a"} if name == "forward" else {"a", "b"})
    assert stats["a"] == stats.get("b", stats["a"])
    expected = {tag for tag in data["writes"] if "_dml_" in tag or "_lateb_" in tag}
    assert Counter(r[0] for r in stats["a"]) == Counter(expected)
    for tag, finish, trials, commits, aborts, parts, latency, commit, size in stats["a"]:
        assert datetime.fromisoformat(finish.replace("Z", "+00:00")).utcoffset() is not None
        assert (trials, commits, aborts) == (10, 10, 0)
        _, stage, api, key = tag.split("_")
        n = len(keys(name)[key])
        ranges = {k // 4096 for k in keys(name)[key]}
        assert parts == (1 if stage == "earlya" else len(ranges))
        assert latency >= commit > 0
        if api == "mutation":
            assert size == 152 * n
        elif parts == 1:
            assert size == 0
        elif key in SKEWED:
            # Same row count, two touched ranges and a 7:1 or 1:7 distribution.
            assert 152 <= size <= 1064
        else:
            assert (parts, size) in ((2, 152), (8, 1064))


def validate(archive):
    assert archive["commit_fields"] == COMMIT_FIELDS
    assert archive["stat_fields"] == ["tag", *SUMMARY_FIELDS]
    assert set(archive["trials"]) == {"forward", "reverse"}
    for name, data in archive["trials"].items():
        expected = STAGES if name == "forward" else STAGES[:2] + STAGES[2:][::-1]
        assert data["stage_order"] == expected
        validate_commits(name, data)
        validate_stats(name, data)
        validate_routing(data)
        print(name, "tagged commits", 10 * len(data["writes"]), "visible tags",
              len(data["stats"]["a"]))
