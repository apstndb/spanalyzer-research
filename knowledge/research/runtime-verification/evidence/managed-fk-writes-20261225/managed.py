"""Run the frozen composite foreign key sequences against one dedicated managed database.

Usage:
  managed.py preflight --database PATH --owner-token TOKEN --state DIR
  managed.py run main  --database PATH --owner-token TOKEN --state DIR [--retry N]
  managed.py run pilot --database PATH --owner-token TOKEN --state DIR [--retry N]

fk.py and probe.py are imported unmodified from the December 25 evidence and pinned by digest. This file only
replaces the transport, and journals every database operation before and after it is sent. The database must already
exist, use GoogleSQL, hold no tables at the first start, and have an ID that ends with the owner token. Nothing here
creates or drops a database, or touches any other resource. Everything in DIR is private.

Exit codes: 0 complete, 2 usage, 3 stopped on an operation that was not applied, 4 stopped on a commit whose outcome
is unknown, 5 guard refused, 1 unexpected error (details only in DIR).
"""
import argparse
import base64
import datetime as dt
import fcntl
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback

EVIDENCE = Path(__file__).resolve().parents[2] / (
    "knowledge/research/runtime-verification/evidence/omni-boundary-controls-20261225")
FROZEN = {"fk.py": "f4dcbabda0008607c7228c36539a2e152046a5724a4f43bbfc9267009aa139d1",
          "probe.py": "2881885a40dbff9987c48190b5fc8ccab0dc9b5793a390aa3ea275a410ceab19"}
for _name, _digest in FROZEN.items():
    if hashlib.sha256((EVIDENCE / _name).read_bytes()).hexdigest() != _digest:
        raise SystemExit(f"{_name} differs from the frozen producer")
sys.dont_write_bytecode = True
sys.path.insert(0, str(EVIDENCE))
import grpc  # noqa: E402
probe = importlib.import_module("probe")
fk = importlib.import_module("fk")
from google.api_core.gapic_v1.routing_header import to_grpc_metadata  # noqa: E402
from google.cloud import spanner_admin_database_v1 as admin  # noqa: E402
from google.cloud import spanner_v1 as sp  # noqa: E402
from google.longrunning.operations_pb2 import GetOperationRequest, Operation  # noqa: E402

GET_OPERATION = "google.longrunning.Operations/GetOperation"
SERIES = {"main": 18, "pilot": 74}
# Deterministic replies are results. Any other code says nothing about the constraint and stops the run.
RESULTS = {"INVALID_ARGUMENT", "FAILED_PRECONDITION", "ALREADY_EXISTS", "NOT_FOUND", "OUT_OF_RANGE", "INTERNAL",
           "UNIMPLEMENTED"}
TRANSPORT = re.compile(r"RST_STREAM|stream (terminated|removed)|GOAWAY|socket closed|connection (reset|closed)", re.I)
RESOURCE = re.compile(r"(session|database|instance|project|transaction) not found|(session|transaction).*expired", re.I)


class Stop(Exception):
    """Ends the run. It is not an RpcError, so the frozen code cannot record it as an outcome."""
    def __init__(self, exit_code, reason, again=False):
        super().__init__(reason)
        self.exit_code, self.reason, self.again = exit_code, reason, again  # again: a new schema operation is needed


class Recorded(grpc.RpcError):
    """An error replayed from the journal."""
    def __init__(self, code, details):
        super().__init__(code)
        self._code, self._details = grpc.StatusCode[code], details

    def code(self):
        return self._code

    def details(self):
        return self._details


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def is_result(code, details):
    return code in RESULTS and not TRANSPORT.search(details) and not RESOURCE.search(details)


class Journal:
    """Append-only JSON lines, synced before an operation is sent and after it returns."""
    def __init__(self, path):
        self.path, self.header, self.done, self.open, self.complete = path, None, {}, {}, None
        text = path.read_bytes() if path.exists() else b""
        if text and not text.endswith(b"\n"):  # a crash can leave a partial last line
            text = text[:text.rfind(b"\n") + 1]
            with open(path, "r+b") as file:
                file.truncate(len(text))
        for line in text.splitlines():
            entry = json.loads(line)
            if entry["event"] == "header":
                self.header = entry
            elif entry["event"] == "complete":
                self.complete = entry
            elif entry["event"] == "intent":
                self.open[entry["i"]] = dict(entry, commit_sent=False)
            elif entry["event"] == "commit":
                self.open[entry["i"]]["commit_sent"] = True
            elif entry["event"] == "stopped":
                self.open[entry["i"]]["stopped"] = entry
            elif entry["event"] == "done":
                intent = self.open.pop(entry["i"])
                self.done[entry["i"]] = dict(entry, digest=intent["digest"])
        self.file = open(path, "ab")
        os.chmod(path, 0o600)

    def write(self, event, **fields):
        entry = {"event": event, "at": now(), **fields}
        self.file.write(json.dumps(entry, separators=(",", ":")).encode() + b"\n")
        self.file.flush()
        os.fsync(self.file.fileno())
        return entry


class Database(probe.Database):
    """The frozen client with a journaled operation at each public method."""
    def __init__(self, server, prefix):  # the frozen constructor would build an Omni path and open a session
        self.server, self.name, self.prefix, self._session = server, server.path, prefix, None

    @property
    def session(self):
        if self._session is None:  # a fully replayed run opens none
            request = sp.CreateSessionRequest.pb()(database=self.name, session={"multiplexed": True})
            self._session = self.server.rpc(probe.API + "CreateSession", request, sp.Session.pb()).name
        return self._session

    def own(self, sql):
        """Give the pilot its own table and constraint names. Column names and aliases never match."""
        return re.sub(r"\b(?:[PCF]\d+|Unused)\b", lambda m: self.prefix + m[0], sql)

    def own_mutation(self, mutation):
        [(kind, body)] = mutation.items()
        return {kind: {**body, "table": self.own(body["table"])}}

    def ddl(self, *statements):
        sent = [self.own(s) for s in statements]
        return self.server.step("ddl", sent, lambda: super(Database, self).ddl(*sent))

    def query(self, sql, mode="NORMAL", version="", tx=None, seqno=0, **params):
        if tx:  # part of a journaled DML transaction, whose statements are already translated
            return super().query(sql, mode, version, tx, seqno, **params)
        sent = self.own(sql)
        payload = [sent, mode, version, params]
        return self.server.step("query", payload, lambda: super(Database, self).query(sent, mode, version, **params))

    def commit(self, *mutations):
        sent = [self.own_mutation(m) for m in mutations]
        return self.server.step("commit", sent, lambda: super(Database, self).commit(*sent))

    def dml(self, *statements):
        sent = [self.own(s) for s in statements]
        return self.server.step("dml", sent, lambda: super(Database, self).dml(*sent))


class Observations(list):
    """Print progress without identifiers."""
    def append(self, row):
        super().append(row)
        print(f"{now()} {len(self)} {row['case']}", flush=True)


class Server:
    """Stands in for probe.Server. transport(name, request, response, timeout, metadata) sends one RPC."""
    def __init__(self, path, journal, transport, token, series, retry=None, sleep=time.sleep):
        self.path, self.journal, self.transport, self.token = path, journal, transport, token
        self.series, self.retry, self.sleep = series, retry, sleep
        self.observations, self.n, self.calls, self.current, self.tx = Observations(), 0, [], None, None

    def database(self, name, ddl):
        db = Database(self, "" if self.series == "main" else "Pilot")
        probe.need(db.ddl(*ddl) is None, "first table")
        return db

    def step(self, kind, payload, send):
        i, self.n = self.n, self.n + 1
        digest = hashlib.sha256(json.dumps([kind, payload], sort_keys=True).encode()).hexdigest()
        if i in self.journal.done:
            entry = self.journal.done[i]
            probe.need(entry["digest"] == digest, "journal does not match the sequence at", i)
            if "error" in entry:
                raise Recorded(**entry["error"])
            return entry["value"]
        attempt, previous = 0, self.journal.open.get(i)
        if previous:
            probe.need(previous["digest"] == digest, "journal does not match the sequence at", i)
            attempt = previous["attempt"]
            if kind in ("commit", "dml") and previous["commit_sent"]:
                stopped = previous.get("stopped")
                if not stopped or stopped["exit_code"] == 4:
                    raise Stop(4, f"operation {i} ({kind}) may have been applied. It will not be sent again")
            if kind in ("commit", "dml") or previous.get("stopped", {}).get("again"):
                # Not applied, so sending it again needs an explicit decision. Reads can simply run again. An
                # unfinished schema change keeps its attempt number and resumes under the same operation ID.
                if self.retry != i:
                    raise Stop(3, f"operation {i} ({kind}) was not applied. Use --retry {i} to send it once more")
                self.retry, attempt = None, attempt + 1
        self.journal.write("intent", i=i, kind=kind, digest=digest, attempt=attempt, payload=payload)
        self.current, self.calls, self.tx = {"i": i, "kind": kind, "attempt": attempt}, [], None
        try:
            value = send()
        except Stop as stop:
            if self.tx and stop.exit_code == 3:
                self.rollback()  # the frozen code rolls back only after an RpcError
            self.journal.write("stopped", i=i, exit_code=stop.exit_code, reason=stop.reason, again=stop.again,
                               calls=self.calls)
            raise
        except grpc.RpcError as err:
            error = {"code": err.code().name, "details": err.details() or ""}
            self.journal.write("done", i=i, error=error, calls=self.calls)
            raise
        self.journal.write("done", i=i, value=value, calls=self.calls)
        return value

    def rollback(self):
        from google.protobuf.empty_pb2 import Empty
        try:
            self.rpc(probe.API + "Rollback", sp.RollbackRequest.pb()(session=self.tx[0], transaction_id=self.tx[1]), Empty)
        except grpc.RpcError:
            pass

    def rpc(self, name, request, response, timeout=90):
        method = name.rsplit("/", 1)[1]
        field = next(f for f in ("session", "database", "name") if f in request.DESCRIPTOR.fields_by_name)
        if field == "session" and method == "CreateSession":
            field = "database"
        metadata = [("google-cloud-resource-prefix", self.path), to_grpc_metadata({field: getattr(request, field)})]
        safe = method in ("CreateSession", "GetOperation", "GetDatabase") or (
            method == "ExecuteSql" and request.transaction.HasField("single_use"))
        final = method == "Commit"
        if final and self.current:
            self.journal.write("commit", i=self.current["i"])
        for tries in range(6):
            try:
                reply = self.transport(name, request, response, timeout, metadata)
            except grpc.RpcError as err:
                code, details = err.code().name, err.details() or ""
                self.calls.append({"method": method, "code": code, "details": details[:2000]})
                if method == "Rollback" or is_result(code, details):
                    raise
                if method == "UpdateDatabaseDdl":
                    raise Launch(code, details) from err
                if safe and tries < 5 and code not in ("PERMISSION_DENIED", "UNAUTHENTICATED"):
                    self.sleep(2 ** tries)
                    continue
                # ABORTED and authorization failures are definite. A lost commit reply is not.
                unknown = final and code not in ("ABORTED", "PERMISSION_DENIED", "UNAUTHENTICATED", "RESOURCE_EXHAUSTED")
                raise Stop(4 if unknown else 3, f"{method} returned {code}") from err
            self.calls.append({"method": method, "code": "OK"})
            if method == "BeginTransaction":
                self.tx = (request.session, reply.id)
            return reply

    def operation(self, name, request, limit=3600):
        """Start one DDL operation under a fixed ID, so that a lost reply or a restart cannot start it twice."""
        probe.need(name == "UpdateDatabaseDdl", "unexpected admin operation", name)
        request.operation_id = f"q20_{self.series}_{self.current['i']:04d}_{self.current['attempt']}_{self.token}"
        lookup = GetOperationRequest(name=f"{self.path}/operations/{request.operation_id}")
        end, op = time.monotonic() + limit, None
        while op is None:
            try:
                op = self.rpc(probe.ADMIN + name, request, Operation, 240)
            except Launch as lost:
                op = self.find(lookup)
                if op is None:
                    if lost.code in ("PERMISSION_DENIED", "UNAUTHENTICATED") or time.monotonic() > end:
                        raise Stop(3, f"UpdateDatabaseDdl returned {lost.code}") from lost
                    self.sleep(5)
            except grpc.RpcError as err:
                op = self.find(lookup) if err.code().name == "ALREADY_EXISTS" else None
                if op is None:
                    raise
        while not op.done:
            if time.monotonic() > end:
                raise Stop(3, "a schema change is still running. Run again to keep waiting for the same operation")
            self.sleep(2)
            op = self.rpc(GET_OPERATION, GetOperationRequest(name=op.name), Operation)
        self.calls.append({"method": "result", "operation": base64.b64encode(op.SerializeToString()).decode()})
        if op.HasField("error") and not is_result(probe.grpc_name(op.error.code), op.error.message):
            raise Stop(3, f"a schema change ended with {probe.grpc_name(op.error.code)}", again=True)
        return op

    def find(self, lookup):
        try:
            return self.rpc(GET_OPERATION, lookup, Operation)
        except grpc.RpcError as err:
            if err.code().name != "NOT_FOUND":
                raise
            return None


class Launch(Exception):
    """The reply to a schema change request was lost."""
    def __init__(self, code, details):
        super().__init__(code)
        self.code, self.details = code, details


def tables(series):
    prefix = "" if series == "main" else "Pilot"
    return {prefix + "Unused"} | {f"{prefix}{t}{n}" for t in "PC" for n in range(SERIES[series])}


def guard(ok, reason):
    if not ok:
        raise Stop(5, reason)


def inspect(server):
    """Read the creation time, dialect and table names of the named database. Read-only."""
    request = admin.GetDatabaseRequest.pb()(name=server.path)
    info = server.rpc(probe.ADMIN + "GetDatabase", request, admin.Database.pb())
    guard(info.name == server.path, "the service returned a different database")
    guard(info.database_dialect == admin.DatabaseDialect.GOOGLE_STANDARD_SQL.value, "the database is not GoogleSQL")
    guard(info.state == admin.Database.State.READY.value, "the database is not ready")
    db = Database(server, "")
    got = super(Database, db).query("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ''")
    return info.create_time.ToJsonString(), {row[0] for row in got.get("rows", [])}


def identity(path, token):
    match = re.fullmatch(r"projects/[a-z0-9:.-]+/instances/[a-z0-9-]+/databases/([a-z][a-z0-9_-]{0,28}[a-z0-9])", path)
    guard(match, "--database must be a full database path")
    guard(re.fullmatch(r"[a-z0-9]{8,16}", token), "--owner-token must be 8 to 16 lowercase letters or digits")
    guard(match[1].endswith(token) and match[1] != token, "the database ID must end with the owner token")
    guard("SPANNER_EMULATOR_HOST" not in os.environ, "SPANNER_EMULATOR_HOST is set")
    return hashlib.sha256(path.encode()).hexdigest()


def source():
    return {**FROZEN, "managed.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def execute(command, series, path, token, state, transport, retry=None, sleep=time.sleep):
    digest = identity(path, token)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(state / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop(5, "another runner uses this state directory") from None
        main = Journal(state / "main.jsonl")
        journal = main if series == "main" else Journal(state / "pilot.jsonl") if series else None
        server = Server(path, journal, transport, token, series, retry, sleep)
        created, found = inspect(server)
        if main.header:
            guard(main.header["database_sha256"] == digest and main.header["created"] == created,
                  "the state directory belongs to another database")
        if command == "preflight":
            guard(main.header or not found, "the database already has tables")
            print("preflight ok, tables", len(found), "main started", bool(main.header))
            return None
        guard(series == "main" or main.complete, "finish the main series first")
        guard(not journal.complete, "this series is already complete")
        if journal.header:
            guard(journal.header["created"] == created and journal.header["database_sha256"] == digest,
                  "the journal belongs to another database")
            guard(found <= tables("main") | (tables("pilot") if series == "pilot" else set()), "unexpected tables")
        else:
            guard(found == (set() if series == "main" else tables("main")), "unexpected tables at the first start")
            journal.header = journal.write("header", series=series, database_sha256=digest, created=created,
                                           source_sha256=source())
        {"main": fk.run, "pilot": probe.fk}[series](server)
        guard(len(server.observations) == SERIES[series], "unexpected number of cases")
        target = state / f"{series}.json"
        target.write_text(json.dumps({"series": series, "source_sha256": source(), "finished": now(),
                                      "observations": server.observations}, separators=(",", ":")) + "\n")
        os.chmod(target, 0o600)
        journal.write("complete", operations=server.n, result_sha256=hashlib.sha256(target.read_bytes()).hexdigest())
        print("complete", series, "cases", len(server.observations), "operations", server.n)
        return server.observations


def managed_transport():
    """Application Default Credentials and the default endpoint of the installed client library."""
    import google.auth
    from google.auth.transport import grpc as auth_grpc
    from google.auth.transport.requests import Request
    from google.cloud.spanner_v1.services.spanner import SpannerClient
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    channel = auth_grpc.secure_authorized_channel(
        credentials, Request(), SpannerClient.DEFAULT_ENDPOINT + ":443",
        options=[("grpc.enable_retries", 0), ("grpc.max_receive_message_length", 32 << 20),
                 ("grpc.keepalive_time_ms", 120000)])

    def send(name, request, response, timeout, metadata):
        call = channel.unary_unary("/" + name, request_serializer=lambda r: r.SerializeToString(),
                                   response_deserializer=response.FromString)
        return call(request, timeout=timeout, metadata=metadata)
    return send


def main():
    parser = argparse.ArgumentParser(description="Foreign key write sequences on one dedicated managed database")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "run"):
        sub = commands.add_parser(name)
        if name == "run":
            sub.add_argument("series", choices=SERIES)
            sub.add_argument("--retry", type=int, metavar="N")
        sub.add_argument("--database", required=True)
        sub.add_argument("--owner-token", required=True)
        sub.add_argument("--state", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        identity(args.database, args.owner_token)
        execute(args.command, getattr(args, "series", None), args.database, args.owner_token, args.state,
                managed_transport(), getattr(args, "retry", None))
    except Stop as stop:
        print("STOPPED", stop.reason, file=sys.stderr)
        return stop.exit_code
    except KeyboardInterrupt:
        print("INTERRUPTED. Run the same command again to resume", file=sys.stderr)
        return 130
    except Exception as error:  # messages can hold resource names, so keep them out of the terminal
        args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(args.state / "failure.txt", "a") as file:
            file.write(now() + "\n" + traceback.format_exc() + "\n")
        print("FAILED", type(error).__name__, "- see failure.txt in the state directory", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
