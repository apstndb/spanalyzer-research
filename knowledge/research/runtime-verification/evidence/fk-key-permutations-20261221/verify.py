"""Check the archived catalogs and writes. This script never contacts Spanner."""
import csv
import hashlib
import itertools
import json
from collections import Counter
from pathlib import Path

from cases import COLUMNS, KEY, cases

ROOT = Path(__file__).resolve().parent


def records(name):
    with (ROOT / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def layout(parent, fk, ref, child_pk):
    # Candidate omission order and actual index order are separate hypotheses.
    assert sorted(ref) == sorted(parent) and len(set(fk)) == len(ref)
    forward = [fk[parent.index(c)] for c in ref]
    inverse = [fk[ref.index(c)] for c in parent]
    omitted = child_pk[:len(fk)] == forward
    return ([] if omitted else inverse), omitted and forward != inverse


def check_pairs():
    groups = list(cases())
    data = (json.dumps(groups, separators=(",", ":")) + "\n").encode()
    assert hashlib.sha256(data).hexdigest() == (
        "792450512916c0935326e9a3acc88bfffc3873b853131c714fd4d8b2e307ba1a"
    )
    inputs = [(g["parent"], t) for g in groups for t in g["children"]]
    assert len(inputs) == len({(p, t["case"]) for p, t in inputs}) == 216
    observed = Counter()
    for (p, t), m, o in zip(inputs, records("managed.csv"), records("omni.csv"), strict=True):
        values = m.pop("readback").split()
        assert o["stage"] in ("dml", "commit", "count")
        if o["stage"] == "count":  # Readback after a successful Omni commit.
            o["stage"] = "commit"
        assert m == o, (p, t["case"], m, o)
        assert (m["parent"], m["case"], m["table"]) == (p, t["case"], t["table"])
        ref, variant = m["case"].split("-")
        order = m["parent_keys"].split()
        assert order == list(KEY if p == "ABC" else p)
        if p == "ABC":
            assert m["referenced"].startswith("IDX_P_A_B_C_D_U_")
        else:
            assert m["referenced"] == "PK_P"
        assert m["positions"] == "".join(str(order.index(c) + 1) for c in ref)
        pk = m["pk"].split()
        assert t["sql"].endswith("PRIMARY KEY (" + ", ".join(pk) + ")")
        keys, risk = layout(order, COLUMNS, ref, pk)
        assert keys == m["keys"].split() and bool(m["index"]) == bool(keys)
        if risk:
            assert variant == "forward" and m["stage"] == "dml"
            assert m["code"] == "INTERNAL" and not m["mutations"]
            assert m["rows"] == "0" and not values
        else:
            assert m["code"] == "OK" and m["stage"] == "commit"
            assert m["rows"] == "1" and int(m["mutations"]) == 5 + bool(keys)
            assert values == [str(KEY.index(c) + 1) for c in ref] + ["100"]
        observed[p, variant, m["code"], m["mutations"]] += 1
    for p in ("ABC", "ABCD", "DABC"):
        assert observed[p, "forward", "OK", "5"] == 10
        assert observed[p, "forward", "INTERNAL", ""] == 14
        assert observed[p, "inverse", "OK", "5"] == 10
        assert observed[p, "inverse", "OK", "6"] == 14
        assert observed[p, "surrogate", "OK", "6"] == 24


def check_controls():
    perms = ["".join(p) for p in itertools.permutations("ABC")]
    studies = {
        "seq": (["PA", "PB"], perms, perms),
        "suffix": (perms, ["FT", "IT", "FM", "IF"]),
        "slot": (["ABC", "BCA", "CAB"], ["ABC", "CAB", "BAC"], ["F", "I"],
                 ["distinct", "equal", "partial", "miss"]),
        "key": (["ABC", "ACB", "BCA", "CAB"], ["F", "I", "S"], ["dml", "api"],
                ["hit", "miss"]),
        "edge": (["BCA", "CAB", "ABC"], ["F", "I"], ["bare", "before", "after", "ordered"]),
    }
    todo = {(study, "-".join(k)) for study, dims in studies.items()
            for k in itertools.product(*dims)}
    assert len(todo) == 240
    errors = Counter()
    for r in records("controls.csv"):
        study, case = r["study"], r["case"]
        todo.remove((study, case))
        cols = COLUMNS[:3]
        parts = case.split("-")
        parent = "CAB" if parts[0] == "PB" else "ABC"
        assert "".join(r["parent_pk"].split()) == parent
        ref = parts[1] if study == "seq" else parts[0]
        fk = ["C" + c for c in parts[1]] if study == "slot" else cols
        fwd = [fk[parent.index(c)] for c in ref]
        inv = [fk[ref.index(c)] for c in parent]
        pk = r["child_pk"].split()
        if study == "seq":
            assert pk == ["C" + c for c in parts[2]]
        elif study == "suffix":
            assert pk == {"FT": fwd + ["Id"], "IT": inv + ["Id"],
                          "FM": fwd[:1] + ["Id"] + fwd[1:], "IF": ["Id"] + inv}[parts[1]]
        else:
            assert pk == {"F": fwd, "I": inv, "S": ["Id"]}[parts[2 if study == "slot" else 1]]
        if parts[-1] == "ordered":
            fk, ref = inv, parent
        assert r["fk"].split() == fk and "".join(r["refs"].split()) == ref
        seed = {"miss": "789", "equal": "444", "partial": "556"}.get(parts[-1], "123")
        assert r["values"].split() == [seed["ABC".index(c)] for c in ref]
        keys, risk = layout(parent, fk, ref, pk)
        assert r["managed"].split() == keys
        explicit = parts[-1] in ("before", "after")
        assert r["declared"].split() == (inv if explicit else [])
        code = "INTERNAL" if risk else "FAILED_PRECONDITION" if seed == "789" else "OK"
        assert r["code"] == code, (study, case, r["code"], code)
        if code == "OK":
            width = 3 if study in ("slot", "seq") else 4
            assert r["stage"] == "success" and r["rows"] == "1"
            assert int(r["mutations"]) == width + bool(keys) + explicit
        else:
            assert r["stage"] == ("commit" if "api" in parts else "dml")
            assert r["rows"] == "0" and not r["mutations"]
            errors[code] += 1
    assert not todo
    assert errors == {"INTERNAL": 44, "FAILED_PRECONDITION": 32}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    check_pairs()
    check_controls()
    print("Matched 216 managed/Omni cases and checked 240 additional Omni insert attempts.")

