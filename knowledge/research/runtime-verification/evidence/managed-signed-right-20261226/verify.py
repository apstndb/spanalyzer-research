"""Check the archived observations offline. Usage: python3 -B verify.py [DIRECTORY]

Expected pairs come from the seeded values alone. The conditions of each plan are evaluated on every pair of seeded rows and must
give the pairs that PROFILE returned, right or wrong.
"""
import ast
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import types

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")
HERE = Path(__file__).resolve().parent
PRODUCERS = {"managed.py": HERE, "run.py": HERE, "extra.py": HERE, "signed.py": HERE.parent / "managed-signed-join-20261225",
             "probe.py": HERE.parent / "omni-boundary-controls-20261225"}
KEY = ("suite", "seed", "hint_at", "form", "side", "col", "hint", "version")
TARGETS = ["managed", "2026.r6.3", "2026.r5.2"]
LEFT = [(1, 0.0), (2, -0.0), (3, 2.0), (4, -2.0), (5, None)]
RIGHT = {"positive": [(1, 0.0), (3, 2.0)], "both": [(1, 0.0), (2, -0.0), (3, 2.0)]}
JOINS = {"apply": "Cross Apply", "apply_batch": "Cross Apply", "apply_row": "Cross Apply", "hash": "Hash Join", "merge": "Merge Join"}
TOKEN = re.compile(r"\s*(BLOOM_FILTER_MATCH|IEEE_DIVIDE|CAST<FLOAT64>|IF|AND|[LR]\.\w+|true|false|\d+|<=|>=|[()=<>+,])")
COMPARE = {"=": lambda a, b: a == b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
           "+": lambda a, b: a + b}


def evaluate(source, row):
    """Evaluate a condition with SQL NULL as None. Only the shapes that occur are accepted."""
    tokens, at, pos = [], 0, 0
    while at < len(source):
        m = TOKEN.match(source, at)
        assert m, source[at:]
        tokens.append(m[1])
        at = m.end()

    def take(want=None):
        nonlocal pos
        got = tokens[pos]
        assert want in (None, got), source
        pos += 1
        return got

    def args():
        take("(")
        got = [expression()]
        while tokens[pos] == ",":
            take()
            got.append(expression())
        take(")")
        return got

    def atom():
        t = take()
        if t == "(":
            value = expression()
            take(")")
            return value
        if t == "BLOOM_FILTER_MATCH":
            args()
            return True  # It can only let extra rows through. The join condition is evaluated separately.
        if t == "IEEE_DIVIDE":
            a, b = args()
            return None if None in (a, b) else math.copysign(math.inf, a) * math.copysign(1, b) if b == 0 else a / b
        if t == "CAST<FLOAT64>":
            return args()[0]
        if t == "IF":
            test, yes, no = args()
            return yes if test is True else no
        return {"true": True, "false": False}[t] if t in ("true", "false") else row[t] if "." in t else int(t)

    def expression():
        value = atom()
        while pos < len(tokens) and tokens[pos] in ("AND", *COMPARE):
            op, other = take(), atom()
            if op == "AND":
                value = False if False in (value, other) else None if None in (value, other) else True
            else:
                value = None if None in (value, other) else COMPARE[op](value, other)
        return value
    result = expression()
    assert pos == len(tokens), source
    return result


def pairs(seed, test):
    return sorted([str(l), str(r)] for l, a in LEFT for r, b in RIGHT[seed] if test(l, a, r, b))


def expected(r):
    return pairs(r["seed"], lambda l, a, q, b: a is not None and a == b and math.copysign(1, a if r["side"] == "l" else b) < 0)


def operators(tree):
    return [tree[0], *(x for child in tree[1:] for x in operators(child))]


def signs(plan):
    """[operator, kind, column, below a Limit] of every sign test, without the Split Range that repeats it."""
    return [(c["at"], c["kind"], column, c["below_limit"]) for c in plan["conditions"] if c["kind"] != "Split Range"
            for column in sorted(set(re.findall(r"IEEE_DIVIDE\(1, ([LR])\.\w+\)", c["source"])))]


def check(r, plan):
    """Checks that hold for every accepted case on every target."""
    row = lambda l, a, q, b: {"L.Id": l, "L.F": a, "L.G": a, "R.Id": q, "R.F": b, "R.G": b}
    by_plan = pairs(r["seed"], lambda *x: all(evaluate(c["source"], row(*x)) is True for c in plan["conditions"]))
    assert by_plan == r["rows"], ("the plan does not explain the rows", r)
    assert r["plan_mode_agrees"] is True, r
    assert sorted(scan[0] for scan in r["scans"]) == ["L", "R"], r
    # A skipped input can have no counters. Preserve that distinction from a measured zero.
    for _, scanned, returned in r["scans"]:
        assert (scanned is None and returned is None) or all(type(n) is int and n >= 0 for n in (scanned, returned)), r
    if (r["suite"], r["seed"], r["side"], r["hint"], r["version"]) == ("main", "both", "r", "apply", "9"):
        right = next(n for table, n, _ in r["scans"] if table == "R")
        assert right == (6 if r["form"] == "baseline" else 15), r
    names = operators(plan["tree"])
    if r["hint"] in JOINS:
        assert JOINS[r["hint"]] in names, r
    if r["hint"] in ("apply_batch", "apply_row"):
        assert ("Create Batch" in names) is (r["hint"] == "apply_batch"), r


def rule(r):
    """The columns whose sign the plan tests, or None for a rejection. Observed on every target, and no documented contract."""
    form, side, hint, v = r["form"], r["side"], r["hint"], int(r["version"])
    apply, one, other = hint.startswith("apply"), side.upper(), "L"
    if side == "r" and hint == "apply_batch" and "limit" in form:
        return None
    if form in ("baseline", "limit_outer_filter"):
        only_left = v <= 4 if hint == "auto" or form == "limit_outer_filter" and apply else apply and v != 5
        return "L" if only_left else "LR"
    if form in ("if_id", "filter_only"):
        return other if hint == "auto" and v <= 4 or apply and v != 5 else one
    return one


def statements():
    """Rebuild every case from the producers. Only the constants of signed.py are run, so no Spanner client is needed."""
    tree = ast.parse((PRODUCERS["signed.py"] / "signed.py").read_text())
    names = {"LEFT", "RIGHT", "IEEE", "PAIR", "FORMS", "VERSIONS"}
    tree.body = [n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in names]
    signed, probe = types.ModuleType("signed"), types.ModuleType("probe")
    exec(compile(tree, "signed.py", "exec"), signed.__dict__)
    probe.grpc = signed.now = signed.seed = None
    signed.probe = probe
    sys.modules.update(signed=signed, probe=probe)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HERE))
    import extra
    import run
    out = []
    for seed in RIGHT:
        out += [("main", seed, "join", form, side, c, hint, v, run.statement(form, side, c, hint)) for form, side, c, hint, v in run.cases()]
        out += [("extra", seed, at, form, "r", "F", hint, v, sql) for at, form, hint, v, sql in extra.cases()]
    return out


def controls(targets):
    """The stored signs of both columns, read around each phase, and the type of a FLOAT32 or FLOAT64 column plus 0.0."""
    def reciprocal(f):
        return None if f is None else ("Infinity" if math.copysign(1, f) > 0 else "-Infinity") if f == 0 else 1 / f

    assert list(targets) == TARGETS
    for name, suites in targets.items():
        assert list(suites) == ["main", "extra"], name
        for suite, about in suites.items():
            start, end = (datetime.fromisoformat(about[k]) for k in ("started", "finished"))
            assert start.utcoffset() == end.utcoffset() == timedelta(0) and start < end, (name, suite)
            runtime = about["runtime"]
            if name == "managed":
                assert runtime == name
                recorded = set(PRODUCERS)
            else:
                assert runtime == suites["main"]["runtime"] and runtime["platform"] == "linux/arm64"
                image = "us-docker.pkg.dev/spanner-omni/images/spanner-omni"
                assert runtime["image"] == f"{image}:{name}" and re.fullmatch("sha256:[0-9a-f]{64}", runtime["image_id"])
                assert runtime["repo_digests"] == [image + "@" + runtime["image_id"]]
                # The extra Omni driver recorded its own hash in place of the client's.
                recorded = {"run.py", "signed.py", "probe.py" if suite == "main" else "extra.py"}
            assert set(about["sources"]) == recorded, (name, suite)
            for source, digest in about["sources"].items():
                assert hashlib.sha256((PRODUCERS[source] / source).read_bytes()).hexdigest() == digest, source
            # extra.py reads the signs once per phase on Omni. The other runs read them before and after.
            once = suite == "extra" and name != "managed"
            want = [[seed if once else f"{seed} {when}", table, [[reciprocal(f)] * 2 for _, f in rows]]
                    for seed in RIGHT for when in (("",) if once else ("before", "after")) for table, rows in (("L", LEFT), ("R", RIGHT[seed]))]
            assert about["stored"] == want, (name, suite, "stored signs")
            cols = "FG" if suite == "main" else ""
            assert about["types"] == {c: ["FLOAT64"] * 2 for c in cols}, (name, suite, "types")
            assert set(about["plus_zero"]) == set(cols)
            for col, rows in about["plus_zero"].items():
                ((value, inverse),) = rows
                assert type(value) is float and value == 0 and math.copysign(1, value) > 0 and inverse == "Infinity", (name, col)


def main():
    here = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    capture = json.loads((here / "capture.json").read_text())
    assert set(capture["files"]) == {"results.jsonl", "plans.json"}
    for name, digest in capture["files"].items():
        assert hashlib.sha256((here / name).read_bytes()).hexdigest() == digest, name
    controls(capture["targets"])
    plans = json.loads((here / "plans.json").read_text())
    for key, plan in plans.items():
        text = json.dumps(plan, separators=(",", ":"))
        assert hashlib.sha256(text.encode()).hexdigest()[:12] == key, key
    data = [json.loads(line) for line in (here / "results.jsonl").read_text().splitlines()]
    cases = statements()
    assert len(set(cases)) == len(cases) == 2896
    # Managed Spanner and both Omni builds share one line per case: rows, errors, ordered plan nodes, versions and scan counters.
    assert all(r["targets"] == TARGETS for r in data)
    assert Counter((*(r[k] for k in KEY), r["sql"]) for r in data) == Counter(cases)
    tally, repeats, packages = Counter(), defaultdict(list), Counter()
    # Each compact plan mapped to one digest of the full static nodes in this capture.
    nodes, scans = {}, {}
    for r in data:
        want = rule(r)
        if want is None:
            assert r["error"] == "INVALID_ARGUMENT" and not r["auto_package"], r
            assert r["message"] == "Hint batch_mode results in no plan. Please remove the hint and submit the query again.", r
            assert not {"rows", "scans", "plan", "nodes", "effective", "plan_mode_agrees"}.intersection(r), r
            tally[r["suite"], "rejected"] += 1
        else:
            plan = plans[r["plan"]]
            check(r, plan)
            assert re.fullmatch("[0-9a-f]{16}", r["nodes"])
            assert nodes.setdefault(r["plan"], r["nodes"]) == r["nodes"], r
            assert scans.setdefault((r["seed"], r["plan"]), r["scans"]) == r["scans"], r
            sources = "".join(sorted({s[2] for s in signs(plan)}))
            assert sources == want and r["effective"] == r["version"], (r, sources, want)
            tally[r["suite"], "expected" if r["rows"] == expected(r) else "wrong"] += 1
            packages[r["suite"], r["seed"]] += r["auto_package"] == ["managed"]
            assert r["auto_package"] in ([], ["managed"])
            # A Limit consumes the sign test when the subquery filters before it, and never when the filter is outside.
            if "limit" in r["form"]:
                assert {s[3] for s in signs(plan)} == {r["form"] != "limit_outer_filter"}, r
        repeats[r["seed"], r["sql"], r["version"]].append(r)
    assert nodes.keys() == plans.keys() and len(set(nodes.values())) == len(plans) == 179
    assert tally == {("main", "expected"): 2176, ("main", "wrong"): 380, ("main", "rejected"): 36,
                     ("extra", "expected"): 225, ("extra", "wrong"): 63, ("extra", "rejected"): 16}, tally
    # 2,824 distinct requests. The repeats agree on rows, nodes and errors, also where only one of them reported a package.
    assert len(repeats) == 2824
    mixed = 0
    for group in repeats.values():
        assert len({json.dumps([r.get(k) for k in ("rows", "nodes", "error", "message")]) for r in group}) == 1, group
        mixed += len({bool(r["auto_package"]) for r in group}) == 2
    assert (dict(+packages), mixed) == ({("main", "both"): 345, ("extra", "both"): 65}, 12), (packages, mixed)
    # FLOAT64 and FLOAT32 agree on rows, errors and sign tests.
    main_rows = {tuple(r[k] for k in KEY if k != "suite"): r for r in data if r["suite"] == "main"}
    view = lambda r: (r.get("rows"), r.get("error"), signs(plans[r["plan"]]) if "plan" in r else None)
    assert all(view(r) == view(main_rows[(*k[:4], "G", *k[5:])]) for k, r in main_rows.items() if k[4] == "F")
    # The baseline has the same nodes whichever side the query names. Expected rows on one side are no evidence of correct placement.
    base = {k: r for k, r in main_rows.items() if k[2] == "baseline" and k[3] == "r"}
    assert len(base) == 216 and all(r["nodes"] == main_rows[(*k[:3], "l", *k[4:])]["nodes"] for k, r in base.items())
    masked = sum(r["rows"] == expected(r) and rule(r) == "LR" for r in base.values())
    assert masked == 52
    print(json.dumps({"tally": {" ".join(k): v for k, v in tally.items()}, "distinct requests": len(repeats), "distinct plans": len(plans),
                      "managed profiles with a generated package": sum(packages.values()), "repeats in both states": mixed,
                      "right baseline cases that look correct but test both sides": masked}, indent=1))


if __name__ == "__main__":
    main()
