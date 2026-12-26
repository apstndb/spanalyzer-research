"""Supplement for one image: statement-level hints, and which part of the LIMIT rewrite rejects a forced batch.

Usage: extra.py IMAGE OUT.jsonl.gz      FLOAT64 F and the right-side sign predicate only.
"""
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys

import run
from run import EXTRA, HINTS, LEFT, RIGHT, call, expected
from signed import FORMS, IEEE, now, probe, seed

SIGN = IEEE.format("r.F")
R_LIMIT = "SELECT l.Id, r.Id FROM L l JOIN (SELECT * FROM R r WHERE {p} LIMIT 1000000) r ON l.{c} = r.{c}"
STATEMENT = {"baseline": FORMS["inner"], "inequalities_reversed": FORMS["w_range"], "plus_right": FORMS["w_expr"],
             "plus_left": FORMS["w_expr_left"], "limit": R_LIMIT}
JOIN = {"filter_limit": "SELECT l.Id, r.Id FROM L l JOIN{at} (SELECT * FROM R WHERE IEEE_DIVIDE(1.0, F) < 0 LIMIT 1000000) r ON l.F = r.F",
        "filter_only": "SELECT l.Id, r.Id FROM L l JOIN{at} (SELECT * FROM R WHERE IEEE_DIVIDE(1.0, F) < 0) r ON l.F = r.F",
        "limit_outer_filter": "SELECT l.Id, r.Id FROM L l JOIN{at} (SELECT * FROM R LIMIT 1000000) r ON l.F = r.F WHERE " + SIGN}


def cases():
    for v in "4569":
        for form, sql in STATEMENT.items():
            for hint in ("auto", "apply", "hash", "merge"):
                yield "statement", form, hint, v, (f"@{{JOIN_METHOD={HINTS[hint]}}} " if HINTS[hint] else "") + sql.format(c="F", p=SIGN)
        for form, sql in JOIN.items():
            for hint in HINTS:
                yield "join", form, hint, v, sql.format(at=f"@{{JOIN_METHOD={HINTS[hint]}}}" if HINTS[hint] else "")


def main():
    image, out = sys.argv[1:]
    os.umask(0o077)
    with gzip.open(out, "xt", compresslevel=6) as file:
        def emit(**row):
            file.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
        with probe.Server(image) as server:
            sha = lambda name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            emit(kind="start", at=now(), extra_sha256=sha("extra.py"), run_sha256=sha("run.py"), signed_sha256=sha("signed.py"),
                 runtime=server.runtime, binding=server.binding)
            db = server.database("signs", [f"CREATE TABLE {t} (Id INT64 NOT NULL, F FLOAT64, G FLOAT32) PRIMARY KEY (Id)" for t in "LR"])
            for t, rows in (("L", LEFT), ("R", RIGHT)):
                seed(db, t, ["Id", "F", "G"], [(i, f, f) for i, f in rows])
            right = RIGHT
            for name in ("positive", "both"):
                if name == "both":
                    seed(db, "R", ["Id", "F", "G"], [(i, f, f) for i, f in EXTRA])
                    right = sorted(RIGHT + EXTRA)
                for t in "LR":
                    emit(kind="stored", table=t, when=name, result=db.query(
                        f"SELECT Id, IEEE_DIVIDE(1.0, F), IEEE_DIVIDE(1.0, G) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id"))
                todo = [(*c, m) for c in cases() for m in ("PLAN", "PROFILE")]
                with ThreadPoolExecutor(4) as pool:
                    def one(x):
                        at, form, hint, v, sql, mode = x
                        return dict(kind="case", seed=name, hint_at=at, form=form, side="r", col="F", hint=hint, version=v, mode=mode,
                                    sql=sql, expected=expected("r", right), **call(db, sql, mode, v))
                    for row in pool.map(one, todo):
                        emit(**row)
                print(now(), name, len(todo), flush=True)
            emit(kind="complete", at=now())
        print("container removed", flush=True)


if __name__ == "__main__":
    main()
