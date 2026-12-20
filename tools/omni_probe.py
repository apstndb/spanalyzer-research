"""GoogleSQL controls for a disposable, already seeded local Omni database.

Requires google-cloud-spanner (tested with 3.72.3) only for live probes.
The caller owns the container. No credential or managed endpoint discovery.
"""
import re
import time


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def wait_for_operation(name, fetch, timeout, *, compact=False):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Omni operation is not confirmed")
        op = fetch(name, min(remaining, 30))
        require(op.name.removeprefix("projects/default/") == name.removeprefix("projects/default/")
                and not op.HasField("error"), "failed or unrelated operation")
        if op.done:
            kind = op.metadata.type_url.split(".")[-1]
            if compact:
                require(kind == "CompactDatabaseMetadata", "unexpected compaction metadata")
            return {"done": True, "metadata": kind}
        time.sleep(min(1, remaining))


def split_barrier(sample, ranges, timeout):
    """Check a known full-scan calibration query twice, independently of the split RPC."""
    end = time.monotonic() + timeout
    streak = 0
    while time.monotonic() < end:
        streak = streak + 1 if sample() == ranges else 0
        if streak == 2:
            return {"ranges": ranges, "consecutive": streak}
        time.sleep(0.25)
    raise TimeoutError("split control did not stabilize")


class OmniProbe:
    def __init__(self, port, database):
        require(type(port) is int and 0 < port <= 65535, "expected a local port")
        require(re.fullmatch("[a-z][a-z0-9_-]{1,28}[a-z0-9]", database), "bad database name")
        import grpc
        from google.cloud import spanner_v1 as sp
        from google.cloud import spanner_admin_database_v1 as admin

        self.sp, self.admin = sp, admin
        self.db = "projects/default/instances/default/databases/" + database
        self.channel = grpc.insecure_channel(f"127.0.0.1:{port}", options=[("grpc.enable_http_proxy", 0)])
        try:
            request = sp.CreateSessionRequest.pb()(database=self.db, session={"multiplexed": True})
            self.session = self.rpc("CreateSession", request, sp.Session.pb()).name
        except Exception:
            self.channel.close()
            raise

    def close(self):
        self.channel.close()

    def rpc(self, method, request, response, timeout=60):
        if method == "GetOperation":
            service = "google.longrunning.Operations"
        elif method in ("AddSplitPoints", "UpdateDatabaseDdl"):
            service = "google.spanner.admin.database.v1.DatabaseAdmin"
        else:
            service = "google.spanner.v1.Spanner"
        call = self.channel.unary_unary("/" + service + "/" + method)
        return response.FromString(call(request.SerializeToString(), timeout=timeout))

    def query(self, sql, package=None, version="9", timestamp=None, **params):
        from google.protobuf.json_format import MessageToDict
        tx = {"read_timestamp": timestamp} if timestamp else {"strong": True}
        req = self.sp.ExecuteSqlRequest.pb()(
            session=self.session, sql=sql, transaction={"single_use": {"read_only": tx}},
            query_mode="PROFILE" if package else "NORMAL",
            query_options={"optimizer_version": version, "optimizer_statistics_package": package or ""},
            **params)
        result = MessageToDict(self.rpc("ExecuteSql", req, self.sp.ResultSet.pb()))
        if package:
            stats = result["stats"]["queryStats"]
            require(stats["optimizer_statistics_package"] == package, "package mismatch")
            require(result["stats"]["queryPlan"]["planNodes"], "missing PROFILE")
        return result

    def read(self, sql):
        return self.query(sql).get("rows", [])

    def wait(self, name, timeout, compact=False):
        from google.longrunning.operations_pb2 import GetOperationRequest, Operation
        # Omni CALL can return instances/... while Admin RPCs include projects/default/.
        relative = self.db.removeprefix("projects/default/")
        require(re.fullmatch(r"(?:projects/default/)?" + re.escape(relative) + r"/operations/[^/]+", name),
                "operation outside this database")

        def fetch(key, remaining):
            return self.rpc("GetOperation", GetOperationRequest(name=key), Operation, remaining)

        return wait_for_operation(name, fetch, timeout, compact=compact)

    def ddl(self, sql, timeout):
        from google.longrunning.operations_pb2 import Operation
        req = self.admin.UpdateDatabaseDdlRequest.pb()(database=self.db, statements=[sql])
        op = self.rpc("UpdateDatabaseDdl", req, Operation, timeout=min(60, timeout))
        require(not op.HasField("error"), "DDL failed")
        if not op.done:
            self.wait(op.name, timeout)

    def analyze(self, timeout=480):
        sql = "SELECT PACKAGE_NAME, ALLOW_GC FROM INFORMATION_SCHEMA.SPANNER_STATISTICS"
        before = dict(self.read(sql))
        self.ddl("ANALYZE", timeout)
        names = [k for k in dict(self.read(sql)) if k.startswith("analyze_") and k not in before]
        require(len(names) == 1 and re.fullmatch("analyze_[a-zA-Z0-9_]+", names[0]), "ambiguous package")
        name = names[0]
        self.ddl(f"ALTER STATISTICS {name} SET OPTIONS (allow_gc=false)", timeout)
        require(dict(self.read(sql)).get(name) is False, "package was not pinned")
        return name

    def split(self, table, cuts, rows, package, timeout=90):
        """Single INT64 primary key, one fresh table, cuts inside the populated domain."""
        require(re.fullmatch("[a-zA-Z][a-zA-Z0-9_]*", table), "invalid table")
        require(cuts and all(type(k) is int for k in cuts) and cuts == sorted(set(cuts)), "invalid cuts")
        from google.protobuf.timestamp_pb2 import Timestamp
        expiry = Timestamp(seconds=int(time.time()) + 7200)
        for start in range(0, len(cuts), 8):
            points = [{"table": table, "keys": [{"key_parts": {"values": [{"string_value": str(k)}]}}],
                       "expire_time": expiry} for k in cuts[start:start + 8]]
            req = self.admin.AddSplitPointsRequest.pb()(database=self.db, split_points=points)
            self.rpc("AddSplitPoints", req, self.admin.AddSplitPointsResponse.pb())

        def sample():
            result = self.query(f"SELECT COUNT(*) FROM {table}", package)
            require(result.get("rows") == [[str(rows)]], "split control row count")
            scans = [n for n in result["stats"]["queryPlan"]["planNodes"] if n["displayName"] == "Scan"]
            require(len(scans) == 1 and scans[0]["metadata"]["scan_target"] == table, "split control scan")
            return int(scans[0]["executionStats"]["execution_summary"]["num_executions"])

        return {"cuts": cuts, **split_barrier(sample, len(cuts) + 1, timeout)}

    def compact(self, timeout=900):
        [[name]] = self.read("CALL compact_all()")
        return self.wait(name, timeout, compact=True)
