"""Replay the two Omni builds offline. No Cloud credentials or SQL execution."""
import csv
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from cases import STATEMENTS, cases, seed

ROOT = Path(__file__).resolve().parent
BUILDS = {"lts": "2026.r4-lts.3", "r6": "2026.r6.2"}


def check(ok, where):
    if not ok:
        raise ValueError(f"Unexpected observation at {where}")


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def paired(name, keys, expected):
    # Never compare via zip or before checking for omissions and duplicate keys.
    runtime = load("runtime.json")
    runs = {build: {} for build in BUILDS}
    with (ROOT / name).open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            build = row.pop("runtime")
            run = runs[build]
            if name == "groups.csv":
                # Compare each reported package with the one selected in
                # that database before checking cross-build equality.
                check(row.pop("effective_package", None) == runtime[build]["pkg"], (build, row["case"]))
            key = tuple(row[k] for k in keys)
            check(key in expected and key not in run and None not in row and None not in row.values(), key)
            run[key] = row
    for build, run in runs.items():
        check(run.keys() == expected, (build, name))
    for key, row in runs["lts"].items():
        check(row == runs["r6"][key], key)
    return runs["lts"]


def check_fixture():
    runtime = load("runtime.json")
    check(runtime.keys() == BUILDS.keys(), "builds")
    check(len(seed()) == len({row[:3] for row in seed()}) == 10000, "primary keys")
    check([row for row in seed() if row[:2] == (1, 1) and row[2] in (1, 51)] ==
          [(1, 1, 1, 4, 23)], "control before rollback")
    for name, tag in BUILDS.items():
        meta = runtime[name]
        check(meta["tag"] == tag and "@sha256:" in meta["image"], name)
        check((meta["platform"], meta["python_client"], meta["python"], meta["sdk"]) ==
              ("linux/arm64", "google-cloud-spanner", "3.13.7", "3.72.3"), name)
        check((meta["go"], meta["go_client"]) ==
              ("1.26.12", "cloud.google.com/go/spanner v1.96.2"), name)
        check(meta["go_roles"] == {
            "LedgerViewer": ["SELECT ON TABLE Ledger"],
            "LedgerMonitor": ["SELECT ON TABLE Ledger", "ROLE spanner_sys_reader"],
        }, name)
        check(meta["pkg"].startswith("analyze_") and meta["seed_batches"] == 10 and
              meta["seed_mutations_per_batch"] == 7000, name)
        check(meta["at"] < meta["group_begin"] < meta["group_end"] <
              meta["first_control"] < meta["last_python_control"], name)
        check(datetime.fromisoformat(meta["last_python_control"]) <
              datetime.fromisoformat(meta["go_begin"].replace("Z", "+00:00")) <=
              datetime.fromisoformat(meta["go_end"].replace("Z", "+00:00")), name)
    for field in ("image", "pkg"):
        check(runtime["lts"][field] != runtime["r6"][field], field)


def expected_operators(name, method, version):
    # These signatures describe the retained plans, not a planning algorithm.
    if name == "gap_fixed":
        return []
    if method == "HASH_GROUP":
        return ["Global Hash", "Local Hash"]
    if name in {"leading", "prefix", "permuted", "suffix_fixed", "range", "covered", "max"}:
        return ["Global Stream", "Local Stream"]
    if method == "auto":
        if version != 5:
            return ["Global Hash", "Local Hash"]
        if name in {"suffix", "unordered"}:
            return ["Global Stream", "Sort", "Local Hash"]
    if name == "partial_fixed" and version > 4:
        return ["Stream", "Sort" if version >= 8 else "Minor Sort"]
    sort = "Sort" if name in {"suffix", "unordered"} else "Minor Sort"
    return ["Global Stream", sort, "Local Stream", sort]


def check_groups():
    expected = {}
    for name, scan, method, _, result in cases():
        data = json.dumps(sorted(result), separators=(",", ":")).encode()
        for version in range(4, 10):
            key = (f"{name}-{scan}-{method}-{version}",)
            check(key not in expected, key)
            expected[key] = name, scan, method, version, len(result), hashlib.sha256(data).hexdigest()
    check(len(expected) == 270, "group coverage")
    rows = paired("groups.csv", ["case"], expected.keys())
    trees = load("trees.json")
    check({r["plan"] for r in rows.values()} == trees.keys() and len(trees) == 18, "tree coverage")
    check(len({json.dumps(t, sort_keys=True) for t in trees.values()}) == 18, "distinct projections")
    for key, row in rows.items():
        name, scan, method, version, count, digest = expected[key]
        check(row["requested"] == row["effective"] == str(version), key)
        check(row["sorted_result_sha256"] == digest and int(row["returned"]) == count, key)
        check(row["plan"] == row["profile"], key)
        nodes = trees[row["plan"]]
        indices = [n["index"] for n in nodes]
        check(indices == list(range(len(nodes))), key)
        # Every relational projection here is a single connected chain.
        ops = []
        for i, n in enumerate(nodes):
            check(n["inputs"] == indices[i + 1:i + 2], key)
            if n["operator"] == "Aggregate":
                m = n["metadata"]
                ops.append((m.get("call_type", "") + " " + m["iterator_type"]).strip())
            elif n["operator"] in ("Sort", "Minor Sort"):
                ops.append(n["operator"])
        check(ops == expected_operators(name, method, version), (key, ops))
        target = "LedgerByBucket" if name in {"covered", "range"} else "Ledger"
        check([n["metadata"]["scan_target"] for n in nodes if n["operator"] == "Scan"] == [target], key)
        scanned = 10000
        if name == "max" and scan != "FALSE":
            scanned = 20
        elif name == "gap_fixed" and version >= 7:
            scanned = 1000
        elif name in {"suffix_fixed", "partial_fixed", "range"}:
            scanned = 500
        check(row["scanned"] == row["scan_node"] == str(scanned) and row["deleted"] == "0", key)
        check(row["seeks"] == ("41" if scanned in {20, 1000} else ""), key)
        memory = int(row["memory_peak_usage_bytes"]), int(row["total_memory_peak_usage_byte"])
        check(min(memory) >= 0, key)
        if name == "unordered" and version == 9 and method != "auto":
            check(memory == ((98, 139858) if method == "HASH_GROUP" else (32, 589984)), key)
    check(Counter(r["scanned"] for r in rows.values()) ==
          {"10000": 171, "500": 54, "1000": 9, "20": 36}, "scan totals")


def permitted(grant):
    # Only the literal grants in this fixture. Model the columns referenced
    # by the six statements independently of their RPC status.
    readable = set()
    if grant.startswith("SELECT ("):
        readable.update(grant.split("(", 1)[1].split(")", 1)[0].split(", "))
    elif grant.startswith("SELECT"):
        readable.update(["TenantId", "ShardId", "Seq", "Amount", "Bucket"])
    allowed = set()
    if "Amount" in readable and {"TenantId", "ShardId", "Seq"} <= readable:
        allowed.add("read")
    if "INSERT" in grant:
        allowed.update(["insert", "duplicate"])
    if {"TenantId", "ShardId", "Seq"} <= readable:
        if "UPDATE" in grant:
            allowed.add("update")
            if "Amount" in readable:
                allowed.add("returning")
        if "DELETE" in grant:
            allowed.add("delete")
    return allowed


def check_statements():
    roles = load("roles.json")
    check(len(roles) == 14 and len(set(roles.values())) == 14, "role coverage")
    plans = dict(read=31, insert=27, duplicate=27, update=34, returning=35, delete=33)
    check(STATEMENTS.keys() == plans.keys(), "statement coverage")
    expected = {(tx, "", "PLAN", s) for tx in ["single", "snapshot", "rw"] for s in plans}
    expected.update(("rw", role, mode, s)
                    for role in roles for mode in ["PLAN", "NORMAL"] for s in plans)
    rows = paired("statements.csv", ["tx", "role", "mode", "statement"], expected)
    for key, row in rows.items():
        tx, role, mode, stmt = key
        rw = tx == "rw"
        dml = stmt != "read"
        code = "OK"
        if dml and not rw:
            code = "INVALID_ARGUMENT"
        elif role and stmt not in permitted(roles[role]):
            code = "PERMISSION_DENIED"
        elif stmt == "duplicate" and mode == "NORMAL":
            code = "ALREADY_EXISTS"
        check(row["code"] == code and int(row["seqno"]) == int(rw and dml), key)
        check(int(row["rollback"]) == int(rw) and json.loads(row["after"]) == [[1, 23]], key)
        planned = code == "OK" and mode == "PLAN"
        check(int(row["plan_nodes"]) == (plans[stmt] if planned else 0), key)
        affected = ""
        if dml and code == "OK":
            affected = "0" if planned else "1"
        check(row["row_count_exact"] == affected, key)
        result = []
        if mode == "NORMAL" and code == "OK":
            result = {"read": [["23"]], "returning": [["999"]]}.get(stmt, [])
        check(json.loads(row["result_rows"]) == result, key)


def check_go():
    # The two named Go sessions have the same Ledger privileges. Giving
    # LedgerMonitor spanner_sys_reader permits monitoring, not Ledger writes.
    keys = {(role, tx, s)
            for role in ("", "LedgerViewer", "LedgerMonitor")
            for tx in ("single", "snapshot", "rw") for s in STATEMENTS}
    go = paired("go-plans.csv", ["role", "tx", "statement"], keys)
    with (ROOT / "statements.csv").open(encoding="utf-8", newline="") as stream:
        control = {(r["role"], r["tx"], r["statement"]): r for r in csv.DictReader(stream)
                   if r["runtime"] == "lts" and r["mode"] == "PLAN"}
    for (role, tx, stmt), row in go.items():
        equivalent = "LedgerViewer" if role and tx == "rw" else ""
        python = control[equivalent, tx, stmt]
        check(row["rollback_requested"] == ("true" if tx == "rw" else "false"), (role, tx, stmt))
        check((row["control_seq"], row["control_amount"]) == ("1", "23"), (role, tx, stmt))
        check(row["go_code"].upper() == python["code"].replace("_", "") and
              row["plan_nodes"] == python["plan_nodes"], (role, tx, stmt))


if __name__ == "__main__":
    check_fixture()
    check_groups()
    check_statements()
    check_go()
    print("Verified 540 PLAN and PROFILE pairs, 18 relational trees, 372 RPC controls and 108 Go plans.")

