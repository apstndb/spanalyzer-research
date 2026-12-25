"""Check the signed-zero join and delete results offline, without a database or a Spanner client.

Expected rows come from the stored values and the documented meaning of each query. A second model then asks what the
reported plan would return: equal pairs that pass each sign condition on the column where the plan evaluates it.
"""
import ast
from collections import Counter
import hashlib
import json
from math import copysign
from pathlib import Path
import re

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the offline checks")

HERE = Path(__file__).resolve().parent
RUNTIMES = {"managed": None, "omni-6.3": "2026.r6.3", "omni-5.2": "2026.r5.2"}
LEFT = {1: 0.0, 2: -0.0, 3: 2.0, 4: -2.0, 5: None}
RIGHT = {1: 0.0, 3: 2.0}
SIGN = re.compile(r"\(IEEE_DIVIDE\(1, ([LR])\.[FG]\) (<|>) 0\)|STARTS_WITH\((?:CAST<STRING>\(|FORMAT\('%g', )([LR])\.[FG]\), '-'\)")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def negative(value):
    return value is not None and copysign(1, value) < 0


def generators():
    """Run only the constants and case generators of the producers, so that no client library is needed."""
    space = {}
    for name, wanted in (("signed.py", {"LEFT", "RIGHT", "IEEE", "SIGNS", "PAIR", "FORMS", "VERSIONS", "NEG", "NEG, POS",
                                        "CONTROLS", "HINTS", "join_cases", "control_cases", "delete_cases"}),
                         ("right.py", {"RIGHT_ONLY", "cases"}), ("normal.py", {"ANTI", "EXISTS", "cases"})):
        body = []
        for node in ast.parse((HERE / name).read_text()).body:
            label = node.name if isinstance(node, ast.FunctionDef) else (
                ast.unparse(node.targets[0]).strip("()") if isinstance(node, ast.Assign) else None)
            if label in wanted:
                body.append(node)
        assert len(body) >= 2
        exec(compile(ast.Module(body, []), name, "exec"), space)
        if name != "signed.py":
            space[name] = list(space.pop("cases")())
    for name, seed in (("LEFT", LEFT), ("RIGHT", RIGHT)):
        # Plain equality cannot distinguish the exact values this test is about.
        assert dict(space[name]) == seed
        assert [i for i, v in space[name] if negative(v)] == [i for i, v in seed.items() if negative(v)]
    return space


def check_delete_trees(rows, differences):
    """Compare ordered operator names. Only collapse unary Serialize Result for the second check."""
    def collapse(tree):
        name, *children = tree
        if name == "Serialize Result":
            assert len(children) == 1
            child, count = collapse(children[0])
            return child, count + 1
        below = [collapse(child) for child in children]
        return (name, *(child for child, _ in below)), sum(n for _, n in below)

    by_target = {target: {} for target in RUNTIMES}
    shapes = set()
    for line in (HERE / "delete-trees.jsonl").read_text().splitlines():
        record = json.loads(line)
        tree = record["tree"]
        assert tree[0] == "Apply Mutations" and record["cases"]
        # Validate shared trees too. A change to one shared tree leaves the comparison between engines unchanged.
        stripped, count = collapse(tree)
        assert count == 1
        encoded = json.dumps(tree)
        assert encoded not in shapes
        shapes.add(encoded)
        for name, cases in record["cases"].items():
            assert cases
            for label in cases:
                assert label not in by_target[name]
                by_target[name][label] = (tree, stripped)

    labels = {r["case"] for r in rows if r["series"] == "delete"}
    assert len(shapes) == 15 and len(labels) == 30 and all(set(d) == labels for d in by_target.values())
    managed, omni = by_target["managed"], by_target["omni-6.3"]
    assert by_target["omni-5.2"] == omni
    changed = {k for k in labels if managed[k] != omni[k]}
    assert labels - changed == {"left_join v4", "plus_zero v4", "left_join hash v4", "left_join merge v4"}
    remaining = {k for k in changed if managed[k][1] != omni[k][1]}
    assert remaining == {f"left_join apply v{v}" for v in (6, 8, 9)}
    assert {(d["target"], d["record"]["case"]) for d in differences} == {
        (target, k) for target in ("omni-5.2", "omni-6.3") for k in remaining}
    print("DELETE operator trees differing", len(changed), "after collapsing Serialize Result", len(remaining))


def load():
    capture = json.loads((HERE / "capture.json").read_text())
    lines = (HERE / "results.jsonl").read_text().splitlines()
    changed = [json.loads(d) for d in (HERE / "differences.jsonl").read_text().splitlines()]
    assert {p.name for p in HERE.iterdir() if p.is_file()} == {
        "capture.json", "results.jsonl", "differences.jsonl", "delete-trees.jsonl",
        "signed.py", "normal.py", "right.py", "reduce.py", "verify.py",
    }
    assert list(capture["targets"]) == list(RUNTIMES)
    for name, target in capture["targets"].items():
        assert set(target) == {"runtime", "runs", "output_sha256"} and list(target["runs"]) == ["signed.py", "normal.py", "right.py"]
        runtime = target["runtime"]
        if name == "managed":
            assert runtime == {"service": "managed Spanner"}
        else:
            assert set(runtime) == {"image", "image_id", "repo_digests", "platform"}
            assert runtime["platform"] == "linux/arm64" and re.fullmatch(r"sha256:[a-f0-9]{64}", runtime["image_id"])
            assert runtime["repo_digests"] == [runtime["image"].partition(":")[0] + "@" + runtime["image_id"]]
        own = list(lines)
        for d in changed:
            if d["target"] == name:
                assert 0 <= d["line"] < len(own)
                own[d["line"]] = json.dumps(d["record"], separators=(",", ":"), sort_keys=True)
        assert sha(("\n".join(own) + "\n").encode()) == target["output_sha256"], name
        assert target["runtime"].get("image", "").partition(":")[2] == (RUNTIMES[name] or "")
        for program, run in target["runs"].items():
            assert run["source_sha256"] == sha((HERE / program).read_bytes()), program
            assert run["started"].startswith("2026-12-25T") and run["started"] < run["finished"]
    assert {d["target"] for d in changed} == {"omni-6.3", "omni-5.2"}
    rows = [json.loads(line) for line in lines]
    check_delete_trees(rows, changed)
    # In the narrower summaries, only three forced Apply cases differ per Omni build.
    for d in changed:
        ours, theirs = rows[d["line"]], d["record"]
        assert ours["series"] == "delete" and ours.keys() == theirs.keys()
        assert {k for k in ours if ours[k] != theirs[k]} == {"dml_plan"}
        assert theirs["dml_plan"]["version"] == ours["requested"]
        assert [w for w in ours["dml_plan"]["where"] if w[0] == "R scan"] == [w for w in theirs["dml_plan"]["where"] if w[0] == "R scan"]
    assert all("BLOOM_FILTER_MATCH(," not in line and "(L.Id = L.Id)" not in line for line in lines)
    return rows, len(changed)


def inverse(v):
    if v is None:
        return None
    if v == 0:
        return "-Infinity" if negative(v) else "Infinity"
    return 1 / v


def check_inputs(rows, space):
    """Check both stored signs and the individual predicates, before using any join outcomes."""
    left = [[str(i), inverse(x), inverse(x)] for i, x in LEFT.items()]
    right = [left[0], left[2]]
    stored = {r["case"]: r["rows"] for r in rows if r["series"] == "stored"}
    assert stored == {
        "L start": left, "L end": left, "L with negative zero": left,
        "R start": right, "R end": right, "R with negative zero": left[:3],
        **{case: [r[:2] for r in right] for case in ("R normal", "RW normal", "R right")},
    }
    truth = {r["case"]: r for r in rows if r["series"] == "truth"}
    for col in "FG":
        for name, expr in space["SIGNS"].items():
            row = truth[f"{col} {name}"]
            assert row["sql"] == f"SELECT Id, {expr.format(col)} FROM L"
            if name == "json":
                assert row["error"] == "UNIMPLEMENTED" and "rows" not in row
                continue
            assert row["plan"]["version"] == row["requested"] == "9"
            expected = [False, name in ("ieee", "cast", "format"), False, True, None]
            assert row["rows"] == [[str(i), value] for i, value in enumerate(expected, 1)]


def equal(left, right):
    return [(a, b) for a in left for b in right if left[a] is not None and left[a] == right[b]]


def show(rows):
    return sorted(([None if v is None else str(v) for v in row] for row in rows), key=str)


def wanted_join(form, passes, right=RIGHT):
    """The documented result, given the left IDs that satisfy the predicate."""
    pairs = equal(LEFT, right)
    matched = {a for a, _ in pairs}
    if form in ("exists", "in"):
        return show([(a,) for a in matched & passes])
    if form == "not_exists":
        return show([(a,) for a in passes - matched])
    kept = [(a, b) for a, b in pairs if a in passes]
    if form == "left_where":
        kept += [(a, None) for a in passes - matched]
    if form == "left_on":
        kept += [(a, None) for a in LEFT if a not in {x for x, _ in kept}]
    return show(kept)


def wanted_control(label, right):
    test = {"raw": lambda a, b: True, "projected": lambda a, b: True, "left": lambda a, b: negative(LEFT[a]),
            "right": lambda a, b: negative(right[b]), "both": lambda a, b: negative(LEFT[a]) and negative(right[b]),
            "opposite": lambda a, b: negative(LEFT[a]) and not negative(right[b]), "less": lambda a, b: LEFT[a] < 0}
    return [(a, b) for a, b in equal(LEFT, right) if test.get(label, test["left"])(a, b)]


def from_plan(plan, right):
    """Equal pairs that pass every sign condition on the column named in the reduced plan."""
    kept = equal(LEFT, right)
    for _, _, condition in plan["where"]:
        for first, operator, second in SIGN.findall(condition):
            values, at = (LEFT, 0) if (first or second) == "L" else (right, 1)
            kept = [p for p in kept if negative(values[p[at]]) == (operator != ">")]
    return show(kept)


def sides(plan):
    return "".join(sorted({a or c for w in plan["where"] for a, _, c in SIGN.findall(w[2])}))


def joins(rows, space):
    tally, placed, missing, predicted, twins = Counter(), set(), Counter(), 0, 0
    sources = {"join": list(space["join_cases"]()), "control": list(space["control_cases"]()),
               "control2": list(space["control_cases"]()), "right": space["right.py"]}
    for series, cases in sources.items():
        found = [r for r in rows if r["series"] == series]
        assert [(r["case"], r["sql"], r["requested"]) for r in found] == cases
        right = {**RIGHT, 2: -0.0} if series == "control2" else RIGHT
        for r in found:
            label, *words = r["case"].split()
            if series == "join" and words[1] == "json":
                assert r["error"] == "UNIMPLEMENTED"  # TO_JSON_STRING does not take a floating-point value
                tally[series, "refused"] += 1
                continue
            plan = r["plan"]
            assert plan["version"] == r["requested"]
            if series == "join":
                name = words[1]
                passes = {a for a, v in LEFT.items() if (negative(v) if name in ("ieee", "cast", "format") else v is not None and v < 0)}
                want = wanted_join(label, passes)
            else:
                pairs = wanted_control(label.removesuffix("_if_id") if series == "right" else label, right)
                want = show(pairs) if label != "projected" else None
            if label == "projected":
                assert [x[:2] for x in r["rows"]] == show(pairs)
                assert r["rows"] == [[a, b, inverse(LEFT[int(a)]), inverse(right[int(b)])] for a, b in show(pairs)]
                tally[series, "right"] += 1
                continue
            wrong = r["rows"] != want
            tally[series, "wrong" if wrong else "right"] += 1
            method = words[-2]
            if wrong:
                extra, lost = [x for x in r["rows"] if x not in want], [x for x in want if x not in r["rows"]]
                tally["wrong", "extra" if extra else "", "lost" if lost else ""] += 1
            if series == "join":
                residual = [w for w in plan["where"] if w[:2] == ["R scan", "Residual"]]
                assert wrong == ("R" in sides({"where": residual})), r["case"]
                if wrong:
                    missing[name] += 1
                    assert plan["scans"]["R"][0][1] == 0
                if label == "inner" and words[:2] == ["F", "ieee"]:
                    v = int(r["requested"])
                    keep = (method == "auto" and v <= 4) or (method == "APPLY_JOIN" and v != 5)
                    assert r["rows"] == ([["2", "1"]] if keep else []), r["case"]
            elif series == "right":
                v = int(r["requested"])
                extra_pair = v <= 4 if method == "auto" else v != 5
                assert r["rows"] == ([["2", "1"]] if extra_pair else []), r["case"]
            # The simple inner joins can be replayed from the observed condition bindings.
            inner = label in ("inner", "inner_on", "swap") or series != "join" and label not in ("raw", "less", "or_id")
            if inner and (series != "join" or words[1] not in ("sign", "less")):
                assert r["rows"] == from_plan(plan, right), (series, r["case"])
                predicted += 1
            if series != "join" and label in ("left", "right") and method in ("auto", "apply", "hash", "merge"):
                placed.add((label, method, r["requested"], sides(plan), "wrong" if wrong else "ok", series))
    assert missing == {"ieee": 133, "cast": 40, "format": 40}
    # Queries that differ only in the side named by the predicate have the same plan and return the same rows.
    named = {}
    for r in rows:
        if "nodes_sha256" in r.get("plan", {}):
            key = (r["series"] == "control2", r["sql"], r["requested"])
            assert named.setdefault(key, r)["rows"] == r["rows"] and named[key]["plan"] == r["plan"]
    for (extra, sql, v), r in named.items():
        other = named.get((extra, sql.replace("(1.0, r.F)", "(1.0, l.F)"), v))
        if "(1.0, r.F)" in sql and other:
            assert r["plan"] == other["plan"] and r["rows"] == other["rows"]
            twins += 1
    return tally, placed, predicted, twins


def check_boundary(rows):
    """Check the operators, variable sources and scan counts used in the diagnostic examples."""
    plans = {r["case"]: r["plan"] for r in rows if r["series"] == "join" and r["case"].startswith("inner F ieee ")}
    for case, p in plans.items():
        version = int(p["version"])
        method = case.split()[-2]
        if method == "auto":
            method = "APPLY_JOIN" if version <= 4 else "HASH_JOIN"
        op = {"APPLY_JOIN": "Cross Apply", "HASH_JOIN": "Hash Join INNER", "MERGE_JOIN": "Merge Join INNER"}[method]
        assert op in p["joins"], case
        conditions = {kind: expr for src, kind, expr in p["where"] if src == "R scan"}
        if method == "APPLY_JOIN":
            residual = "(R.F = L.F)" if version != 5 else "((R.F = L.F) AND (IEEE_DIVIDE(1, R.F) < 0))"
            assert conditions["Residual"] == residual, case
            assert conditions.get("Seek") == ("(IEEE_DIVIDE(1, L.F) < 0)" if version >= 6 else None), case
            assert p["scans"]["R"] == [[4, int(version != 5)]], case
        else:
            assert "(IEEE_DIVIDE(1, R.F) < 0)" in conditions["Residual"], case
            assert ("BLOOM_FILTER_MATCH" in conditions["Residual"]) == (method == "HASH_JOIN"), case
            assert p["scans"]["R"] == [[2, 0]], case
    assert len(plans) == 36
    dml = {r["case"]: r["dml_plan"] for r in rows if r["series"] == "delete"}
    for case, emitted in (("left_join v4", 0), ("plus_zero v4", 1)):
        assert "Hash Join BUILD_ANTI_SEMI" in dml[case]["joins"]
        assert dml[case]["scans"]["R"] == [[2, emitted]]


def deletes(rows, space):
    seen = Counter()
    found = [r for r in rows if r["series"] == "delete"]
    assert [(r["case"], r["select"], r["sql"], r["requested"]) for r in found] == list(space["delete_cases"]())
    normal = [r for r in rows if r["series"] == "normal_delete"]
    assert [(r["case"], r.get("select"), r["sql"], r.get("requested", "")) for r in normal] == [
        (case, select, sql, v) for case, _, select, sql, v in space["normal.py"]]
    stored = [[str(i), inverse(v)] for i, v in LEFT.items()]
    for r in found + normal:
        assert r["before"] == stored
        gone = {int(b[0]) for b in r["before"] if b not in r["after"]}
        assert r["after"] == [b for b in r["before"] if int(b[0]) not in gone]
        if r["case"] == "not_exists statement hint":
            assert (r["state"], gone) == ("INVALID_ARGUMENT", set())
            continue
        # Only IDs 2 and 4 pass the sign test. ID 2 has a matching positive zero.
        assert r["state"] == "OK" and gone in ({4}, {2, 4})
        assert ("chosen" in r) == ("select" in r)
        wrong = gone == {2, 4}
        method = r["case"].rsplit(" ", 1)[0]
        assert wrong == (method in ("left_join", "left_join hash", "left_join merge")
                         or r["case"] == "left_join apply v5"), r["case"]
        if "chosen" in r:
            assert r["chosen"] == show([(i,) for i in gone])
            assert r["select_plan"]["version"] == r["requested"] and ("R" in sides(r["select_plan"])) == wrong
        if r["series"] == "delete":
            assert r["deleted"] == len(gone) and r["dml_plan"]["version"] == r["requested"]
            assert ("R" in sides(r["dml_plan"])) == wrong
        seen[r["series"], r["case"].rsplit(" ", 1)[0], "wrong" if wrong else "ok"] += 1
    return seen


def main():
    rows, changed = load()
    assert len({(r["series"], r["case"]) for r in rows}) == len(rows) == 1015
    space = generators()
    check_inputs(rows, space)
    check_boundary(rows)
    tally, placed, predicted, twins = joins(rows, space)
    assert tally == {("control", "right"): 140, ("control", "wrong"): 32, ("control2", "right"): 133, ("control2", "wrong"): 39,
                     ("join", "refused"): 64, ("join", "right"): 295, ("join", "wrong"): 213, ("right", "right"): 9,
                     ("right", "wrong"): 31, ("wrong", "", "lost"): 238, ("wrong", "extra", ""): 50, ("wrong", "extra", "lost"): 27}
    assert (predicted, twins, changed) == (404, 33, 6)
    print("results", {" ".join(filter(None, k)): n for k, n in sorted(tally.items())})
    print("rows given by the plan", predicted, "left/right pairs with one plan", twins)
    for label, method in sorted({p[:2] for p in placed}):
        group = {(v, side, state, "both signs on R" if series == "control2" else "")
                 for test, hint, v, side, state, series in placed if (test, hint) == (label, method)}
        print("control", label, method, sorted(group))
    removed = {" ".join(k): n for k, n in sorted(deletes(rows, space).items())}
    assert removed == {"delete left_join wrong": 5, "delete left_join hash wrong": 5, "delete left_join merge wrong": 5,
                       "delete left_join apply ok": 4, "delete left_join apply wrong": 1, "delete not_exists ok": 5,
                       "delete plus_zero ok": 5, "normal_delete left_join wrong": 2, "normal_delete not_exists ok": 3,
                       "normal_delete plus_zero ok": 2}
    print("deletes", removed)
    print("records", len(rows), "plan-only differences between targets", changed)


if __name__ == "__main__":
    main()
