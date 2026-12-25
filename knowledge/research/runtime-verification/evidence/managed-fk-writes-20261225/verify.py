"""Check the managed foreign key writes offline, then compare them with the declared pairs and with Spanner Omni."""
from collections import Counter
from datetime import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the offline checks")

HERE = Path(__file__).resolve().parent
OMNI = HERE.parent / "omni-boundary-controls-20261225"
# The reference files and the producers that the managed run imported.
PINNED = {"fk.txt": "ddd3a280cdf4d55168c0334830ddf8b062d50024b8431ac6da1607ecf3f8ddfa",
          "fk-pilot.txt": "1d4ed5ce43f15c465c8f6a6332709a3ac6f808195f5d6862cfab606e0135a6cf",
          "fk.py": "f4dcbabda0008607c7228c36539a2e152046a5724a4f43bbfc9267009aa139d1",
          "probe.py": "2881885a40dbff9987c48190b5fc8ccab0dc9b5793a390aa3ea275a410ceab19",
          "verify.py": "dc5f233e765714cbe309879d11dd02d59934dc37f82e8110d7e4d13da3cc8105"}
CASES = [f"{layout}-{held}" for layout in ("orig", "pair", "idpk") for held in ("none", "good", "shifted")]
REJECTED = {"orig-good", "pair-shifted", "idpk-shifted"}
CODE = {"managed.py", "normalize.py", "verify.py"}
# The UTC minutes stated in the note. No other retained file can confirm the recorded seconds.
MINUTES = {"main": ("05:34", "05:48"), "pilot": ("05:48", "09:07")}
PILOT_FIELDS = ("add", "parent insert", "child or parent write", "parent rows", "child rows", "count", "payload")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def text(name):
    return (HERE / name).read_text()


def omni_verifier():
    """The write model and row format of the Omni verifier, loaded from its pinned file."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("omni_verify", OMNI / "verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def unique_fields(items):
    """A later value must not silently replace an earlier observation."""
    fields = {}
    for key, value in items:
        assert key not in fields, "duplicate field"
        fields[key] = value
    return fields


def receipts():
    for name, digest in PINNED.items():
        assert sha((OMNI / name).read_bytes()) == digest, name
    capture = json.loads(text("capture.json"), object_pairs_hook=unique_fields)
    assert set(capture) == {"service", "dialect", "series", "files"}
    assert (capture["service"], capture["dialect"]) == ("managed Spanner", "GoogleSQL")
    assert {p.name for p in HERE.iterdir()} == set(capture["files"]) | {"capture.json", *CODE}
    assert set(capture["files"]) == {"fk.txt", "fk-pilot.txt", "plans.txt", "errors.txt"}
    for name, digest in capture["files"].items():
        assert sha((HERE / name).read_bytes()) == digest, name
    sources = {name: PINNED[name] for name in ("fk.py", "probe.py")}
    sources["managed.py"] = sha((HERE / "managed.py").read_bytes())
    assert set(capture["series"]) == {"main", "pilot"}
    for series, cases in (("main", 18), ("pilot", 74)):
        run = capture["series"][series]
        assert set(run) == {"started", "finished", "cases", "operations", "stopped", "sent_again",
                            "source_sha256", "output_sha256"}
        assert run["source_sha256"] == sources and run["cases"] == cases
        assert (run["stopped"], run["sent_again"]) == (0, 0)
    times(capture["series"])
    # fk.py prints both repeats with the same labels, and they were identical.
    assert capture["series"]["main"]["output_sha256"] == sha((text("fk.txt") * 2).encode())
    assert capture["series"]["pilot"]["output_sha256"] == capture["files"]["fk-pilot.txt"]
    return {series: run["operations"] for series, run in capture["series"].items()}


def times(series):
    """Check the format, the UTC date, the order and the stated minutes of the recorded times."""
    ordered = []
    for name in ("main", "pilot"):
        for field, minute in zip(("started", "finished"), MINUTES[name], strict=True):
            stamp = series[name][field]
            assert re.fullmatch(r"2026-12-25T\d\d:\d\d:\d\d\.\d{3}\+00:00", stamp, re.ASCII), (name, field)
            ordered.append(datetime.fromisoformat(stamp))
            assert ordered[-1].strftime("%H:%M") == minute, (name, field)
    assert all(a < b for a, b in zip(ordered, ordered[1:])), "the recorded times are out of order"


def parse(data):
    cases = {}
    for line in data.splitlines():
        kind, case, *rest = line.split(" ")
        found = cases.setdefault(case, {"join": {}, "steps": [], "after": []})
        if kind == "join":
            assert rest[0] not in found["join"]
            fields = unique_fields(word.split("=", 1) for word in rest[1:])
            assert set(fields) == {"ddl", "rows", "count", "payload", "count_scans", "payload_scans"}
            found["join"][rest[0]] = fields
        else:
            index, action, api, new, old, outcome, rows = rest
            found[kind].append({"action": action, "api": api, "new": new, "old": old, "outcome": outcome,
                                "rows": rows.removeprefix("rows=")})
            assert int(index) == len(found[kind])
    assert list(cases) == CASES
    for name, case in cases.items():
        assert list(case["join"]) == ["before", "added", "dropped"]
        steps = 0 if name in REJECTED else 18 if name.endswith("none") else 13
        assert (len(case["steps"]), len(case["after"])) == (steps, 4)
    return cases


def stage(name, phase):
    """Writes ran under the constraint, after its DROP, or on tables whose ADD had been rejected."""
    return "active" if phase == "steps" else "ADD rejected" if name in REJECTED else "dropped"


def tuple_of(word):
    values = word.split("=")[1]
    return tuple(map(int, values.split(","))) if values else None


def writes(cases, omni):
    """Replay every write. Success must apply exactly the request, and failure must leave both tables unchanged.

    Return (case, phase, index) -> (outcome, outcome under the declared column pairs, requested child was stored).
    """
    out = {}
    for name, case in cases.items():
        seed = omni.HELD[name.split("-")[1]]
        state = ({(1, 2, 3, 4, 100)}, {(*seed, 101)} if seed else set())
        ddl = [case["join"][phase]["ddl"] for phase in ("before", "added", "dropped")]
        assert ddl == (["-", "FAILED_PRECONDITION", "-"] if name in REJECTED else ["-", "OK", "OK"]), (name, ddl)
        assert all(case["join"][phase]["rows"] == omni.stored(state)[5:] for phase in ("before", "added"))
        for phase in ("steps", "after"):
            if phase == "after":
                assert case["join"]["dropped"]["rows"] == omni.stored(state)[5:]
            for index, w in enumerate(case[phase], 1):
                before, new, old = state, tuple_of(w["new"]), tuple_of(w["old"])
                applied, _ = omni.write(state, w["action"], w["api"], new, old, False, False)
                # A write breaks the declared pairs only through a child that it adds or strands.
                broken = [c for c in applied[1] if not omni.matched(applied[0], c)
                          and (c not in before[1] or omni.matched(before[0], c))]
                declared = "FAILED_PRECONDITION" if stage(name, phase) == "active" and broken else "OK"
                if w["action"] == "insert_parent" and before[0]:
                    declared = "ALREADY_EXISTS"
                state = applied if w["outcome"] == "OK" else before
                assert w["rows"] == omni.stored(state)[5:], (name, phase, index, w)
                out[name, phase, index] = w["outcome"], declared, old in before[1]
    assert len(out) == 129
    return out


def outcomes(cases, found):
    tally = Counter()
    for (name, phase, index), (outcome, declared, was_stored) in found.items():
        layout, where = name.split("-")[0], stage(name, phase)
        w = cases[name][phase][index - 1]
        if layout != "orig" or where != "active":
            assert outcome == declared, (name, phase, index)
        elif w["action"] == "touch_parent" or (w["action"], w["api"], was_stored) == ("delete_child", "dml", False):
            assert outcome == "OK", (name, phase, index)
        else:
            assert outcome == "INTERNAL", (name, phase, index)
        tally[layout, where, outcome] += 1
    assert sum(n for (_, where, _), n in tally.items() if where == "active") == 93
    assert (tally["orig", "active", "INTERNAL"], tally["orig", "active", "OK"]) == (26, 5)
    # One DML DELETE matched no row and one named the stored child.
    deletes = {name: found[name, "steps", i][0] for name in ("orig-none", "orig-shifted")
               for i, w in enumerate(cases[name]["steps"], 1) if (w["action"], w["api"]) == ("delete_child", "dml")}
    assert deletes == {"orig-none": "OK", "orig-shifted": "INTERNAL"}
    print("writes per repeat", {" ".join(k): n for k, n in sorted(tally.items())})


def joins(cases, omni):
    """Compare both join results with the pairs in the stored rows, then check every scan target."""
    surplus, plans = {}, {}
    for line in text("plans.txt").splitlines():
        name, phase, query, version, targets = line.split(" ")
        assert (name, phase, query) not in plans and version == "v9"
        plans[name, phase, query] = targets.split("+")
    assert set(plans) == {(n, p, q) for n in CASES for p in ("before", "added", "dropped") for q in ("count", "payload")}
    for name, case in cases.items():
        for phase, j in case["join"].items():
            parents, children = ([(*map(int, r.split(":")[0].split(",")), int(r.split(":")[1])) for r in side.split("+") if r]
                                 for side in j["rows"].split(";"))
            pairs = [f"{c[-1]}:{p[-1]}" for c in children for p in parents if omni.matched([p], c)]
            assert j["payload"] == "+".join(pairs), (name, phase)
            if int(j["count"]) != len(pairs):
                surplus[name, phase] = int(j["count"]) - len(pairs)
            active = phase == "added" and name not in REJECTED
            reduced = {"orig": ["child"], "pair": ["child-index(CD,CA,CB,CC)"], "idpk": ["child"]}[name.split("-")[0]]
            both = ["child", "batch", "parent"]
            assert plans[name, phase, "count"] == (reduced if active else both), (name, phase)
            assert plans[name, phase, "payload"] == both
            for query in ("count", "payload"):  # fk.txt names base tables only
                base = ",".join(t for t in ("parent", "child") if t in plans[name, phase, query])
                assert j[query + "_scans"] == base
    assert surplus == {("orig-shifted", "added"): 1}
    held = cases["orig-shifted"]["join"]
    assert [held[p]["rows"] for p in held] == ["1,2,3,4:100;4,1,2,3:101"] * 3
    assert [held[p]["count"] for p in held] == ["0", "1", "0"]
    print("joins per repeat", len(plans), "wrong counts", {" ".join(k): n for k, n in surplus.items()})


def errors(cases):
    """Every recorded error must name its RPC, and only the retained errors may appear."""
    expected, calls = set(), Counter()
    for name, case in cases.items():
        if name in REJECTED:
            expected.add(f"{name} add FAILED_PRECONDITION operation")
        for phase in ("steps", "after"):
            for index, w in enumerate(case[phase], 1):
                if w["outcome"] != "OK":
                    # Statement 1 of a DML replacement is the DELETE and statement 2 is the INSERT.
                    second = w["action"] == "replace_child" and name != "orig-shifted"
                    call = "Commit" if w["api"] == "mutation" else "ExecuteSql2" if second else "ExecuteSql1"
                    expected.add(f"{name} {phase} {index} {w['action']} {w['api']} {w['outcome']} {call}")
                    calls[w["api"], call, w["outcome"]] += 1
    lines = text("errors.txt").splitlines()
    main_lines = [line for line in lines if not line.startswith("pilot ")]
    assert len(main_lines) == len(set(main_lines)) and set(main_lines) == expected, set(main_lines) ^ expected
    print("write errors per repeat by RPC", {" ".join(k): n for k, n in sorted(calls.items())})
    return [line.split(" ")[1:] for line in lines if line.startswith("pilot ")]


def compare(cases, reference):
    """Compare with Omni. Outcomes, stored rows, join values and base-table scans are counted separately."""
    differ, same = {}, Counter()
    for name in CASES:
        ours, theirs = cases[name], reference[name]
        for phase in ours["join"]:
            for field in ("ddl", "rows", "count", "payload", "count_scans", "payload_scans"):
                equal = ours["join"][phase][field] == theirs["join"][phase][field]
                same["join " + field] += equal
                if not equal:
                    differ.setdefault("join " + field, []).append((name, phase))
        for phase in ("steps", "after"):
            for index, (a, b) in enumerate(zip(ours[phase], theirs[phase], strict=True), 1):
                assert all(a[k] == b[k] for k in ("action", "api", "new", "old"))
                for field in ("outcome", "rows"):
                    same["write " + field] += a[field] == b[field]
                    if a[field] != b[field]:
                        differ.setdefault("write " + field, []).append((name, phase, index))
    # The one different outcome leaves the child in place, which changes every later snapshot of that pair.
    assert differ == {
        "write outcome": [("orig-shifted", "steps", 9)],
        "write rows": [("orig-shifted", "steps", i) for i in range(9, 14)] + [("orig-shifted", "after", i) for i in range(1, 5)],
        "join rows": [("orig-shifted", "dropped")]}, differ
    assert same["write outcome"] == 128 and same["write rows"] == 120
    print("same as Omni per repeat", dict(sorted(same.items())))


def main_operations(cases, recorded):
    """Two repeats of: create, seeds, ADD, optional DROP, two reads per write and four per join point."""
    apis = Counter(w["api"] for c in cases.values() for phase in ("steps", "after") for w in c[phase])
    seeds = sum(1 if name.endswith("none") else 2 for name in CASES)
    drops = len(CASES) - len(REJECTED)
    assert recorded == {"commit": 2 * (apis["mutation"] + seeds), "ddl": 1 + 2 * (2 * len(CASES) + drops),
                        "dml": 2 * apis["dml"], "query": 2 * (2 * sum(apis.values()) + 3 * 4 * len(CASES))}


def pilot_keys():
    keys = []
    for layout in ("orig", "pair", "idpk"):
        trials = [("insert", when, held) for when in ("empty", "seeded") for held in ("good", "shifted", "inverse", "absent")]
        trials += [("delete_unreferenced", "seeded", "none"), ("delete_parent", "seeded", "good"),
                   ("delete_parent", "seeded", "shifted"), ("replace_child", "seeded", "shifted")]
        trials += [("update_child", "seeded", "shifted")] * (layout == "idpk")
        keys += [(layout, *trial, api) for trial in trials for api in ("dml", "mutation")]
    return keys


def pilot_rows(data):
    rows = {}
    for line in data.splitlines():
        kind, layout, action, when, held, *words = line.split(" ")
        assert kind == "fk" and [w.split("=")[0] for w in words] == ["dml", "mutation"]
        for word in words:
            api, values = word.split("=")
            key = layout, action, when, held, api
            assert key not in rows, key
            rows[key] = dict(zip(PILOT_FIELDS, values.split("/"), strict=True))
    assert list(rows) == pilot_keys()
    return rows


def pilot_expected(layout, action, when, held):
    """The retained rule. Declared pairs decide the pair and idpk layouts, and the original layout fails."""
    original, refused = layout == "orig", "INTERNAL" if layout == "orig" else "FAILED_PRECONDITION"
    stored = {"delete_parent": held, "replace_child": "good", "update_child": "good"}.get(action)
    if stored and stored != ("shifted" if original else "good"):  # ADD rejects the stored child
        return ("FAILED_PRECONDITION", "-", "SKIP", "0", "0", "-", "-")
    children = int(bool(stored))
    parent_insert = "-" if when == "seeded" else "INTERNAL" if original else "OK"
    parents = 0 if when == "empty" and original else 1
    valid = action == "delete_unreferenced" or (action, held) == ("insert", "good")
    outcome = "OK" if valid and not original else refused
    if outcome == "OK":
        parents, children = (0, children) if action == "delete_unreferenced" else (parents, children + 1)
    joined = children if parents else 0
    # On the original layout the only stored child is unmatched, so the projection stays empty.
    return ("-", parent_insert, outcome, str(parents), str(children), str(joined), "101" if joined and not original else "-")


def pilot(calls, recorded):
    ours, theirs = pilot_rows(text("fk-pilot.txt")), pilot_rows((OMNI / "fk-pilot.txt").read_text())
    expected_calls, operations = set(), Counter(ddl=1)
    for key, row in ours.items():
        layout, action, when, held, api = key
        assert tuple(row.values()) == pilot_expected(layout, action, when, held), (key, row)
        label = " ".join(key)
        kind = "dml" if api == "dml" else "commit"
        operations.update({"ddl": 2, "query": 1})
        operations["commit"] += (when == "seeded") + (action in ("delete_parent", "replace_child", "update_child"))
        operations[kind] += when == "empty"
        if row["add"] != "-":
            expected_calls.add(f"{label} add {row['add']} operation")
            continue
        operations.update({kind: 1, "query": 4})
        second = action == "replace_child"
        for field, code, statement in (("parent_insert", row["parent insert"], 1),
                                       ("outcome", row["child or parent write"], 2 if second else 1)):
            if code not in ("-", "OK"):
                expected_calls.add(f"{label} {field} {code} " + (f"ExecuteSql{statement}" if api == "dml" else "Commit"))
    found = [" ".join(call) for call in calls]
    assert len(found) == len(set(found)) and set(found) == expected_calls, set(found) ^ expected_calls
    assert recorded == dict(operations), (recorded, dict(operations))
    same = {field: sum(ours[k][field] == theirs[k][field] for k in ours) for field in PILOT_FIELDS}
    assert all(n == 74 for n in same.values()), same
    print("pilot trials", len(ours), "same as Omni", same)


def main():
    recorded = receipts()
    omni = omni_verifier()
    cases, reference = parse(text("fk.txt")), parse((OMNI / "fk.txt").read_text())
    main_operations(cases, recorded["main"])
    outcomes(cases, writes(cases, omni))
    joins(cases, omni)
    calls = errors(cases)
    compare(cases, reference)
    pilot(calls, recorded["pilot"])


if __name__ == "__main__":
    main()
