"""Signed zero in join predicates and anti-join deletes, on one local Spanner Omni server or one managed database.

Usage:
  signed.py omni IMAGE OUT.jsonl
  signed.py managed --database PATH --owner-token TOKEN --out OUT.jsonl

The managed database must already exist, use GoogleSQL, hold no tables, and have an ID that ends with the owner token.
The script creates tables in it, but never creates or drops a database. Reads are retried. A commit is sent once,
except after ABORTED, which guarantees that nothing was applied. Any other commit error ends the run.
Keep the output private until it is reduced, because error messages can hold resource names.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

EVIDENCE = Path(__file__).resolve().parents[2] / (
    "knowledge/research/runtime-verification/evidence/omni-boundary-controls-20261225")
PROBE_SHA256 = "2881885a40dbff9987c48190b5fc8ccab0dc9b5793a390aa3ea275a410ceab19"
if hashlib.sha256((EVIDENCE / "probe.py").read_bytes()).hexdigest() != PROBE_SHA256:
    raise SystemExit("probe.py differs from the pinned client")
sys.dont_write_bytecode = True
sys.path.insert(0, str(EVIDENCE))
import probe  # noqa: E402
from probe import admin, grpc, sp  # noqa: E402

LEFT = [(1, 0.0), (2, -0.0), (3, 2.0), (4, -2.0), (5, None)]
RIGHT = [(1, 0.0), (3, 2.0)]
IEEE = "IEEE_DIVIDE(1.0, {}) < 0"
SIGNS = {"ieee": IEEE, "cast": "STARTS_WITH(CAST({} AS STRING), '-')",
         "format": "STARTS_WITH(FORMAT('%g', {}), '-')", "json": "STARTS_WITH(TO_JSON_STRING({}), '-')",
         "sign": "SIGN({}) < 0", "less": "{} < 0"}
PAIR = "SELECT l.Id, r.Id FROM L l "
FORMS = {
    "inner": PAIR + "JOIN R r ON l.{c} = r.{c} WHERE {p}", "inner_on": PAIR + "JOIN R r ON l.{c} = r.{c} AND {p}",
    "swap": "SELECT l.Id, r.Id FROM R r JOIN L l ON r.{c} = l.{c} WHERE {p}",
    "left_where": PAIR + "LEFT JOIN R r ON l.{c} = r.{c} WHERE {p}",
    "left_on": PAIR + "LEFT JOIN R r ON l.{c} = r.{c} AND {p}",
    "exists": "SELECT l.Id FROM L l WHERE {p} AND EXISTS (SELECT 1 FROM R r WHERE l.{c} = r.{c})",
    "in": "SELECT l.Id FROM L l WHERE {p} AND l.{c} IN (SELECT r.{c} FROM R r)",
    "not_exists": "SELECT l.Id FROM L l WHERE {p} AND NOT EXISTS (SELECT 1 FROM R r WHERE l.{c} = r.{c})",
    "w_abs": PAIR + "JOIN R r ON ABS(l.{c}) = ABS(r.{c}) AND l.{c} = r.{c} WHERE {p}",
    "w_expr": PAIR + "JOIN R r ON l.{c} = r.{c} + 0.0 WHERE {p}",
    "w_expr_left": PAIR + "JOIN R r ON l.{c} + 0.0 = r.{c} WHERE {p}",
    "w_range": PAIR + "JOIN R r ON l.{c} <= r.{c} AND l.{c} >= r.{c} WHERE {p}",
    "w_flag": "SELECT l.Id, r.Id FROM (SELECT Id, {c}, {q} AS neg FROM L) l JOIN R r ON l.{c} = r.{c} WHERE l.neg",
    "w_limit": "SELECT l.Id, r.Id FROM (SELECT * FROM L l WHERE {p} LIMIT 1000000) l JOIN R r ON l.{c} = r.{c}"}
VERSIONS = [str(v) for v in range(1, 10)]


def join_cases():
    """The join cases of the first Omni run, with unchanged SQL and labels."""
    for form, sql in FORMS.items():
        for c in "FG":
            for name in SIGNS:
                if form.startswith("w_") and name != "ieee":
                    continue
                for method in ("", "HASH_JOIN", "APPLY_JOIN", "MERGE_JOIN"):
                    full = form == "inner" and name == "ieee" and c == "F"
                    for v in VERSIONS if full else ("9",) if name != "ieee" else ("5", "9"):
                        text = (f"@{{JOIN_METHOD={method}}} " if method else "") + sql.format(
                            c=c, p=SIGNS[name].format("l." + c), q=SIGNS[name].format(c))
                        yield f"{form} {c} {name} {method or 'auto'} v{v}", text, v


# Each control changes one part of the inner join: the equality, or the side and shape of the sign predicate.
NEG, POS = IEEE.format("l.F"), "IEEE_DIVIDE(1.0, r.F) > 0"
CONTROLS = {
    "raw": ("l.F = r.F", ""), "left": ("l.F = r.F", NEG), "right": ("l.F = r.F", IEEE.format("r.F")),
    "both": ("l.F = r.F", NEG + " AND " + IEEE.format("r.F")), "opposite": ("l.F = r.F", NEG + " AND " + POS),
    "right_plus_zero": ("l.F = r.F + 0.0", NEG), "left_plus_zero": ("l.F + 0.0 = r.F", NEG),
    "two_inequalities": ("l.F >= r.F AND l.F <= r.F", NEG), "or_id": ("l.F = r.F", NEG + " OR l.Id = -1"),
    "if_id": ("l.F = r.F", f"IF(l.Id > 0, {NEG}, FALSE)"), "less": ("l.F = r.F", "l.F < 0")}
HINTS = {"auto": "", "hash": "HASH_JOIN", "merge": "MERGE_JOIN", "apply": "APPLY_JOIN",
         "apply_batch": "APPLY_JOIN,BATCH_MODE=TRUE", "apply_row": "APPLY_JOIN,BATCH_MODE=FALSE",
         "build_left": "HASH_JOIN,HASH_JOIN_BUILD_SIDE=BUILD_LEFT",
         "build_right": "HASH_JOIN,HASH_JOIN_BUILD_SIDE=BUILD_RIGHT"}


def control_cases():
    for v in ("4", "5", "6", "9"):
        for kind, hint in HINTS.items():
            for label, (equal, where) in CONTROLS.items():
                if "_" in kind and label not in ("raw", "left", "right_plus_zero"):
                    continue
                if v in "46" and label not in ("raw", "left", "right_plus_zero", "if_id"):
                    continue
                at = f"@{{JOIN_METHOD={hint}}}" if hint else ""
                yield (f"{label} {kind} v{v}",
                       f"SELECT l.Id, r.Id FROM L l JOIN{at} R r ON {equal}" + (f" WHERE {where}" if where else ""), v)
        yield (f"projected auto v{v}", "SELECT l.Id, r.Id, IEEE_DIVIDE(1.0, l.F), IEEE_DIVIDE(1.0, r.F) "
               "FROM L l JOIN R r ON l.F = r.F", v)


def delete_cases():
    """(label, SELECT, DELETE, version). Each uses its own table, seeded just before."""
    for v in ("4", "5", "6", "8", "9"):
        for kind, hint in (("left_join", ""), ("plus_zero", ""), ("not_exists", ""), ("left_join apply", "APPLY_JOIN"),
                           ("left_join hash", "HASH_JOIN"), ("left_join merge", "MERGE_JOIN")):
            at = f"@{{JOIN_METHOD={hint}}}" if hint else ""
            if kind == "not_exists":
                tail = f"FROM @T l WHERE {NEG} AND NOT EXISTS (SELECT 1 FROM R r WHERE l.F = r.F)"
                select, delete = "SELECT l.Id " + tail, "DELETE " + tail
            else:
                equal = "l.F = r.F" + (" + 0.0" if kind == "plus_zero" else "")
                select = f"SELECT l.Id FROM @T l LEFT JOIN{at} R r ON {equal} WHERE {NEG} AND r.Id IS NULL"
                delete = f"DELETE FROM @T d WHERE d.Id IN ({select})"
            yield f"{kind} v{v}", select, f"@{{OPTIMIZER_VERSION={v}}} " + delete, v


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


class Database(probe.Database):
    """Adds the PROFILE statistics of a DML statement, which run once inside its own transaction."""
    seen = None

    def query(self, sql, mode="NORMAL", version="", tx=None, seqno=0, **params):
        raw = super().query(sql, "PROFILE" if tx else mode, version, tx, seqno, **params)
        if tx:
            self.seen = probe.MessageToDict(raw.stats)
        return raw


class ManagedServer:
    """Sends each request to the default endpoint with Application Default Credentials."""
    def __init__(self, path):
        import google.auth
        from google.api_core.gapic_v1.routing_header import to_grpc_metadata
        from google.auth.transport import grpc as auth_grpc
        from google.auth.transport.requests import Request
        from google.cloud.spanner_v1.services.spanner import SpannerClient
        self.path, self.route = path, to_grpc_metadata
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        self.channel = auth_grpc.secure_authorized_channel(
            credentials, Request(), SpannerClient.DEFAULT_ENDPOINT + ":443",
            options=[("grpc.enable_retries", 0), ("grpc.max_receive_message_length", 32 << 20)])

    def rpc(self, name, request, response, timeout=120):
        method = name.rsplit("/", 1)[1]
        field = "database" if method == "CreateSession" else next(
            f for f in ("session", "database", "name") if f in request.DESCRIPTOR.fields_by_name)
        call = self.channel.unary_unary("/" + name, request_serializer=lambda r: r.SerializeToString(),
                                        response_deserializer=response.FromString)
        safe = method in ("CreateSession", "GetOperation", "GetDatabase") or (
            method == "ExecuteSql" and request.transaction.HasField("single_use"))
        for tries in range(6):
            try:
                return call(request, timeout=timeout, metadata=[
                    ("google-cloud-resource-prefix", self.path), self.route({field: getattr(request, field)})])
            except grpc.RpcError as err:
                if not (safe and tries < 5 and err.code().name in ("UNAVAILABLE", "DEADLINE_EXCEEDED", "RESOURCE_EXHAUSTED")):
                    raise
                time.sleep(2 ** tries)

    operation = probe.Server.operation

    def guard(self, token):
        match = re.fullmatch(r"projects/[a-z0-9:.-]+/instances/[a-z0-9-]+/databases/([a-z][a-z0-9_-]{0,28}[a-z0-9])", self.path)
        probe.need(match and re.fullmatch(r"[a-z0-9]{8,16}", token) and match[1].endswith(token) and match[1] != token, "target")
        probe.need("SPANNER_EMULATOR_HOST" not in os.environ, "SPANNER_EMULATOR_HOST is set")
        info = self.rpc(probe.ADMIN + "GetDatabase", admin.GetDatabaseRequest.pb()(name=self.path), admin.Database.pb())
        probe.need(info.name == self.path and info.database_dialect == admin.DatabaseDialect.GOOGLE_STANDARD_SQL.value
                   and info.state == admin.Database.State.READY.value, "identity, dialect or state")

    def open(self):
        db = Database.__new__(Database)
        db.server, db.name = self, self.path
        request = sp.CreateSessionRequest.pb()(database=self.path, session={"multiplexed": True})
        db.session = self.rpc(probe.API + "CreateSession", request, sp.Session.pb()).name
        return db


def tables(db):
    return {t for [t] in db.rows("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ''")}


def seed(db, table, columns, rows):
    value = lambda v: {"null_value": 0} if v is None else {"number_value": v} if isinstance(v, float) else {"string_value": str(v)}
    db.commit({"insert": {"table": table, "columns": columns, "values": [{"values": [value(v) for v in row]} for row in rows]}})


def ask(db, sql, version="", mode="PROFILE", **params):
    try:
        got = db.query(sql, mode, version, **params)
    except grpc.RpcError as err:
        return {"error": err.code().name, "message": (err.details() or "")[:300]}
    return {"rows": sorted(got.get("rows", []), key=str), **({"stats": got["stats"]} if mode == "PROFILE" else {})}


def run(db, emit):
    deletes = list(delete_cases())
    schema = [f"CREATE TABLE {t} (Id INT64 NOT NULL, F FLOAT64, G FLOAT32) PRIMARY KEY (Id)" for t in "LR"]
    schema += [f"CREATE TABLE X{i} (Id INT64 NOT NULL, F FLOAT64) PRIMARY KEY (Id)" for i in range(len(deletes))]
    probe.need(not tables(db), "the database already has tables")
    probe.need(db.ddl(*schema) is None, "schema")
    seed(db, "L", ["Id", "F", "G"], [(i, f, f) for i, f in LEFT])
    seed(db, "R", ["Id", "F", "G"], [(i, f, f) for i, f in RIGHT])

    def batch(series, cases):
        with ThreadPoolExecutor(4) as pool:
            cases = list(cases)
            for (case, sql, v), got in zip(cases, pool.map(lambda c: ask(db, c[1], c[2]), cases)):
                emit(series=series, case=case, sql=sql, version=v, **got)
        print(now(), series, len(cases), flush=True)

    def signs(when):
        for t in "LR":
            emit(series="stored", case=f"{t} {when}", **ask(db, (
                f"SELECT Id, IEEE_DIVIDE(1.0, F), IEEE_DIVIDE(1.0, G) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}}"), mode="NORMAL"))
    signs("start")
    batch("truth", [(f"{c} {n}", f"SELECT Id, {text.format(c)} FROM L", "9") for c in "FG" for n, text in SIGNS.items()])
    batch("join", join_cases())
    batch("control", control_cases())
    for i, (case, select, delete, v) in enumerate(deletes):
        t = f"X{i}"
        seed(db, t, ["Id", "F"], LEFT)
        before = db.rows(f"SELECT Id, IEEE_DIVIDE(1.0, F) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id")
        chosen, sql = ask(db, select.replace("@T", t), v), delete.replace("@T", t)
        for tries in range(3):
            db.seen = None
            try:
                db.dml(sql)
                state = "OK"
            except grpc.RpcError as err:
                state = err.code().name
                if state == "ABORTED" and tries < 2:
                    continue
                emit(series="delete", case=case, state=state, message=(err.details() or "")[:300])
                raise
            break
        after = db.rows(f"SELECT Id, IEEE_DIVIDE(1.0, F) FROM {t}@{{FORCE_INDEX=_BASE_TABLE}} ORDER BY Id")
        emit(series="delete", case=case, version=v, select=select, sql=delete, chosen=chosen, state=state, sent=tries + 1,
             dml=db.seen, before=before, after=after)
    print(now(), "delete", len(deletes), flush=True)
    # The same controls once the right side also holds a negative zero.
    signs("end")
    seed(db, "R", ["Id", "F", "G"], [(2, -0.0, -0.0)])
    signs("with negative zero")
    batch("control2", control_cases())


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
                db = server.database("signs", [])
                db.__class__ = Database
                run(db, emit)
        else:
            server = ManagedServer(args.database)
            server.guard(args.owner_token)
            emit(**header, runtime={"service": "managed Spanner"})
            run(server.open(), emit)
        emit(series="run", case="complete", at=now())
    print("complete")


if __name__ == "__main__":
    main()
