"""The eight deletes of the first Omni runs in NORMAL mode, so that PROFILE cannot explain a result.

Usage: normal.py omni IMAGE OUT.jsonl
       normal.py managed --database PATH --owner-token TOKEN --out OUT.jsonl   (after signed.py, in the same database)
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

import signed
from signed import LEFT, NEG, RIGHT, ask, grpc, now, probe, seed

ANTI = "SELECT l.Id FROM @T l LEFT JOIN RW r ON l.F = r.F{plus} WHERE " + NEG + " AND r.Id IS NULL"
EXISTS = "FROM @T l WHERE " + NEG + " AND NOT EXISTS (SELECT 1 FROM {r} r WHERE l.F = r.F)"


def cases():
    """(label, table, SELECT or None, DELETE, version). RW has no G column, as in the original run."""
    tables = iter(f"Y{i}" for i in range(6))
    for name, select, delete in (
            ("left_join", ANTI.format(plus=""), None), ("plus_zero", ANTI.format(plus=" + 0.0"), None),
            ("not_exists", "SELECT l.Id " + EXISTS.format(r="RW"), "DELETE " + EXISTS.format(r="RW"))):
        for v in "89":
            sql = delete or f"DELETE FROM @T d WHERE d.Id IN ({select})"
            yield f"{name} v{v}", next(tables), select, f"@{{OPTIMIZER_VERSION={v}}} " + sql, v
    yield "not_exists default", "D1", None, "DELETE " + EXISTS.format(r="R"), ""
    yield "not_exists statement hint", "D2", None, "@{JOIN_METHOD=HASH_JOIN} DELETE " + EXISTS.format(r="R"), ""


def run(db, emit, create_r):
    probe.need(type(db) is probe.Database, "a PROFILE client must not run these deletes")
    column = "(Id INT64 NOT NULL, F FLOAT64{}) PRIMARY KEY (Id)"
    names = ["RW", *(f"Y{i}" for i in range(6))]
    wide = ["D1", "D2"] + (["R"] if create_r else [])
    probe.need(db.ddl(*[f"CREATE TABLE {t} " + column.format("") for t in names],
                      *[f"CREATE TABLE {t} " + column.format(", G FLOAT32") for t in wide]) is None, "schema")
    seed(db, "RW", ["Id", "F"], RIGHT)
    if create_r:
        seed(db, "R", ["Id", "F", "G"], [(i, f, f) for i, f in RIGHT])
    else:  # signed.py added a negative zero to R at its end. Restore the first state.
        db.commit({"delete": {"table": "R", "key_set": {"keys": [{"values": [{"string_value": "2"}]}]}}})
    for t in ("R", "RW"):
        emit(series="stored", case=f"{t} normal", rows=db.rows(f"SELECT Id, IEEE_DIVIDE(1.0, F) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id"))
    for case, t, select, delete, v in cases():
        if t in wide:
            seed(db, t, ["Id", "F", "G"], [(i, f, f) for i, f in LEFT])
        else:
            seed(db, t, ["Id", "F"], LEFT)
        read = f"SELECT Id, IEEE_DIVIDE(1.0, F) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id"
        before, chosen = db.rows(read), select and ask(db, select.replace("@T", t), v)
        for sent in (1, 2, 3):
            message = None
            try:
                db.dml(delete.replace("@T", t))
                state = "OK"
            except grpc.RpcError as err:
                state, message = err.code().name, (err.details() or "")[:300]
                if state == "ABORTED" and sent < 3:
                    continue
            break
        emit(series="normal_delete", case=case, version=v, select=select, sql=delete, chosen=chosen, state=state,
             message=message, sent=sent, before=before, after=db.rows(read))
        probe.need(state in ("OK", "INVALID_ARGUMENT"), "unexpected outcome", state)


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
                run(server.database("signs", []), emit, True)
        else:
            server = signed.ManagedServer(args.database)
            server.guard(args.owner_token)
            db = server.open()
            probe.need(signed.tables(db) == {"L", "R", *(f"X{i}" for i in range(30))}, "unexpected tables")
            db.__class__ = probe.Database
            emit(**header, runtime={"service": "managed Spanner"})
            run(db, emit, False)
        emit(series="run", case="complete", at=now())
    print("complete")


if __name__ == "__main__":
    main()
