"""Recount the December 15 controls without contacting a database."""
from collections import Counter
import csv
import json
from pathlib import Path

BASE = (Path(__file__).resolve().parents[1] / "knowledge/research/runtime-verification"
        / "evidence/reverification-20261215")
OMNI = ("lts", "r52", "r6", "r61")


def table(name, size):
    with (BASE / f"{name}.tsv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    assert len(rows) == size, name
    return rows


def shapes():
    cases = table("differential/cases", 70)
    catalog = table("catalog/cases", 100)
    for engine in OMNI:
        assert Counter(r[engine] for r in cases) == {
            "equal": 57, "metadata_delta": 2, "Unimplemented": 7, "InvalidArgument": 4}
        rejected = [r for r in cases if r[engine] in ("Unimplemented", "InvalidArgument")]
        assert sum(r["analyzer"] == "OK" for r in rejected) == 10
        accepted = {r["case"] for r in rejected if r["vet"] == r["generate"] == "OK"}
        assert accepted == {"window", "array_agg_struct", "search_score", "pending_ts", "approx_vector"}
        assert sum(r[engine] == r["managed"] for r in catalog) == 99

    calls = table("readers/calls", 147)
    assert Counter(r["target"] for r in calls) == dict.fromkeys((*OMNI, "e59", "e59amd", "e61amd"), 21)
    for row in calls:
        if row["reader"] in ("GuardAgg", "GuardUnnamed", "ArraySub"):
            assert row["status"] == "OK"
            assert row["checked_array"] == {"empty": "empty array", "seeded": "two typed elements"}[row["input"]]
        if row["reader"] in ("WindowExpr", "DirectAgg", "SearchScore", "PendingTs", "ApproxVec"):
            if row["target"] in OMNI:
                assert row["status"] != "OK"


def catalogs():
    cases = table("qualification/cases", 232)
    statements = json.loads((BASE / "qualification/cases.json").read_bytes())
    assert {r["case"] for r in cases} == set(statements)
    extra = [r for r in cases if r["case"].startswith("extra/")]
    for engine in ("managed", "lts", "r61"):
        assert len(extra) == 16
        for row in extra:
            suffix = row["case"].split("/")[-1]
            expected = "OK" if suffix in ("LIMIT 1", "WHERE FALSE") else "Unimplemented"
            assert row[engine + "_code"] == expected, (row["case"], engine)
    changed = [r for r in table("emulator/comparison", 46) if r["comparison"] != "same"]
    assert sorted((r["issue"], r["step"]) for r in changed) == [
        ("424", "export"), ("424", "score-catalog")]
    for row in table("focus/cases", 29):
        if row["case"].endswith("/delimiter-order"):
            assert row["managed_code"] == "OK"
            assert all(row[engine + "_code"] == "Internal" for engine in OMNI)
            assert row["e61amd_code"] == ("Internal" if "/default/" in row["case"] else "InvalidArgument")
    for row in table("queues/summary", 9):
        assert row["preseeded_by_trial"] == "1,1,1"
        assert row["delayed_by_trial"] == ("0,0,0" if row["target"] == "spanbolt" else "1,1,1")
        assert (row["ack1"], row["ack2"]) == ("OK", "NotFound")


def optimizer():
    rows = table("seek/scans", 960)
    def projection(engine):
        return Counter(tuple(v for k, v in row.items() if k != "image")
                       for row in rows if row["image"] == engine)

    assert projection("lts") == projection("r61")
    keys = {(r["case"], r["version"], r["mode"]) for r in rows}
    assert len(keys) == 291 and len({key[0] for key in keys}) == 97
    targets = [r for r in rows if r["target"] == "HashEvents" and
               r["case"].startswith("hash/") and r["mode"] == "PROFILE"]
    assert len(targets) == 12
    for row in targets:
        expected = ("3", "20") if row["case"].endswith("/computed") else ("0", "-")
        assert (row["keys"], row["seeks"]) == expected
        assert (row["result_rows"], row["query_scanned"]) == ("20", "40")

    for row in table("options/profiles", 36):
        assert row["requested"] == row["effective"]
        assert row["package"].startswith("analyze_")
        keep = row["effective"] == "7" or row["hint"] == "FALSE"
        assert row["parent_scanned"] == str(keep)
        assert int(row["rows_scanned"]) == (2 if keep else 1)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Recount requires Python assertions")
    shapes()
    catalogs()
    optimizer()
    print("December 15 cross-engine rechecks match the recorded controls.")
