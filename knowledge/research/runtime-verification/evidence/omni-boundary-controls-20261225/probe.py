"""GoogleSQL controls for four open questions on one disposable local Spanner Omni server.

Usage: python3 -B probe.py IMAGE SERIES OUT.json
SERIES is seek, stamp, fk or version. Requires Docker and google-cloud-spanner 3.72.3.
The script starts its own container on a loopback port and always removes it.
It uses no credentials and connects to no other endpoint.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import platform
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

# The script runs docker as a child process while gRPC threads exist.
os.environ["GRPC_ENABLE_FORK_SUPPORT"] = "0"
import grpc  # noqa: E402
from google.cloud import spanner_admin_database_v1 as admin
from google.cloud import spanner_v1 as sp
from google.longrunning.operations_pb2 import GetOperationRequest, Operation
from google.protobuf.json_format import MessageToDict
from google.protobuf.timestamp_pb2 import Timestamp

ROOT = "projects/default/instances/default"
API = "google.spanner.v1.Spanner/"
ADMIN = "google.spanner.admin.database.v1.DatabaseAdmin/"
MIN = -2**63


def need(ok, *why):
    if not ok:
        raise RuntimeError(why)


def docker(*args, timeout=120):
    done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, close_fds=False)
    need(done.returncode == 0, "docker", args[0], done.returncode, done.stderr[-400:])
    return done.stdout.strip()


class Server:
    def __init__(self, image):
        self.image, self.label, self.id = image, "oq1225=" + secrets.token_hex(8), None
        self.channel, self.observations = None, []  # observations survive a failed run

    def __enter__(self):
        try:
            return self.start()
        except BaseException:
            self.__exit__()
            raise

    def start(self):
        self.id = docker("run", "-d", "--label", self.label, "--memory", "3g", "--memory-swap", "3g",
                         "-p", "127.0.0.1::15000", self.image, "start-single-server",
                         "--listen-addresses=0.0.0.0", timeout=900).splitlines()[-1]
        ports = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Ports}}", self.id))
        published = [b for v in ports.values() for b in v or []]
        need(len(published) == 1 and published[0]["HostIp"] == "127.0.0.1", "binding", ports)
        self.binding = {"host_ip": "127.0.0.1", "published_count": 1, "confirmed_before_seed": True}
        self.channel = grpc.insecure_channel("127.0.0.1:" + published[0]["HostPort"], options=[
            ("grpc.enable_http_proxy", 0), ("grpc.max_receive_message_length", 32 << 20)])
        info = json.loads(docker("image", "inspect", self.image))[0]
        self.runtime = {"image": self.image, "image_id": info["Id"], "repo_digests": info["RepoDigests"],
                        "platform": info["Os"] + "/" + info["Architecture"]}
        return self

    def __exit__(self, *_):
        if self.channel:
            self.channel.close()
        ids = docker("ps", "-aq", "--no-trunc", "--filter", "label=" + self.label).split()
        for cid in ids:
            docker("rm", "-f", "-v", cid)
        need(not docker("ps", "-aq", "--filter", "label=" + self.label), "container remains")

    def rpc(self, name, request, response, timeout=90):
        call = self.channel.unary_unary("/" + name, request_serializer=lambda r: r.SerializeToString(),
                                        response_deserializer=response.FromString)
        return call(request, timeout=timeout)

    def operation(self, name, request, limit=600):
        op = self.rpc(ADMIN + name, request, Operation, 240)
        end = time.monotonic() + limit
        while not op.done:
            need(time.monotonic() < end, "operation deadline", name)
            time.sleep(0.3)
            op = self.rpc("google.longrunning.Operations/GetOperation", GetOperationRequest(name=op.name), Operation)
        return op

    def database(self, name, ddl):
        request = admin.CreateDatabaseRequest.pb()(parent=ROOT, create_statement="CREATE DATABASE " + name,
                                                   extra_statements=ddl)
        end = time.monotonic() + 300
        while True:  # the server accepts connections before it can create a database
            try:
                op = self.operation("CreateDatabase", request)
                need(not op.HasField("error"), op.error.message)
                break
            except grpc.RpcError as err:
                need(err.code() in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED,
                                    grpc.StatusCode.NOT_FOUND, grpc.StatusCode.FAILED_PRECONDITION)
                     and time.monotonic() < end, "create database", str(err.code()), err.details())
                time.sleep(2)
        return Database(self, name)


def typed(params):
    values, types = {}, {}
    for name, (kind, value) in params.items():
        if kind == "INT64S":
            types[name] = {"code": "ARRAY", "array_element_type": {"code": "INT64"}}
            values[name] = [str(v) for v in value]
        else:
            types[name], values[name] = {"code": kind}, str(value)
    return {"params": values, "param_types": types}


class Database:
    def __init__(self, server, name):
        self.server, self.name = server, ROOT + "/databases/" + name
        request = sp.CreateSessionRequest.pb()(database=self.name, session={"multiplexed": True})
        self.session = server.rpc(API + "CreateSession", request, sp.Session.pb()).name

    def ddl(self, *statements):
        """Return None, or the error of a rejected change."""
        request = admin.UpdateDatabaseDdlRequest.pb()(database=self.name, statements=statements)
        try:
            op = self.server.operation("UpdateDatabaseDdl", request)
        except grpc.RpcError as err:
            return {"code": err.code().name, "message": err.details()[:300]}
        if op.HasField("error"):
            return {"code": grpc_name(op.error.code), "message": op.error.message[:300]}
        return None

    def query(self, sql, mode="NORMAL", version="", tx=None, seqno=0, **params):
        request = sp.ExecuteSqlRequest.pb()(
            session=self.session, sql=sql, query_mode=mode, seqno=seqno,
            query_options={"optimizer_version": version},
            transaction=tx or {"single_use": {"read_only": {"strong": True}}}, **typed(params))
        raw = self.server.rpc(API + "ExecuteSql", request, sp.ResultSet.pb())
        return raw if tx else MessageToDict(raw)

    def rows(self, sql):
        return self.query(sql).get("rows", [])

    def commit(self, *mutations):
        request = sp.CommitRequest.pb()(session=self.session, mutations=mutations,
                                        single_use_transaction={"read_write": {}})
        done = self.server.rpc(API + "Commit", request, sp.CommitResponse.pb())
        return done.commit_timestamp.ToJsonString()

    def dml(self, *statements):
        begin = sp.BeginTransactionRequest.pb()(session=self.session, options={"read_write": {}})
        tid = self.server.rpc(API + "BeginTransaction", begin, sp.Transaction.pb()).id
        token = None
        try:
            for i, sql in enumerate(statements, 1):
                got = self.query(sql, tx={"id": tid}, seqno=i)
                token = got.precommit_token if got.HasField("precommit_token") else token
            for _ in range(4):
                request = sp.CommitRequest.pb()(session=self.session, transaction_id=tid, precommit_token=token)
                done = self.server.rpc(API + "Commit", request, sp.CommitResponse.pb())
                if done.HasField("commit_timestamp"):
                    return done.commit_timestamp.ToJsonString()
                token = done.precommit_token
            raise RuntimeError("commit was not confirmed")
        except grpc.RpcError:
            from google.protobuf.empty_pb2 import Empty
            try:
                self.server.rpc(API + "Rollback",
                                sp.RollbackRequest.pb()(session=self.session, transaction_id=tid), Empty)
            except grpc.RpcError:
                pass
            raise

    def split(self, table, keys):
        """Add split points, then wait for two full scans that each use one more range than points."""
        if keys:
            expiry = Timestamp(seconds=int(time.time()) + 7200)
            points = [{"table": table, "expire_time": expiry, "keys": [
                {"key_parts": {"values": [{"string_value": str(part)} for part in key]}}]} for key in keys]
            request = admin.AddSplitPointsRequest.pb()(database=self.name, split_points=points)
            self.server.rpc(ADMIN + "AddSplitPoints", request, admin.AddSplitPointsResponse.pb(), 240)
        streak, seen, end = 0, None, time.monotonic() + 120
        while streak < 2:
            need(time.monotonic() < end, "split layout not confirmed", table, keys, seen)
            result = self.query(f"SELECT COUNT(*) FROM {table}@{{FORCE_INDEX=_BASE_TABLE}}", "PROFILE", "9")
            seen = [execution(n) for n in scans(result, table)]
            streak = streak + 1 if seen == [len(keys) + 1] else 0
            time.sleep(0.25)
        return len(keys) + 1

    def compact(self):
        [[name]] = self.rows("CALL compact_all()")
        name = name if name.startswith("projects/") else "projects/default/" + name
        end = time.monotonic() + 900
        while True:
            op = self.server.rpc("google.longrunning.Operations/GetOperation",
                                 GetOperationRequest(name=name), Operation)
            if op.done:
                need(not op.HasField("error"), op.error.message)
                return
            need(time.monotonic() < end, "compaction deadline")
            time.sleep(1)


def grpc_name(number):
    return next(c.name for c in grpc.StatusCode if c.value[0] == number)


def nodes(result):
    return result["stats"]["queryPlan"]["planNodes"]


def scans(result, table):
    return [n for n in nodes(result) if n["displayName"] == "Scan" and n["metadata"].get("scan_target") == table]


def counter(node, name):
    """Return the total, or None when PROFILE omits it. Absent is not zero."""
    value = node.get("executionStats", {}).get(name, {}).get("total")
    return None if value is None else int(value)


def execution(node):
    value = node.get("executionStats", {}).get("execution_summary", {}).get("num_executions")
    return None if value is None else int(value)


def insert(table, columns, rows, kind="insert"):
    values = [{"values": [{"string_value": str(v)} for v in row]} for row in rows]
    return {kind: {"table": table, "columns": columns, "values": values}}


def delete(table, keys):
    return {"delete": {"table": table, "key_set": {"keys": [
        {"values": [{"string_value": str(v)} for v in key]} for key in keys]}}}


def plan_digest(result):
    bare = [{k: v for k, v in n.items() if k != "executionStats"} for n in nodes(result)]
    return hashlib.sha256(json.dumps(bare, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# Q1 and Q3. A cut can fall inside the key range of one requested position.
SEEK_CUTS = {
    "None": [], "Miss35Mid": [(2, 35, 0)], "Miss35Min": [(2, 35, MIN)], "Have30Mid": [(2, 30, 0)],
    "Have30Min": [(2, 30, MIN)], "Have30After": [(2, 30, 10)], "TwoMiss": [(2, 35, 0), (2, 285, 0)],
    "TwoInside": [(2, 35, 0), (2, 35, 5)], "Across": [(2, 35, 0), (9, 35, 0)], "Empty": [(4, 35, 0)],
    "MissHave": [(2, 30, 0), (2, 35, 0)],
}
HAVE = [20, 30, 40, 50, 280, 290, 300, 310]
SEEK_POSITIONS = {"base": HAVE, "p35": sorted(HAVE + [35]), "p285": sorted(HAVE + [285]),
                  "both": sorted(HAVE + [35, 285])}
CLIP_CUTS = {
    "None": [], "Gap": [(2, 150, 0)], "StartMin": [(2, 200, MIN)], "StartRow": [(2, 200, 0)],
    "StartAfter": [(2, 200, 1)], "EndRow": [(2, 103, 0)], "EndAfter": [(2, 103, 1)], "Next": [(2, 104, MIN)],
}


def seek(server):
    ddl = [f"CREATE TABLE {t} (A INT64 NOT NULL, Pos INT64 NOT NULL, Marker INT64 NOT NULL) PRIMARY KEY (A, Pos, Marker)"
           for t in ["S" + c for c in SEEK_CUTS] + ["C" + c for c in CLIP_CUTS]]
    db = server.database("seekdb", ddl)
    columns = ["A", "Pos", "Marker"]
    steps = [(a, 10 * i, 9) for a in (1, 2, 9) for i in range(1, 34)] + [(2, 150, 1000 + i) for i in range(200)]
    out = server.observations
    for name, cuts in SEEK_CUTS.items():
        table = "S" + name
        db.commit(insert(table, columns, steps))
        ranges = db.split(table, cuts)
        for prefixes in ([2], [2, 9], [2, 4]):
            for label, positions in SEEK_POSITIONS.items():
                for form, size, extra in (("range", 2, ""), ("point", 3, " AND Marker = @m")):
                    sql = (f"@{{AUTO_PARAMETER='OFF'}} SELECT A, Pos FROM {table}@{{FORCE_INDEX=_BASE_TABLE,"
                           f"SEEKABLE_KEY_SIZE={size}}} WHERE A IN UNNEST(@a) AND Pos IN UNNEST(@p){extra} ORDER BY A, Pos")
                    params = {"a": ("INT64S", prefixes), "p": ("INT64S", positions)}
                    if extra:
                        params["m"] = ("INT64", 9)
                    for repeat in (1, 2):
                        got = db.query(sql, "PROFILE", "9", **params)
                        [scan] = scans(got, table)
                        out.append({"case": f"seek-{name}-{'.'.join(map(str, prefixes))}-{label}-{form}-{repeat}",
                                    "status": "ok", "test": "seek", "layout": name, "ranges": ranges,
                                    "prefixes": prefixes, "positions": label, "form": form, "sql": sql,
                                    "rows": got.get("rows", []), "seeks": counter(scan, "Seek Count"),
                                    "scanned": counter(scan, "scanned_rows"), "executions": execution(scan),
                                    "version": got["stats"]["queryStats"]["optimizer_version"]})
    clip = [(2, i, 0) for i in range(401)]
    for name, cuts in CLIP_CUTS.items():
        table = "C" + name
        db.commit(insert(table, columns, clip))
        ranges = db.split(table, cuts)
        for form, extra in (("open", ""), ("bound", " AND Marker = 0")):
            sql = (f"@{{AUTO_PARAMETER='OFF'}} SELECT A, Pos FROM {table}@{{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=0}} "
                   f"WHERE A = 2 AND ((Pos BETWEEN 100 AND 103) OR (Pos BETWEEN 200 AND 203)){extra} ORDER BY A, Pos")
            for repeat in (1, 2):
                got = db.query(sql, "PROFILE", "9")
                [scan] = scans(got, table)
                out.append({"case": f"clip-{name}-{form}-{repeat}", "status": "ok", "test": "clip", "layout": name,
                            "ranges": ranges, "form": form, "sql": sql, "rows": got.get("rows", []),
                            "scanned": counter(scan, "scanned_rows"), "seeks": counter(scan, "Seek Count"),
                            "executions": execution(scan),
                            "version": got["stats"]["queryStats"]["optimizer_version"]})
    return out


# Q9. P changes on keys 0..63 and Q on 2048..2111. No timestamp value changes.
STAMP_CUTS = {"None": ([], []), "Apart": ([1024], []), "Together": ([3000], []), "Through": ([2080], []),
              "Late": ([], [1024])}
PROJECTIONS = {"count": "COUNT(*)", "p": "COUNT(*), SUM(BYTE_LENGTH(P))", "q": "COUNT(*), SUM(BYTE_LENGTH(Q))",
               "pq": "COUNT(*), SUM(BYTE_LENGTH(P)), SUM(BYTE_LENGTH(Q))", "r": "COUNT(*), SUM(BYTE_LENGTH(R))"}


def stamp(server):
    db = server.database("stampdb", [
        f"CREATE TABLE {t} (Id INT64 NOT NULL, C TIMESTAMP OPTIONS (allow_commit_timestamp=true), P BYTES(128), "
        "Q BYTES(128), R BYTES(128)) PRIMARY KEY (Id)" for t in STAMP_CUTS])
    out, bound = server.observations, {}
    for table, (cuts, _) in STAMP_CUTS.items():
        text = {c: base64.b64encode(c.encode() * 64).decode() for c in "pqr"}
        db.commit(insert(table, ["Id", "C", "P", "Q", "R"], [
            (i, "spanner.commit_timestamp()", text["p"], text["q"], text["r"]) for i in range(4096)]))
        [[low, high]] = db.rows(f"SELECT MIN(C), MAX(C) FROM {table}")
        need(low == high, "seed used one commit timestamp")
        bound[table] = low
        db.split(table, [(k,) for k in cuts])
    db.compact()

    def measure(phase):
        for table in STAMP_CUTS:
            for push in ("TRUE", "FALSE"):
                for name, columns in PROJECTIONS.items():
                    sql = f"@{{ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN={push}}} SELECT {columns} FROM {table} WHERE C > @c"
                    got = db.query(sql, "PROFILE", "9", c=("TIMESTAMP", bound[table]))
                    [scan] = scans(got, table)
                    out.append({"case": f"{phase}-{table}-{push}-{name}", "status": "ok", "phase": phase,
                                "layout": table, "pushdown": push, "projection": name, "sql": sql,
                                "rows": got.get("rows", []), "scanned": counter(scan, "scanned_rows"),
                                "deleted": counter(scan, "deleted_rows"), "executions": execution(scan),
                                "scan_counters": {k: v for k, v in scan.get("executionStats", {}).items()
                                                  if "rows" in k},
                                "query_rows_scanned": got["stats"]["queryStats"].get("rows_scanned"),
                                "query_deleted": got["stats"]["queryStats"].get("deleted_rows_scanned")})

    measure("seeded")
    for table in STAMP_CUTS:
        db.dml(f"UPDATE {table} SET P = CAST(REPEAT('x', 64) AS BYTES) WHERE Id BETWEEN 0 AND 63")
    measure("p")
    for table in STAMP_CUTS:
        db.dml(f"UPDATE {table} SET Q = CAST(REPEAT('y', 64) AS BYTES) WHERE Id BETWEEN 2048 AND 2111")
    measure("pq")
    for table, (_, late) in STAMP_CUTS.items():
        if late:
            db.split(table, [(k,) for k in late])
    measure("latecut")
    db.compact()
    measure("compacted")
    for table in STAMP_CUTS:
        [[n, same]] = db.rows(f"SELECT COUNT(*), COUNTIF(C = (SELECT MIN(C) FROM {table})) FROM {table}")
        need((n, same) == ("4096", "4096"), "a timestamp changed", table)
    return out


# Q20. FK(CA,CB,CC,CD) references P(B,C,D,A). GOOD is the only matching child of (1,2,3,4).
GOOD, SHIFTED, INVERSE, ABSENT = (2, 3, 4, 1), (4, 1, 2, 3), (3, 4, 1, 2), (9, 9, 9, 9)
FK_LAYOUTS = {
    "orig": ("CB, CC, CD, CA", "(CA, CB, CC, CD) REFERENCES {p} (B, C, D, A)"),
    "pair": ("CB, CC, CD, CA", "(CD, CA, CB, CC) REFERENCES {p} (A, B, C, D)"),
    "idpk": ("Id", "(CA, CB, CC, CD) REFERENCES {p} (B, C, D, A)"),
}
CHILD = ["CA", "CB", "CC", "CD", "Id"]


def attempt(db, api, statements, mutations):
    """Send one transaction once. An INTERNAL reply is a result here, not a reason to retry."""
    try:
        return {"committed": db.dml(*statements) if api == "dml" else db.commit(*mutations)}
    except grpc.RpcError as err:
        return {"code": err.code().name, "message": (err.details() or "")[:300]}


def fk(server):
    tests = []
    for layout in FK_LAYOUTS:
        for when in ("empty", "seeded"):  # add the constraint before or after the parent row exists
            for tuple_name, value in (("good", GOOD), ("shifted", SHIFTED), ("inverse", INVERSE), ("absent", ABSENT)):
                for api in ("dml", "mutation"):
                    tests.append((layout, "insert", when, tuple_name, value, api))
        for api in ("dml", "mutation"):
            tests.append((layout, "delete_unreferenced", "seeded", "none", None, api))
            for tuple_name, value in (("good", GOOD), ("shifted", SHIFTED)):
                tests.append((layout, "delete_parent", "seeded", tuple_name, value, api))
            tests.append((layout, "replace_child", "seeded", "shifted", SHIFTED, api))
        if layout == "idpk":
            tests += [(layout, "update_child", "seeded", "shifted", SHIFTED, api) for api in ("dml", "mutation")]
    out = server.observations
    db = server.database("fkdb", ["CREATE TABLE Unused (Id INT64 NOT NULL) PRIMARY KEY (Id)"])
    for i, (layout, action, when, tuple_name, value, api) in enumerate(tests):
        p, c = f"P{i}", f"C{i}"
        child_pk, reference = FK_LAYOUTS[layout]
        create = [f"CREATE TABLE {p} (A INT64 NOT NULL, B INT64 NOT NULL, C INT64 NOT NULL, D INT64 NOT NULL, Id INT64 NOT NULL) PRIMARY KEY (A, B, C, D)",
                  f"CREATE TABLE {c} (CA INT64 NOT NULL, CB INT64 NOT NULL, CC INT64 NOT NULL, CD INT64 NOT NULL, Id INT64 NOT NULL) PRIMARY KEY ({child_pk})"]
        add = f"ALTER TABLE {c} ADD CONSTRAINT F{i} FOREIGN KEY " + reference.format(p=p)
        need(db.ddl(*create) is None, "create", layout)
        row = {"case": f"{layout}-{action}-{when}-{tuple_name}-{api}", "status": "ok", "layout": layout,
               "action": action, "when": when, "tuple": tuple_name, "api": api, "ddl": [*create, add]}
        out.append(row)
        if when == "empty":
            row["add"] = db.ddl(add)
        parent = insert(p, ["A", "B", "C", "D", "Id"], [(1, 2, 3, 4, 100)])
        if when == "empty":
            # The constraint already exists, so this insert is a measurement too.
            row["parent_insert"] = attempt(db, api, [f"INSERT INTO {p} (A, B, C, D, Id) VALUES (1, 2, 3, 4, 100)"], [parent])
        else:
            db.commit(parent)
        before = {"delete_parent": value, "replace_child": GOOD, "update_child": GOOD}.get(action)
        if before:
            db.commit(insert(c, CHILD, [(*before, 101)]))
        if when == "seeded":
            row["add"] = db.ddl(add)
        row["child_before"] = db.rows(f"SELECT CA, CB, CC, CD, Id FROM {c}@{{FORCE_INDEX=_BASE_TABLE}}")
        if row["add"] is not None:
            row["outcome"] = {"skipped": "validation rejected the existing rows"}
            continue
        key_columns = child_pk.split(", ")
        old_key = [dict(zip(CHILD, (*(before or GOOD), 101)))[k] for k in key_columns]
        where = " AND ".join(f"{k} = {v}" for k, v in zip(key_columns, old_key))
        new = f"INSERT INTO {c} (CA, CB, CC, CD, Id) VALUES ({', '.join(map(str, value))}, 101)" if value else None
        plans = {
            "insert": ([new], [insert(c, CHILD, [(*(value or ()), 101)])]),
            "delete_parent": ([f"DELETE FROM {p} WHERE A = 1"], [delete(p, [(1, 2, 3, 4)])]),
            "delete_unreferenced": ([f"DELETE FROM {p} WHERE A = 1"], [delete(p, [(1, 2, 3, 4)])]),
            "replace_child": ([f"DELETE FROM {c} WHERE {where}", new],
                              [delete(c, [old_key]), insert(c, CHILD, [(*(value or ()), 101)])]),
            "update_child": ([f"UPDATE {c} SET CA = 4, CB = 1, CC = 2, CD = 3 WHERE Id = 101"],
                             [insert(c, CHILD, [(*SHIFTED, 101)], "update")]),
        }
        statements, mutations = plans[action]
        row["statements"] = statements if api == "dml" else mutations
        row["outcome"] = attempt(db, api, statements, mutations)
        row["parent"] = db.rows(f"SELECT A, B, C, D, Id FROM {p}@{{FORCE_INDEX=_BASE_TABLE}}")
        row["child"] = db.rows(f"SELECT CA, CB, CC, CD, Id FROM {c}@{{FORCE_INDEX=_BASE_TABLE}}")
        on = "c.CA = p.B AND c.CB = p.C AND c.CC = p.D AND c.CD = p.A"
        row["join_count"] = db.rows(f"SELECT COUNT(*) FROM {c} c JOIN {p} p ON {on}")
        row["join_payload"] = db.rows(f"SELECT c.Id, p.Id FROM {c} c JOIN {p} p ON {on}")
    return out


# Q8. Which syntax adds up to the point where an API v5 request runs as v4?
def version_forms(n):
    t = [f"P{i}" for i in range(1, n + 1)]
    chain = "SELECT K FROM P1"
    for i in range(2, n + 1):
        chain = f"SELECT K FROM P{i} WHERE K IN ({chain})"
    nested = "SELECT K FROM P1"
    for _ in range(n - 1):
        nested = f"SELECT K + 1 AS K FROM ({nested} LIMIT 100)"
    forms = {
        "union": "SELECT MIN(K) FROM (" + " UNION ALL ".join(f"SELECT K FROM {x}" for x in t) + ")",
        "join": "SELECT COUNT(*) FROM P1" + "".join(f" JOIN {x} ON {x}.Id = P1.Id" for x in t[1:]),
        "scalar": "SELECT " + " + ".join(f"(SELECT MIN(K) FROM {x})" for x in t),
        "scalar_same": "SELECT " + " + ".join("(SELECT MIN(K) FROM P1)" for _ in t),
        "scalar_unnest": "SELECT " + " + ".join(f"(SELECT MIN(v) FROM UNNEST([{i}, 9]) v)" for i in range(1, n + 1)),
        "array": "SELECT " + " + ".join(f"ARRAY_LENGTH(ARRAY(SELECT K FROM {x}))" for x in t),
        "exists": "SELECT COUNT(*) FROM P1" + (" WHERE " + " AND ".join(
            f"EXISTS (SELECT 1 FROM {x} WHERE {x}.Id = P1.Id)" for x in t[1:]) if n > 1 else ""),
        "in_nested": f"SELECT COUNT(*) FROM ({chain})",
        "derived_depth": f"SELECT COUNT(*) FROM ({nested})",
    }
    if n >= 3:  # two joined tables, and the rest as scalar subqueries
        forms["mixed"] = ("SELECT COUNT(*)" + "".join(f" + (SELECT MIN(K) FROM {x})" for x in t[2:]) +
                          " FROM P1 JOIN P2 ON P1.Id = P2.Id")
    return forms


def version(server):
    db = server.database("versiondb", [f"CREATE TABLE P{i} (Id INT64 NOT NULL, K INT64 NOT NULL) PRIMARY KEY (Id)"
                                       for i in range(1, 8)])
    db.commit(*[insert(f"P{i}", ["Id", "K"], [(k, k) for k in range(1, 6)]) for i in range(1, 8)])
    out = server.observations
    for n in range(1, 8):
        for form, sql in version_forms(n).items():
            settings = [("api", "5", ""), ("hint", "5", "@{OPTIMIZER_VERSION=5} ")]
            if n in (4, 5, 6):
                settings += [("api", v, "") for v in ("4", "6", "7", "9")]
            for route, requested, hint in settings:
                got = db.query(hint + sql, "PROFILE", requested if route == "api" else "")
                out.append({"case": f"{form}-{n}-{route}{requested}", "status": "ok", "form": form, "inputs": n,
                            "route": route, "requested": requested, "sql": hint + sql, "rows": got.get("rows", []),
                            "reported": got["stats"]["queryStats"]["optimizer_version"],
                            "scan_nodes": sum(x["displayName"] == "Scan" for x in nodes(got)),
                            "rows_scanned": got["stats"]["queryStats"].get("rows_scanned"),
                            "plan_sha256": plan_digest(got)})
    return out


def compact(observations):
    """One line per layout or form. A dash is an absent counter. Differing repeats are joined with a bar."""
    def show(*values):
        return "/".join("-" if v is None else str(v) for v in values)

    def rows(value):
        return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:8]

    def result(value):
        return None if value is None else value.get("code") or ("OK" if "committed" in value else "SKIP")

    lines = {}
    for o in observations:
        if o.get("test") == "seek":
            key = ("seek", o["layout"], ".".join(map(str, o["prefixes"])), o["form"])
            column, value = o["positions"], show(o["seeks"], o["scanned"], o["executions"], rows(o["rows"]))
        elif o.get("test") == "clip":
            key, column = ("clip", o["layout"]), o["form"]
            value = show(o["seeks"], o["scanned"], o["executions"], rows(o["rows"]))
        elif "pushdown" in o:
            key, column = ("stamp", o["phase"], o["layout"], o["pushdown"]), o["projection"]
            value = show(o["query_rows_scanned"], o["query_deleted"], o["deleted"], o["executions"], rows(o["rows"]))
        elif "reported" in o:
            key, column = ("version", o["form"], o["route"] + o["requested"]), str(o["inputs"])
            value = show(o["reported"], o["scan_nodes"], rows(o["rows"]))
        else:
            key, column = ("fk", o["layout"], o["action"], o["when"], o["tuple"]), o["api"]
            value = show(result(o.get("add")), result(o.get("parent_insert")), result(o.get("outcome")),
                         len(o.get("parent", [])), len(o.get("child", [])),
                         *[(o.get(k) or [[None]])[0][0] for k in ("join_count", "join_payload")])
        seen = lines.setdefault(key, {}).setdefault(column, [])
        if value not in seen:
            seen.append(value)
    return "".join(" ".join(key) + " " + " ".join(f"{c}={'|'.join(v)}" for c, v in columns.items()) + "\n"
                   for key, columns in lines.items())


def main():
    image, series, target = sys.argv[1:]
    need(re.fullmatch(r"us-docker\.pkg\.dev/spanner-omni/images/spanner-omni:[a-z0-9.-]+", image), "unexpected image")
    run = {"seek": seek, "stamp": stamp, "fk": fk, "version": version}[series]
    record = {"series": series, "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "host": platform.machine(), "cleanup": {"removed": False}}
    server = Server(image)
    try:
        with server:
            record.update(runtime=server.runtime, binding_check=server.binding)
            record["observations"] = server.observations
            run(server)
        record["cleanup"]["removed"] = True
    except Exception as exc:
        record["failure"] = f"{type(exc).__name__}: {exc}"[:2000]
        raise
    finally:
        record["finished"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        Path(target).write_text(json.dumps(record, separators=(",", ":")) + "\n")
    text = compact(record["observations"])
    print(text, end="")
    print("COMPACT_SHA256", hashlib.sha256(text.encode()).hexdigest())
    print("RAW_SHA256", hashlib.sha256(Path(target).read_bytes()).hexdigest())
    print("COUNT", len(record["observations"]), "REMOVED", record["cleanup"]["removed"], json.dumps(record["runtime"]))


if __name__ == "__main__":
    main()
