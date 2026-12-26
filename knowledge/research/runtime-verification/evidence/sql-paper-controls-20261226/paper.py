"""Test predictions drawn from "Spanner: Becoming a SQL System" (SIGMOD 2017) on one disposable Spanner Omni server.

Usage: python3 -B paper.py IMAGE OUT.json SERIES...
SERIES is any of runs, pairs, whole, random, tail. The predictions below were written before the first run on 2026-12-25.
The tail series was added after it. Copy this file two levels below the repository root before running it.

runs   Adjacent discrete keys merge into one range (section 4.3), and a scan with a later key then walks the stored
       values. A separated key costs 1 seek. A run of two or more adjacent keys costs 2 * stored values + 1.
       STRING has no adjacent values, so its cost equals the number of keys.
pairs  (k1=1 AND k2="a") OR (k1=2 AND k2="b") reads two rows, not the four of the cross product (section 4.2).
whole  A predicate that leaves every range in place is dispatched like one that drops a single row, unless the
       executor switches strategy when the key range covers the whole table (section 3.2).
random Results never depend on the access path, optimizer version or join method, and match a local evaluator.
"""
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
EVIDENCE = Path(__file__).resolve().parents[2] / (
    "knowledge/research/runtime-verification/evidence/omni-boundary-controls-20261225")
assert hashlib.sha256((EVIDENCE / "probe.py").read_bytes()).hexdigest() == (
    "2881885a40dbff9987c48190b5fc8ccab0dc9b5793a390aa3ea275a410ceab19")
sys.path.insert(0, str(EVIDENCE))
import probe  # noqa: E402
from probe import counter, execution, insert, nodes, scans  # noqa: E402


def typed(params):
    values, types = {}, {}
    for name, (kind, value) in params.items():
        if kind.endswith("[]"):
            types[name] = {"code": "ARRAY", "array_element_type": {"code": kind[:-2]}}
            values[name] = [str(v) for v in value]
        else:
            types[name], values[name] = {"code": kind}, str(value)
    return {"params": values, "param_types": types}


probe.typed = typed
OFF = "@{AUTO_PARAMETER='OFF'} "


def measure(db, table, sql, version="9", **params):
    try:
        got = db.query(sql, "PROFILE", version, **params)
    except probe.grpc.RpcError as err:
        return {"error": err.code().name}
    [scan] = scans(got, table)
    links = {}
    for link in scan.get("childLinks", []):
        links.setdefault(link.get("type", ""), []).append(
            nodes(got)[link.get("childIndex", 0)].get("shortRepresentation", {}).get("description", ""))
    return {"rows": got.get("rows", []), "seeks": counter(scan, "Seek Count"), "scanned": counter(scan, "scanned_rows"),
            "executions": execution(scan), "size": scan["metadata"].get("seekable_key_size"), "conditions": links,
            "version": got["stats"]["queryStats"]["optimizer_version"]}


# ---- runs
def day(n):
    import datetime
    return (datetime.date(2026, 1, 1) + datetime.timedelta(days=n)).isoformat()


KINDS = {"INT64": lambda n: n, "DATE": day, "STRING": lambda n: f"k{n:03d}"}
LISTS = {"nine": [range(10, 19)], "gaps": [[k] for k in range(10, 27, 2)],
         "eight_one": [range(10, 18), [30]], "four_five": [range(10, 14), range(20, 25)],
         "triples": [range(10, 13), range(20, 23), range(30, 33)],
         "pairs": [range(10, 12), range(20, 22), range(30, 32), range(40, 42), [50]],
         "one_pair": [range(10, 12), [20], [22], [24], [26], [28], [30], [32]]}
STORED = {"dense": lambda k: True, "third": lambda k: k % 3 == 0, "none": lambda k: k >= 60}


def predicted_seeks(kind, chunks, stored):
    if kind == "STRING":
        return sum(len(c) for c in chunks)
    return sum(1 if len(c) == 1 else 2 * sum(map(stored, c)) + 1 for c in chunks)


def series_runs(server, out):
    ddl = [f"CREATE TABLE R{kind}{s} (K {'STRING(MAX)' if kind == 'STRING' else kind} NOT NULL, Id INT64 NOT NULL) "
           "PRIMARY KEY (K, Id)" for kind in KINDS for s in STORED]
    db = server.database("runsdb", ddl)
    for kind, value in KINDS.items():
        for s, stored in STORED.items():
            table = f"R{kind}{s}"
            db.commit(insert(table, ["K", "Id"], [(value(k), i) for k in range(64) if stored(k) for i in range(4)]))
            for name, chunks in LISTS.items():
                keys = [k for c in chunks for k in c]
                for form, extra in (("point", "Id = 2"), ("absent", "Id = 9"), ("range", "Id IN (1, 2)")):
                    for version in ("5", "9"):
                        sql = (f"{OFF}SELECT K, Id FROM {table}@{{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=2}} "
                               f"WHERE K IN UNNEST(@k) AND {extra} ORDER BY K, Id")
                        got = measure(db, table, sql, version, k=(kind + "[]", map(value, keys)))
                        out.append({"series": "runs", "case": f"{kind} {s} {name} {form} v{version}",
                                    "predicted": predicted_seeks(kind, chunks, stored), **got})
                        got.get("rows") and out[-1].update(rows=len(got["rows"]))


# ---- pairs
def series_pairs(server, out):
    db = server.database("pairsdb", ["CREATE TABLE T (K1 INT64 NOT NULL, K2 STRING(MAX) NOT NULL, V STRING(MAX)) "
                                     "PRIMARY KEY (K1, K2)"])
    db.commit(insert("T", ["K1", "K2", "V"], [(k, c, f"v{k}{c}") for k in range(1, 17) for c in "abcdefgh"]))
    where = {"paper": "(K1=1 AND K2='a') OR (K1=2 AND K2='b')", "apart": "(K1=1 AND K2='a') OR (K1=9 AND K2='b')",
             "cross": "K1 IN (1, 2) AND K2 IN ('a', 'b')", "same": "(K1=1 AND K2='a') OR (K1=2 AND K2='a')",
             "four": "(K1=1 AND K2='a') OR (K1=3 AND K2='c') OR (K1=5 AND K2='e') OR (K1=7 AND K2='g')",
             "mixed": "(K1=1 AND K2='a' AND REGEXP_CONTAINS(V, 'v1')) OR (K1=2 AND K2<'c')",
             "mixed_miss": "(K1=1 AND K2='a' AND REGEXP_CONTAINS(V, 'zz')) OR (K1=2 AND K2<'c')",
             "struct": "STRUCT(K1, K2) IN UNNEST([STRUCT(1, 'a'), STRUCT(2, 'b')])"}
    need = {"paper": 2, "apart": 2, "cross": 4, "same": 2, "four": 4, "mixed": 3, "mixed_miss": 3, "struct": 2}
    for name, text in where.items():
        for size in ("", ",SEEKABLE_KEY_SIZE=1", ",SEEKABLE_KEY_SIZE=2"):
            for version in ("1", "4", "5", "6", "7", "9"):
                got = measure(db, "T", f"{OFF}SELECT K1, K2 FROM T@{{FORCE_INDEX=_BASE_TABLE{size}}} WHERE {text} "
                              "ORDER BY K1, K2", version)
                out.append({"series": "pairs", "case": f"{name} size={size[-1:] or 'auto'} v{version}",
                            "predicted": need[name], **got})


# ---- whole
def series_whole(server, out):
    rows, tables = 4096, {"W1": [], "W8": range(512, 4096, 512), "W32": range(128, 4096, 128)}
    db = server.database("wholedb", [f"CREATE TABLE {t} (Id INT64 NOT NULL, V INT64 NOT NULL) PRIMARY KEY (Id)"
                                     for t in tables])
    where = {"none": "", "true": "WHERE Id >= -1", "exact": "WHERE Id >= 0 AND Id <= 4095",
             "drop_first": "WHERE Id >= 1", "drop_last": "WHERE Id <= 4094", "drop_mid": "WHERE Id != 2000",
             "drop_range": f"WHERE Id >= {4096 // 32}", "residual": "WHERE V >= 0"}
    for table, cuts in tables.items():
        db.commit(insert(table, ["Id", "V"], [(i, i * 7 % 100) for i in range(rows)]))
        db.split(table, [(c,) for c in cuts])
        for hint in ("", "USE_ADDITIONAL_PARALLELISM=TRUE", "USE_ADDITIONAL_PARALLELISM=FALSE"):
            for name, text in where.items():
                for select, tail in (("SUM(V)", ""), ("Id", "ORDER BY Id LIMIT 3")):
                    sql = f"{'@{' + hint + '} ' if hint else ''}SELECT {select} FROM {table}@{{FORCE_INDEX=_BASE_TABLE}} {text} {tail}"
                    for repeat in (1, 2, 3):
                        got = db.query(sql, "PROFILE", "9")
                        unions = [n for n in nodes(got) if "Union" in n["displayName"]]
                        stats = got["stats"]["queryStats"]
                        out.append({"series": "whole", "case": f"{table} {hint[-5:].strip('=') or 'omit'} {name} "
                                    f"{'sum' if not tail else 'top'} {repeat}",
                                    "unions": [[n["metadata"].get("call_type", "") + " " + n["displayName"], execution(n),
                                                counter(n, "remote_calls")] for n in unions],
                                    "scan": [[execution(n), counter(n, "scanned_rows")] for n in scans(got, table)],
                                    "server_calls": stats.get("remote_server_calls")})



# ---- random
ZERO, INF = [0.0, -0.0], float("inf")
FLOATS = [None, 0.0, -0.0, 1.5, -1.5, INF, -INF, math.nan]
TEXTS = [None, "", "a", "ab", "abc", "b", "B", "é"]
OPS = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
       ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, str):
        return f"'{v}'"
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return f"CAST('{str(v)}' AS FLOAT64)"
        return repr(v)
    return str(v)


def atom(r):
    """Return SQL, a three-valued evaluator over a row dict, and whether the text can see the sign of zero."""
    col = r.choice(["I", "I", "F", "F", "S", "Id"])
    pool = {"I": [0, 1, 2, 3, 5, -1], "F": FLOATS[1:], "S": TEXTS[1:], "Id": list(range(0, 80, 9))}[col]
    kind = r.choice(["cmp", "cmp", "cmp", "in", "between", "null", "sign", "like", "cols"])
    if kind == "null":
        yes = r.random() < .5
        return f"{col} IS {'' if yes else 'NOT '}NULL", lambda x: (x[col] is None) == yes, False
    if kind == "in":
        vals = r.sample(pool, 3)
        return (f"{col} IN ({', '.join(map(lit, vals))})",
                lambda x: None if x[col] is None else any(x[col] == v for v in vals), False)
    if kind == "between":
        a, b = r.choice(pool), r.choice(pool)
        return f"{col} BETWEEN {lit(a)} AND {lit(b)}", lambda x: None if x[col] is None else a <= x[col] <= b, False
    if kind == "sign":
        return ("IEEE_DIVIDE(1.0, F) < 0", lambda x: None if x["F"] is None else
                (math.copysign(1, x["F"]) < 0 and x["F"] == 0) or (x["F"] != 0 and 1 / x["F"] < 0), True)
    if kind == "like":
        p = r.choice(["a", "ab", "b", ""])
        return f"S LIKE '{p}%'", lambda x: None if x["S"] is None else x["S"].startswith(p), False
    op = r.choice(list(OPS))
    if kind == "cols":
        return f"I {op} F", lambda x: None if None in (x["I"], x["F"]) else OPS[op](x["I"], x["F"]), False
    v = r.choice(pool)
    if col == "S" and op not in ("=", "!="):  # Spanner orders by code point, as Python does
        return f"S {op} {lit(v)}", lambda x: None if x["S"] is None else OPS[op](x["S"], v), False
    return f"{col} {op} {lit(v)}", lambda x: None if x[col] is None else OPS[op](x[col], v), False


def predicate(r, depth):
    if depth == 0 or r.random() < .25:
        return atom(r)
    kind = r.choice(["AND", "OR", "AND", "OR", "NOT"])
    a = predicate(r, depth - 1)
    if kind == "NOT":
        return f"NOT ({a[0]})", lambda x: None if a[1](x) is None else not a[1](x), a[2]
    b = predicate(r, depth - 1)

    def both(x):
        u, v = a[1](x), b[1](x)
        stop = kind == "OR"
        return stop if stop in (u, v) else None if None in (u, v) else not stop
    return f"({a[0]}) {kind} ({b[0]})", both, a[2] or b[2]


def cell(v):
    if v is None:
        return {"null_value": 0}
    if isinstance(v, float):
        return {"string_value": {"nan": "NaN", "inf": "Infinity", "-inf": "-Infinity"}[str(v)]} if not math.isfinite(v) \
            else {"number_value": v}
    return {"string_value": str(v)}


def series_random(server, out):
    paths = {"MI": "(I) STORING (F, S)", "MF": "(F) STORING (I, S)", "MIF": "(I, F DESC) STORING (S)",
             "MS": "(S DESC, I) STORING (F)", "MFI": "(F DESC, I) STORING (S)"}
    columns = "(Id INT64 NOT NULL, I INT64, F FLOAT64, S STRING(MAX)) PRIMARY KEY (Id)"
    db = server.database("randomdb", [f"CREATE TABLE M {columns}", f"CREATE TABLE N {columns}"] +
                         [f"CREATE INDEX {n} ON M{d}" for n, d in paths.items()] +
                         ["CREATE INDEX NI ON N(I) STORING (F, S)", "CREATE INDEX NF ON N(F, I) STORING (S)"])
    r, data = random.Random(1225), {}
    for table, size in (("M", 80), ("N", 40)):
        data[table] = [{"Id": i, "I": r.choice([None, 0, 1, 2, 3, 4, 5, -1]), "F": r.choice(FLOATS[:-1]), "S": r.choice(TEXTS)}
                       for i in range(size)]
        db.commit({"insert": {"table": table, "columns": ["Id", "I", "F", "S"], "values": [
            {"values": [cell(x[c]) for c in ("Id", "I", "F", "S")]} for x in data[table]]}})

    def ids(sql, version):
        try:
            return sorted(tuple(None if v is None else int(v) for v in row) for row in db.query(sql, version=version).get("rows", []))
        except probe.grpc.RpcError as err:
            return err.code().name + " " + (err.details() or "")[:160]

    checked, pool = 0, ThreadPoolExecutor(4)
    for number in range(500):
        text, truth, signed = predicate(r, 3)
        want = sorted((x["Id"],) for x in data["M"] if truth(x) is True)
        wrong = {}
        cells = [(v, name) for v, names in (("9", ["_BASE_TABLE", *paths]), ("5", ["_BASE_TABLE", "MIF", "MF"]),
                                            ("1", ["_BASE_TABLE", "MF"])) for name in names]
        answers = pool.map(lambda c: ids(f"SELECT Id FROM M@{{FORCE_INDEX={c[1]}}} WHERE {text}", c[0]), cells)
        for (version, name), got in zip(cells, answers):
                checked += 1
                if got != want:
                    wrong[f"{name} v{version}"] = got if isinstance(got, str) else [
                        [i for (i,) in set(got) - set(want)], [i for (i,) in set(want) - set(got)]]
        out.append({"series": "random", "case": f"filter {number}", "sql": text, "signed": signed, "rows": len(want), "wrong": wrong})
    r = random.Random(1226)
    for number in range(150):
        on = r.choice([["I"], ["F"], ["I", "F"], ["S"], ["F", "S"]])
        text, truth, signed = predicate(r, 1)
        left = [x for x in data["M"] if truth(x) is True]
        match = lambda a, b: all(a[c] is not None and b[c] is not None and a[c] == b[c] for c in on)
        cond = " AND ".join(f"a.{c} = b.{c}" for c in on)
        source = f"(SELECT * FROM M WHERE {text}) a"
        inner = sorted((a["Id"], b["Id"]) for a in left for b in data["N"] if match(a, b))
        semi = sorted((a["Id"],) for a in left if any(match(a, b) for b in data["N"]))
        anti = sorted((a["Id"],) for a in left if not any(match(a, b) for b in data["N"]))
        wrong, asks = {}, []
        for method in ("HASH_JOIN", "APPLY_JOIN", "MERGE_JOIN"):
            h = f"@{{JOIN_METHOD={method}}}"
            for kind, sql, want in (
                    ("inner", f"SELECT a.Id, b.Id FROM {source} JOIN{h} N b ON {cond}", inner),
                    ("count", f"SELECT COUNT(*) FROM {source} JOIN{h} N b ON {cond}", [(len(inner),)]),
                    ("semi", f"@{{JOIN_METHOD={method}}} SELECT a.Id FROM {source} WHERE EXISTS (SELECT 1 FROM N b WHERE {cond})", semi),
                    ("anti", f"@{{JOIN_METHOD={method}}} SELECT a.Id FROM {source} WHERE NOT EXISTS (SELECT 1 FROM N b WHERE {cond})", anti)):
                asks.append((f"{kind} {method}", sql, want))
        for (label, _, want), got in zip(asks, pool.map(lambda a: ids(a[1], "9"), asks)):
                checked += 1
                if got != want:
                    wrong[label] = got if isinstance(got, str) else [
                        sorted(set(got) - set(want))[:6], sorted(set(want) - set(got))[:6], len(got), len(want)]
        out.append({"series": "random", "case": f"join {number}", "sql": f"{text} ON {cond}", "signed": signed,
                    "rows": len(inner), "wrong": wrong})
    out.append({"series": "random", "case": "total", "checked": checked})


# ---- follow-ups chosen after the first run
def series_tail(server, out):
    """The first run cost 2 fewer seeks when Id was above every stored Id of a full run."""
    sizes = (1, 4, 16, 64)
    db = server.database("taildb", [f"CREATE TABLE G{m} (K INT64 NOT NULL, Id INT64 NOT NULL) PRIMARY KEY (K, Id)" for m in sizes])
    for m in sizes:
        db.commit(insert(f"G{m}", ["K", "Id"], [(k, 10 * i) for k in range(64) for i in range(m)]))
        for n in (2, 3, 5, 9, 17):
            for name, target in (("first", 0), ("last", 10 * (m - 1)), ("above", 9999), ("below", -1), ("inside", 5)):
                sql = (f"{OFF}SELECT K, Id FROM G{m}@{{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=2}} "
                       "WHERE K IN UNNEST(@k) AND Id = @i ORDER BY K, Id")
                got = measure(db, f"G{m}", sql, "9", k=("INT64[]", range(10, 10 + n)), i=("INT64", target))
                out.append({"series": "tail", "case": f"m{m} n{n} {name}", "predicted": 2 * n + 1, "seeks": got["seeks"],
                            "scanned": got["scanned"], "rows": len(got["rows"])})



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
