"""Compare the managed GoogleSQL replay with the retained Omni controls offline."""

from collections import Counter
from datetime import datetime
import hashlib
from itertools import permutations, product
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OMNI = ROOT.parent / "omni-plan-questions-20261222"
STAGES = ("seed", "updated", "moved")
ROLES = ("filtered_table", "filtered_index", "back_join")


def load(name, folder=ROOT):
    return json.loads((folder / (name + ".json")).read_bytes())


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def cases(data, count):
    by_case = {row["case"]: row for row in data}
    assert len(data) == len(by_case) == count
    return by_case


def check_stats(read):
    assert read["version"] == "9" and isinstance(read["package"], str)
    assert read["scanned"] == sum(int(n) for _, _, n in read["scans"] if n is not None)
    return [target for _, target, _ in read["scans"]]


def check_tree(key, nodes):
    assert key == digest(nodes)[:16]
    index = {n.get("index", 0): n for n in nodes}
    assert len(nodes) == len(index)
    assert all(e["childIndex"] in index for n in nodes for e in n.get("childLinks", []))
    return index


def timestamp(s):
    assert s.endswith("Z")
    # Some timestamps omit trailing fractional zeros. Python 3.10's
    # fromisoformat only accepts three or six digits, while %f accepts 1..6.
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f%z")


def check_inputs():
    run = load("run")
    assert (run["engine"], run["dialect"]) == ("managed Spanner", "GoogleSQL")
    assert run["google_cloud_spanner"] == "3.72.3" and run["service_build"] is None
    assert set(run["fixture_sha256"]) == {
        "q20.json", "q20-permutations.json", "q20-joins.json", "q21.json", "q21-plans.json"}
    for name, value in run["fixture_sha256"].items():
        assert value == hashlib.sha256((OMNI / name).read_bytes()).hexdigest()
    expected = dict(joins=8, controls=22, permutations=24, sign=48, vw=16)
    assert {k: v["cases"] for k, v in run["runs"].items()} == expected
    for group, details in run["runs"].items():
        assert details["complete"].startswith("2026-12-22T")
        if group != "vw":
            assert datetime.fromisoformat(details["complete"]) > datetime.fromisoformat(details["setup_complete"])
        opts = run["query_options"][group]
        if group in ("sign", "vw"):
            assert opts is None
        else:
            assert opts == dict(optimizer_version="9", optimizer_statistics_package="")


def check_fk_group(name, n):
    omni = cases(load(name, OMNI), n)
    data = cases(load(name), n)
    assert data.keys() == omni.keys()
    for label, r in data.items():
        ref = omni[label]
        assert (r["ddl_code"], r["ddl_delivery"], r["ddl_message"]) == (
            ref["ddl_code"], ref["ddl_delivery"], ref["ddl_message"])
        assert (r["code"], r["stage"]) == (ref["code"], ref["stage"])
        assert r["writes"] == [{k: w[k] for k in ("code", "stage", "count")} for w in ref["writes"]]
        for key in ("parent", "child"):
            assert r[key] == [[int(v) for v in row] for row in ref[key]]
        assert r["parent"] == [[1, 2, 3, 100]]
        # The two declarations pair the same columns. Read the actual catalog after ADD.
        meta = r["metadata"]
        assert meta == ref["metadata"]
        layout, order, _ = label.split("-")
        added = r["ddl_code"] == "OK"
        assert meta["parent_pk"] == (["Id"] if layout == "alt" else ["A", "B", "C"])
        assert meta["child_pk"] == ["CB", "CC", "CA"]
        assert meta["parent_managed"] == ([["A", "B", "C"]] if added and layout == "alt" else [])
        assert meta["child_managed"] == ([["CC", "CA", "CB"]] if added and order == "paired" else [])
        assert dict(meta["fk_pairs"]) == ({"CA": "B", "CB": "C", "CC": "A"} if added else {})
        assert meta["referenced_parent"] == (ref["parent_ddl"].split()[2] if added else None)
    return data


def check_fk():
    controls = check_fk_group("q20", 22)
    inserts = Counter()
    for label, row in controls.items():
        _, order, action = label.split("-")
        if action in ("hit", "miss"):
            assert row["ddl_code"] == "OK"
            inserts[order, action, row["code"]] += 1
        elif action in ("delete", "change"):
            assert row["stage"] == ("ddl" if order == "orig" else "dml")
    assert inserts == {("orig", "hit", "INTERNAL"): 2, ("orig", "miss", "INTERNAL"): 2,
                       ("paired", "hit", "OK"): 2, ("paired", "miss", "FAILED_PRECONDITION"): 2}

    records = check_fk_group("q20-permutations", 24)
    omni = cases(load("q20-permutations", OMNI), 24)
    assert records.keys() == {"-".join(p) for p in product(
        ("pk", "alt"), ("orig", "paired"), ("".join(s) for s in permutations("123")))}
    errors = Counter()
    for label, r in records.items():
        _, order, child = label.split("-")
        assert r["child"] == [[*map(int, child), 101]]
        # Count queries may lose a join after validation. Derive truth from independent reads.
        a, b, c, _ = r["parent"][0]
        ca, cb, cc, _ = r["child"][0]
        match = (ca, cb, cc) == (b, c, a)
        added = r["ddl_code"] == "OK"
        if match != added:
            errors[order, child] += 1
        assert r["join_count"] == omni[label]["join_count"] == int(match or added)
    assert errors == {("orig", "312"): 2, ("orig", "231"): 2}
    print("Q20 matches Omni on 22 DDL/DML controls and 24 permutations, including 4 wrong decisions.")
    return records


def check_joins():
    refs = cases(load("q20-joins", OMNI), 8)
    observed = cases(load("q20-joins"), 8)
    shapes = load("q20-shapes")
    examples = shapes["examples"]
    relations = shapes["relations"]
    used, singles = set(), set()
    packages = Counter()
    for key, nodes in examples.items():
        check_tree(key, nodes)
        assert relations[key] == [[n.get("index", 0), n["displayName"]] for n in nodes if n["kind"] == "RELATIONAL"]
    for label, ref in refs.items():
        r = observed[label]
        parent = ref["parent_ddl"].split()[2]
        child = ref["child_ddl"].split()[2]
        assert (r["ddl_code"], r["ddl_delivery"], r["drop_code"]) == (
            ref["ddl_code"], ref["ddl_delivery"], ref["drop_code"])
        added = r["ddl_code"] == "OK"
        assert added == ("single_snapshot" in r)
        phases = {"before", "after", "dropped"} if added else {"before", "after"}
        assert set(r["phases"]) == set(ref["phases"]) == phases
        for phase, group in r["phases"].items():
            expected = ref["phases"][phase]
            assert group["parent"] == expected["parent"] == [[1, 2, 3, 100]]
            assert group["child"] == expected["child"] == [[*map(int, label[-3:]), 101]]
            match = label.endswith("231")
            for kind in ("count", "payload", "cast"):
                read = group[kind]
                plan = read["plan"]
                used.add(plan)
                targets = check_stats(read)
                packages[read["package"]] += 1
                other = expected[kind]
                assert relations[plan] == other["relations"]
                assert read["rows"] == other["rows"] and read["scans"] == other["scans"]
                assert (read["version"], read["scanned"]) == (
                    other["stats"]["optimizer_version"], other["stats"]["rows_scanned"])
                if "nodes" in other:
                    assert examples[plan] == other["nodes"]
                omitted = added and phase == "after" and kind == "count"
                assert (parent not in targets) == omitted
                assert child in targets or any(t.startswith("IDX_" + child + "_") for t in targets)
                if kind == "payload":
                    assert read["rows"] == ([[101, 100]] if match else [])
                else:
                    assert read["rows"] == [[int(match or omitted)]]
                if label.endswith("orig-312") and kind == "count":
                    # A zero-row lookup still has a Scan. ADD removes the node.
                    assert read["scanned"] == 1
                    assert plan in examples
                    assert [(i, n["metadata"]["scan_target"]) for i, n in check_tree(plan, examples[plan]).items()
                            if n["displayName"] == "Scan"] == [(i, t) for i, t, _ in read["scans"]]
        if added:
            tx = r["single_snapshot"]
            singles.add(timestamp(tx["ts"]))
            for k in ("parent", "child", "count", "payload", "cast"):
                used.add(tx[k]["plan"])
                check_stats(tx[k])
                after = r["phases"]["after"][k]
                if k in ("parent", "child"):
                    assert tx[k]["rows"] == after
                else:
                    assert all(tx[k][f] == after[f] for f in ("rows", "plan", "scans", "scanned"))
    assert used == relations.keys() and len(singles) == 4
    assert sum(packages.values()) == 60
    print("Q20 matches 60 Omni v9 profiles by rows, scan targets, scan counts and relational nodes.")
    print("Four extra snapshots read both rows and all three joins after successful ADD.")


def check_parent():
    records = cases(load("q20-permutations"), 24)
    joins = cases(load("q20-joins"), 8)
    parents = cases(load("q20-parent"), 4)
    assert set(parents) == {k for k, r in records.items() if r["ddl_code"] == "OK"}
    relations = load("q20-shapes")["relations"]
    extra = load("q20-base-shapes")
    times, used = set(), set()
    for name, row in parents.items():
        earlier = records[name]
        table = earlier["metadata"]["referenced_parent"]
        tx = row["before"]
        times.add(timestamp(tx["ts"]))
        assert set(tx) == {"parent", "child", "count", "payload", "cast", "ts"}
        for k in ("parent", "child", "count", "payload", "cast"):
            read = tx[k]
            same = joins[name]["single_snapshot"][k]
            targets = check_stats(read)
            plan = read["plan"]
            assert read["rows"] == same["rows"]
            if k in ("parent", "child"):
                # These two reads explicitly force _BASE_TABLE.
                assert targets == [table if k == "parent" else "C" + table[1:]]
                assert read["rows"] == earlier[k] == row["after"][k]
                assert read["scanned"] == 1
            if k == "parent" and name.startswith("alt-"):
                assert plan not in relations
                nodes = check_tree(plan, extra[plan])
                assert [(i, n["metadata"]["scan_target"]) for i, n in nodes.items()
                        if n["displayName"] == "Scan"] == [(i, t) for i, t, _ in read["scans"]]
                used.add(plan)
            else:
                assert plan in relations
                assert all(read[f] == same[f] for f in ("plan", "scans", "scanned"))
        expected = "INTERNAL" if name.endswith("orig-312") else "FAILED_PRECONDITION"
        assert row["write"] == dict(sql=f"DELETE FROM {table} WHERE Id = 100",
                                    stage="dml", code=expected, count=None)
    assert len(times) == 4 and len(extra) == 2 and used == extra.keys()
    print("Four more snapshots forced base reads. Both invalid pairs returned INTERNAL on parent DELETE.")


def signed_paths(shapes):
    # The residual's input identifies which copy of V was tested in the back join.
    for key, nodes in shapes["plans"].items():
        index = check_tree(key, nodes)
        owner, = [n for n in nodes for e in n.get("childLinks", [])
                  if e.get("type") == "Residual Condition" and
                  "IEEE_DIVIDE(1, $V) < 0" in index[e["childIndex"]]["shortRepresentation"]["description"]]
        assert owner["displayName"] == "Filter Scan"
        child, = [index[e["childIndex"]] for e in owner["childLinks"] if not e.get("type")]
        assert child["displayName"] == "Scan"
        scans = [(n.get("index", 0), n["metadata"]["scan_target"])
                 for n in nodes if n["displayName"] == "Scan"]
        assert child["metadata"]["scan_target"] == scans[0][1]
        yield key, scans


def check_q21():
    omni = load("q21", OMNI)
    data = load("q21")
    shapes = load("q21-shapes")
    vw = load("q21-vw")
    assert data["stage_columns"] == omni["stage_columns"]
    assert tuple(data["profile_columns"]) == ROLES
    assert vw["sql"] == omni["query_templates"]["update_kvw"].replace("K=@k, ", "")
    assert vw["mutation_columns"] == ["Id", "V", "W"]
    table_sql = omni["query_templates"]["filtered_table"]
    key_sql = table_sql.replace("Id=@id", "K=@k AND J=@j")
    hint = "@{FORCE_INDEX=_BASE_TABLE}"
    assert data["extra_sql"] == dict(id=table_sql.replace(hint, ""), base_key=key_sql, key=key_sql.replace(hint, ""))
    assert data["extra_columns"] == ["timestamp", "id_ids", "base_key_ids", "key_ids",
                                     "id_profile", "base_key_profile", "key_profile"]
    other = cases(omni["cases"], 48)
    primary = cases(data["cases"], 48)
    control = cases(vw["cases"], 16)
    assert primary.keys() == other.keys()
    assert control.keys() == {k.replace("-kvw-", "-vw-") for k in other if "-kvw-" in k}
    assert all(shapes["plans"][k] == tree for k, tree in load("q21-plans", OMNI).items())
    targets = dict(signed_paths(shapes))
    assert len(targets) == 10
    assert [x["id"] for x in data["cases"] + vw["cases"]] == list(range(1, 65))
    timestamps, used_plans = set(), set()
    gaps, extra_gaps = Counter(), Counter()
    for rows, profiles in [(primary, shapes["profiles"]), (control, vw["profiles"])]:
        used = set()

        def read(code):
            p = profiles[code]
            used.add(code)
            used_plans.add(p["plan"])
            assert code == digest(p)[:8]
            assert targets[p["plan"]] == [(i, t) for i, t, _ in p["scans"]]
            return check_stats(p)

        for label, r in rows.items():
            layout, method, direction, variant, repeat = label.split("-")
            assert method in ("dml", "api") and repeat in ("1", "2")
            prefix = "Plain" if layout == "plain" else "Unique"
            table, index = prefix + "T", prefix + "Ix"
            key = r["id"]
            initial = 1 if direction == "p2n" else -1
            stale = variant == "kv" or (variant == "kvw" and layout == "unique")
            update = {"v": 4, "kv": 3, "kvw": 6 if layout == "unique" else 9, "vw": 6}[variant]
            assert r["seed_count"] == 11 and r["counts"] == [update, 7]
            if label in other:
                ref = other[label]
                assert (key, r["counts"]) == (ref["id"], ref["counts"])
            sequence = []
            for phase in STAGES:
                ts, base, stored, inv, copy, ids, covered, joined = r[phase]
                sequence.append(timestamp(ts))
                assert base == (initial if phase == "seed" else -initial)
                assert stored == (-base if stale and phase == "updated" else base)
                assert inv == ("-Infinity" if base < 0 else "Infinity")
                assert copy == ("-Infinity" if stored < 0 else "Infinity")
                assert ids == ([key] if base < 0 else [])
                assert covered == joined == ([key] if stored < 0 else [])
                if ids != covered:
                    gaps[phase, direction] += 1
                codes = r["profiles"][phase]
                assert [read(code) for code in codes] == [[table], [index], [index, table]]
                assert [profiles[k]["plan"] for k in codes] == [omni["plans"][table][role] for role in ROLES]
                if label in other:
                    assert r[phase][1:] == ref[phase][1:]
                    # Compare identical K and J predicates in a second transaction.
                    when, by_id, forced, chosen, *extra = r["extra"][phase]
                    sequence.append(timestamp(when))
                    assert [read(code) for code in extra] == [[table], [table], [index]]
                    assert by_id == forced == ids and chosen == covered
                    if forced != chosen:
                        extra_gaps[phase, direction] += 1
            assert sequence == sorted(sequence) and len(set(sequence)) == len(sequence)
            assert timestamps.isdisjoint(sequence)
            timestamps.update(sequence)
        assert used == profiles.keys()
    assert used_plans == targets.keys() and len(timestamps) == 144 + 144 + 48
    assert gaps == extra_gaps == {("updated", "p2n"): 12, ("updated", "n2p"): 12}
    print("Q21 matches Omni on 48 sequences and 144 snapshots. The index missed 12 IDs and added 12.")
    print("Managed controls reproduced all 24 gaps without forcing the index. V,W alone agreed in 16/16.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_inputs()
    check_fk()
    check_joins()
    check_parent()
    check_q21()
