"""Mirror the SELECT rewrites with the sign predicate on either join input, on one local Spanner Omni server.

Usage: run.py IMAGE OUT.jsonl.gz
Each case runs once in PLAN mode and once in PROFILE mode. Every line keeps the complete response.
"""
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sys

import signed
from signed import LEFT, VERSIONS, now, probe, seed
from probe import grpc

RIGHT = [(1, 0.0), (3, 2.0)]
EXTRA = [(2, -0.0)]
HINTS = {"auto": "", "apply": "APPLY_JOIN", "hash": "HASH_JOIN", "merge": "MERGE_JOIN",
         "apply_batch": "APPLY_JOIN,BATCH_MODE=TRUE", "apply_row": "APPLY_JOIN,BATCH_MODE=FALSE"}
EQUAL = {"baseline": "l.{c} = r.{c}", "plus_right": "l.{c} = r.{c} + 0.0", "plus_left": "l.{c} + 0.0 = r.{c}",
         "inequalities": "l.{c} >= r.{c} AND l.{c} <= r.{c}", "limit": "l.{c} = r.{c}", "if_id": "l.{c} = r.{c}"}


def statement(form, side, c, hint):
    """The join hint always follows the JOIN keyword."""
    at = f"@{{JOIN_METHOD={HINTS[hint]}}}" if HINTS[hint] else ""
    sign = f"IEEE_DIVIDE(1.0, {side}.{c}) < 0"
    left, right, where = "L l", "R r", f" WHERE {sign}"
    if form == "if_id":
        where = f" WHERE IF({side}.Id > 0, {sign}, FALSE)"
    if form == "limit":
        T = side.upper()
        inner = f"(SELECT * FROM {T} WHERE IEEE_DIVIDE(1.0, {c}) < 0 LIMIT 1000000) {side}"
        left, right, where = (inner, right, "") if side == "l" else (left, inner, "")
    return f"SELECT l.Id, r.Id FROM {left} JOIN{at} {right} ON {EQUAL[form].format(c=c)}{where}"


def expected(side, right):
    """Pairs from the seeds alone. Python compares the two zeros as equal and copysign tells them apart."""
    pairs = [(l, r) for l in LEFT for r in right if l[1] is not None and l[1] == r[1]]
    return sorted([str(l[0]), str(r[0])] for l, r in pairs if math.copysign(1, (l if side == "l" else r)[1]) < 0)


def cases():
    for form in EQUAL:
        for side in "rl":
            for c in "FG":
                for hint in HINTS:
                    for v in VERSIONS:
                        yield form, side, c, hint, v


def call(db, sql, mode, version):
    try:
        return {"result": db.query(sql, mode, version)}
    except grpc.RpcError as err:
        return {"error": err.code().name, "message": err.details() or ""}


def main():
    image, out = sys.argv[1:]
    os.umask(0o077)
    with gzip.open(out, "xt", compresslevel=6) as file:
        def emit(**row):
            file.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
        with probe.Server(image) as server:
            sha = lambda name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            emit(kind="start", at=now(), run_sha256=sha("run.py"), signed_sha256=sha("signed.py"),
                 probe_sha256=signed.PROBE_SHA256, runtime=server.runtime, binding=server.binding)
            db = server.database("signs", [f"CREATE TABLE {t} (Id INT64 NOT NULL, F FLOAT64, G FLOAT32) PRIMARY KEY (Id)" for t in "LR"])
            seed(db, "L", ["Id", "F", "G"], [(i, f, f) for i, f in LEFT])
            seed(db, "R", ["Id", "F", "G"], [(i, f, f) for i, f in RIGHT])

            def stored(when, right):
                for t, want in (("L", LEFT), ("R", right)):
                    sql = f"SELECT Id, IEEE_DIVIDE(1.0, F), IEEE_DIVIDE(1.0, G) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id"
                    got = db.query(sql)
                    r = lambda f: None if f is None else ("Infinity" if math.copysign(1, f) > 0 else "-Infinity") if f == 0 else 1 / f
                    probe.need(got["rows"] == [[str(i), r(f), r(f)] for i, f in sorted(want)], "stored signs", t, got["rows"])
                    emit(kind="stored", table=t, when=when, sql=sql, result=got)

            for c in "FG":
                sql = f"SELECT {c} + 0.0, IEEE_DIVIDE(1.0, {c} + 0.0) FROM L WHERE Id = 2"
                emit(kind="type", col=c, sql=sql, **call(db, sql, "NORMAL", "9"))
            right = list(RIGHT)
            for name in ("positive", "both"):
                if name == "both":
                    seed(db, "R", ["Id", "F", "G"], [(i, f, f) for i, f in EXTRA])
                    right = sorted(RIGHT + EXTRA)
                stored(name + " before", right)
                todo = [(*case, mode) for case in cases() for mode in ("PLAN", "PROFILE")]
                with ThreadPoolExecutor(4) as pool:
                    def one(x):
                        form, side, c, hint, v, mode = x
                        sql = statement(form, side, c, hint)
                        return dict(kind="case", seed=name, form=form, side=side, col=c, hint=hint, version=v, mode=mode,
                                    sql=sql, expected=expected(side, right), **call(db, sql, mode, v))
                    for row in pool.map(one, todo):
                        emit(**row)
                stored(name + " after", right)
                print(now(), name, len(todo), flush=True)
            emit(kind="complete", at=now())
        print("container removed", flush=True)


if __name__ == "__main__":
    main()
