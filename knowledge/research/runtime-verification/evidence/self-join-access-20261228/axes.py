"""Reproduce the 15 ordered query pairs, Visit seed commits and additive DDL.

Run with a new output directory to write the three inputs without contacting a
database. The same SQL may occur in more than one pair. Keep both executions.
"""
import argparse
import hashlib
import json
from pathlib import Path

from cases import HOT, INDEX, TABLE, seed, statement

VERSIONS = tuple(range(3, 10))
AXES = (("baseline", "sql_only"), ("ddl_only", "sql_and_ddl"))
CHECK = "SELECT Id,Tenant,Tick,Score FROM Visit@{FORCE_INDEX=_BASE_TABLE} ORDER BY Id"

# Label, left-side interval, baseline (predicate, method), candidate.
PAIRS = (
    ("hot", 0, 104, ("residual", "auto"), ("residual", "hash")),
    ("bounded", 0, 104, ("delta", "auto"), ("window", "auto")),
    *(
        (f"left-{size}", 0, size, ("left", "auto"), ("left", "hash"))
        for size in (82, 104, 188)
    ),
    ("left-cold", HOT, 104, ("left", "auto"), ("left", "hash")),
    *(
        (f"residual-{size}", 0, size, ("residual", "auto"), ("residual", "hash"))
        for size in (82, 188, 24, 44)
    ),
    ("residual-cold", HOT, 104, ("residual", "auto"), ("residual", "hash")),
    *(
        (kind + "-join", 0, 104, (kind, "hash"), (kind, "apply"))
        for kind in ("residual", "left", "delta", "window")
    ),
)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def workload():
    """Each pair uses the same binding set and ordered output on both schemas."""
    for label, start, size, baseline, candidate in PAIRS:
        yield {
            "case_id": label,
            "baseline_sql": statement(baseline[0], start, size, baseline[1]),
            "candidate_sql": statement(candidate[0], start, size, candidate[1]),
            "bindings": {},
        }


def cells():
    """Yield the phase, pair ordinal, label, axis, requested version and SQL."""
    for phase, axes in enumerate(AXES):
        for number, pair in enumerate(workload(), 1):
            for version in VERSIONS:
                for axis, side in zip(axes, ("baseline_sql", "candidate_sql")):
                    yield phase, number, pair["case_id"], axis, version, pair[side]


def inputs():
    data = seed()
    insert = "INSERT INTO Visit(Id,Tenant,Tick,Score) VALUES "
    commits = [
        [insert + ",".join(map(str, data[i:i + 1024]))]
        for i in range(0, len(data), 1024)
    ]
    fixture = dict(version="v1alpha1", ddl=[TABLE], seed_commits=commits,
                   analyze=True, seed_check={"sql": CHECK})
    pairs = dict(version="v1alpha1", pairs=list(workload()))
    return {
        "fixture.json": json.dumps(fixture, indent=2),
        "pairs.json": json.dumps(pairs, indent=2),
        "add.sql": INDEX + ";\n",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the three inputs")
    target = parser.parse_args().output
    target.mkdir()
    for name, text in inputs().items():
        (target / name).write_bytes(text.encode("utf-8"))
        print(sha(text), name)
