"""Check the retained Omni boundary controls offline. Expected counts are derived from the inputs."""
from collections import Counter
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent
MIN = -2**63


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(rows):
    return sha(json.dumps(rows).encode())[:8]


def table(name, text_field, expected):
    """Map line keys to columns. Require exactly the expected keys, each once. Keep the result digest as text."""
    out = {}
    for line in (HERE / name).read_text().splitlines():
        words = line.split()
        key = tuple(w for w in words if "=" not in w)
        assert key not in out, key
        out[key] = {}
        for word in words[len(key):]:
            column, value = word.split("=", 1)
            assert column not in out[key] and "|" not in value, (key, column)
            out[key][column] = [v if i == text_field else None if v == "-" else int(v)
                                for i, v in enumerate(value.split("/"))]
    found = Counter((key, column) for key, columns in out.items() for column in columns)
    assert found == Counter(expected), (name, Counter(expected) - found, found - Counter(expected))
    return out


# The layouts of the producer, whose digest is fixed below.
SEEK_CUTS = {
    "None": [], "Miss35Mid": [(2, 35, 0)], "Miss35Min": [(2, 35, MIN)], "Have30Mid": [(2, 30, 0)],
    "Have30Min": [(2, 30, MIN)], "Have30After": [(2, 30, 10)], "TwoMiss": [(2, 35, 0), (2, 285, 0)],
    "TwoInside": [(2, 35, 0), (2, 35, 5)], "Across": [(2, 35, 0), (9, 35, 0)], "Empty": [(4, 35, 0)],
    "MissHave": [(2, 30, 0), (2, 35, 0)],
}
HAVE = {20, 30, 40, 50, 280, 290, 300, 310}
SEEK_POSITIONS = {"base": HAVE, "p35": HAVE | {35}, "p285": HAVE | {285}, "both": HAVE | {35, 285}}
CLIP_CUTS = {
    "None": [], "Gap": [(2, 150, 0)], "StartMin": [(2, 200, MIN)], "StartRow": [(2, 200, 0)],
    "StartAfter": [(2, 200, 1)], "EndRow": [(2, 103, 0)], "EndAfter": [(2, 103, 1)], "Next": [(2, 104, MIN)],
}
SEEK_KEYS = [(("seek", cut, prefixes, form), positions) for cut in SEEK_CUTS for prefixes in ("2", "2.9", "2.4")
             for form in ("range", "point") for positions in SEEK_POSITIONS]
CLIP_KEYS = [(("clip", cut), form) for cut in CLIP_CUTS for form in ("open", "bound")]
FORMS = ("union", "join", "scalar", "scalar_same", "scalar_unnest", "array", "exists", "in_nested", "derived_depth",
         "mixed")
VERSION_KEYS = [(("version", form, route), str(n)) for form in FORMS
                for route in ("api4", "api5", "api6", "api7", "api9", "hint5")
                for n in range(3 if form == "mixed" else 1, 8) if route in ("api5", "hint5") or n in (4, 5, 6)]
STAMP_KEYS = [(("stamp", phase, layout, push), projection)
              for phase in ("seeded", "p", "pq", "latecut", "compacted")
              for layout in ("None", "Apart", "Together", "Through", "Late")
              for push in ("TRUE", "FALSE") for projection in ("count", "p", "q", "pq", "r")]

PROBE = "2881885a40dbff9987c48190b5fc8ccab0dc9b5793a390aa3ea275a410ceab19"
# Earlier harness revisions with the same SQL, fixtures and measurements for the series they ran.
EARLY = "a0d0a7e8fe8357858ff8e2b7d6dc37cce207ef9be8df7fa3ea0766c103293f8e"
CLEANUP = "f81c86a7b3fbb9c4942d5bea95404e1ae6636d0587938292ddd7bbc0db24fb35"
FK = "f4dcbabda0008607c7228c36539a2e152046a5724a4f43bbfc9267009aa139d1"
# The local run used a revision that also printed the number of the table pair in each case label.
FK_LOCAL_PRINTED = "5b9a32b6a70306a68224137373a6fead78a83262c0961fb47a1de4708c410d3f"
FK_LOCAL = "713d834fb02c4d33ef5cb4a1a3949db530155eb515632cd3c141b9e19617d5d5"
IMAGES = {
    "2026.r6.3": "sha256:18672908b28dda72e3361e69d66df5fbbd98e556713993a81cddf879818b19f1",
    "2026.r5.2": "sha256:09fbca681b5185bb223cae2b0d87276b47b7541f2a4901c4f28522f7ff27ce05",
}
OUTPUTS = {
    "seek": "7c089fc8f3ba5caad7230c695492ed6af8501cf18d4eb2f14dc1145dfd18a1c6",
    "version": "b7970e3607c078184f0c28adf967beafebd8449a90857d2f38f870ab00859718",
    "stamp": "fc927de94787e497da78f0280d131431a9b30951151b49c26c22225374914491",
    "fk": "74a255a82e3d75690fbd1595846d20c9eca13c42489bf29619ad4c8ad83bb41a",
    "fk-pilot": "1d4ed5ce43f15c465c8f6a6332709a3ac6f808195f5d6862cfab606e0135a6cf",
}


def receipts():
    assert sha((HERE / "probe.py").read_bytes()) == PROBE
    assert sha((HERE / "fk.py").read_bytes()) == FK
    for series, output in OUTPUTS.items():
        text = (HERE / f"{series}.txt").read_bytes()
        # Each fk run printed the same lines for two fresh sets of table pairs. One set is retained.
        assert sha(text * 2 if series == "fk" else text) == output, series
    expected = [(series, tag, "linux/amd64", FK if series == "fk" else PROBE)
                for series in ("seek", "version", "stamp", "fk") for tag in IMAGES]
    expected += [("seek", "2026.r6.3", "linux/arm64", CLEANUP), ("version", "2026.r6.3", "linux/arm64", EARLY),
                 ("version", "2026.r6.3", "linux/arm64", PROBE), ("stamp", "2026.r6.3", "linux/arm64", CLEANUP),
                 ("fk", "2026.r6.3", "linux/arm64", FK_LOCAL), ("fk-pilot", "2026.r6.3", "linux/arm64", CLEANUP)]
    runs = json.loads((HERE / "runs.json").read_text())["runs"]
    found = Counter((r["series"], r["image"], r["platform"], r["probe_sha256"]) for r in runs)
    assert found == Counter(expected), (found, expected)
    for run in runs:
        assert run["exit"] == 0 and run["removed"] is True and run["date"] == "2026-12-25"
        assert run["image_digest"] == IMAGES[run["image"]] and run["output_sha256"] == OUTPUTS[run["series"]]
        # Printed text was hashed as the producer wrote it. Regenerated text came from the saved raw records.
        live = run["platform"] == "linux/amd64" or (run["series"], run["probe_sha256"]) == ("version", PROBE)
        assert run["output"] == ("printed" if live else "relabeled" if run["series"] == "fk" else "regenerated")
        assert ("printed_sha256" in run) == (run["output"] == "relabeled")
        if run["output"] == "relabeled":
            lines = [line.split(" ", 2) for line in (HERE / "fk.txt").read_text().splitlines()]
            printed = "".join(f"{kind} {case}-{n} {rest}\n" for n in (1, 2) for kind, case, rest in lines)
            assert run["printed_sha256"] == FK_LOCAL_PRINTED == sha(printed.encode())
    print("runs with identical normalized output", dict(sorted(Counter(r["series"] for r in runs).items())))
    print("how the output was obtained", dict(sorted(Counter(r["output"] for r in runs).items())))


def seeks(data):
    data = {k: v for k, v in data.items() if k[0] == "seek"}
    prefix, points = Counter(), 0
    for (_, layout, prefix_text, form), columns in data.items():
        prefixes = [int(p) for p in prefix_text.split(".")]
        cuts = SEEK_CUTS[layout]
        for label, (count, scanned, executions, rows) in columns.items():
            wanted = SEEK_POSITIONS[label]
            expected = [[str(a), str(p)] for a in prefixes for p in sorted(wanted) if a in (1, 2, 9) and p % 10 == 0]
            assert rows == digest(expected) and scanned == len(expected), (layout, prefix_text, form, label)
            base = len(prefixes) * len(wanted)
            hit = [(a, p, m) for a, p, m in cuts if a in prefixes and p in wanted]
            if form == "point":
                assert count == base, (layout, prefix_text, label, count, base)
                points += 1
                continue
            # Compare the two rules only where the query leaves Marker unconstrained.
            divided = base + sum(m > MIN for _, _, m in hit)
            missing = base + len({(a, p) for a, p, _ in hit if p % 10})
            prefix["requests"] += 1
            prefix["range divided"] += count == divided
            prefix["missing key at a cut"] += count == missing
    assert prefix == {"requests": 132, "range divided": 132, "missing key at a cut": 84}, prefix
    assert points == 132
    print("prefix seek counts", dict(prefix), "point controls with no extra seeks", points)


def clipping(data):
    data = {k[1]: v for k, v in data.items() if k[0] == "clip"}
    result = digest([["2", str(p)] for p in (*range(100, 104), *range(200, 204))])
    for form, last in (("open", None), ("bound", 0)):
        for layout, cuts in CLIP_CUTS.items():
            # Specified bounds of the two intervals. An open trailing column runs from minimum to maximum.
            low, high = (MIN, 2**63) if last is None else (last, last)
            bounds = [((2, 100, low), (2, 103, high)), ((2, 200, low), (2, 203, high))]
            read = 0
            edges = [(-1,), *cuts, (3,)]
            for left, right in zip(edges, edges[1:]):  # one split
                inside = [(max(a, left), b) for a, b in bounds if b >= left and a < right]
                if inside:
                    first, end = min(a for a, _ in inside), max(b for _, b in inside)
                    read += sum(first <= (2, i, 0) <= end and left <= (2, i, 0) < right for i in range(401))
            seek, scanned, executions, rows = data[layout][form]
            assert (seek, scanned, executions, rows) == (None, read, len(cuts) + 1, result), (layout, form, read)
    print("clipping cases", len(data) * 2)


def versions():
    data = table("version.txt", 2, VERSION_KEYS)
    changed, requests = 0, 0
    results = {}
    for (_, form, route), columns in data.items():
        for n, (reported, scans, rows) in columns.items():
            tables = 0 if form == "scalar_unnest" else 1 if form == "derived_depth" else int(n)
            expected = 4 if route == "api5" and tables >= 5 else int(route[-1])
            assert reported == expected, (form, route, n)
            assert results.setdefault((form, n), rows) == rows
            changed += route == "api5" and reported == 4
            requests += route == "api5"
    assert (changed, requests) == (24, 68)
    print("API v5 requests that ran as v4", changed, "of", requests)


def stamps():
    data = table("stamp.txt", 4, STAMP_KEYS)
    p, q = set(range(64)), set(range(2048, 2112))
    cut = {"None": [], "Apart": [1024], "Together": [3000], "Through": [2080], "Late": []}
    for (_, phase, layout, push), columns in data.items():
        parts = [0, *cut[layout], 4096]
        ranges = [set(range(a, b)) for a, b in zip(parts, parts[1:])]
        done = {"P": p if phase != "seeded" else set(),
                "Q": q if phase in ("pq", "latecut") else set()}
        for name, (scanned, deleted, node_deleted, executions, rows) in columns.items():
            # COUNT(*) returns zero and each SUM returns NULL on the empty input.
            sums = {"count": 0, "p": 1, "q": 1, "pq": 2, "r": 1}[name]
            assert rows == digest([["0"] + [None] * sums]), (phase, layout, name, rows)
            assert deleted == node_deleted
            late = layout == "Late" and phase in ("latecut", "compacted")
            assert executions == len(ranges) + late
            if push == "FALSE":
                assert (scanned, deleted) == (4096, 0)
            elif phase == "compacted":
                assert (scanned, deleted) == (3000 if layout == "Together" else 4096, 0)
            else:
                # Early splits precede both seed compaction and updates. The late split follows both.
                read = {c.upper() for c in name} & {"P", "Q"} if name in ("p", "q", "pq") else set()
                expected = sum(len((done["P"] | done["Q"]) & r) for r in ranges
                               if any(done[c] & r for c in read))
                assert (scanned, deleted) == (0, expected), (phase, layout, name, deleted, expected)
    print("timestamp cases", sum(map(len, data.values())))


# FOREIGN KEY (CA, CB, CC, CD) REFERENCES P (B, C, D, A), or the same pairs in another order.
GOOD, SHIFTED, INVERSE = (2, 3, 4, 1), (4, 1, 2, 3), (3, 4, 1, 2)
HELD = {"none": None, "good": GOOD, "shifted": SHIFTED}


def matched(parents, child):
    return any((b, c, d, a) == child[:4] for a, b, c, d, _ in parents)


def write(state, action, api, new, old, constrained, original):
    """Apply one write to (parents, children) and return the outcome that the measurements show.

    The paired and ID layouts follow ordinary enforcement. The original layout fails with INTERNAL
    whenever a write inserts a child, or inserts or deletes a parent key, while the constraint exists.
    """
    parents, children = set(state[0]), set(state[1])
    if action == "insert_child":
        children.add(new)
    elif action == "delete_child":
        children.discard(old)
    elif action == "replace_child":
        children.discard(old)
        children.add(new)
    elif action == "insert_parent":
        parents.add((1, 2, 3, 4, 100))
    elif action == "delete_parent":
        parents.clear()
    else:
        parents = {(*row[:4], 200 if api == "dml" else 100) for row in parents}
    if constrained and original and action not in ("touch_parent", "delete_child"):
        return state, "INTERNAL"
    if constrained and not original and not all(matched(parents, child) for child in children):
        return state, "FAILED_PRECONDITION"
    return (parents, children), "OK"


def stored(state):
    def text(rows):
        return "+".join(",".join(map(str, r[:-1])) + f":{r[-1]}" for r in sorted(rows, key=lambda r: r[-1]))
    return "rows=" + text(state[0]) + ";" + text(state[1])


def foreign_keys():
    lines = (HERE / "fk.txt").read_text().splitlines()
    cases = {}
    for line in lines:
        kind, case, *rest = line.split(" ")
        cases.setdefault(case, {"join": [], "steps": [], "after": []})[kind].append(rest)
    assert list(cases) == [f"{layout}-{held}" for layout in ("orig", "pair", "idpk") for held in HELD]
    outcomes = Counter()
    for case, data in cases.items():
        layout, held = case.split("-")
        original = layout == "orig"
        state = ({(1, 2, 3, 4, 100)}, {(*HELD[held], 101)} if HELD[held] else set())
        accepted = held in ("none", "shifted" if original else "good")
        assert [j[0] for j in data["join"]] == ["before", "added", "dropped"]

        def join(record, change, constrained):
            pairs = [f"{c[-1]}:{p[-1]}" for c in state[1] for p in state[0] if matched([p], c)]
            # The constrained count included the unmatched child. Scan lists name base tables only, so index
            # scans are unknown, and the state after DROP reflects the writes made in between.
            count = len(state[1]) if constrained else len(pairs)
            scan = {"orig": "child", "pair": "", "idpk": "child"}[layout] if constrained else "parent,child"
            assert record[1:] == [f"ddl={change}", stored(state), f"count={count}", "payload=" + "+".join(pairs),
                                  f"count_scans={scan}", "payload_scans=parent,child"], (case, record)

        def replay(phase, constrained):
            nonlocal state
            for number, (index, action, api, new, old, outcome, rows) in enumerate(data[phase], 1):
                assert int(index) == number
                new, old = (tuple(map(int, x.split("=")[1].split(","))) if x[-1] != "=" else None for x in (new, old))
                before = state
                state, expected = write(state, action, api, new, old, constrained, original)
                # One mutation deleted an absent child and still failed. DML on absent rows changed nothing.
                if constrained and original and action == "delete_child" and api == "mutation":
                    assert old not in before[1]
                    expected = "INTERNAL"
                assert (outcome, rows) == (expected, stored(state)), (case, phase, number, outcome, rows, expected)
                outcomes[layout, phase, outcome] += 1

        join(data["join"][0], "-", False)
        join(data["join"][1], "OK" if accepted else "FAILED_PRECONDITION", accepted)
        assert len(data["steps"]) == (0 if not accepted else 18 if held == "none" else 13)
        replay("steps", True)
        join(data["join"][2], "OK" if accepted else "-", False)
        assert len(data["after"]) == 4
        replay("after", False)
    assert sum(outcomes.values()) == 129
    assert outcomes["orig", "steps", "INTERNAL"] == 25
    print("writes per set of nine table pairs", {" ".join(k): v for k, v in sorted(outcomes.items())})


def pilot():
    """The first, longer series. It adds a parent insert into an empty table and a child key update."""
    data, trials = {}, 0
    for line in (HERE / "fk-pilot.txt").read_text().splitlines():
        words = line.split()
        key = tuple(words[1:5])
        assert key not in data
        data[key] = {k: v.split("/") for k, v in (w.split("=") for w in words[5:])}
        assert set(data[key]) == {"dml", "mutation"} and data[key]["dml"] == data[key]["mutation"]
        trials += 2
    assert trials == 74
    for layout, bad in (("orig", "INTERNAL"), ("pair", "FAILED_PRECONDITION"), ("idpk", "FAILED_PRECONDITION")):
        original = layout == "orig"
        for name in ("good", "shifted", "inverse", "absent"):
            empty = data[layout, "insert", "empty", name]["dml"]
            assert empty[:3] == ["-", "INTERNAL" if original else "OK", "OK" if name == "good" and not original else bad]
            assert data[layout, "insert", "seeded", name]["dml"][2] == empty[2]
        assert data[layout, "delete_unreferenced", "seeded", "none"]["dml"][2] == ("INTERNAL" if original else "OK")
    assert data["idpk", "update_child", "seeded", "shifted"]["dml"][2] == "FAILED_PRECONDITION"
    print("pilot trials", trials)


def main():
    if not __debug__:
        raise SystemExit("Run without Python optimization to enable the offline checks")
    receipts()
    reads = table("seek.txt", 3, SEEK_KEYS + CLIP_KEYS)
    seeks(reads)
    clipping(reads)
    versions()
    stamps()
    foreign_keys()
    pilot()


if __name__ == "__main__":
    main()
