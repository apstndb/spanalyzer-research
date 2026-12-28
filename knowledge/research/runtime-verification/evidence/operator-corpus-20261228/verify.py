"""Check archived QueryPlans and direct captures offline. Use --extract DIR to
rebuild archived QueryPlans in a new directory. Family labels are expectations
for plan consumers. This script checks the underlying nodes and links.
"""

import argparse
import hashlib
import json
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parent
TREES = "optimizer-version-history-20261213/trees/"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def archived_plan(case, inputs):
    source = case["source"]
    raw = inputs[source["path"]]
    if "line" in source:
        lines = raw.splitlines()
        require(1 <= source["line"] <= len(lines), "invalid PLAN locator")
        item = json.loads(lines[source["line"] - 1])
        require(case["runtime"] == "Managed Spanner", "wrong PLAN runtime")
        require(item.get("step", item.get("label")) == source["label"], "wrong PLAN case")
        require(case["mode"] == "PLAN" and item["sql"] == case["sql"], "wrong PLAN SQL")
        if "at" in item:
            require(json.loads(lines[0])["backend"] == "managed", "wrong join backend")
            require(item["plan_requested"] and item["at"] == case["observed_at"], "wrong PLAN")
            require(source["label"].startswith(f"v{case['optimizer_request']}/"), "wrong request")
        else:
            receipt = json.loads(inputs[source["receipt"]])
            window = receipt["observed_on"] + " " + receipt["managed_observation_window_jst"] + " JST"
            require(case["observed_at"] == window and case["optimizer_request"] == "default",
                    "wrong default optimizer observation")
            require(any(cap["runtime"] == case["runtime"] and cap["dialect"] == "GoogleSQL"
                        and cap["observations"] == Path(source["path"]).name
                        for cap in receipt["captures"]), "wrong PLAN receipt")
        if "execution_line" in source:
            require(1 <= source["execution_line"] <= len(lines), "invalid execution locator")
            run = json.loads(lines[source["execution_line"] - 1])
            require(run["sql"] == item["sql"] and not run.get("plan_requested"), "wrong execution")
            rows = run["rows"]
            require((len(rows) if isinstance(rows, list) else rows) == case["result_rows"],
                    "unexpected execution row count")
        return item["plan"]

    data = json.loads(raw)
    require(1 <= source["capture"] <= len(data["captures"]), "invalid PROFILE locator")
    run = data["captures"][source["capture"] - 1]
    runtime = json.loads(inputs[source["receipt"]])["runtimes"]["r61"]["runtime"]
    version = "Omni " + runtime["version"]
    identity = " ".join(("Spanner", version, runtime["platform"], runtime["image"].split("@")[1]))
    require(run["runtime"] == version and case["runtime"] == identity, "wrong PROFILE runtime")
    require(run["api_version"] == case["optimizer_request"], "wrong API version")
    require(case["mode"] == "PROFILE" and run["case"] == source["label"], "wrong PROFILE")
    for key in ("sql", "observed_at", "optimizer_version", "rows_scanned"):
        require(run[key] == case[key], f"wrong PROFILE {key}")
    require(run["optimizer_statistics_package"] == case["statistics_package"], "wrong restored package")
    require(data["result_rows"] == case["result_rows"], "unexpected PROFILE row count")
    # This pinned helper restores the saved PROFILE counters, replacing any
    # PLAN-only executionStats. Its rendering and network paths are not run.
    helper = TREES + "replay.py"
    require(helper in inputs, "missing replay helper pin")
    return runpy.run_path(str(EVIDENCE / helper))["query_plan"](data, run, "PROFILE")


def encode(plan):
    # Keep the original proto field spellings and one complete node per line.
    (key, nodes), = plan.items()
    rows = [json.dumps(n, separators=(",", ":"), allow_nan=False) for n in nodes]
    return ('{"' + key + '":[\n' + ',\n'.join(rows) + '\n]}\n').encode()


def check_nodes(case, raw):
    plan = raw.get("queryPlan", raw.get("query_plan", raw))
    nodes = plan.get("planNodes", plan.get("plan_nodes"))
    require(nodes and case["operators"], "empty graph or operator selection")
    names = []
    links = []
    for i, node in enumerate(nodes):
        index = node.get("index", 0)
        require(type(index) is int and index == i, f"wrong index at {i}")
        names.append(node.get("displayName", node.get("display_name")))
        links.append([(link.get("childIndex", link.get("child_index")), link.get("type", ""))
                      for link in node.get("childLinks", node.get("child_links", []))])

    # Scalar references can point backwards and multiple links can share a node.
    seen = set()
    active = set()

    def visit(i):
        require(type(i) is int and 0 <= i < len(nodes), f"invalid child {i}")
        require(i not in active, f"cycle at {i}")
        if i not in seen:
            active.add(i)
            for child, _ in links[i]:
                visit(child)
            active.remove(i)
            seen.add(i)

    visit(0)
    require(len(seen) == len(nodes), "unreachable node")

    for op in case["operators"]:
        i = op["index"]
        require(i in seen and op["family"] and names[i] == op["name"], f"wrong operator at {i}")
        require(nodes[i]["kind"] == op.get("kind", "RELATIONAL"), f"wrong kind at {i}")
        for key, value in op.get("metadata", {}).items():
            require(nodes[i]["metadata"].get(key) == value, f"wrong {key} at {i}")
        if "parent" in op:
            parent = op["parent"]
            require(parent in seen and (i, op["edge"]) in links[parent], f"missing edge to {i}")
        if "executions" in op:
            stats = nodes[i]["executionStats"]["execution_summary"]
            require(stats["num_executions"] == str(op["executions"]), f"wrong executions at {i}")
    for name in case.get("absent", []):
        require(name not in names, f"unexpected {name}")
    return len(nodes)


def check_direct(case, raw):
    stats = raw["queryStats"]
    require(case["mode"] == "PROFILE" and stats["query_text"] == case["sql"], "wrong SQL")
    require(case["runtime"].startswith("Spanner Omni 2026.r6.3 linux/arm64 sha256:")
            and case["optimizer_request"] == 9 and stats["optimizer_version"] == case["optimizer_version"] == "9",
            "wrong direct capture")
    for wire, key in (("rows_returned", "result_rows"), ("rows_scanned", "rows_scanned")):
        require(int(stats[wire]) == case[key], f"wrong {key}")
    package = stats["optimizer_statistics_package"]
    require(package == case["statistics_package"] and package.startswith("analyze_") == case["setup"]["analyze"],
            "wrong statistics package")
    require(case["setup"]["ddl"] and case["setup"].get("seed", case["setup"].get("seed_template")),
            "missing fixture")


def check_recursion(control, cases):
    graph = cases[control["graph"]]
    require(control["cte_sql"].startswith("WITH RECURSIVE ") and graph["sql"].startswith("GRAPH Roads "),
            "missing recursion probes")
    require(control["optimizer_request"] == graph["optimizer_request"], "wrong recursion request")
    versions = set()
    for runtime in control["runtimes"]:
        versions.add(runtime["runtime"].split()[2])
        observations = runtime["observations"]
        require([o["mode"] for o in observations] == ["PLAN", "PROFILE"], "missing recursion mode")
        for row in observations:
            require(row["cte_code"] == "INVALID_ARGUMENT" and "RECURSIVE is not supported" in row["cte_error"],
                    "unexpected CTE outcome")
            require(row["graph_nodes"] == 72 and row["recursive_nodes"] == [4, 21],
                    "unexpected recursion shape")
            if row["mode"] == "PROFILE":
                require(row["optimizer_version"] == "9" and row["result_ids"] == [1, 2, 3]
                        and row["rows_scanned"] == graph["rows_scanned"] == 7, "unexpected path result")
                if runtime["runtime"] == graph["runtime"]:
                    require(row["graph_at"] == graph["observed_at"], "wrong retained graph")
    require(versions == {"2026.r4-lts.5", "2026.r6.3"} and
            graph["runtime"] in {r["runtime"] for r in control["runtimes"]}, "wrong recursion engines")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", type=Path, metavar="DIR")
    args = parser.parse_args()
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    inputs = {}
    for name, digest in manifest["sources"].items():
        path = (EVIDENCE / name).resolve()
        require(path.is_relative_to(EVIDENCE), f"invalid source path: {name}")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, f"source changed: {name}")
        inputs[name] = raw

    if args.extract:
        args.extract.mkdir()
    files = set()
    total = 0
    for case in manifest["cases"]:
        name = case["file"]
        require(Path(name).name == name and name not in files, f"invalid or duplicate file: {name}")
        files.add(name)
        require(case["sql"] and case["runtime"] and case["observed_at"], f"incomplete case: {name}")
        if "source" in case:
            raw = encode(archived_plan(case, inputs))
        else:
            raw = (HERE / name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == case["sha256"], f"hash mismatch: {name}")
        parsed = json.loads(raw)
        if "source" not in case:
            check_direct(case, parsed)
        count = check_nodes(case, parsed)
        total += count
        if args.extract and "source" in case:
            (args.extract / name).write_bytes(raw)
        else:
            require(raw == (HERE / name).read_bytes(), f"fixture changed: {name}")
        print(f"{name}: {case['mode']} {count} nodes")
    require(files == {f.name for f in HERE.glob("*.json")} - {"manifest.json"}, "unexpected fixture set")
    require(len(files) == 10 and total == 397, "incomplete operator corpus")
    check_recursion(manifest["recursion_controls"], {c["file"]: c for c in manifest["cases"]})
    print(f"{len(files)} fixtures, {total} nodes")


if __name__ == "__main__":
    main()
