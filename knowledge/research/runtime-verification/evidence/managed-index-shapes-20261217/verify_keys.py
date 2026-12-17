"""Offline comparison of managed Spanner and Omni key and NULL placement controls."""
import csv
from fractions import Fraction
import json
from pathlib import Path

from verify import check_profiles, digest, renamed_count
import fixture
import key_controls as k

ROOT = Path(__file__).resolve().parent


def load(file):
    with (ROOT / file).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def expected_page(kind):
    rows = [row for row in fixture.seed() if row[1] == 1 and row[2] and row[2].lower() == "alice@example.test"]
    if kind == "detail":
        rows = [row for row in rows if row[3] >= "2025-01-02T00:00:00Z"]
    else:
        rows.reverse()
    rows.sort(key=lambda row: row[3], reverse=True)
    return [[str(i), date] + ([email] if kind == "detail" else []) for i, _, email, date in rows[:5]]


def order_control(records, measurements):
    # Sort a copy of the seed by the actual query keys, including the id tie-break.
    for label, observation in records.items():
        first = label in ("gsql.def", "pg.front")
        page = [[str(i), date, email] for i, t, email, date in fixture.seed() if t == 1]
        page.sort(key=lambda x: ((x[2] is not None) if first else (x[2] is None), x[2] or ""))
        page.sort(key=lambda x: x[1], reverse=True)
        assert digest(page) == observation["ordered_rows_sha256"]
        ordered = measurements[label + ".ordered"]
        assert observation["rows"] == int(ordered["rows_scanned"]) == 250 and not ordered["sort"]
        assert set(observation["positions"]) == {"lookup", "null"}
        for kind, pos in observation["positions"].items():
            ids = [i for i, (_, _, x) in enumerate(page, 1)
                   if (x is None if kind == "null" else x and x.lower() == "alice@example.test")]
            assert pos == ids
            # The sixth NULL has the fifth match's date. The next date starts at match seven.
            boundary = page[ids[4] - 1][1]
            next_date = next(i for i in ids[5:] if page[i - 1][1] != boundary)
            assert next_date == ids[6 if kind == "null" else 5]
            assert measurements[label + "." + kind]["sort"] == "Minor Sort Limit"
            assert next_date == int(measurements[label + "." + kind]["rows_scanned"])


def check_tradeoffs(samples, dialect, primary, ties):
    data = {row["case"]: row for row in samples}
    key = dialect + "_rows"

    def cost(name):
        return int(data[name + ".auto.raw"][key]), int(data[name + ".auto.lookup"][key])

    original = tuple(int(primary["time.auto." + kind]["rows_scanned"]) for kind in ("raw", "lookup"))
    assert cost("store") == original
    assert cost("time") == ((5, 227) if dialect == "gsql" else (5, 226))
    assert cost("cover") == (250, 5)
    for kind in ("lookup", "null"):
        row = data["time.auto." + kind]
        assert row["gsql_nodes_sha256"] == row["pg_nodes_sha256"]
        assert row["sort"] == "Minor Sort Limit"
        assert row[key] == ties[dialect + ".def." + kind]["rows_scanned"]
    assert data["store.auto.lookup"]["sort"] == ""
    # For linear read costs, winning at the endpoints of an interval
    # implies winning throughout that interval, allowing for ties.
    raw, folded = cost("time")
    cover_raw, cover_folded = cost("cover")
    cross = Fraction(cover_raw - raw, (folded - raw) - (cover_folded - cover_raw))
    assert cross == Fraction(245, 467 if dialect == "gsql" else 466)
    costs = [cost(v) for v in k.VARIANTS if v not in ("pair", "first")] + [original]
    at_crossing = [a * (1 - cross) + b * cross for a, b in costs]
    assert min(a for a, _ in costs) == min(b for _, b in costs) == 5
    assert min(at_crossing) == raw * (1 - cross) + folded * cross == cover_raw * (1 - cross) + cover_folded * cross

    for tag, rows, sort in (
        ("expr.auto.lookup", 5, ""), ("expr.auto.desc", 6, "Minor Sort Limit"),
        ("flip.auto.lookup", 6, "Minor Sort Limit"), ("flip.auto.desc", 5, ""),
        ("pair.auto.lookup", 6, "Minor Sort Limit"), ("first.auto.lookup", 5, ""),
        ("expr.auto.detail", 1000, "Sort Limit"), ("cover.auto.detail", 5, ""),
    ):
        assert (int(data[tag][key]), data[tag]["sort"]) == (rows, sort)
    assert data["expr.forced.detail"][dialect + "_scan_totals"] == "5|-|5"


def control_profiles(dialect, stage, info, samples, ties):
    # Each run digest comes from raw responses before consolidation by kind.
    results = info["per_kind"]
    profiles = []
    if stage == "keys":
        for row in samples:
            tag = dialect + "." + row["case"]
            result = results[tag.split(".")[-1]]
            profiles.append([tag, row[dialect + "_nodes_sha256"], row["targets"],
                             row[dialect + "_scan_totals"], int(row[dialect + "_rows"]),
                             result["rows"], result["ordered_rows_sha256"], result["row_type_sha256"]])
    else:
        for row in ties:
            d, variant, kind = row["case"].split(".")
            if d != dialect:
                continue
            result = info["null_orders"][d + "." + variant] if kind == "ordered" else results[kind]
            # Each NULL-order control used one forced index scan.
            profiles.append([row["case"], row["plan_nodes_sha256"], "ix" + variant,
                             row["rows_scanned"], int(row["rows_scanned"]),
                             result["rows"], result["ordered_rows_sha256"], result["row_type_sha256"]])
    return profiles


def check_managed(dialect, run, info, samples, ties):
    """Reconstruct each managed digest from the shared cases and recorded exceptions."""
    assert run["run"] == "managed-" + dialect
    assert run["requested_and_returned_version"] == "9"
    assert run["requested_and_returned_package"].startswith("analyze_")
    assert run["allow_gc"] == ("NO" if dialect == "pg" else False)
    assert run["get_after_drop"] == "NOT_FOUND"
    variants = k.ties(dialect)
    # Only r6.1 ran the separate NULL-order stage on Omni.
    null_run, = [r for r in info["runs"] if r["stage"] == "nulls" and r["run"] == "r61-" + dialect]
    assert null_run["insert_mutations"] == {v: 5000 for v in variants}
    assert run["insert_mutations"] == {**info["mutations"], **null_run["insert_mutations"]}

    # The readback projects only the supplied columns, in id order.
    # Spanner encodes INT64 as a string. Keep SQL NULL distinct from text.
    readback = []
    for v in (*k.VARIANTS, *variants):
        rows = [[str(x) if isinstance(x, int) else x for x in row] for row in k.inserts(v)[1]]
        assert len(rows) == 1000
        readback.append([v, len(rows), digest(rows)])
    assert digest(readback) == run["seed_readback_sha256"]

    # INDEX_COLUMNS reported ASC for the PostgreSQL default and explicit NULLS LAST.
    null_columns = []
    for v in variants:
        for table, index, column, pos, order in info["columns"]:
            if table == "peopletime":
                if column == "email" and v == "front":
                    order = "ASC NULLS FIRST"
                null_columns.append(["people" + v, index.replace("ixtime", "ix" + v), column, pos, order])
    assert digest(sorted(null_columns, key=lambda row: row[:3])) == null_run["columns_sha256"]
    columns = info["columns"] + null_columns
    assert digest(sorted(columns, key=lambda row: row[:3])) == run["columns_sha256"]

    exceptions = run["differing_plan_nodes_sha256"]
    assert set(exceptions) == ({"pg." + v + ".group" for v in variants} if dialect == "pg" else set())
    if exceptions:
        # Reuse the archived time-index GROUP BY plan. First verify the Omni
        # digest with the right index name, then change the COUNT binding only.
        time, = [r for r in samples if r["case"] == "time.forced.group"]
        plans = json.loads((ROOT / "group-plans.json").read_text(encoding="utf-8"))
        template = plans[time["pg_nodes_sha256"][:12]]
        assert digest(template) == time["pg_nodes_sha256"]
        for row in ties:
            tag = row["case"]
            if tag in exceptions:
                name = "ix" + tag.split(".")[1]
                nodes = json.loads(json.dumps(template).replace("ixtime", name))
                assert digest(nodes) == row["plan_nodes_sha256"]
                assert renamed_count(nodes) == exceptions[tag]

    stages = run["stages"]
    assert set(stages) == {"keys", "nulls", "reverse"}
    controls = []
    for stage in ("keys", "nulls"):
        profiles = control_profiles(dialect, stage, info, samples, ties)
        for profile in profiles:
            if profile[0] in exceptions:
                profile[1] = exceptions[profile[0]]
        check_profiles({**run, **stages[stage]}, profiles)
        controls.extend(profiles)
    groups = [r for r in reversed(controls) if r[0].endswith(".group")]
    check_profiles({**run, **stages["reverse"]}, groups)


def check():
    if not __debug__:
        raise RuntimeError("Assertions are required.")
    info = json.loads((ROOT / "key-runs.json").read_text(encoding="utf-8"))
    samples = load("key-cases.csv")
    ties = load("null-order.csv")
    baseline = load("measurements.csv")
    plans = {row["plan"]: row["plan_nodes_sha256"] for row in load("plans.csv")}
    outputs = {row["result"]: row for row in load("results.csv")}
    assert len(samples) == 134 and len(ties) == 28
    runs = {(r["stage"], r["run"]): r["pairs"] for r in info["runs"]}
    expected = {("keys", b + "-" + d): 134 for b in ("lts", "r61") for d in ("gsql", "pg")}
    expected.update({("nulls", "r61-gsql"): 7, ("nulls", "r61-pg"): 21})
    assert runs == expected and len(runs) == len(info["runs"])
    for r in info["runs"]:
        assert r["requested_and_returned_package"].startswith("analyze_")
        assert r["requested_and_returned_version"] == "9"
        check_profiles(r, control_profiles(r["run"].split("-")[1], r["stage"], info, samples, ties))
    assert [info["mutations"][label] for label in k.VARIANTS] == [
        4000, 5000, 5000, 7000, 7000, 6000, 5000, 8000, 7000, 9000, 9000]
    assert set(info["null_orders"]) == {"gsql.def", "pg.def", "pg.front", "pg.back"}
    assert info["null_orders"]["gsql.def"] == info["null_orders"]["pg.front"]
    assert info["null_orders"]["pg.def"] == info["null_orders"]["pg.back"]
    assert info["null_orders"]["pg.back"] != info["null_orders"]["pg.front"]
    for name in ("ixexpr", "ixgen", "ixplain"):
        declared = [row for row in info["columns"] if row[1] == name]
        assert len(declared) == 3 and all(row[2] != "id" for row in declared)
    assert ["peoplestore", "ixstore", "email", None, None] in info["columns"]
    by_case = {r["case"]: r for r in ties}
    for d in ("gsql", "pg"):
        inputs = [[k.definition(d, v), k.inserts(v)[0], digest(k.inserts(v)[1]), list(k.cases(d, v))]
                  for v in k.VARIANTS]
        assert digest(inputs) == info["keys_sha256"][d]
        assert [r["case"] for r in samples] == [q[0] for item in inputs for q in item[-1]]
        controls = [[k.tie_ddl(d, v), list(k.tie_cases(d, v))] for v in k.ties(d)]
        assert digest(controls) == info["nulls_sha256"][d]
        assert [r["case"] for r in ties if r["case"].startswith(d + ".")] == [
            d + "." + tag for _, queries in controls for tag, _, _ in queries]
        primary = {r["case"]: r for r in baseline if r["run"] == "lts-" + d}
        check_tradeoffs(samples, d, primary, by_case)
        for row in samples:
            tag = row["case"]
            label, _, kind = tag.split(".")
            totals = row[d + "_scan_totals"].split("|")
            assert len(totals) == len(row["targets"].split("|"))
            assert sum(int(n) for n in totals if n != "-") == int(row[d + "_rows"])
            # Dropping the interior id changes the time-first pages, but all
            # eleven original grouping queries still match their Omni plans.
            if tag in primary and (label != "time" or kind == "group"):
                ref = primary[tag]
                assert row[d + "_nodes_sha256"] == plans[ref["plan"]]
                assert row[d + "_scan_totals"] == ref["scan_totals"]
                assert info["per_kind"][kind]["ordered_rows_sha256"] == outputs[ref["result"]]["ordered_rows_sha256"]
        for kind in ("desc", "detail"):
            assert digest(expected_page(kind)) == info["per_kind"][kind]["ordered_rows_sha256"]
    order_control(info["null_orders"], by_case)
    managed = json.loads((ROOT / "managed-controls.json").read_text(encoding="utf-8"))
    assert managed["python_spanner"] == "3.72.3"
    assert managed["gsql"]["scope"] == "primary" and managed["pg"]["scope"] == "archived-reference"
    for dialect in ("gsql", "pg"):
        check_managed(dialect, managed[dialect], info, samples, ties)
    print("Verified 564 Omni pairs and 296 managed pairs plus 50 repeats from saved responses.")


if __name__ == "__main__":
    check()
