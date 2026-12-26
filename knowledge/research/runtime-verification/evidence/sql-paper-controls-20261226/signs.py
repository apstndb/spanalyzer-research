"""Follow-up controls for signed zero, NaN bounds and scan partitioning on one disposable Spanner Omni server.

Usage: python3 -B signs.py IMAGE OUT.json SERIES...   (keys, group, nan, bytes)
Run it beside paper.py, which supplies the pinned client. The joins and deletes are in managed-signed-join-20261225.
"""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
import paper  # noqa: E402  installs the array-capable parameter encoder
from paper import cell, probe  # noqa: E402
from probe import counter, execution, nodes, scans  # noqa: E402

NAN = "CAST('nan' AS FLOAT64)"


def put(db, table, columns, rows):
    db.commit({"insert": {"table": table, "columns": columns,
                          "values": [{"values": [cell(v) for v in row]} for row in rows]}})


def ask(db, sql, version="", mode="NORMAL", **params):
    try:
        got = db.query(sql, mode, version, **params)
    except probe.grpc.RpcError as err:
        return {"error": err.code().name + ": " + (err.details() or "")[:200]}
    out = {"rows": sorted(got.get("rows", []), key=str)}
    if mode == "PROFILE":
        out["plan"] = sorted({n["displayName"] for n in nodes(got) if any(w in n["displayName"] for w in ("Join", "Apply"))})
        out["version"] = got["stats"]["queryStats"]["optimizer_version"]
    return out


def attempt(action):
    try:
        action()
        return "OK"
    except probe.grpc.RpcError as err:
        return err.code().name



def series_keys(server, out):
    sign = "IEEE_DIVIDE(1.0, F) < 0"
    names = [f"{o}{s}" for o in ("before", "after") for s in ("A", "D")]
    ddl = ["CREATE TABLE P (F FLOAT64 NOT NULL, N INT64) PRIMARY KEY (F)",
           "CREATE TABLE PD (F FLOAT64 NOT NULL, N INT64) PRIMARY KEY (F DESC)",
           "CREATE TABLE U (Id INT64 NOT NULL, F FLOAT64) PRIMARY KEY (Id)", "CREATE UNIQUE INDEX UF ON U(F)"]
    for n in names:
        ddl.append(f"CREATE TABLE T{n} (Id INT64 NOT NULL, F FLOAT64, S FLOAT64) PRIMARY KEY (Id)")
        if n.startswith("before"):
            ddl.append(f"CREATE INDEX I{n} ON T{n}(F{' DESC' if n[-1] == 'D' else ''}) STORING (S)")
    db = server.database("keysdb", ddl)
    add = lambda case, **k: out.append({"series": "keys", "case": case, **k})
    for t in ("P", "PD"):
        for first, second in ((-0.0, 0.0), (0.0, -0.0)):
            db.dml(f"DELETE FROM {t} WHERE TRUE")
            a, b = attempt(lambda: put(db, t, ["F", "N"], [(first, 1)])), attempt(lambda: put(db, t, ["F", "N"], [(second, 2)]))
            add(f"pk {t} first={first}", states=[a, b], rows=db.rows(f"SELECT CAST(F AS STRING), {sign}, N FROM {t} ORDER BY N"),
                lookup={z: db.rows(f"SELECT CAST(F AS STRING), N FROM {t} WHERE F = {z}") for z in ("0.0", "-0.0")})
            state = attempt(lambda: db.commit({"insert_or_update": {"table": t, "columns": ["F", "N"], "values": [
                {"values": [cell(second), cell(3)]}]}}))
            add(f"pk upsert {t} first={first} then={second}", states=[state], rows=db.rows(f"SELECT CAST(F AS STRING), N FROM {t} ORDER BY N"))
    a, b = attempt(lambda: put(db, "U", ["Id", "F"], [(1, -0.0)])), attempt(lambda: put(db, "U", ["Id", "F"], [(2, 0.0)]))
    add("unique -0 then +0", states=[a, b], rows=db.rows("SELECT Id, CAST(F AS STRING) FROM U ORDER BY Id"))
    for n in names:
        put(db, "T" + n, ["Id", "F", "S"], [(1, 0.0, 0.0), (2, -0.0, -0.0), (3, -2.0, -2.0)])
        if n.startswith("after"):
            error = db.ddl(f"CREATE INDEX I{n} ON T{n}(F{' DESC' if n[-1] == 'D' else ''}) STORING (S)")
            assert error is None, error
        for step in ("seed", "flip"):
            if step == "flip":
                db.commit({"update": {"table": "T" + n, "columns": ["Id", "F", "S"], "values": [
                    {"values": [cell(v) for v in r]} for r in ((1, -0.0, -0.0), (2, 0.0, 0.0))]}})
            read = lambda path: db.rows(f"SELECT Id, CAST(F AS STRING), CAST(S AS STRING) FROM T{n}@{{FORCE_INDEX={path}}} ORDER BY Id")
            add(f"index {n} {step}", base=read("_BASE_TABLE"), index=read("I" + n))


def series_group(server, out):
    db = server.database("groupdb", [f"CREATE TABLE {t} (Id INT64 NOT NULL, F FLOAT64) PRIMARY KEY (Id)" for t in ("PN", "NP", "P1", "N1")])
    for t, vals in (("PN", (0.0, -0.0, 2.0)), ("NP", (-0.0, 0.0, 2.0)), ("P1", (0.0,)), ("N1", (-0.0,))):
        put(db, t, ["Id", "F"], list(enumerate(vals)))
    sources = {"group": "SELECT F FROM {t} GROUP BY F", "group_hash": "SELECT F FROM {t} GROUP@{{GROUP_METHOD=HASH_GROUP}} BY F",
               "group_stream": "SELECT F FROM {t} GROUP@{{GROUP_METHOD=STREAM_GROUP}} BY F", "distinct": "SELECT DISTINCT F FROM {t}",
               "any_value": "SELECT ANY_VALUE(F) F FROM {t} GROUP BY F", "min": "SELECT MIN(F) F FROM {t} WHERE F = F AND F < 1",
               "max": "SELECT MAX(F) F FROM {t} WHERE F = F AND F < 1"}
    pairs = {"union": "SELECT F FROM {a} UNION DISTINCT SELECT F FROM {b}", "intersect": "SELECT F FROM {a} INTERSECT DISTINCT SELECT F FROM {b}",
             "except": "SELECT F FROM {a} EXCEPT DISTINCT SELECT F FROM {b}"}
    todo = [(f"{n} {t}", s.format(t=t)) for n, s in sources.items() for t in ("PN", "NP")]
    todo += [(f"{n} {a}-{b}", s.format(a=a, b=b)) for n, s in pairs.items() for a, b in (("P1", "N1"), ("N1", "P1"))]
    for case, sql in todo:
        for v in ("5", "9"):
            whole = ask(db, f"SELECT CAST(F AS STRING), IEEE_DIVIDE(1.0, F) < 0 FROM ({sql})", v)
            kept = ask(db, f"SELECT CAST(F AS STRING), IEEE_DIVIDE(1.0, F) < 0 FROM ({sql}) WHERE IEEE_DIVIDE(1.0, F) < 0", v)
            want = [r for r in whole.get("rows", []) if r[1] is True]
            out.append({"series": "group", "case": f"{case} v{v}", "all": whole.get("rows", whole.get("error")),
                        "negative": kept.get("rows", kept.get("error")), "ok": kept.get("rows") == want})
    out.append({"series": "group", "case": "count distinct", "all": db.rows("SELECT COUNT(DISTINCT F) FROM PN")})


def series_nan(server, out):
    db = server.database("nandb", ["CREATE TABLE A (Id INT64 NOT NULL, F FLOAT64, H FLOAT64) PRIMARY KEY (Id)",
                                   "CREATE TABLE B (Id INT64 NOT NULL, F FLOAT64) PRIMARY KEY (Id)"])
    put(db, "A", ["Id", "F", "H"], [(1, None, None), (2, 1.5, 0.0), (3, -2.5, None)])
    # name: (short form, expanded form with the documented meaning)
    forms = {"col x..nan": (f"F BETWEEN 0.0 AND {NAN}", f"F >= 0.0 AND F <= {NAN}"),
             "not between": (f"F NOT BETWEEN 0.0 AND {NAN}", f"NOT (F >= 0.0 AND F <= {NAN})"),
             "expr": (f"F + 1 BETWEEN 0.0 AND {NAN}", f"F + 1 >= 0.0 AND F + 1 <= {NAN}"),
             "ieee nan": ("F BETWEEN 0.0 AND IEEE_DIVIDE(0.0, 0.0)", "F >= 0.0 AND F <= IEEE_DIVIDE(0.0, 0.0)"),
             "col bound": (f"F BETWEEN H AND {NAN}", f"F >= H AND F <= {NAN}"),
             "nan input": (f"{NAN} BETWEEN F AND 1.0", f"{NAN} >= F AND {NAN} <= 1.0"),
             "null bound": (f"F BETWEEN NULL AND {NAN}", f"F >= CAST(NULL AS FLOAT64) AND F <= {NAN}"),
             "finite": ("F BETWEEN 0.0 AND 1.0", "F >= 0.0 AND F <= 1.0"),
             "literal null": (f"CAST(NULL AS FLOAT64) BETWEEN 0.0 AND {NAN}", f"CAST(NULL AS FLOAT64) >= 0.0 AND CAST(NULL AS FLOAT64) <= {NAN}"),
             "greater": (f"F > {NAN}", f"{NAN} < F"), "in": (f"F IN ({NAN})", f"F = {NAN}")}
    for name, texts in forms.items():
        for v in ("1", "5", "9"):
            a, b = (ask(db, f"SELECT Id, {t} FROM A", v) for t in texts)
            c, d = (ask(db, f"SELECT Id FROM A WHERE NOT ({t})", v) for t in texts)
            out.append({"series": "nan", "case": f"{name} v{v}", "ok": a == b and c == d, "short": a, "expanded": b, "not_short": c, "not_expanded": d})
    # A LEFT JOIN supplies the NULL here, so the stored data has none.
    for v in ("5", "9"):
        a, b = (ask(db, f"SELECT x.Id FROM A x LEFT JOIN B y ON x.Id = y.Id WHERE NOT ({t})", v) for t in
                (f"y.F BETWEEN 0.0 AND {NAN}", f"y.F >= 0.0 AND y.F <= {NAN}"))
        out.append({"series": "nan", "case": f"left join v{v}", "ok": a == b, "short": a, "expanded": b})


def series_bytes(server, out):
    layouts = [(w, mib, copy) for w in (1024, 8192, 65536) for mib in (16, 64) for copy in (1, 2)]
    db = server.database("bytesdb", [f"CREATE TABLE B{w}m{m}c{c} (Id INT64 NOT NULL, V INT64 NOT NULL, P STRING(MAX)) PRIMARY KEY (Id)"
                                     for w, m, c in layouts])

    def load(layout):
        w, m, c = layout
        count, step = (m << 20) // w, (8 << 20) // w
        for low in range(0, count, step):
            db.commit(probe.insert(f"B{w}m{m}c{c}", ["Id", "V", "P"], [(i, i % 7, "abcdef"[i % 6] * w) for i in range(low, min(count, low + step))]))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(load, layouts))
    for phase in ("loaded", "compacted"):
        if phase == "compacted":
            db.compact()
        for w, m, c in layouts:
            t = f"B{w}m{m}c{c}"
            for select in ("SUM(V)", "SUM(LENGTH(P))"):
                for repeat in (1, 2):
                    [scan] = scans(db.query(f"@{{USE_ADDITIONAL_PARALLELISM=TRUE}} SELECT {select} FROM {t}@{{FORCE_INDEX=_BASE_TABLE}}", "PROFILE", "9"), t)
                    out.append({"series": "bytes", "case": f"{phase} {w} {m} {select} {c}.{repeat}", "executions": execution(scan),
                                "scanned": counter(scan, "scanned_rows")})


def main():
    image, target, *names = sys.argv[1:]
    record = {"source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "observations": [], "failures": {}}
    try:
        with probe.Server(image) as server:
            record["runtime"] = server.runtime
            for name in names:
                began = time.monotonic()
                try:
                    globals()["series_" + name](server, record["observations"])
                except Exception as err:
                    record["failures"][name] = f"{type(err).__name__}: {err}"[:900]
                print(name, "seconds", round(time.monotonic() - began, 1), record["failures"].get(name, "ok"), flush=True)
        record["removed"] = True
    finally:
        Path(target).write_text(json.dumps(record, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
