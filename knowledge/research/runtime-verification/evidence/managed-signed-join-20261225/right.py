"""SELECT-only controls: the sign predicate names only the right side, whose stored zero is positive.

Usage: right.py omni IMAGE OUT.jsonl
       right.py managed --database PATH --owner-token TOKEN --out OUT.jsonl   (after normal.py, in the same database)
No stored right-side value satisfies the predicate, so every correct result is empty.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path

import signed
from signed import HINTS, IEEE, LEFT, RIGHT, VERSIONS, ask, now, probe, seed

RIGHT_ONLY = IEEE.format("r.F")


def cases():
    for kind in ("auto", "apply", "apply_batch", "apply_row"):
        at = f"@{{JOIN_METHOD={HINTS[kind]}}}" if HINTS[kind] else ""
        for label, where, versions in (("right", RIGHT_ONLY, VERSIONS), ("right_if_id", f"IF(r.Id > 0, {RIGHT_ONLY}, FALSE)", ["9"])):
            for v in versions:
                yield f"{label} {kind} v{v}", f"SELECT l.Id, r.Id FROM L l JOIN{at} R r ON l.F = r.F WHERE {where}", v


def run(db, emit):
    rows = db.rows("SELECT Id, IEEE_DIVIDE(1.0, F) FROM R@{FORCE_INDEX=_BASE_TABLE} ORDER BY Id")
    probe.need(rows == [["1", "Infinity"], ["3", 0.5]], "R must hold only positive values", rows)
    emit(series="stored", case="R right", rows=rows)
    todo = list(cases())
    with ThreadPoolExecutor(4) as pool:
        for (case, sql, v), got in zip(todo, pool.map(lambda c: ask(db, c[1], c[2]), todo)):
            emit(series="right", case=case, sql=sql, version=v, **got)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="target", required=True)
    local, managed = commands.add_parser("omni"), commands.add_parser("managed")
    local.add_argument("image")
    local.add_argument("out", type=Path)
    managed.add_argument("--database", required=True)
    managed.add_argument("--owner-token", required=True)
    managed.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    with open(args.out, "x") as file:
        def emit(**row):
            file.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
            file.flush()
        header = {"series": "run", "case": "start", "at": now(), "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
        if args.target == "omni":
            with probe.Server(args.image) as server:
                emit(**header, runtime=server.runtime)
                db = server.database("signs", [f"CREATE TABLE {t} (Id INT64 NOT NULL, F FLOAT64, G FLOAT32) PRIMARY KEY (Id)" for t in "LR"])
                for t, values in (("L", LEFT), ("R", RIGHT)):
                    seed(db, t, ["Id", "F", "G"], [(i, f, f) for i, f in values])
                run(db, emit)
        else:
            server = signed.ManagedServer(args.database)
            server.guard(args.owner_token)
            emit(**header, runtime={"service": "managed Spanner"})
            run(server.open(), emit)
        emit(series="run", case="complete", at=now())
    print("complete")


if __name__ == "__main__":
    main()
