"""Recompute the four Omni comparisons from retained fields, without a database."""
import csv
from collections import Counter, defaultdict
from datetime import datetime
from itertools import product
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INPUTS = json.loads((ROOT / "inputs.json").read_text(encoding="utf-8"))


def rows(label):
    with (ROOT / f"{label}.csv").open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def sort_limit():
    cfg = INPUTS["q6"]
    cases = list(product(cfg["hints"], cfg["shapes"], cfg["sizes"]))
    expected = [f"{mode}-{shape}-{size}-{i}"
                for i in range(1, 4)
                for mode, shape, size in (cases[::-1] if i == 2 else cases)]
    data = rows("q6")
    assert [r["case"] for r in data] == expected and len(data) == 36
    assert len({r["package"] for r in data}) == 1 and data[0]["package"].startswith("analyze_")
    assert len(cfg["split_cuts"]) + 1 == 9
    winner = sorted(range(10000), key=lambda i: (7 * i % 10000, i))[68]
    assert winner == 5724
    wide = defaultdict(list)
    for r in data:
        mode, shape, size, _ = r["case"].split("-")
        assert int(r["id"]) == winner and r["frames"] == "1"
        assert r["length"] == ("" if shape == "hidden" else size)
        assert r["rows"] == "10000" and r["local_exec"] == r["scan_exec"] == "9"
        assert r["global_rows"] == ("1" if mode == "offMore" else "")
        if mode == "more" and size == "32768" and shape != "hidden":
            wide[shape].append(int(r["local_rows"]))
        else:
            assert r["local_rows"] == "145"
    assert {k: (len(v), min(v), max(v)) for k, v in wide.items()} == {
        "inline": (3, 98, 103), "outer": (3, 96, 104)}


def packages():
    data = rows("q7")
    cfg = INPUTS["q7"]
    assert len(data) == 40
    shapes = defaultdict(set)
    for run in ("batch", "clipping"):
        trial = cfg[run]
        cases = trial["pass1"]
        assert Counter(cases) == Counter(f"{p}-{c}" for p in trial["package_order"] for c in "GH")
        run_rows = [r for r in data if r["run"] == run]
        assert [r["case"] for r in run_rows] == (
            [c + "-1" for c in cases] + [c + "-2" for c in reversed(cases)])
        packages = {}
        for r in run_rows:
            label, col, _ = r["case"].split("-")
            assert r["package"].startswith("analyze_")
            assert packages.setdefault(label, r["package"]) == r["package"]
            if label == "idle":
                assert r["prime_rows"] == r["seconds"] == ""
            else:
                assert r["prime_rows"] == ("800" if label == "broad" else "32")
                assert 0 <= float(r["seconds"]) < 3
            direct = label in {"eq", "range", "broad", "flip", "between"}
            child = 13600 if col == "G" and direct else 726
            assert int(r["child"]) == child and int(r["total"]) == child + 17
            assert r["parent"] == "17" and r["result_rows"] == "16"
            assert r["batches"] == "1" and r["version"] == "9"
            assert len(r["shape"]) == 16
            shapes[col].add(r["shape"])
        assert len(set(packages.values())) == 5
    assert len(shapes["G"]) == len(shapes["H"]) == 1 and shapes["G"] != shapes["H"]


def arms():
    cfg = INPUTS["q8"]
    data = rows("q8")
    cases = set(product(cfg["families"], cfg["n"], cfg["modes"]))
    assert len(cases) == len(data) == 96
    assert set(cfg["families"]) == set(cfg["one_arm"])
    for r in data:
        kind, number, mode = r["case"].split("-")
        n = int(number)
        cases.remove((kind, n, mode))
        threshold = 4 if kind in {"unused", "unused2", "scalar"} else 5
        assert r["effective"] == ("4" if mode == "api5" and n >= threshold else "5")
        p2 = n if kind == "vdouble" else int(kind == "scalar")
        assert (int(r["p1"]), int(r["p2"])) == (n, p2)
        assert int(r["variable"]) == (n if kind == "vdouble" else 0)
        assert int(r["rows_scanned"]) == 5 * (n + p2) and r["minimum"] == "1"
    assert not cases


def signs():
    counts = {"vk": 3, "vj": 3, "j": 2, "move": 7, "v": 4, "w": 4}
    cases = product(("plain", "unique"), ("p2n", "n2p"), counts, ("1", "2"))
    steps = ("start", "first", "second", "third")
    gaps = Counter()
    for i, (r, case) in enumerate(zip(rows("q14"), cases, strict=True), 1):
        assert r["case"] == "-".join(case) and int(r["id"]) == i
        mode, direction, action, _ = case
        unique = mode == "unique"
        assert r["counts"] == f"{6 if unique else 9} {counts[action]} 8"
        times = [datetime.fromisoformat(r[s + "_ts"].replace("Z", "+00:00")) for s in steps]
        assert times == sorted(set(times))
        initial = 1 if direction == "p2n" else -1
        for step in steps:
            t, ix = map(int, r[step + "_signs"].split())
            assert t == (initial if step == "start" else -initial)
            stale = unique and (step == "first" or (step == "second" and action not in ("v", "move")))
            assert ix == (initial if stale else t)
            if t != ix:
                gaps[mode, step] += 1
    assert gaps == {("unique", "first"): 24, ("unique", "second"): 16}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    sort_limit()
    packages()
    arms()
    signs()
    print("Verified 36 sort profiles, 40 join profiles, 96 version profiles and 48 write sequences.")
