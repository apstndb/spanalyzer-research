"""Replay the managed GoogleSQL comparison against all three Omni captures offline."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import gzip
import json
import re

import verify as local
from with_package import pinned

ROOT = local.ROOT
IS, SYS = local.IS, local.SYS
IMAGES = ("lts", "r61", "r62")
SETTINGS = ("", "OFF", "AUTO", "ON")
V4_SYS = {"ROW_DELETION_POLICIES", "SUPPORTED_OPTIMIZER_VERSIONS", "TASKS"}
WINDOWS = ("10MINUTE", "HOUR", "MINUTE")
TXN = {"TXN_STATS_TOP_" + w for w in WINDOWS}
LOCK = {"LOCK_STATS_TOTAL_" + w for w in WINDOWS}
EXTRA = ("LOCK_LATENCY_DISTRIBUTION", "LOCK_LATENCY_DISTRIBUTION_JSON_STRING")
LITERAL = "ARRAY<STRUCT<Id INT64>>[]"


def instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def check_bind_types(rows):
    # In Python, False == 0 and True == 1. Value equality cannot check SQL bind types.
    for r in rows:
        bind = r.get("bind") or r.get("binds") or {}
        if "n" in bind:
            assert type(bind["n"]) is int
        if "b" in bind:
            assert type(bind["b"]) is bool


def read(stem, producer, fixed, stats):
    stem = ("fixed-" if fixed else "") + stem
    data = gzip.decompress((ROOT / f"{stem}.jsonl.gz").read_bytes())
    first, *rows, last = map(json.loads, data.splitlines())
    assert first["engine"] == "managed" and first["start"] < last["endUTC"]
    source = (ROOT / producer).read_text()
    assert first.get("requestedPackage") == (stats if fixed else None)
    assert first["source"] == sha256((pinned(source) if fixed else source).encode()).hexdigest()
    if producer == "managed.go.txt":
        assert first["dialect"] == "GoogleSQL" and first["ddl"] == local.DDL
    check_bind_types(rows)
    return rows, (instant(first["start"]), instant(last["endUTC"]))


def read_pass(fixed, stats):
    obs, (start, end) = read("managed", "managed.go.txt", fixed, stats)
    cross, (cross_start, cross_end) = read("managed-cross", "cross.go.txt", fixed, stats)
    assert start < cross_start < cross_end < end
    if not fixed:
        # The name carries a timestamp. It does not tell us when readers could use it.
        stamp = datetime.strptime(stats, "auto_%Y%m%d_%H_%M_%SUTC").replace(tzinfo=timezone.utc)
        assert stamp < start
        # Each stream preserves output order from several workers, not request order.
        for stream in (obs, cross):
            names = [r.get("optimizer_statistics_package", r.get("package")) for r in stream
                     if r.get("code") == "OK" and r.get("mode", "PROFILE") == "PROFILE"]
            assert set(names) == {"", stats}
            first = names.index(stats)
            assert first > 0 and "" in names[first + 1:]
            next_empty = names.index("", first + 1)
            assert stats in names[next_empty + 1:]
            if stream is obs:
                assert first == 1403
    return obs, cross, (start, end)


def inventory(obs):
    views = [(r["schema"], v) for r in obs if "tables" in r for v in r["tables"]]
    cols = {t: {} for t in views}
    assert len(cols) == len(views)
    for r in obs:
        if "col" in r:
            fields = cols[r["schema"], r["table"]]
            assert r["col"] not in fields and r["position"] == len(fields) + 1
            fields[r["col"]] = r["type"]
    assert all(cols.values())
    return cols


def signature(cols):
    return [name + " " + re.sub(r"\((MAX|\d+)\)", "", typ) for name, typ in cols.items()]


def fallback(t):
    return t[0] == IS or (t[0] == SYS and t[1] in V4_SYS)


def catalog(obs, queries, columns):
    assert len(obs) == 8 + 2 + 940 + 3407 + 3901
    assert len(queries) == 3407
    assert Counter(s for s, _ in columns) == {IS: 48, SYS: 52}
    assert [sum(len(cols) for (s, _), cols in columns.items() if s == schema)
            for schema in (IS, SYS)] == [310, 630]
    for r in queries.values():
        if r["mode"] == "PROFILE" and r["code"] == "OK":
            assert isinstance(r["optimizer_statistics_package"], str)
    bad, nested = Counter(), Counter()
    for t, cols in columns.items():
        star = local.select("*", *t)
        sig = signature(cols)
        assert queries[star, "bare", "PLAN"]["fields"] == sig
        arrays = [f for f, typ in cols.items() if "ARRAY<STRUCT<" in typ]
        rejected = set()
        for col in arrays:
            assert t[0] == SYS
            errors = local.literal_errors(col)
            nested.update(errors)
            rejected.update(errors)
            expr = f"a.`{col}`"
            local.check_shape(queries, local.select(expr, *t), errors, modes=("NORMAL",),
                              expected=signature({col: cols[col]}))
            local.check_shape(queries, local.select(f"ARRAY_LENGTH({expr}) AS n", *t),
                              set(), ("false", "l0"), ("NORMAL",), ["n INT64"])
        if arrays:
            omit = ", ".join(f"`{name}`" for name in arrays)
            kept = [f for f in sig if f.split()[0] not in arrays]
            local.check_shape(queries, local.select(f"* EXCEPT ({omit})", *t), set(),
                              ("false", "l0", "fl1"), expected=kept)
        bad.update(rejected)
        local.check_shape(queries, star, rejected, expected=sig)
        for auto in SETTINGS:
            sql = local.hint(auto) + star
            local.check_shape(queries, sql, set() if auto == "ON" else rejected,
                              ("l0", "p0"), ("PROFILE",), sig)
            for end in ("l0", "p0"):
                r = queries[sql, end, "PROFILE"]
                if r["code"] == "OK":
                    assert r["optimizer_version"] == ("4" if fallback(t) else "9")
    assert bad == dict(false=4, l0=19, fl1=19)
    assert nested == dict(false=5, l0=56, fl1=56)


def examples(qs, baselines):
    lock = local.select("a.SAMPLE_LOCK_REQUESTS", SYS, "LOCK_STATS_TOP_MINUTE")
    txn = local.select("a.OPERATIONS_BY_TABLE", SYS, "TXN_STATS_TOP_MINUTE")
    expr = "SELECT ARRAY(SELECT AS STRUCT b.Id FROM P AS b) AS xs FROM P AS a"
    for auto in SETTINGS:
        for projection in (lock, txn, expr, f"SELECT {LITERAL} AS xs FROM P AS a"):
            sql = local.hint(auto) + projection
            if auto == "ON":
                bad = set(local.SUFFIXES) if LITERAL in sql else set()
            elif LITERAL in sql:
                bad = set()
            else:
                bad = {"l0", "fl1"} if projection == txn else {"l0", "fl1", "false"}
            local.check_shape(qs, sql, bad)
            for end in local.SUFFIXES:
                for mode in local.MODES:
                    key = sql, end, mode
                    for other in baselines.values():
                        for field in ("code", "fields", "message"):
                            assert qs[key].get(field) == other[key].get(field), (key, field)


def version_grid(obs, columns):
    by_key = {(r["sql"], r["api"]): r for r in obs if r.get("case") == "version"}
    assert len(by_key) == 3838 == sum(r.get("case") == "version" for r in obs)
    actual = {}
    for end, suffix, bind in (("p0", " LIMIT @n", {"n": 0}), ("l1", " LIMIT 1", {})):
        changed = set()
        for t, cols in {**columns, ("", "P"): {"Id": "INT64"}}.items():
            sql = (local.select("*", *t) if t[0] else "SELECT * FROM `P` AS a") + suffix
            for v in range(10):
                request = str(v) if v else ""
                for use_hint in ([False, True] if v else [False]):
                    key = (f"@{{OPTIMIZER_VERSION={v}}} " + sql, "") if use_hint else (sql, request)
                    r = by_key.pop(key)
                    assert r["bind"] == bind and r["code"] == "OK" and r["nodes"] > 0
                    assert r["fields"] == len(cols)
                    assert r["rows"] == 0 or (end == "l1" and r["rows"] == 1)
                    expected = request or ("4" if fallback(t) else "9")
                    if v == 5 and not use_hint:
                        if r["version"] == "4":
                            changed.add(t)
                        if fallback(t):
                            expected = "4"
                    assert r["version"] == expected, (key, r)
                    actual[key] = r
        assert changed == {t for t in columns if fallback(t)} and len(changed) == 51
    assert not by_key
    assert sum(r["rows"] for r in actual.values()
               if r["api"] == "5" and r["version"] == "4" and r["bind"] == {}) == 18
    return actual


def wire(t):
    if t["code"] == "ARRAY":
        return "ARRAY<" + wire(t["arrayElementType"]) + ">"
    if t["code"] == "STRUCT":
        return "STRUCT<" + ", ".join(proto_fields(t["structType"])) + ">"
    return t["code"]


def proto_fields(t):
    return [f["name"] + " " + wire(f["type"]) for f in t["fields"]]


def crossed(records, columns, qs, omni):
    samples = {(r["sql"], r["api"]): r for r in records}
    assert len(samples) == len(records) == 1618
    for end in ("l0", "p0"):
        suffix, bind = local.ENDINGS[end]
        for t, cols in columns.items():
            star = local.select("*", *t)
            for auto in SETTINGS:
                api = local.hint(auto)
                both = ("@{AUTO_PARAMETER='" + auto + "', " if auto else "@{") + "OPTIMIZER_VERSION=5} "
                ref = qs[api + star, end, "PROFILE"]
                for prefix, opt in [(api, "5"), (both, "")]:
                    key = prefix + star + suffix, opt
                    r = samples.pop(key)
                    assert r["bind"] == (bind or {}) and r["rows"] == 0
                    assert r["code"] == ref["code"] and r["fields"] == len(ref["fields"]), key
                    if r["code"] == "OK":
                        assert r["nodes"] > 0 and r["fields"] == len(cols)
                        assert r["version"] == ("4" if opt and fallback(t) else "5"), key
                    else:
                        assert not fallback(t) and r["code"] == "Unimplemented"
                        assert r["message"] == ref["message"] and "version" not in r
        for view in TXN:
            star = local.select("*", SYS, view)
            omitted = "* EXCEPT (" + ", ".join(f"`{f}`" for f in EXTRA) + ")"
            for expr in [f"a.`{c}`" for c in EXTRA] + [omitted]:
                rec = samples.pop((local.select(expr, SYS, view) + suffix, ""))
                assert rec["bind"] == (bind or {}) and rec["rows"] == 0
                if end == "l0" and expr != f"a.`{EXTRA[1]}`":
                    assert rec["code"] == "Unimplemented" and "version" not in rec
                    continue
                assert rec["code"] == "OK" and rec["version"] == "9" and rec["nodes"] > 0
                fields = proto_fields(rec["type"])
                if expr == omitted:
                    assert rec["fields"] == 27 and rec["nodes"] == 550
                    for image in ("r61", "r62"):
                        orig = omni[image][star, end, "PROFILE"]
                        assert fields == orig["fields"] and rec["nodes"] == orig["nodes"]
                else:
                    assert rec["fields"] == 1
                    assert fields == [s for s in signature(columns[SYS, view]) if s.startswith(expr[3:-1] + " ")]
    assert not samples


def compare_omni(columns, qs, grid):
    omni, api5 = {}, {}
    for image in IMAGES:
        cat = local.load("catalog")["runs"][image]
        obs = local.capture(cat, image, "probe")
        check_bind_types(obs)
        other = inventory(obs)
        assert set(other) == set(columns) - ({(SYS, "BATCH_OPERATIONS")} if image == "lts" else set())
        oq = omni[image] = local.by_query(obs, image)
        diffs, rejected, node_diffs = set(), set(), set()
        for t in other:
            q = local.select("*", *t)
            for end in local.SUFFIXES:
                for mode in local.MODES:
                    k = q, end, mode
                    if qs[k]["code"] != oq[k]["code"]:
                        assert image == "lts" and end in ("l0", "fl1")
                        assert qs[k]["code"] == "Unimplemented" and oq[k]["code"] == "OK"
                        rejected.add(t)
            k = q, "p0", "PLAN"
            a, b = qs[k], oq[k]
            assert a["code"] == b["code"] == "OK"
            assert b["fields"] == signature(other[t])
            if a["fields"] != b["fields"]:
                diffs.add(t)
            if a["nodes"] != b["nodes"]:
                node_diffs.add(t)
            if image != "lts":
                tail = list(columns[t].items())[len(other[t]):]
                assert list(other[t].items()) + tail == list(columns[t].items())
                assert [c for c, _ in tail] == (list(EXTRA) if t[1] in TXN else [])
        if image == "lts":
            assert rejected == {(SYS, v) for v in LOCK}
            assert len(diffs) == 12 and len(node_diffs) == 13
        else:
            assert not rejected and diffs == {(SYS, v) for v in TXN}
            assert node_diffs == diffs | {(SYS, "BATCH_OPERATIONS"), (SYS, "GRAPH_OPERATION_EXECUTION_STATUS")}

        controls = local.load("controls")["runs"][image]
        rows = local.capture(controls, image, "controls")
        check_bind_types(rows)
        local.arrays(rows)
        api5[image] = {}
        keys = set()
        fallback_sql = set()
        for r in rows:
            if r["case"] != "version":
                continue
            k = r["sql"], r["api"]
            assert k not in keys
            keys.add(k)
            a = grid[k]
            assert a["bind"] == r["bind"] and r["code"] == "OK" and a["version"] == r["version"]
            assert r["package"] == ""
            if r["api"] == "5" and r["bind"] == {"n": 0}:
                api5[image][r["sql"]] = r["version"]
                if r["version"] == "4":
                    fallback_sql.add(r["sql"])
        assert fallback_sql == {local.select("*", *t) + " LIMIT @n" for t in columns if fallback(t)}
        assert len(keys) == (2033 if image == "lts" else 2052)
    return omni, api5


def table(columns, qs, omni, grid, api5, write):
    rows = [["schema", "view", "fields", "nested_fields", "where_false", "limit_0",
             "limit_0_on", "bound_0", "default", "api_5", "hint_5", "bound_0_plan_nodes"] +
            [f"{image}_{key}" for image in IMAGES for key in ("fields", "limit_0", "api_5", "bound_0_plan_nodes")]]
    for t, cols in sorted(columns.items()):
        star = local.select("*", *t)
        sql = star + " LIMIT @n"
        versions = [grid[key]["version"] for key in [(sql, ""), (sql, "5"), ("@{OPTIMIZER_VERSION=5} " + sql, "")]]
        status = [qs[local.hint(auto) + star, end, "PROFILE"]["code"]
                  for auto, end in [("", "false"), ("", "l0"), ("ON", "l0"), ("", "p0")]]
        key = star, "p0", "PLAN"
        peers = []
        for image, oq in omni.items():
            if key not in oq:
                peers.extend(["-"] * 4)
                continue
            p = oq[key]
            peers.extend([len(p["fields"]), oq[star, "l0", "PROFILE"]["code"], api5[image][sql], p["nodes"]])
        rows.append([*t, len(cols), sum("ARRAY<STRUCT<" in typ for typ in cols.values()),
                     *status, *versions, qs[key]["nodes"], *peers])
    local.table("managed-views.tsv", rows, write)


def retention():
    before, refused, change, after, accepted = map(
        json.loads, (ROOT / "retention.jsonl").read_text().splitlines())
    name = before["name"]
    assert re.fullmatch(r"auto_[0-9_]+UTC", name) and name == after["name"]
    assert before["allow_gc"] is True and after["allow_gc"] is False
    assert before["sql"] == after["sql"] and "SPANNER_STATISTICS" in before["sql"]
    assert change["ddl"] == f"ALTER STATISTICS {name} SET OPTIONS (allow_gc=false)"
    assert change["code"] == "OK"
    times = [instant(r["utc"]) for r in (before, refused, change, after, accepted)]
    assert times == sorted(set(times))
    for r in (refused, accepted):
        assert r["sql"] == local.select("*", IS, "CHANGE_STREAMS") + " LIMIT @n"
        assert r["api"] == "5" and r["requestedPackage"] == name and r["mode"] == "PROFILE"
        assert r["bind"] == {"n": 0} and type(r["bind"]["n"]) is int and r["rows"] == 0
    assert refused["code"] == "InvalidArgument" and "not frozen or pinned" in refused["message"]
    assert accepted["code"] == "OK" and accepted["package"] == name and accepted["version"] == "4"
    return name, (times[0], times[-1])


def validate(obs, cross, fixed, stats, write):
    qs = local.by_query(obs, "managed")
    cols = inventory(obs)
    catalog(obs, qs, cols)
    grid = version_grid(obs, cols)
    controls = [r for r in obs if "case" in r]
    local.arrays(controls)
    omni, api5 = compare_omni(cols, qs, grid)
    examples(qs, omni)
    crossed(cross, cols, qs, omni)
    table(cols, qs, omni, grid, api5, write)
    samples = [*qs.values(), *controls, *cross]
    assert len(samples) == 8926
    assert Counter(r["code"] for r in samples) == {"OK": 8399, "Unimplemented": 527}
    reported = Counter()
    comparison = {}
    row_counts = {}
    for group, data in (("catalog", qs.values()), ("controls", controls), ("cross", cross)):
        for r in data:
            if group == "catalog":
                key = (group, r["q"], r["end"], r["mode"])
                if r["mode"] == "PROFILE" and r["code"] == "OK":
                    reported[r["optimizer_statistics_package"]] += 1
            else:
                key = (group, r["sql"], r["api"], json.dumps(r["bind"], sort_keys=True))
                if r["code"] == "OK":
                    reported[r["package"]] += 1
            assert key not in comparison
            row_counts[key] = r["rows"]
            # The live catalog can change between passes. Check row counts separately.
            comparison[key] = {k: v for k, v in r.items() if k not in
                               ("optimizer_statistics_package", "package", "state", "rows")}
    assert reported == ({stats: 6606} if fixed else {"": 3712, stats: 2894}), reported
    print("Fixed" if fixed else "Unspecified", "successful PROFILE packages", dict(reported))
    return comparison, row_counts


def plan_nodes(columns, stats):
    """Compare serialized PlanNodes within the same producer and Go module versions."""
    runs = json.loads(gzip.decompress((ROOT / "managed-omni-nodes.json.gz").read_bytes()))
    assert set(runs) == {"managed", *IMAGES}
    source = sha256((ROOT / "nodes.go.txt").read_bytes()).hexdigest()
    cases = [("api4", "4", False), ("api5", "5", False), ("hint5", "", True),
             ("both5", "5", True), ("api9", "9", False), ("repeat5", "5", False)]
    reference = {}
    txn = local.select("*", SYS, "TXN_STATS_TOP_MINUTE") + " LIMIT @n"
    targets = [local.select("*", *t) + " LIMIT @n" for t in columns if fallback(t)]
    assert len(targets) == 51
    for image, capture in runs.items():
        first, *rows, last = capture
        assert first["engine"] == image and first["source"] == source and first["ddl"] == local.DDL
        assert first["start"] < last["endUTC"]
        if image == "managed":
            assert first["requestedPackage"] == stats
            managed_window = instant(first["start"]), instant(last["endUTC"])
        else:
            provenance = rows.pop(0)
            digest = local.IMAGES[image][1]
            assert first["image"].endswith("@sha256:" + digest) and last["closed"]
            assert provenance == {"platform": "linux/arm64", "imageID": "sha256:" + digest}
        check_bind_types(rows)
        assert len(rows) == 53 * 6
        for sql in [*targets, txn, "SELECT * FROM `P` AS a LIMIT @n"]:
            variants = {}
            for name, api, hint in cases:
                row = rows.pop(0)
                assert row["request"] == name and row["api"] == api and row["bind"] == {"n": 0}
                assert row["sql"] == ("@{OPTIMIZER_VERSION=5} " if hint else "") + sql
                expected = "5" if hint else ("4" if sql in targets and api == "5" else api)
                assert row["version"] == expected and row["package"] == (stats if image == "managed" else "")
                assert row["nodes"] > 0 and all(re.fullmatch("[0-9a-f]{64}", row[k]) for k in ("plan", "links"))
                variants[name] = (row["nodes"], row["plan"], row["links"])
            if sql != txn:
                assert len(set(variants.values())) == 1, (image, sql)
                assert reference.setdefault(sql, variants["api4"]) == variants["api4"], (image, sql)
                continue
            # A positive control can distinguish variable spelling even at equal node counts.
            assert variants["api5"] == variants["hint5"] == variants["both5"] == variants["repeat5"]
            count = 674 if image == "managed" else 549
            assert variants["api4"][0] == variants["api5"][0] == count and variants["api9"][0] == count + 1
            for k in (1, 2):
                assert (variants["api4"][k] != variants["api5"][k]) == (image == "managed")
            if image == "managed":
                txn_digests = {v: variants["api" + v][1] for v in ("4", "5")}
        assert not rows
    return txn_digests, managed_window


def position_names(stats, digests):
    raw = gzip.decompress((ROOT / "managed-txn-links.jsonl.gz").read_bytes())
    start, *records, end = map(json.loads, raw.splitlines())
    assert start["engine"] == "managed" and start["requestedPackage"] == stats and start["start"] < end["endUTC"]
    assert start["source"] == sha256((ROOT / "txn.go.txt").read_bytes()).hexdigest()
    check_bind_types(records)
    assert len(records) == 84
    a, b = (f"`{name}`" for name in EXTRA)
    expressions = {"*": 2, f"* EXCEPT ({a})": 2, f"* EXCEPT ({b})": 2, f"* EXCEPT ({a}, {b})": 2,
                   f"a.{a}": 0, f"a.{b}": 0, "a.`OPERATIONS_BY_TABLE`": 1}
    for window in ("MINUTE", "10MINUTE", "HOUR"):
        for expr, n in expressions.items():
            query = local.select(expr, SYS, "TXN_STATS_TOP_" + window) + " LIMIT @n"
            group = [records.pop(0) for _ in range(4)]
            for i, row in enumerate(group):
                api = "4554"[i]
                assert row["api"] == row["version"] == api and row["position"] == i
                assert row["sql"] == query and row["bind"] == {"n": 0} and row["package"] == stats
                assert row["nodes"] == group[0]["nodes"] > 0
                assert row["plan"] == group[3 - i]["plan"] and row["againstFirst"] == group[3 - i]["againstFirst"]
                if expr == "*" and window == "MINUTE":
                    assert row["plan"] == digests[api]
                changes = row["againstFirst"] or []
                assert len(changes) == (n if api == "5" else 0), query
                assert (row["plan"] != group[0]["plan"]) == bool(changes)
                for change in changes:
                    assert set(change) == {"index", "from", "to", "oldChildren", "newChildren"}
                    assert change["from"] == change["to"] == "Array Unnest"
                    old, new = change["oldChildren"], change["newChildren"]
                    assert len(old) == len(new) == 2 and old[0] == new[0]
                    assert set(old[1]) == set(new[1]) == {"variable", "child_index"}
                    assert old[1]["child_index"] == new[1]["child_index"]
                    assert old[1]["variable"] != new[1]["variable"]
                    if expr == "*" and window == "MINUTE" and change == changes[0]:
                        assert change["index"] == 574 and old[1]["child_index"] == 579
                        assert old[1]["variable"] == "by_table_proto_bytes_unnest_pos"
                        assert new[1]["variable"] == "by_table_proto_bytes'3_unnest_pos"
                    assert all(c[1]["variable"].endswith("_unnest_pos") for c in (old, new))
    return instant(start["start"]), instant(end["endUTC"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="rebuild managed-views.tsv")
    args = parser.parse_args()
    stats, (unfrozen, frozen) = retention()
    obs, cross, (_, end) = read_pass(False, stats)
    assert end < unfrozen
    first, before = validate(obs, cross, False, stats, args.write)
    obs, cross, (start, end) = read_pass(True, stats)
    assert frozen < start
    second, after = validate(obs, cross, True, stats, False)
    digests, node_window = plan_nodes(inventory(obs), stats)
    link_window = position_names(stats, digests)
    for begin, finish in (node_window, link_window):
        assert start < begin < finish < end
    assert first == second
    changes = Counter()
    for k, n in before.items():
        if after[k] == n:
            continue
        assert n == 0 and after[k] == 1
        sql = k[1]
        assert (k[0] == "catalog" and k[2] == "l1") or sql.endswith(" LIMIT 1")
        table_name = re.search(r"FROM `(INFORMATION_SCHEMA|SPANNER_SYS)`\.`([A-Z0-9_]+)`", sql)
        assert table_name, k
        changes[table_name.groups()] += 1
    assert sum(changes.values()) == 100 and len(changes) == 11
    assert changes[IS, "SPANNER_STATISTICS"] == 2
    print("Verified 8,926 paired managed probes and the three Omni comparisons")


if __name__ == "__main__":
    main()
