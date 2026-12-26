"""Run each documented query and schema limit at the limit and one past it, in NORMAL mode.

Usage: python3 -B limits.py IMAGE OUT.json
Each schema case gets its own CREATE DATABASE request, so a refusal cannot affect another case.
A case that names two limits shows which one is reached first.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from examples import probe  # noqa: E402

c = ", ".join


def nest(n, inner, wrap):
    for i in range(n):
        inner = wrap(inner, i)
    return inner


def split(n):
    """Use n parameters without passing 10,000 values to one IN list."""
    h = n // 2
    return ("SELECT COUNT(*) FROM T WHERE Id IN (" + c(f"@p{i}" for i in range(h)) + ") OR Id IN ("
            + c(f"@p{i}" for i in range(h, n)) + ")", {f"p{i}": ("INT64", str(i)) for i in range(n)})


def path(low, high):
    return f"GRAPH G MATCH (a:N {{Id: 1}})-[e:E]->{{{low},{high}}}(b:N) RETURN MAX(ARRAY_LENGTH(e)) AS deepest, COUNT(*) AS n"


QUERIES = {  # name: (SQL for n, values of n)
    "GROUP BY columns": (lambda n: "SELECT COUNT(*) FROM W, W2 GROUP BY " + c(
        [f"W.C{i}" for i in range(900)] + [f"W2.C{i}" for i in range(n - 900)]), (1000, 1001)),
    "IN values": (lambda n: f"SELECT COUNT(*) FROM T WHERE Id IN ({c(map(str, range(n)))})", (10000, 10001)),
    "parameters": (split, (10000, 10001)),
    "joins": (lambda n: "SELECT COUNT(*) FROM T t0" + "".join(f" JOIN T t{i} ON t{i}.Id=t0.Id" for i in range(1, n + 1)), (20, 21)),
    "nested ABS calls": (lambda n: "SELECT " + nest(n, "Id", lambda s, i: f"ABS({s})") + " FROM T", (75, 76)),
    "nested GROUP BY": (lambda n: nest(n, "SELECT Id FROM T", lambda s, i: f"SELECT Id FROM ({s}) GROUP BY Id"), (35, 36)),
    "nested subquery expressions": (lambda n: "SELECT " + nest(n, "1", lambda s, i: f"(SELECT {s} FROM T WHERE Id=1)"), (25, 26)),
    "nested SELECT": (lambda n: nest(n - 1, "SELECT Id FROM T", lambda s, i: f"SELECT Id FROM ({s})"), (60, 61)),
    "STRUCT fields": (lambda n: "SELECT ARRAY(SELECT AS STRUCT " + c(f"Id AS f{i}" for i in range(n)) + " FROM T WHERE Id=1)", (1000, 1001)),
    "ABS calls": (lambda n: "SELECT " + c(f"ABS(Id) AS c{i}" for i in range(n)) + " FROM T", (1000, 1001)),
    "+ operators": (lambda n: "SELECT " + c(f"Id+{i} AS c{i}" for i in range(n)) + " FROM T", (1000, 1001)),
    "UNION ALL operators": (lambda n: " UNION ALL ".join(["SELECT 1 AS x"] * (n + 1)), (199, 200)),
    "UNION DISTINCT operators": (lambda n: " UNION DISTINCT ".join(["SELECT 1 AS x"] * (n + 1)), (199, 200)),
    "ASCII statement bytes": (lambda n: "SELECT 1 /*" + "x" * (n - 13) + "*/", (1000001, 1048576, 1048577)),
    "3-byte characters in a statement": (lambda n: "SELECT '" + "\u3042" * (n - 9) + "'", (349500, 349600)),
    "graph hops": (lambda n: "GRAPH G MATCH (:N)" + "-[:E]->(:N)" * n + " RETURN COUNT(*) AS n", (29, 30, 50)),
    "path {1,n} on a cycle": (lambda n: path(1, n), (100, 101, 400)),
    "path {n,n} on a cycle": (lambda n: path(n, n), (100, 101))}


def table(name, cols, key="Id"):
    return f"CREATE TABLE {name} ({cols}) PRIMARY KEY ({key})"


def chain(n):
    for d in range(n):
        keys = [f"K{i}" for i in range(d + 1)]
        yield table(f"A{d}", c(f"{k} INT64" for k in keys), c(keys)) + (f", INTERLEAVE IN PARENT A{d - 1}" if d else "")


SCHEMAS = {
    "table name length": (lambda n: [table("t" * n, "Id INT64")], 128),
    "column name length": (lambda n: [table("C", f"Id INT64, {'c' * n} INT64")], 128),
    "index name length": (lambda n: [f"CREATE INDEX {'i' * n} ON T(V)"], 128),
    "view name length": (lambda n: [f"CREATE VIEW {'v' * n} SQL SECURITY INVOKER AS SELECT T.Id FROM T"], 128),
    "property graph name length": (lambda n: [f"CREATE PROPERTY GRAPH {'g' * n} NODE TABLES (T)"], 128),
    "columns per table": (lambda n: [table("C", c(f"C{i} INT64" for i in range(n)), "C0")], 1024),
    "key columns": (lambda n: [table("K", c(f"K{i} INT64" for i in range(n)), c(f"K{i}" for i in range(n)))], 16),
    "index key columns with the table key": (lambda n: [
        table("K", c(["Id INT64"] + [f"K{i} INT64" for i in range(n)])), f"CREATE INDEX X ON K({c(f'K{i}' for i in range(n - 1))})"], 16),
    "interleaved tables": (lambda n: list(chain(n)), 7),
    "nested views": (lambda n: ["CREATE VIEW V0 SQL SECURITY INVOKER AS SELECT T.Id FROM T"] + [
        f"CREATE VIEW V{i} SQL SECURITY INVOKER AS SELECT v.Id FROM V{i - 1} AS v" for i in range(1, n + 1)], 10),
    "indexes per table": (lambda n: [table("I", c(["Id INT64"] + [f"V{i} INT64" for i in range(n)]))] + [
        f"CREATE INDEX I{i} ON I(V{i})" for i in range(n)], 128),
    "change streams per database": (lambda n: [f"CREATE CHANGE STREAM S{i}" for i in range(n)], 10),
    "change streams per column": (lambda n: [f"CREATE CHANGE STREAM S{i} FOR T(V)" for i in range(n)], 3)}


def main():
    image, target = sys.argv[1:]
    base, wide = [table("T", "Id INT64 NOT NULL, V INT64")], c(["Id INT64"] + [f"C{i} INT64" for i in range(1000)])
    with probe.Server(image) as server:
        db = server.database("limitsdb", base + [table("W", wide), table("W2", wide), table("L", "Id INT64 NOT NULL, D INT64 NOT NULL", "Id, D"),
            "CREATE PROPERTY GRAPH G NODE TABLES (T LABEL N) EDGE TABLES (L SOURCE KEY (Id) REFERENCES T (Id) "
            "DESTINATION KEY (D) REFERENCES T (Id) LABEL E)"])
        db.dml("INSERT INTO T (Id,V) VALUES (1,1),(2,2)", "INSERT INTO L (Id,D) VALUES (1,2),(2,1)",
               "INSERT INTO W (Id) VALUES (1)", "INSERT INTO W2 (Id) VALUES (1)")

        def query(job):
            name, make, n = job
            sql = make(n)
            sql, params = sql if isinstance(sql, tuple) else (sql, {})
            row = {"series": "query", "case": name, "n": n, "bytes": len(sql.encode())}
            try:
                got = json.dumps(db.query(sql, **params).get("rows", []))
                return {**row, "result": "ok", "rows": got if len(got) < 60 else f"{len(got)} characters"}
            except probe.grpc.RpcError as err:
                return {**row, "result": err.code().name, "message": (err.details() or "")[:200]}

        def schema(job):
            i, name, make, n = job
            row = {"series": "schema", "case": name, "n": n}
            request = probe.admin.CreateDatabaseRequest.pb()(
                parent=probe.ROOT, create_statement=f"CREATE DATABASE d{i}", extra_statements=base + make(n))
            try:
                op = server.operation("CreateDatabase", request)
                return {**row, "result": "ok"} if not op.HasField("error") else {
                    **row, "result": probe.grpc_name(op.error.code), "message": op.error.message[:200]}
            except probe.grpc.RpcError as err:
                return {**row, "result": err.code().name, "message": (err.details() or "")[:200]}
        with ThreadPoolExecutor(3) as pool:
            out = list(pool.map(query, [(name, make, n) for name, (make, ns) in QUERIES.items() for n in ns]))
            out += pool.map(schema, [(i, name, make, n) for i, (name, make, n) in enumerate(
                (name, make, n + more) for name, (make, n) in SCHEMAS.items() for more in (0, 1))])
    Path(target).write_text(json.dumps({"runtime": server.runtime, "observations": out}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
