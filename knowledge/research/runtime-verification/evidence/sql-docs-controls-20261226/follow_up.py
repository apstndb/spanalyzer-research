"""Private follow-up in the same database: NaN bounds, signed zero over set operations, and documentation checks."""
import json, sys, argparse, os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import signed
from signed import probe, grpc, ask, seed, now
NAN = "CAST('nan' AS FLOAT64)"; INF = "CAST('inf' AS FLOAT64)"
c = ", ".join
NANS = {"col x..nan": (f"F BETWEEN 0.0 AND {NAN}", f"F >= 0.0 AND F <= {NAN}"), "expr": (f"F + 1 BETWEEN 0.0 AND {NAN}", f"F + 1 >= 0.0 AND F + 1 <= {NAN}"),
 "ieee nan": ("F BETWEEN 0.0 AND IEEE_DIVIDE(0.0, 0.0)", "F >= 0.0 AND F <= IEEE_DIVIDE(0.0, 0.0)"), "col bound": (f"F BETWEEN H AND {NAN}", f"F >= H AND F <= {NAN}"),
 "finite": ("F BETWEEN 0.0 AND 1.0", "F >= 0.0 AND F <= 1.0"), "in": (f"F IN ({NAN})", f"F = {NAN}"), "param": ("F BETWEEN 0.0 AND @n", "F >= 0.0 AND F <= @n")}
SETS = {f"{n} {a}-{b}": s.format(a=a, b=b) for n, s in {"union": "SELECT F FROM {a} UNION DISTINCT SELECT F FROM {b}", "intersect": "SELECT F FROM {a} INTERSECT DISTINCT SELECT F FROM {b}",
 "except": "SELECT F FROM {a} EXCEPT DISTINCT SELECT F FROM {b}"}.items() for a, b in (("P1", "N1"), ("N1", "P1"))}
SETS.update({f"{n} {t}": s.format(t=t) for n, s in {"group": "SELECT F FROM {t} GROUP BY F", "distinct": "SELECT DISTINCT F FROM {t}"}.items() for t in ("PN", "NP")})
DOCS = {f"{f} [{n}]": f"SELECT {f}(x) FROM UNNEST([{a}]) AS x" for f in ("STDDEV_SAMP", "VAR_SAMP", "STDDEV", "VARIANCE") for n, a in
 {"10,14,inf": f"10,14,{INF}", "inf,10,14": f"{INF},10,14", "inf,inf": f"{INF},{INF}", "10,14,nan": f"10,14,{NAN}", "10,14": "10,14.0"}.items()}
DOCS.update({f"{f}(FLOAT32)": f"SELECT {f}(CAST(2.5 AS FLOAT32))" for f in ("CEIL", "FLOOR", "ROUND", "TRUNC", "ABS", "SQRT")})
DOCS.update({f"{f}(column)": f"SELECT {f}(G) FROM V" for f in ("CEIL", "FLOOR", "ROUND", "TRUNC", "STDDEV_SAMP", "VAR_SAMP")})
DOCS.update({f"{f}(column F)": f"SELECT {f}(F) FROM V" for f in ("STDDEV_SAMP", "VAR_SAMP")})
DOCS.update({"tokenize_number array range": "SELECT DEBUG_TOKENLIST(TOKENIZE_NUMBER([1, 10], min=>1, max=>10))",
 "tokenize_number array equality": "SELECT DEBUG_TOKENLIST(TOKENIZE_NUMBER([1, 10], comparison_type=>'equality'))",
 "tokenlist fulltext": "SELECT DEBUG_TOKENLIST(TOKENIZE_FULLTEXT('Hello DB #World'))",
 "25 hour": "SELECT TIMESTAMP '2021-01-02 00:01:02.345+00' + INTERVAL 25 HOUR", "cast": "SELECT CAST('2020-06-02 17:00:53.110+00:00' AS TIMESTAMP)",
 "element definition": "GRAPH G MATCH (:N {Id: 1000})-[e:E]->(:N) RETURN ELEMENT_DEFINITION_NAME(e) AS d, LABELS(e) AS l"})
path = lambda s, b, pre="": f"GRAPH G MATCH {pre}(a:N {{Id: {s}}})-[e:E]->{b}(b:N) RETURN MAX(ARRAY_LENGTH(e)) AS deepest, COUNT(*) AS n"
LIMITS = {f"UNION ALL {n}": " UNION ALL ".join(["SELECT 1 AS x"] * (n + 1)) for n in (199, 200)}
LIMITS.update({f"ASCII bytes {n}": "SELECT 1 /*" + "x" * (n - 13) + "*/" for n in (1048576, 1048577)})
LIMITS.update({f"3-byte characters {n}": "SELECT CHAR_LENGTH('" + "\u3042" * n + "')" for n in (349500, 349600)})
LIMITS.update({f"operators {n}": "SELECT " + c(f"Id+{i} AS c{i}" for i in range(n)) + " FROM V" for n in (1000, 1001)})
LIMITS.update({f"graph hops {n}": "GRAPH G MATCH (:N)" + "-[:E]->(:N)" * n + " RETURN COUNT(*) AS n" for n in (30, 50)})
PATHS = {f"path {name} {pre}{b}": path(s, b, pre) for name, s in (("89 deep", 1), ("200 deep", 100), ("cycle", 1000)) for b in ("{1,100}", "{1,101}", "{1,400}") for pre in ("", "ANY SHORTEST ")}
def chain(n):
    for d in range(n):
        k = [f"K{i}" for i in range(d + 1)]
        yield f"CREATE TABLE A{d} ({c(x + ' INT64' for x in k)}) PRIMARY KEY ({c(k)})" + (f", INTERLEAVE IN PARENT A{d-1}" if d else "")
def run(db, emit):
    one = "(Id INT64 NOT NULL, F FLOAT64, H FLOAT64, G FLOAT32) PRIMARY KEY (Id)"
    # Error 8 tables first in its own request, so a refusal cannot affect the others.
    probe.need(db.ddl(*[f"CREATE TABLE {t} {one}" for t in ("A", "V", "PN", "NP", "P1", "N1")],
      "CREATE TABLE T (Id INT64 NOT NULL) PRIMARY KEY (Id)", "CREATE TABLE E1 (Id INT64 NOT NULL, D INT64 NOT NULL) PRIMARY KEY (Id, D)",
      "CREATE PROPERTY GRAPH G NODE TABLES (T LABEL N) EDGE TABLES (E1 SOURCE KEY (Id) REFERENCES T (Id) DESTINATION KEY (D) REFERENCES T (Id) LABEL E)", *chain(7)) is None, "schema")
    refused = db.ddl(list(chain(8))[-1])
    emit(series="limit", case="8th interleaved table", refused=refused, catalog=sorted(t for t in signed.tables(db) if t[0] == "A" and t != "A"))
    seed(db, "A", ["Id", "F", "H"], [(1, None, None), (2, 1.5, 0.0), (3, -2.5, None)])
    for t, vals in (("PN", (0.0, -0.0, 2.0)), ("NP", (-0.0, 0.0, 2.0)), ("P1", (0.0,)), ("N1", (-0.0,))): seed(db, t, ["Id", "F"], list(enumerate(vals)))
    db.dml(f"INSERT INTO V (Id, F, G) VALUES (1, 10, 2.5), (2, 14, 2.5), (3, {INF}, CAST('inf' AS FLOAT32))")
    db.dml("INSERT INTO T (Id) SELECT x FROM UNNEST(GENERATE_ARRAY(1,300)) AS x", "INSERT INTO T (Id) VALUES (1000),(1001)",
           "INSERT INTO E1 (Id,D) SELECT x, x+1 FROM UNNEST(GENERATE_ARRAY(1,89)) AS x", "INSERT INTO E1 (Id,D) SELECT x, x+1 FROM UNNEST(GENERATE_ARRAY(100,299)) AS x", "INSERT INTO E1 (Id,D) VALUES (1000,1001),(1001,1000)")
    jobs, neg = [], "IEEE_DIVIDE(1.0, F) < 0"
    for v in ("1", "5", "8", "9"):
        for n, pair in NANS.items():
            p = {"n": ("FLOAT64", "NaN")} if n == "param" else {}
            for form, t in zip(("short", "long"), pair):
                jobs += [("nan", f"{n} {form} value v{v}", f"SELECT Id, {t} FROM A", v, p), ("nan", f"{n} {form} not v{v}", f"SELECT Id FROM A WHERE NOT ({t})", v, p)]
        for n, s in SETS.items():
            jobs += [("set", f"{n} all v{v}", f"SELECT CAST(F AS STRING), {neg} FROM ({s})", v, {}), ("set", f"{n} negative v{v}", f"SELECT CAST(F AS STRING), {neg} FROM ({s}) WHERE {neg}", v, {})]
    for v in ("", "1", "5"): jobs += [("docs", f"{n} v{v or 'default'}", s, v, {}) for n, s in DOCS.items()]
    jobs += [("limit", n, s, "", {}) for n, s in LIMITS.items()]
    for v in ("", "6", "8", "9"): jobs += [("path", f"{n} v{v or 'default'}", s, v, {}) for n, s in PATHS.items()]
    def one_job(j):
        try:
            got = db.query(j[2], "NORMAL", j[3], **j[4]); rows = sorted(got.get("rows", []), key=str)
            return {"rows": rows if len(str(rows)) < 900 else f"{len(rows)} rows, {len(str(rows))} characters", "types": [json.dumps(f["type"]) for f in got["metadata"]["rowType"]["fields"]][:3]}
        except grpc.RpcError as e: return {"error": e.code().name, "message": (e.details() or "")[:300]}
    with ThreadPoolExecutor(4) as pool:
        for j, got in zip(jobs, pool.map(one_job, jobs)): emit(series=j[0], case=j[1], sql=j[2][:300], version=j[3], **got)
    # The depth error inside a read-write transaction, without any write.
    try: db.dml(PATHS["path cycle {1,101}"]); got = {"ok": True}
    except grpc.RpcError as e: got = {"error": e.code().name, "message": (e.details() or "")[:300], "trailing": [k for k, _ in (e.trailing_metadata() or [])]}
    emit(series="path", case="read-write transaction", **got)
    try: db.query(PATHS["path cycle {1,101}"])
    except grpc.RpcError as e: emit(series="path", case="read-only trailers", error=e.code().name, trailing=[k for k, _ in (e.trailing_metadata() or [])])
    print(now(), "extra", len(jobs), flush=True)
def main():
    p = argparse.ArgumentParser(); p.add_argument("target"); p.add_argument("--image"); p.add_argument("--database"); p.add_argument("--owner-token"); p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(); os.umask(0o077)
    with open(a.out, "x") as f:
        def emit(**row): f.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n"); f.flush()
        if a.target == "omni":
            with probe.Server(a.image) as s:
                db = s.database("signs", []); db.__class__ = signed.Database; run(db, emit)
        else:
            s = signed.ManagedServer(a.database); s.guard(a.owner_token); db = s.open()
            probe.need(signed.tables(db) == {"L", "R", *(f"X{i}" for i in range(30)), "RW", "D1", "D2", *(f"Y{i}" for i in range(6))}, "unexpected tables"); run(db, emit)
        emit(series="run", case="complete", at=now())
    print("complete")
if __name__ == "__main__": main()
