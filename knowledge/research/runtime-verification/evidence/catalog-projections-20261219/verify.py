"""Check the catalog and PROFILE captures offline. --write regenerates the two tables."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
BASE = "f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a"
DDL = "CREATE TABLE P (Id INT64 NOT NULL) PRIMARY KEY(Id)"
IS, SYS = "INFORMATION_SCHEMA", "SPANNER_SYS"
VERSIONS = "SUPPORTED_OPTIMIZER_VERSIONS"
MODES = ("NORMAL", "PLAN", "PROFILE")
ENDINGS = {
    "l1": (" LIMIT 1", None), "false": (" WHERE FALSE", None),
    "l0": (" LIMIT 0", None), "p0": (" LIMIT @n", {"n": 0}),
    "bf": (" WHERE @b", {"b": False}), "fl1": (" WHERE FALSE LIMIT 1", None),
    "p1": (" LIMIT @n", {"n": 1}), "bare": ("", None),
}
SUFFIXES = tuple(ENDINGS)[:6]
IMAGES = {
    "lts": ("2026.r4-lts.3", "e1ee15b1b1f9e2f32ce9b9935998ce96f584ef60d3abe550d67dbc2a5eca521b"),
    "r61": ("2026.r6.1", "74127626211574f815c09b5cda709ad20edbf9806925ece768e3b7148e821f2c"),
    "r62": ("2026.r6.2", "3e0a92fe76faa8171a1fd0c73c4306bda40281ae1fb2ec672115014c7273edcb"),
    "emu": ("1.5.62", "8d5a3e450393a55bdeac8eebcaf47ca5f7216c832474988eaa6a3d636a098c12"),
}
AMD64 = {
    "lts": "d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab",
    "emu": "75b3e9927053afef83e082f8211cae17673cfc6a9447819b6d49c6a1dba40dbb",
}
MANIFESTS = {
    IS: (48, 319, "fe19a31991fc923a7223e8bffbdb1b2f2f1150f51bd1eb4be357aa20432c0052"),
    SYS: (53, 638, "9112d3b2483ea0163e1dd07797e0ab0a49b6cf01f0ec3e77dcdac3335b5e5da5"),
}


def load(name):
    data = json.loads(gzip.decompress((ROOT / (name + ".json.gz")).read_bytes()))
    assert data["spanalyzer"] == BASE
    return data


def table(name, rows, write):
    text = io.StringIO()
    csv.writer(text, delimiter="\t", lineterminator="\n").writerows(rows)
    data = text.getvalue().encode()
    if write:
        (ROOT / name).write_bytes(data)
    assert (ROOT / name).read_bytes() == data, name


def capture(run, key, program):
    tag, digest = IMAGES[key]
    assert run["engine"] == key and run["platform"] == "linux/arm64" and run["tag"] == tag
    assert run["imageID"] == "sha256:" + digest and run["image"].endswith("@" + run["imageID"])
    assert run["source"] == sha256((ROOT / (program + ".go.txt")).read_bytes()).hexdigest()
    assert run["closed"] and run["start"] < run["endUTC"] and run["ddl"] == DDL
    return run["observations"]


def select(expr, schema, view):
    return f"SELECT {expr} FROM `{schema}`.`{view}` AS a"


def hint(setting):
    return "@{AUTO_PARAMETER='" + setting + "'} " if setting else ""


def by_query(obs, key):
    endings = {r["ending"]: (r["sql"], r["binds"]) for r in obs if "ending" in r}
    assert endings == ENDINGS
    queries = {}
    for r in obs:
        if "q" not in r:
            continue
        k = (r["q"], r["end"], r["mode"])
        assert k not in queries and r["mode"] in MODES and r["end"] in ENDINGS, k
        queries[k] = r
        valid = r["code"] == "OK"
        assert bool(r["nodes"]) == (valid and key != "emu" and r["mode"] != "NORMAL"), k
        assert bool(r["fields"]) == valid, k
        if not valid:
            assert r["code"] in ("Unimplemented", "InvalidArgument") and r["message"], k
            assert r["state"] == "error" and r["rows"] == 0, k
        elif r["mode"] == "PLAN":
            assert r["state"] == "metadata" and r["rows"] == 0, k
        elif r["rows"]:
            assert r["rows"] == 1 and r["end"] in ("l1", "p1") and r["state"] in ("row", "null"), k
        else:
            assert r["state"] == "empty", k
    return queries


def inventory(obs, key, queries, columns, types, positions):
    views = [(r["schema"], t) for r in obs if "tables" in r for t in r["tables"]]
    assert len(views) == len(set(views))
    fields = {t: {} for t in views}
    for r in obs:
        if "col" in r:
            cols = fields[r["schema"], r["table"]]
            assert r["col"] not in cols and r["position"] == len(cols) + 1
            cols[r["col"]] = r["type"]
            k = r["schema"], r["table"], r["col"]
            assert types.setdefault(k, r["type"]) == r["type"], k
            positions[k] = r["position"]
    listed = {(s, t, c) for (s, t), cols in fields.items() for c in cols}
    assert listed <= columns.keys()
    readable = set()
    different = set()
    for (s, t, c), row in columns.items():
        q = queries[select(f"a.`{c}`", s, t), "l1", "NORMAL"]
        if q["code"] == "OK":
            assert len(q["fields"]) == 1 and q["fields"][0].startswith(c + " ")
            readable.add((s, t, c))
            if (s, t, c) in listed:
                # Wire types omit length annotations, including those inside arrays.
                normalized = re.sub(r"\((MAX|\d+)\)", "", types[s, t, c])
                if q["fields"] != [c + " " + normalized]:
                    different.add((s, t, c))
        else:
            assert q["code"] == "InvalidArgument"
        if row[3] == "docs_only_absent":
            assert s == IS and (s, t, c) not in listed and q["code"] == "InvalidArgument"
            error = f"Table not found: {IS}.{t}" if key == "emu" else f"Name {c} not found inside a"
            assert q["message"].startswith(error), q
        row.extend([positions.get((s, t, c), "-"), q["state"]])
    expected = {(IS, "SCHEMATA", "PROTO_BUNDLE")} if key == "emu" else set()
    assert different == expected, different
    assert fields[IS, "SCHEMATA"]["PROTO_BUNDLE"] == "PROTO<proto2.FileDescriptorSet>"
    proto = queries[select("a.`PROTO_BUNDLE`", IS, "SCHEMATA"), "l1", "NORMAL"]
    package = "google.protobuf" if key == "emu" else "proto2"
    assert proto["fields"] == [f"PROTO_BUNDLE PROTO<{package}.FileDescriptorSet>"]
    star = select("*", SYS, VERSIONS)
    signature = ["VERSION INT64", "RELEASE_DATE DATE", "IS_DEFAULT BOOL"]
    if key == "emu":
        assert listed | {(SYS, VERSIONS, f.split()[0]) for f in signature} == readable
        assert fields[SYS, VERSIONS] == {}
        signature.reverse()
    else:
        assert listed == readable
        missing = {(v, c) for (s, v, c) in columns if s == IS and (s, v, c) not in readable}
        grants = {(f"ROLE_{t}_GRANTS", c) for t in ("COLUMN", "MODEL", "ROUTINE", "TABLE")
                  for c in ("GRANTOR", "IS_GRANTABLE")}
        assert missing == grants | {("TABLE_SYNONYMS", "SYNONYM_TABLE_NAME")}
    for expr, expected in [("*", signature)] + [("a." + f.split()[0], [f]) for f in signature]:
        for end in SUFFIXES[:5]:
            for mode in MODES[:2]:
                q = select(expr, SYS, VERSIONS)
                assert queries[q, end, mode]["fields"] == expected, (q, end, mode)
    assert queries[star, "l1", "NORMAL"]["rows"] == 1
    counts = [(sum(a == s for a, _ in views), sum(a == s for a, _, _ in listed),
               sum(a == s for a, _, _ in readable)) for s in MANIFESTS]
    assert counts[0] == ((30, 204, 204) if key == "emu" else (48, 310, 310))
    assert counts[1] == {"emu": (1, 0, 3), "lts": (51, 598, 598)}.get(key, (52, 624, 624))
    print(key, "views, advertised fields, readable fields", counts)
    return fields, readable


def literal_errors(column):
    # Only five fields rejected WHERE FALSE on its own.
    standalone = {"SAMPLE_LOCK_REQUESTS", "CLUSTER_SIZE_PERCENTILES",
                  "CLUSTER_AVERAGE_DISTANCE_TO_CENTROID_PERCENTILES"}
    return {"l0", "fl1"} | ({"false"} if column in standalone else set())


def check_shape(queries, sql, rejected, endings=SUFFIXES, modes=MODES, expected=None):
    for end in endings:
        for mode in modes:
            q = queries[sql, end, mode]
            assert q["code"] == ("Unimplemented" if end in rejected else "OK"), (sql, end, mode)
            if end not in rejected:
                if expected is None:
                    expected = q["fields"]
                assert q["fields"] == expected, (sql, end, mode)
    return expected


def projections(key, queries, fields, rows):
    nested = Counter()
    failed = Counter()
    for (schema, view), cols in fields.items():
        star = select("*", schema, view)
        signature = queries[star, "bare", "PLAN"]["fields"]
        assert [f.split()[0] for f in signature] == list(cols), view
        arrays = [c for c, t in cols.items() if "ARRAY<STRUCT<" in t]
        bad = set()
        for col in arrays:
            assert schema == SYS
            errors = literal_errors(col)
            nested.update(errors)
            bad.update(errors)
            check_shape(queries, select(f"a.`{col}`", SYS, view), errors, modes=("NORMAL",))
            length = select(f"ARRAY_LENGTH(a.`{col}`) AS n", SYS, view)
            check_shape(queries, length, set(), ("false", "l0"), ("NORMAL",), ["n INT64"])
        check_shape(queries, star, bad, expected=signature)
        failed.update(bad)
        if arrays:
            omit = ", ".join(f"`{c}`" for c in arrays)
            kept = [f for f in signature if f.split()[0] not in arrays]
            check_shape(queries, select(f"* EXCEPT ({omit})", SYS, view), set(),
                        ("false", "l0", "fl1"), expected=kept)
        verdicts = [queries[star, end, "PLAN"]["code"] for end in SUFFIXES]
        rows.append([key, schema, view, len(cols), len(arrays), *verdicts,
                     "OK" if arrays else "-", queries[star, "p0", "PROFILE"]["optimizer_version"]])
    nviews = 16 if key == "lts" else 19
    assert failed == dict(false=4, l0=nviews, fl1=nviews)
    count = 47 if key == "lts" else 53
    assert nested == dict(false=5, l0=count, fl1=count)


def expressions(queries):
    for view in ("QUERY_RECOMMENDATIONS", "SCHEMA_RECOMMENDATIONS"):
        name = f"`{view}`"
        rel = f"`{SYS}`.{name}"
        for field in (name, name + " AS rec"):
            sql = f"SELECT {field} FROM {rel}"
            check_shape(queries, sql, SUFFIXES[:3], SUFFIXES[:3])
            for end in SUFFIXES[:3]:
                for mode in MODES:
                    assert "A struct value cannot be returned" in queries[sql, end, mode]["message"]
        ref = select("a." + name, SYS, view)
        fields = check_shape(queries, ref, set(), SUFFIXES[:3])
        for q in (select(name, SYS, view), f"SELECT {name}.{name} FROM {rel}"):
            check_shape(queries, q, set(), SUFFIXES[:3], expected=fields)

    array = "ARRAY(SELECT AS STRUCT b.Id FROM P AS b)"
    literal = "ARRAY<STRUCT<Id INT64>>[]"
    lock = select("a.SAMPLE_LOCK_REQUESTS", SYS, "LOCK_STATS_TOP_MINUTE")
    txn = select("a.OPERATIONS_BY_TABLE", SYS, "TXN_STATS_TOP_MINUTE")
    for setting in ("", "OFF", "AUTO", "ON"):
        for sql in (lock, txn, f"SELECT {array} AS xs FROM P AS a", f"SELECT {literal} AS xs FROM P AS a"):
            if setting == "ON":
                bad = SUFFIXES if literal in sql else set()
            elif literal in sql:
                bad = set()
            else:
                bad = {"l0", "fl1"} if sql == txn else {"false", "l0", "fl1"}
            check_shape(queries, hint(setting) + sql, bad)
            if literal in sql and setting == "ON":
                assert "null-valued array of struct" in queries[hint(setting) + sql, "l1", "NORMAL"]["message"]
    for source in ("P", "UNNEST([1])"):
        for expr in (array, "ARRAY(SELECT AS STRUCT b.Id, [1,2] AS ns FROM P AS b)",
                     literal, "ARRAY(SELECT b.Id FROM P AS b)", "ARRAY(SELECT AS STRUCT v FROM UNNEST([1,2]) AS v)"):
            bad = {"false", "l0", "fl1"} if expr.startswith("ARRAY(SELECT AS STRUCT b.") else set()
            check_shape(queries, f"SELECT {expr} AS xs FROM {source} AS a", bad, tuple(ENDINGS)[:7])
    aggregate = "SELECT xs FROM (SELECT IFNULL(ARRAY_AGG(STRUCT(a.Id)), ARRAY<STRUCT<Id INT64>>[]) AS xs FROM P AS a)"
    check_shape(queries, aggregate, {"false", "l0", "fl1"}, tuple(ENDINGS)[:7])


def versions(records, fields, queries):
    # Compare the actual query options and SQL for each request with the returned PROFILE version.
    versions = [r for r in records if r["case"] == "version"]
    samples = {(r["sql"], r["api"]): r for r in versions}
    assert len(samples) == len(versions)
    controls = {(IS, "COLUMNS"), (IS, "SCHEMATA"), (SYS, "TASKS"), (SYS, "ROW_DELETION_POLICIES"),
                (SYS, VERSIONS), (SYS, "TXN_STATS_TOP_MINUTE"), ("", "P")}
    fallback = 0
    for (schema, view), cols in {**fields, ("", "P"): {"Id": "INT64"}}.items():
        base = select("*", schema, view) if schema else "SELECT * FROM `P` AS a"
        v4 = schema == IS or (schema == SYS and view in ("TASKS", VERSIONS, "ROW_DELETION_POLICIES"))
        default = "4" if v4 else "9"
        fallback += int(v4)
        for end in (("p0", "l1") if (schema, view) in controls else ("p0",)):
            suffix, bind = ENDINGS[end]
            if schema:
                q = queries[base, end, "PROFILE"]
                assert q["optimizer_version"] == default and q["optimizer_statistics_package"] == ""
            for version in range(10):
                request = str(version) if version else ""
                for use_hint in ([False, True] if version else [False]):
                    sql = (f"@{{OPTIMIZER_VERSION={request}}} " if use_hint else "") + base + suffix
                    r = samples.pop((sql, "" if use_hint else request))
                    expected = "4" if v4 and version == 5 and not use_hint else (request or default)
                    assert r["code"] == "OK" and r["version"] == expected and r["package"] == "", r
                    assert r["bind"] == (bind or {}) and r["nodes"] > 0 and r["fields"] == len(cols), r
                    assert r["rows"] in ([0, 1] if end == "l1" else [0]), r
    assert not samples and fallback == 51


def arrays(records):
    inputs = [None, [], [{"Id": 9}, {"Id": 3}, {"Id": 9}]]
    rows = [r for r in records if r["case"] != "version"]
    tests = {(r["sql"], json.dumps(r["bind"]["xs"])): r for r in rows}
    assert len(rows) == len(tests) == 63
    ordered = "ARRAY(SELECT AS STRUCT v.Id FROM UNNEST(@xs) AS v WITH OFFSET AS pos ORDER BY pos)"
    sql = {
        "direct": "SELECT @xs AS xs",
        "fallback": "SELECT IFNULL(@xs, ARRAY<STRUCT<Id INT64>>[]) AS xs",
        "guard": "SELECT IFNULL(@xs, ARRAY(SELECT AS STRUCT p.Id FROM P AS p WHERE FALSE)) AS xs",
        "ordered": f"SELECT {ordered} AS xs",
        "flagged": f"SELECT @xs IS NULL AS was_null, {ordered} AS xs",
    }
    for xs in inputs:
        ident = json.dumps(xs)
        r = tests.pop(("SELECT @xs IS NULL AS missing, ARRAY_LENGTH(@xs) AS n", ident))
        assert r["code"] == "OK" and r["case"] == "input" and r["isNull"] == (xs is None)
        assert r.get("length") == (None if xs is None else len(xs))
        for setting in ("", "OFF", "AUTO", "ON"):
            for name, text in sql.items():
                r = tests.pop((hint(setting) + text, ident))
                assert r["case"] == name and not r["api"]
                if name in ("ordered", "flagged"):
                    assert r["code"] == "OK" and r["rows"] == 1 and r["result"] == (xs or [])
                    if name == "flagged":
                        assert r["isNull"] == (xs is None)
                else:
                    assert r["code"] == "Unimplemented" and "null-valued" in r["message"], r
    assert not tests


def join_key(sql, mode, binds):
    # These SQL templates differ in identifier quoting and whitespace only.
    # Keep the hint spelling, constants, mode and parameter values in the key.
    text = re.sub(r"\s+", " ", sql.replace("`", "")).replace(", ", ",").strip()
    return text, mode, json.dumps(binds or {}, sort_keys=True)


def second_platform(arm, runs):
    # External receipts are provenance identifiers. Only the main probes have public source copies.
    for name, run in runs.items():
        assert re.fullmatch("[0-9a-f]{64}", run["source"]), name
        if name != "partial-arm64":
            assert re.fullmatch("[0-9a-f]{64}", run["receipt"]), name
    for field in ("source", "receipt"):
        assert runs["a3-lts"][field] == runs["a3-emu"][field]
    partial = runs["partial-arm64"]
    assert partial["imageID"] == arm["emu"]["imageID"] and partial["cleanup_timeout"]
    assert partial["container_exit"] == 255 and partial["oom_killed"] is False
    assert partial["health"] == "DeadlineExceeded"
    first, last = partial["observations"]
    assert first["q"] == last["q"] == select("*", IS, "SCHEMATA") and first["end"] == last["end"] == "l1"
    assert (first["mode"], first["code"], first["rows"]) == ("NORMAL", "OK", 1)
    assert (last["mode"], last["code"]) == ("PLAN", "DeadlineExceeded")
    other = runs["a3-emu"]
    assert partial["incomplete"] and other["incomplete"] and other["cleanup_timeout"]
    start, stop = other["observations"]
    assert start["sql"] == stop["sql"] == first["q"] + " LIMIT 1"
    assert (start["mode"], start["code"], start["rows"]) == ("NORMAL", "OK", 1)
    assert stop["mode"] == "PLAN" and stop["code"] == stop["health"] == "DEADLINE_EXCEEDED"
    assert runs["a4-emu"]["versions_tables"] == 1 and runs["a4-emu"]["versions_columns"] == 0
    assert runs["a4-emu"]["health"] == "OK"

    lookups = {}
    for key in AMD64:
        obs = arm[key]["observations"]
        inventory_run = runs["a3-" + key]
        assert [[r["schema"], t] for r in obs if "tables" in r for t in r["tables"]] == inventory_run["tables"]
        assert [[r["schema"], r["table"], r["col"], r["position"], r["type"]]
                for r in obs if "col" in r] == inventory_run["columns"]
        lookup = defaultdict(list)
        for q in obs:
            if "q" in q:
                ending, bind = ENDINGS[q["end"]]
                lookup[join_key(q["q"] + ending, q["mode"], bind)].append(q)
        lookups[key] = lookup

    sizes = {"a3-emu": 2, "a3-lts": 40, "a4-emu": 44, "b3-lts": 243, "b4-lts": 288}
    assert set(runs) == set(sizes) | {"partial-arm64"}
    mismatches = Counter()
    pairs = 0
    for name, size in sizes.items():
        run = runs[name]
        key = run["engine"]
        assert name.endswith("-" + key) and run["tag"] == IMAGES[key][0]
        assert run["platform"] == "linux/amd64" and run["imageID"] == "sha256:" + AMD64[key]
        assert run["ddl"].replace("KEY (", "KEY(") == DDL and run["live_containers_after"] == 0
        assert len(run["observations"]) == size
        if name == "a3-emu":
            continue
        for r in run["observations"]:
            k = join_key(r["sql"], r["mode"], r["binds"])
            matches = lookups[key][k]
            assert matches, k
            # Some requests appear in more than one arm64 suite. Verify all equivalent spellings.
            for q in matches:
                assert r["code"] == q["code"] and r["plan"] == bool(q["nodes"]), k
                fields = q["fields"]
                if name.startswith("a"):
                    fields = [f.split("<")[0] for f in fields]
                assert r["fields"] == fields, k
                if "version" in r:
                    assert r["version"] == q.get("optimizer_version"), k
                assert q["rows"] == matches[0]["rows"], k
            if r["rows"] != matches[0]["rows"]:
                assert "SPANNER_SYS.QUERY_STATS_TOP_MINUTE AS a" in k[0] and matches[0]["rows"] == 1
                assert r["rows"] == 0 and matches[0]["end"] in ("l1", "p1")
                mismatches[matches[0]["end"]] += 1
            pairs += 1
    assert pairs == 615 and mismatches == {"l1": 4, "p1": 6}
    print("amd64 comparisons", pairs, "different live row counts", dict(mismatches))


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable verification")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    catalog = load("catalog")
    runs = catalog["runs"]
    controls = load("controls")["runs"]
    assert set(runs) == set(IMAGES) and set(controls) == set(IMAGES) - {"emu"}
    columns = {}
    for schema, (nviews, ncols, digest) in MANIFESTS.items():
        spec = catalog["inputs"][schema]
        assert spec["digest"] == digest and len(spec["columns"]) == ncols
        assert len({v[0] for v in spec["columns"]}) == nviews
        for view, col, label, project in spec["columns"]:
            k = (schema, view, col)
            assert k not in columns
            columns[k] = [*k, label, str(project).lower()]
    absent = {k for k, r in columns.items() if r[3] == "absent_both"}
    assert len(columns) == 957 and len(absent) == 99
    assert sum(r[3] == "docs_only_absent" for r in columns.values()) == 9
    header = ["schema", "view", "field", "manifest_status", "project"]
    rows = [["image", "schema", "view", "fields", "array_struct_fields", "limit_1", "where_false",
             "limit_0", "bound_0", "bound_false", "where_false_limit_1", "except_nested", "bound_0_default_v"]]
    found, types, positions = {}, {}, {}
    for key in IMAGES:
        obs = capture(runs[key], key, "probe")
        queries = by_query(obs, key)
        assert len(queries) == {"lts": 4060, "emu": 1001}.get(key, 4141)
        positions[key] = {}
        fields, found[key] = inventory(obs, key, queries, columns, types, positions[key])
        header.extend([key + "_ordinal", key + "_read"])
        if key != "emu":
            assert len(absent & found[key]) == (59 if key == "lts" else 85)
            projections(key, queries, fields, rows)
            expressions(queries)
            records = capture(controls[key], key, "controls")
            assert len(records) == (2096 if key == "lts" else 2115)
            versions(records, fields, queries)
            arrays(records)
    assert found["lts"] < found["r61"] == found["r62"]
    added = found["r61"] - found["lts"]
    assert len(added) == 26 and sum(t == "BATCH_OPERATIONS" for _, t, _ in added) == 11
    assert Counter(c for _, t, c in added if t != "BATCH_OPERATIONS") == {
        "LOCK_WAIT_DISTRIBUTION": 6, "LOCK_WAIT_DISTRIBUTION_JSON_STRING": 6,
        "LATENCY_IMPACT_CORRELATION_SCORE": 3,
    }
    second_platform(runs, load("crosscheck")["runs"])
    for key in ("r61", "r62"):
        assert positions["lts"].items() <= positions[key].items()
    assert positions["r61"] == positions["r62"]
    changes = Counter(k[1] for k, pos in positions["emu"].items() if positions["lts"][k] != pos)
    assert changes == {"COLUMNS": 11, "SCHEMATA": 2}
    header.insert(5, "spanner_type")
    for k, row in columns.items():
        row.insert(5, types.get(k, "-"))
    table("columns.tsv", [header, *columns.values()], args.write)
    table("views.tsv", rows, args.write)
    print("Verified 957 manifest fields, 13,343 catalog queries and 6,326 PROFILE controls")


if __name__ == "__main__":
    main()
