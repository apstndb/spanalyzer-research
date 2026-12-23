"""Recount the four Omni controls from local evidence with no service calls."""

from collections import Counter
from datetime import datetime
import hashlib
from itertools import permutations, product
import json
from pathlib import Path


def load(name):
    return json.loads(Path(__file__).with_name(name + ".json").read_bytes())


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def index(nodes):
    indexed = {n.get("index", 0): n for n in nodes}
    assert len(indexed) == len(nodes)
    assert all(link["childIndex"] in indexed for n in nodes for link in n.get("childLinks", []))
    return indexed


def targets(nodes):
    return [n["metadata"]["scan_target"] for n in nodes if n["displayName"] == "Scan"]


def conditions(nodes, role):
    by_id = index(nodes)
    return [(n, by_id[e["childIndex"]]["shortRepresentation"]["description"])
            for n in nodes for e in n.get("childLinks", []) if e.get("type") == role]


def check_q7():
    data, shapes = load("q7"), load("q7-plans")
    assert data["result"] == [[0, n] for n in range(16)]
    assert data["bind"] == {"val": 0, "k": 16}
    assert set(data["runs"]) == {"forward", "reverse", "clock"}
    by_column = {}
    totals = Counter()
    for order, run in data["runs"].items():
        columns = "GHIJKL" if order == "forward" else "LKJIHG"
        assert "Id INT64 NOT NULL, " + ", ".join(f"{c} INT64 NOT NULL" for c in columns) in run["ddl"][0]
        a, b = run["packages"]["A"], run["packages"]["B"]
        assert a["name"] != b["name"] and a["visible_s"] == 0
        contacts = run["contacts"]
        assert len(contacts) == 10
        for c in contacts:
            pkg = run["packages"][c["label"]]
            assert pkg["analyze_s"] < pkg["visible_s"] < pkg["pinned_s"] < c["sent_s"]
            assert c["code"] == "OK" and c["requested"] == pkg["name"]
            assert abs(c["sent_s"] - pkg["visible_s"] - c["age_s"]) < 0.00001
        if order == "clock":
            assert run["ddl"] == data["runs"]["reverse"]["ddl"]
            assert run["seed"] == data["runs"]["reverse"]["seed"]
            large = check_contact_modes(run)
        else:
            large = check_contact_order(run, order)
        profiles = run["profiles"]
        assert len(profiles) == 24
        assert {p["case"] for p in profiles} == {"-".join(parts) for parts in product("AB", columns, "12")}
        assert [p["case"][:-1] for p in profiles[:12]] == [p["case"][:-1] for p in profiles[:11:-1]]
        for p in profiles:
            label, col, _ = p["case"].split("-")
            pkg = run["packages"][label]
            assert p["requested"] == p["reported"] == pkg["name"]
            assert p["age_s"] + pkg["visible_s"] >= b["visible_s"] + 119.99
            assert p["version"] == "9" and p["batches"] == 1
            assert p["statistics_load_time"] == "0"
            assert p["result"] == digest(data["result"]) and p["returned"] == 16
            assert p["parent"] == 17 and p["rows_scanned"] == p["parent"] + p["child"]
            assert p["child"] == (13600 if label + col in large else 726)
            assert by_column.setdefault(col, p["plan"]) == p["plan"]
            totals[p["child"]] += 1
    assert len(shapes) == 6 and set(by_column.values()) == set(shapes)
    for key, nodes in shapes.items():
        assert digest(nodes) == key and all("executionStats" not in n for n in nodes)
        assert targets(nodes) == ["SouthRows", "$v2", "SouthMap"]
    assert totals == {13600: 32, 726: 40}
    print("Q7: 72 join PROFILEs, 6 shapes, child reads", dict(totals))


def check_contact_order(run, order):
    contacts = run["contacts"]
    a, b = run["packages"]["A"], run["packages"]["B"]
    assert 39 < b["visible_s"] < 40
    sequence = [r["label"] + r["column"] for r in contacts]
    assert sequence == ("AG BH AI BI BJ AJ AH BG BK AK" if order == "forward" else
                        "AH BG BI AI AJ BJ AG BH AK BK").split()
    early = set()
    for c in contacts:
        assert c["mode"] == "PLAN"
        if c["age_s"] < 31:
            early.add(c["label"] + c["column"])
        else:
            assert c["age_s"] >= 69
    assert contacts[5]["sent_s"] - contacts[2]["sent_s"] < 1
    assert len(early) == 4
    # These runs used the client clock just before request preparation.
    # Time zero is the first catalog observation of A, not LRO completion.
    assert contacts[0]["age_s"] < 11 and contacts[0]["sent_s"] - a["analyze_s"] > 106
    assert any(c["label"] == "B" and c["age_s"] >= 70 and
               c["sent_s"] - b["analyze_s"] < 80 for c in contacts)
    return early


def check_contact_modes(run):
    # The first completed poll and first catalog hit need not have the same
    # order. Both follow a negative poll, and the two intervals overlap.
    pkgs = run["packages"]
    assert abs(pkgs["B"]["analyze_s"] - 70) < 0.01
    for key, (done, visible) in {"A": (110.698, 110.710), "B": (5.002, 4.749)}.items():
        p = pkgs[key]
        assert round(p["observed_done_s"] - p["analyze_s"], 3) == done
        assert round(p["visible_s"] - p["analyze_s"], 3) == visible
        before = max(p["last_not_done_s"], p["last_not_visible_s"])
        after = min(p["observed_done_s"], p["visible_s"])
        assert p["analyze_s"] < before < after
        assert max(p["observed_done_s"], p["visible_s"]) < p["pinned_s"]
    contacts = run["contacts"]
    assert [c["label"] + c["column"] for c in contacts] == "AG AH AI AJ AK BK BJ BI BH BG".split()
    for i, c in enumerate(contacts):
        assert abs(c["age_s"] - (10, 35, 45, 55, 65)[i % 5]) < 0.01
        assert c["mode"] == ("PROFILE" if i % 2 else "PLAN")
        if c["mode"] == "PROFILE":
            assert c["version"] == "9" and c["reported"] == c["requested"]
            assert c["reads"] == 800 and c["first_result"] == [["32"]]
            assert c["statistics_load_time"] == "0"
    # Exact observations only. There is no sample strictly between 55 and 65 s.
    return {"AG", "AH", "AI", "AJ", "BK", "BJ", "BI", "BH"}


def check_q11():
    data, plans = load("q11"), load("q11-plans")
    cases = data["cases"]
    saved = load("q11-origins")["cases"]
    assert saved.keys() == cases.keys() and saved["tied0"] == saved["tied1"]
    assert len(cases) == 12 and len(plans) == 11
    assert set(plans) == {r["plan"] for r in cases.values()}
    assert data["inputs"]["optimizer_version"] == "9"
    for label, fields in (("anon", ({"index": "0"}, {"index": "1"})),
                          ("distinct", ({"name": "Pid1"}, {"name": "Cost1"})),
                          ("tied", ({"name": "Pid1"}, {"name": "Pid1"}))):
        left, right = cases[label + "0"], cases[label + "1"]
        assert left["sql"].replace("OFFSET(0)", "OFFSET(1)") == right["sql"]
        assert (left["plan"] == right["plan"]) == (label == "tied")
        for pos, case in enumerate((left, right)):
            ns = plans[case["plan"]]
            assert case["rows"] == [[{"name": "Answer", "value": pos * n * 7}] for n in range(3)]
            assert [n["metadata"] for n in ns if n["displayName"] == "Field"
                    and n["metadata"].get("name") != "N"] == [fields[pos]]
            # The local resolver received the plan alone. Check its output
            # against the public metadata independently of the result rows.
            by_id = index(ns)
            origin, = saved[label + str(pos)]
            step, = origin["field_path"]
            field = by_id[step["index"]]
            assert origin["kind"] == "field_access" and field["metadata"] == fields[pos]
            assert field["childLinks"] == [{"childIndex": origin["reference_index"]}]
            if label == "anon":
                assert step == {"index": field["index"], "ordinal": pos}
            else:
                assert by_id[5]["displayName"] == "Compute Struct"
                name = fields[pos]["name"]
                sources = [{"operator_index": 5, "variable": link["variable"], "child_index": link["childIndex"]}
                           for link in by_id[5]["childLinks"] if link.get("variable") == "v1." + name]
                assert [v["child_index"] for v in sources] == ([15, 16] if label == "tied" else [15 + pos])
                match = {"source": sources[0]} if len(sources) == 1 else {"candidates": sources}
                assert step == {"index": field["index"], "name": name, **match}
            if label == "tied":
                assert field["index"] == 40
    for variant, order in product(("", "suml-", "sumr-"), ("lr", "rl")):
        case = cases[variant + order]
        nodes = plans[case["plan"]]
        by_id = index(nodes)
        scans = {e["variable"]: n["metadata"]["scan_target"] for n in nodes
                 if n["displayName"] == "Scan" for e in n["childLinks"] if "variable" in e}
        actual = {}
        for n in nodes:
            if n["displayName"] == "Compute Struct":
                for e in n["childLinks"]:
                    if "variable" in e:
                        child = by_id[e["childIndex"]]
                        assert child["displayName"] == "Reference"
                        actual[e["variable"]] = scans[child["shortRepresentation"]["description"].removeprefix("$")]
        tables = {"l": "LeftEntries", "r": "RightEntries"}
        remaining = [tables[c] for c in order if "sum" + c + "-" != variant]
        assert actual == dict(zip(("struct.PartC", "struct_1.PartC"), remaining))
        origins = saved[variant + order]
        assert len(origins) == len(actual)
        for origin in origins:
            output, = origin["outputs"]
            owner = by_id[origin["operator_index"]]
            assert origin["kind"] == "struct_fields" and owner["displayName"] == "Compute Struct"
            assert {"variable": output["variable"], "childIndex": output["child_index"]} in owner["childLinks"]
            scan = output["scan"]
            assert scan["column"] == "PartC" and scan["target"] == actual[output["variable"]]
            assert by_id[scan["index"]]["metadata"]["scan_target"] == scan["target"]
        assert {o["outputs"][0]["variable"] for o in origins} == set(actual)
        seek = conditions(nodes, "Seek Condition")
        assert len(seek) == 2
        assert all(("< 120" in expr) == (n["metadata"]["scan_target"] == "LeftEntries") for n, expr in seek)
        assert [row[0]["value"] for row in case["rows"]] == [1, 3, 4]
        for row in case["rows"]:
            values = {v["name"]: v["value"] for v in row}
            for side, nums in (("left", [115]), ("right", [215, 225])):
                expected = sum(nums) if variant == "sum" + side[0] + "-" else [
                    [{"name": "PartC", "value": n}] for n in nums]
                assert values[side + "_a"] == expected
    print("Q11: 12 PLAN and result pairs, 11 distinct plan digests")


def check_q21():
    data, shapes = load("q21"), load("q21-plans")
    assert len(shapes) == 6 and len(data["cases"]) == 48
    assert len({r["id"] for r in data["cases"]}) == 48
    assert {r["case"] for r in data["cases"]} == {
        "-".join(v) for v in product(("unique", "plain"), ("api", "dml"),
                                     ("n2p", "p2n"), ("v", "kv", "kvw"), "12")}
    for name in ("filtered_table", "filtered_index", "back_join"):
        assert data["query_templates"][name].endswith(" WHERE Id=@id AND IEEE_DIVIDE(1.0,V)<0")
    for table, labels in data["plans"].items():
        idx = table[:-1] + "Ix"
        for role, expected in (("filtered_table", [table]), ("filtered_index", [idx]), ("back_join", [idx, table])):
            nodes = shapes[labels[role]]
            assert digest(nodes)[:16] == labels[role] and targets(nodes) == expected
            (owner, predicate), = conditions(nodes, "Residual Condition")
            assert "IEEE_DIVIDE(1, $V) < 0" in predicate
            assert owner["displayName"] == "Filter Scan"
            by_id = index(nodes)
            scan, = [by_id[link["childIndex"]] for link in owner["childLinks"] if not link.get("type")]
            assert scan["displayName"] == "Scan" and scan["metadata"]["scan_target"] == expected[0]
    gaps = Counter()
    snapshots = set()
    for r in data["cases"]:
        layout, _, direction, update, _ = r["case"].split("-")
        initial = 1 if direction == "p2n" else -1
        stale = update == "kv" or (update == "kvw" and layout == "unique")
        assert r["counts"] == [{"v": 4, "kv": 3, "kvw": 6 if layout == "unique" else 9}[update], 7]
        for stage in ("seed", "updated", "moved"):
            time, base, stored, inv_base, inv_stored, rows, covered, joined = r[stage]
            snapshots.add(datetime.fromisoformat(time.replace("Z", "+00:00")))
            assert base == (initial if stage == "seed" else -initial)
            assert stored == (-base if stage == "updated" and stale else base)
            assert inv_base == ("-Infinity" if base < 0 else "Infinity")
            assert inv_stored == ("-Infinity" if stored < 0 else "Infinity")
            assert rows == ([r["id"]] if base < 0 else [])
            assert covered == joined == ([r["id"]] if stored < 0 else [])
            if rows != covered:
                gaps[stage, direction] += 1
    assert len(snapshots) == 144
    assert gaps == {("updated", "p2n"): 12, ("updated", "n2p"): 12}
    print("Q21: 144 snapshots, table and index differed after 24 updates")


def check_fk(r, layout, order, added):
    """Compare constraint pairs, base keys, backing columns and final contents."""
    meta = r["metadata"]
    assert r["ddl_delivery"] == "lro"
    assert meta["parent_pk"] == (["Id"] if layout == "alt" else ["A", "B", "C"])
    assert meta["child_pk"] == ["CB", "CC", "CA"]
    assert r["parent_ddl"].endswith("PRIMARY KEY (" + ", ".join(meta["parent_pk"]) + ")")
    assert r["child_ddl"].endswith("PRIMARY KEY (CB, CC, CA)")
    pairs = [["CA", "B"], ["CB", "C"], ["CC", "A"]]
    if order == "paired":
        pairs = pairs[-1:] + pairs[:-1]
    child_cols, parent_cols = [", ".join(values) for values in zip(*pairs)]
    parent = r["parent_ddl"].split()[2]
    assert r["sql"].endswith(f"FOREIGN KEY ({child_cols}) REFERENCES {parent} ({parent_cols})")
    assert meta["fk_pairs"] == (pairs if added else [])
    assert meta["referenced_parent"] == (parent if added else None)
    assert meta["child_managed"] == ([["CC", "CA", "CB"]] if added and order == "paired" else [])
    assert meta["parent_managed"] == ([["A", "B", "C"]] if added and layout == "alt" else [])
    assert r["parent"] == [["1", "2", "3", "100"]]
    assert r["ddl_code"] == ("OK" if added else "FAILED_PRECONDITION")


def check_q20():
    rows = load("q20")
    operations = ("hit", "miss", "valid", "invalid", "delete", "change")
    assert len(rows) == 22
    assert {r["case"] for r in rows} == {
        "-".join([layout, order, op]) for layout, order, op in product(("pk", "alt"), ("orig", "paired"), operations)
        if op != "change" or layout == "alt"}
    for r in rows:
        layout, order, op = r["case"].split("-")
        paired = order == "paired"
        empty = op in ("hit", "miss")
        match = op not in ("miss", "invalid")
        child = ["2", "3", "1", "101"] if match else ["8", "9", "7", "102"]
        added = empty or (match and paired)
        check_fk(r, layout, order, added)
        writes = r["writes"]
        assert writes[0]["sql"].endswith("VALUES (1, 2, 3, 100)")
        assert writes[1]["sql"].endswith("VALUES (" + ", ".join(child) + ")")
        inserted = not empty or (match and paired)
        assert r["child"] == ([child] if inserted else [])
        counts = [4, (5 if inserted else None) if empty else 4]
        if added and op in ("delete", "change"):
            counts.append(None)
            action = "DELETE FROM" if op == "delete" else "UPDATE"
            assert writes[-1]["sql"].startswith(action) and writes[-1]["sql"].endswith("WHERE Id = 100")
            if op == "change":
                assert "SET B = 4" in writes[-1]["sql"]
        assert [w["count"] for w in writes] == counts
        failure = "INTERNAL" if empty and not paired else "FAILED_PRECONDITION"
        for w in writes:
            assert (w["code"], w["stage"]) == (("OK", "ok") if w["count"] is not None else (failure, "dml"))
        if added:
            assert (r["code"], r["stage"]) == (writes[-1]["code"], writes[-1]["stage"])
        else:
            assert (r["code"], r["stage"]) == ("FAILED_PRECONDITION", "ddl")
    print("Q20: 22 DDL and DML controls, including 3 rejected parent writes")


def check_permutations():
    rows = load("q20-permutations")
    suffixes = ["".join(p) for p in permutations("123")]
    assert len(rows) == 24
    assert {r["case"] for r in rows} == {
        "-".join(v) for v in product(("pk", "alt"), ("orig", "paired"), suffixes)}
    mismatches = Counter()
    for r in rows:
        layout, order, digits = r["case"].split("-")
        assert r["child"] == [[*digits, "101"]]
        assert [w["count"] for w in r["writes"]] == [4, 4]
        assert all(w["code"] == "OK" for w in r["writes"])
        assert r["join_sql"].endswith("ON t.CA=p.B AND t.CB=p.C AND t.CC=p.A")
        # A count after ADD can depend on the constraint. Compare the two
        # independent base rows directly in the declared correspondence.
        a, b, c, _ = r["parent"][0]
        ca, cb, cc, _ = r["child"][0]
        logical = (ca, cb, cc) == (b, c, a)
        prefix = (cb, cc, ca) == (a, b, c)
        added = prefix if order == "orig" else logical
        check_fk(r, layout, order, added)
        assert r["join_count"] == int(logical or added)
        if logical != added:
            mismatches[order, digits] += 1
    assert mismatches == {("orig", "231"): 2, ("orig", "312"): 2}
    print("Q20: 24 permutations, 2 matching rows rejected and 2 unmatched rows accepted")


def check_joins():
    rows = load("q20-joins")
    assert len(rows) == 8
    assert {r["case"] for r in rows} == {
        "-".join(v) for v in product(("pk", "alt"), ("orig", "paired"), ("231", "312"))}
    perms = {r["case"]: r for r in load("q20-permutations")}
    totals = Counter()
    for r in rows:
        layout, order, digits = r["case"].split("-")
        base = perms[r["case"]]
        assert all(r[k] == base[k] for k in ("parent_ddl", "child_ddl", "sql", "writes", "ddl_code"))
        parent = r["parent_ddl"].split()[2]
        child = r["child_ddl"].split()[2]
        added = r["ddl_code"] == "OK"
        phases = r["phases"]
        assert set(phases) == ({"before", "after", "dropped"} if added else {"before", "after"})
        if added:
            assert r["drop_code"] == "OK" and r["drop_sql"] == f"ALTER TABLE {child} DROP CONSTRAINT " + r["sql"].split()[5]
        match = digits == "231"
        assert phases["after"]["count"]["rows"] == [[base["join_count"]]]
        for phase, p in phases.items():
            assert p["child"] == [[int(i) for i in base["child"][0]]]
            assert p["parent"] == [[int(i) for i in base["parent"][0]]]
            assert p["count"]["sql"] == base["join_sql"]
            assert p["payload"]["sql"].endswith("ON t.CA=p.B AND t.CB=p.C AND t.CC=p.A")
            assert p["cast"]["sql"].endswith("ON CAST(t.CA AS STRING)=CAST(p.B AS STRING) AND "
                                              "CAST(t.CB AS STRING)=CAST(p.C AS STRING) AND "
                                              "CAST(t.CC AS STRING)=CAST(p.A AS STRING)")
            for name in ("count", "payload", "cast"):
                result = p[name]
                assert result["sql"] == phases["before"][name]["sql"]
                scans = [s[1] for s in result["scans"]]
                assert result["stats"]["optimizer_version"] == "9"
                assert result["stats"]["rows_scanned"] == sum(int(z) for _, _, z in result["scans"] if z is not None)
                eliminated = added and phase == "after" and name == "count"
                assert (parent not in scans) == eliminated
                assert any(s == child or s.startswith("IDX_" + child + "_") for s in scans)
                if eliminated:
                    assert len(scans) == 1 and "Distributed Cross Apply" not in dict(result["relations"]).values()
                expected = ([[101, 100]] if match else []) if name == "payload" else [[int(match or eliminated)]]
                assert result["rows"] == expected
                if name == "count" and not match:
                    assert result["stats"]["rows_scanned"] == 1
                if r["case"] == "pk-orig-312" and name == "count":
                    index(result["nodes"])
                    assert targets(result["nodes"]) == scans
                totals[name] += 1
    assert totals == {"count": 20, "payload": 20, "cast": 20}
    print("Q20: 60 profiles, both unmatched count queries returned 0, 1, 0 across ADD and DROP")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_q7()
    check_q11()
    check_q20()
    check_permutations()
    check_joins()
    check_q21()
