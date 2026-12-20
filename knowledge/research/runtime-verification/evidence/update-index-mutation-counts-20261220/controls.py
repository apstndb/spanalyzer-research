
"""Replay the Omni-only index controls from the compact measurements."""

from collections import Counter, defaultdict
import json
from pathlib import Path


def read(name):
    return json.loads(Path(__file__).with_name(name + ".json").read_bytes())


def check_unique():
    pairs = defaultdict(dict)
    rows = read("unique")["records"]
    assert len(rows) == 751
    for layout, channel, p, row_id, initial, patches, lts, r62 in rows:
        old = dict(zip("KJVWX", initial, strict=True))
        changed = {k: v for patch in patches for k, v in patch.items()}
        end = old | changed
        assert channel in ("dml", "mutation")
        assert len(patches) == 1 or channel == "mutation"
        stored = set() if layout == "unique_nostore" else set("VWX")

        def present(row):
            return layout != "none" and (layout != "unique_nf" or
                                         (row["K"] is not None and row["J"] is not None))

        cost = sum(2 + len(patch) for patch in patches)
        if not (present(old) and present(end)) or any(old[k] != end[k] for k in "KJ"):
            cost += int(present(old)) + int(present(end)) * (1 + len(stored))
        elif not changed.keys().isdisjoint("KJ"):
            n = sum(old[k] != end[k] for k in stored)
            if n:
                cost += 2 + len(stored) if layout == "plain" else 1 + n
        elif stored.intersection(changed):
            cost += 1 + len(stored.intersection(changed))
        assert lts == r62 == cost, (layout, p, row_id)
        if len(patches) == 1:
            # J is distinct per row. Pair writes by their effects, not row IDs.
            key = (layout, old["K"], *initial[2:], tuple(sorted(
                (k, "same" if k == "J" and v == old[k] else v) for k, v in changed.items())))
            assert channel not in pairs[key], key
            pairs[key][channel] = cost
    assert len(pairs) == 368
    assert all(pair["mutation"] == pair["dml"] for pair in pairs.values())


def check_replacement():
    data = read("replacement")
    assert data["rejected"] == {"dml_insert_or_replace": "Unimplemented", "attempts": 96}
    assert len(data["records"]) == 96
    different = 0
    for layout, k, w, _, patch, _, replace, upsert, dml in data["records"]:
        seed = dict(K=k, V="x", W=w)
        stored = ["V", "W"] if "vw" in layout else []

        def entry(row):
            if layout == "none" or (layout == "ik_vw_nf" and row["K"] is None):
                return None
            return [row["K"]] + [row[c] for c in stored]

        base = 2 + len(patch)
        previous = entry(seed)
        for verb, count in (("replace", replace), ("upsert", upsert)):
            blank = dict.fromkeys(seed)
            after = entry((blank if verb == "replace" else seed) | patch)
            extra = 0
            if verb == "replace" or previous != after:
                extra = int(previous is not None) + int(after is not None) * (1 + len(stored))
            assert count == base + extra
        assert dml == upsert
        different += replace != upsert
    assert different == 44


def check_packing(evaluate):
    rows = read("packing")["records"]
    assert len(rows) == 78
    pairs = defaultdict(dict)
    for layout, k, seq, base, mode, writes, total in rows:
        keys = [(1, 0), (1, 1), (2, 0)]
        state = {key: dict(K=k, V="x", W="w") for key in keys}
        indexes = [] if layout == "unindexed" else [(["K"], ["V", "W"], layout == "nullfiltered")]
        steps = []
        for columns, values in writes:
            assert columns[:2] == ["P", "Id"]
            for p, row_id, *items in values:
                patch = dict(zip(columns[2:], items, strict=True))
                steps.append(((int(p), int(row_id) - base), patch))
        assert evaluate(indexes, state, steps, 0) == total
        if mode != "two_wire_updates":
            pairs[layout, k, seq][mode] = (steps, state, total)
    assert len(pairs) == 36
    assert all(len(pair) == 2 and pair["packed"] == pair["separate"] for pair in pairs.values())


def check_values():
    rows = read("values")["records"]
    assert len(rows) == 155
    for name, _, _, columns, k1, k2, _, _, old, table, index, total in rows:
        assert json.loads(k1) == json.loads(k2)
        # These fields retain the readback tokens. Scalar signed zero
        # compares equal here, but opposite signs inside arrays differ.
        opposite = {old, table} == {"-0", "0"}
        unchanged = (old == table and old != '"NaN"') or opposite
        extra = 0 if unchanged else 4
        if "K" not in columns:
            extra = 2
        assert total == 2 + len(columns) + extra, name
        assert index == (old if opposite and "K" in columns else table), name


def check_reciprocals():
    capture = read("reciprocals")
    assert capture["followup_write"] == {"channel": "mutation", "operation": "update", "columns": ["P", "Id", "V"]}
    data = capture["observations"]
    lts, current = data["2026.r4-lts.3"], data["2026.r6.2"]
    assert (len(lts), len(current)) == (73, 132)
    assert [r[:2] + r[3:] for r in lts[:72]] == [r[:2] + r[3:] for r in current[:72]]
    results = {"+0": "+Inf", "-0": "-Inf", "1": "1", "2": "0.5", "NaN": "NaN", "+Inf": "+0"}
    for rows, dml_cases, expected_rewrites in [(lts, 0, 1), (current, 12, 24)]:
        mismatch = Counter()
        divergent = {}
        rewrites = set()
        assert len(set(row[0] for row in rows)) == len(rows)
        for label, count, timestamp, base, recip, index, other in rows:
            channel, table, change, key, rep, *suffix = label.split("/")
            assert table in ("T32", "T64") and rep in ("r1", "r2", "r3")
            assert timestamp.endswith("Z")
            assert recip == results[base] and other == results[index]
            if suffix:
                # The first component is the original channel. Both
                # producers buffered the follow-up through the Mutation API.
                assert channel in ("mutation", "dml")
                original, _ = label.rsplit("/", 1)
                assert suffix == ["divergent_v_only"] and count == 5
                assert base == index == divergent[original]
                rewrites.add(original)
                continue
            flip = change in ("pos0_to_neg0", "neg0_to_pos0")
            if flip:
                assert base == ("-0" if change == "pos0_to_neg0" else "+0")
            if key == "k_omitted":
                assert base == index and count == 5
            else:
                assert count == (8 if change in ("nan_to_nan", "one_to_two") else 4)
                assert (base != index) == (recip != other) == flip
                if flip:
                    assert {base, index} == {"-0", "+0"}
                    divergent[label] = base
                    mismatch[channel] += 1
        assert mismatch["mutation"] == 12 and mismatch["dml"] == dml_cases
        assert len(rewrites) == expected_rewrites


def check_compaction():
    data = read("compaction")
    action = data["compact"]
    assert action["done"] and action["no_error"] and action["name_polled"]
    assert action["metadata_type_suffix"] == "CompactDatabaseMetadata"
    rows = data["records"]
    assert len(rows) == len({r[0] for r in rows}) == 96
    pairs = defaultdict(dict)
    divergences = Counter()
    for _, table, channel, named, write_w, old, new, n, before, after in rows:
        assert before[0] < action["started_utc"] < action["ended_utc"] < after[0]
        assert before[1:] == after[1:]
        base, recip, index, other = before[1:]
        assert base == new == {"+0": "-0", "-0": "+0", "NaN": "NaN", "1": "2"}[old]
        zero = old in ("+0", "-0")
        if zero:
            assert recip == new[0] + "Inf"
        cost = 3 + int(named) + int(write_w)
        if table == "TNone":
            assert index is None and other is None
        else:
            if not named:
                cost += 2 + int(write_w)
            elif not zero or write_w:
                cost += 4 if table == "TPlain" else 1 + int(not zero) + int(write_w)
            if base != index:
                assert zero and named and index == old and other == old[0] + "Inf"
                divergences[table, write_w] += 1
            else:
                assert recip == other
        assert n == cost
        pairs[table, named, write_w, old][channel] = n
    assert len(pairs) == 48
    assert all(p["dml"] == p["mutation"] for p in pairs.values())
    assert divergences == {("TPlain", False): 4, ("TUnique", False): 4, ("TUnique", True): 4}


def check(evaluate):
    check_unique()
    check_replacement()
    check_packing(evaluate)
    check_values()
    check_reciprocals()
    check_compaction()
