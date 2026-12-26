"""Replay every condition of run.py and extra.py on one empty managed GoogleSQL database.

Usage: managed.py TOKEN OUT_DIR < DATABASE_PATH      managed.py --list
The path arrives on stdin and is never written. TOKEN must end the database ID. Each request runs in PLAN and in PROFILE mode.
"""
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sys

import extra
import run
import signed
from signed import LEFT, now, probe, seed

HERE = Path(__file__).resolve().parent
SCHEMA = [f"CREATE TABLE {t} (Id INT64 NOT NULL, F FLOAT64, G FLOAT32) PRIMARY KEY (Id)" for t in "LR"]


def main_cases(right):
    for form, side, c, hint, v in run.cases():
        yield dict(form=form, side=side, col=c, hint=hint, version=v, sql=run.statement(form, side, c, hint),
                   expected=run.expected(side, right))


def extra_cases(right):
    for at, form, hint, v, sql in extra.cases():
        yield dict(hint_at=at, form=form, side="r", col="F", hint=hint, version=v, sql=sql, expected=run.expected("r", right))


SUITES = {"raw-managed": main_cases, "raw-extra-managed": extra_cases}


def stored(db, right):
    out = []
    for t, want in (("L", LEFT), ("R", right)):
        got = db.query(f"SELECT Id, IEEE_DIVIDE(1.0, F), IEEE_DIVIDE(1.0, G) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id")
        r = lambda f: None if f is None else ("Infinity" if math.copysign(1, f) > 0 else "-Infinity") if f == 0 else 1 / f
        probe.need(got["rows"] == [[str(i), r(f), r(f)] for i, f in sorted(want)], "stored signs", t, got["rows"])
        out.append((t, got))
    return out


def main():
    if sys.argv[1:] == ["--list"]:
        for name, cases in SUITES.items():
            print(name, 2 * sum(1 for _ in cases(run.RIGHT)), "conditions,", 4 * sum(1 for _ in cases(run.RIGHT)), "requests")
        return
    token, out = sys.argv[1], Path(sys.argv[2])
    os.umask(0o077)
    server = signed.ManagedServer(sys.stdin.readline().strip())
    server.guard(token)
    db = server.open()
    probe.need(not signed.tables(db), "the database already has tables")
    probe.need(db.ddl(*SCHEMA) is None, "schema")
    for t, rows in (("L", LEFT), ("R", run.RIGHT)):
        seed(db, t, ["Id", "F", "G"], [(i, f, f) for i, f in rows])
    files = {name: gzip.open(out / f"{name}.jsonl.gz", "xt", compresslevel=6) for name in SUITES}

    def emit(name, **row):
        files[name].write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")

    try:
        hashes = {p: hashlib.sha256((HERE / p).read_bytes()).hexdigest() for p in ("managed.py", "run.py", "extra.py", "signed.py")}
        for name in SUITES:
            emit(name, kind="start", at=now(), sources=hashes, probe_sha256=signed.PROBE_SHA256, runtime="managed")
        for c in "FG":
            sql = f"SELECT {c} + 0.0, IEEE_DIVIDE(1.0, {c} + 0.0) FROM L WHERE Id = 2"
            emit("raw-managed", kind="type", col=c, sql=sql, **run.call(db, sql, "NORMAL", "9"))
        right = list(run.RIGHT)
        for rows in ("positive", "both"):
            if rows == "both":
                seed(db, "R", ["Id", "F", "G"], [(i, f, f) for i, f in run.EXTRA])
                right = sorted(run.RIGHT + run.EXTRA)
            for name, cases in SUITES.items():
                def one(x):
                    case, mode = x
                    return dict(kind="case", seed=rows, mode=mode, **case, **run.call(db, case["sql"], mode, case["version"]))

                for t, got in stored(db, right):
                    emit(name, kind="stored", table=t, when=rows + " before", result=got)
                todo = [(c, m) for c in cases(right) for m in ("PLAN", "PROFILE")]
                with ThreadPoolExecutor(8) as pool:
                    for row in pool.map(one, todo):
                        emit(name, **row)
                for t, got in stored(db, right):
                    emit(name, kind="stored", table=t, when=rows + " after", result=got)
                print(now(), rows, name, len(todo), flush=True)
        for name in SUITES:
            emit(name, kind="complete", at=now())
    finally:
        for f in files.values():
            f.close()


if __name__ == "__main__":
    main()
