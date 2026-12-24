"""Replay permission and shape comparisons offline, without client libraries."""
import csv
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import runpy

HERE = Path(__file__).resolve().parent
LEDGER = HERE.with_name("group-plan-20261222")
PREVIOUS = HERE.with_name("managed-observe-20261222")
DENIED = "PermissionDenied"
COLS = ("TenantId", "ShardId", "Seq", "Bucket", "Amount")
KEYS = set(COLS[:3])
# Column dependencies of the particular statements in this fixture.
READS = {
    "read": KEYS | {"Amount"}, "insert": set(), "duplicate": set(),
    "update": KEYS, "returning": KEYS | {"Amount"}, "delete": KEYS,
    "constant": set(), "update_all": set(), "delete_all": set(),
    "insert_query": set(COLS), "update_self": KEYS | {"Amount"},
    "insert_returning": {"Amount"},
}
SELECTS = {"read", "constant"}


def read(name, root=HERE):
    return json.loads((root / (name + ".json")).read_bytes())


def rows(name, root=HERE):
    with (root / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def permissions(group):
    return sorted(RUN["permissions"][p] for p in group)


def expected_rpc(tx, group, statement):
    if tx == "rw" and "B" not in group:
        return "begin", DENIED, ""
    required = "S" if statement in SELECTS else "W"
    if required not in group or (tx == "inline" and "B" not in group):
        return "plan", DENIED, "OK" if tx == "rw" else ""
    if tx == "single" and statement not in SELECTS:
        return "plan", "InvalidArgument", ""
    return "plan", "OK", "" if tx == "single" else "OK"


def check_rpc():
    shapes = read("shapes")
    for key, nodes in shapes.items():
        assert digest(nodes)[:16] == key
        assert [node[0] for node in nodes] == list(range(len(nodes)))
        assert all(0 <= child[1] < len(nodes) for node in nodes for child in node[3])
    groups = ["CBWSD", "CB", "CBS", "CBWS", "CBW", "CBWSD", "CSW", "BSW", "CBSRODG", "CBWS"]
    batches = {f"f{i:02d}": g for i, g in enumerate(groups, 1)}
    batches["none"] = ""
    assert RUN["rpc"].keys() == batches.keys()
    expected = set()
    for batch, group in batches.items():
        b = RUN["rpc"][batch]
        assert b["Group"] == group and (b["Actual"] or []) == permissions(group)
        assert b["Create"] == {k: "OK" if "C" in group else DENIED for k in ("regular", "multiplexed")}
        if "C" not in group:
            assert not b["Delete"] and not b["AdminCleanup"]
            continue
        assert b["Delete"] == {"regular": "OK" if "D" in group else DENIED, "multiplexed": "ServerManaged"}
        assert b["AdminCleanup"] == ({} if "D" in group else {"regular": "OK"})
        expected.update(product([batch], ("unary", "stream"), ["rw"], "01", READS))
        expected.update(product([batch], ["unary"], ("inline", "single"), "01", ("read", "insert", "update", "delete")))

    all_rows = rows("rpc")
    def case(r):
        return r["rpc"], r["tx"], r["multi"], r["statement"]
    baseline = {case(r): r for r in all_rows if r["batch"] == "f01"}
    assert len(all_rows) == len(expected) == 576 and len(baseline) == 64
    assert {r["shape"] for r in all_rows if r["shape"]} == shapes.keys()
    deltas = set()
    successes = 0
    for r in all_rows:
        batch, stmt = r["batch"], r["statement"]
        expected.remove((batch, *case(r)))
        assert r["rights"] == batches[batch] and r["rows"] == "0"
        assert (r["stage"], r["status"], r["rollback"]) == expected_rpc(r["tx"], r["rights"], stmt)
        if r["status"] != "OK":
            assert not r["shape"] and r["nodes"] == "0" and not r["exact"]
            continue
        nodes = shapes[r["shape"]]
        assert len(nodes) == int(r["nodes"]) > 0
        assert r["exact"] == ("" if stmt in SELECTS else "0")
        successes += stmt not in SELECTS
        control = shapes[baseline[case(r)]["shape"]]
        if nodes != control:
            assert case(r) == ("unary", "rw", "0", "read") and len(nodes) == len(control)
            for before, after in zip(control, nodes):
                if before != after:
                    assert before[0] == after[0] and before[3] == after[3]
                    assert before[1:3] == ["Parameter", "SCALAR"] and after[1:3] == ["Constant", "SCALAR"]
            deltas.add(batch)
    assert not expected and successes == 230 and deltas == {"f03", "f04", "f06", "f09", "f10"}
    return {stmt: baseline["stream", "rw", "1", stmt]["nodes"] for stmt in READS}


def check_grants():
    roles = read("roles")
    assert set(RUN["initial_role_ddl"]) == (
        {f"CREATE ROLE {n}" for n in [*roles, "LedgerDenied"]}
        | {f"GRANT {g} ON TABLE Ledger TO ROLE {n}" for n, g in roles.items() if g}
    )
    binding = RUN["role_binding"]
    assert binding["role"] == "roles/spanner.databaseRoleUser"
    listed = []
    for expr in binding["conditions"]:
        assert expr.startswith('resource.type == "spanner.googleapis.com/DatabaseRole" && (')
        listed.extend(re.findall(r'resource\.name\.endsWith\("/(Ledger[A-Za-z]+)"\)', expr))
    assert sorted(listed) == sorted(roles) and "LedgerDenied" not in roles
    gates = RUN["role_gates"]
    assert set(gates) == {"only-A", "only-use", "combined"}
    for name, gate in gates.items():
        assert (gate["Effective"] or []) == permissions("" if name == "only-use" else "A")
        assert gate["Sessions"] == {"": DENIED, "LedgerDenied": DENIED,
                                    "LedgerWriter": "OK" if name == "combined" else DENIED}
    # Expand the small set of GRANT forms used here. No general SQL parsing.
    by_role = {}
    for name, grants in roles.items():
        rights = set()
        for op, cols in re.findall(r"(SELECT|INSERT|DELETE|UPDATE)(?: \(([^)]+)\))?", grants):
            rights.update((op, col) for col in (cols.split(", ") if cols else COLS))
        by_role[name] = (name, rights)
    assert len(by_role) == 18
    column_records = read("columns")
    assert [r["Missing"] for r in column_records] == [*COLS, "all"]
    for record in column_records:
        missing = record["Missing"]
        for op, role in [("SELECT", "LedgerNobody"), ("INSERT", "LedgerInsertPartial")]:
            rights = {(p, c) for grantee, p, c in record["Grants"] if role == grantee and c != "*"}
            assert {c for p, c in rights if p == op} == set(COLS) - {missing}
            other = set()
            if op == "SELECT":
                other = {("UPDATE", "Amount")} | {("INSERT", c) for c in COLS}
                assert [role, "DELETE", "*"] in record["Grants"]
                rights.update(("DELETE", c) for c in COLS)
                other.update(("DELETE", c) for c in COLS)
            assert {(p, c) for p, c in rights if p != op} == other
            by_role[f"omit-{op}-{missing}"] = (role, rights)
    return by_role


def can_plan(grants, stmt):
    required = {("SELECT", col) for col in READS[stmt]}
    if stmt.startswith("update") or stmt == "returning":
        required.add(("UPDATE", "Amount"))
    if stmt.startswith("insert") or stmt == "duplicate":
        required.update(("INSERT", c) for c in COLS)
    if stmt.startswith("delete"):
        required.update(("DELETE", c) for c in COLS)
    return required <= grants


def check_go(baseline):
    groups = dict(zip(["g01", "g02", "g03", "g04", "g05"], ["CBWS", "CBS", "CBW", "CSW", "CBW"]))
    roles = check_grants()
    groups.update(dict.fromkeys(roles, "A"))
    assert groups.keys() == RUN["go"].keys()
    for name, group in groups.items():
        b = RUN["go"][name]
        assert b["Group"] == group and b["Actual"] == permissions(group) and not b["Other"]
        assert b["DBRole"] == (roles[name][0] if name in roles else "")
    results = {}
    for r in rows("go"):
        batch, stmt = r["batch"], r["statement"]
        group = groups[batch]
        assert (batch, stmt) not in results and r["rights"] == group and r["role"] == RUN["go"][batch]["DBRole"]
        if batch in roles:
            allowed = can_plan(roles[batch][1], stmt)
        else:
            allowed = "B" in group and ("S" if stmt in SELECTS else "W") in group
        assert r["status"] == ("OK" if allowed else DENIED), (batch, stmt)
        assert r["nodes"] == (baseline[stmt] if allowed else "0")
        calls = ["ExecuteStreamingSql-PLAN"] + (["Rollback"] if allowed else [])
        assert r["callback"] == "1" and r["calls"].split() in (calls, ["CreateSession-multi=true", *calls])
        results[batch, stmt] = (r["status"].upper(), r["nodes"])
    assert len(results) == 420 and results.keys() == set(product(groups, READS))
    return results


def compare_archives(results):
    prior = runpy.run_path(str(LEDGER / "cases.py"))
    assert read("ddl") == prior["DDL"] and len(prior["seed"]()) == RUN["seed_rows"] == 10000
    assert prior["STATEMENTS"].items() <= read("statements").items()
    assert read("roles", LEDGER).items() <= read("roles").items()
    managed = read("matching-projections", PREVIOUS)["statements"]
    for engine in ("lts", "r6"):
        archived = [r for r in rows("statements", LEDGER) if r.pop("runtime") == engine]
        assert len(archived) == managed["count"] == 186 and digest(archived) == managed["sha256"]
        controls = {(r["role"], r["statement"]): (r["code"].replace("_", ""), r["plan_nodes"])
                    for r in archived if r["role"] and r["mode"] == "PLAN" and r["tx"] == "rw"}
        assert len(controls) == 84 and all(results[k] == v for k, v in controls.items())


if __name__ == "__main__":
    RUN = read("runtime")
    assert RUN["query_mode"] == "PLAN" and RUN["requested_version"] == "9"
    assert RUN["requested_package"].startswith("analyze_") and set(read("statements")) == READS.keys()
    compare_archives(check_go(check_rpc()))
    print("Verified 576 RPC cases (230 DML plans), 60 Go IAM, 216 role and 144 column checks, 84 shared cases.")
