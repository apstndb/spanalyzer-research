"""Turn a private capture into compact lines without names of the project, instance, database or session.

Usage: normalize.py STATE OUT
Writes OUT/fk.txt and OUT/fk-pilot.txt in the format of the Spanner Omni files, OUT/plans.txt with every scan target and
the effective optimizer version, OUT/errors.txt with the RPC that returned each error, and OUT/capture.json. The two
repeats of the main series must agree, and one of them is kept. output_sha256 covers both, as fk.py prints them.
Keep managed.py and the state directory next to this file, two levels below the repository root.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")

import managed as m  # noqa: E402


def load(state, series):
    entries = [json.loads(line) for line in (state / f"{series}.jsonl").read_text().splitlines()]
    result = (state / f"{series}.json").read_bytes()
    [header] = [e for e in entries if e["event"] == "header"]
    [complete] = [e for e in entries if e["event"] == "complete"]
    assert complete["result_sha256"] == hashlib.sha256(result).hexdigest() and entries[-1] is complete
    report = json.loads(result)
    assert header["series"] == report["series"] == series, "series mismatch"
    assert header["source_sha256"] == report["source_sha256"] == m.source(), "producer mismatch"
    assert re.fullmatch(r"[0-9a-f]{64}", header["database_sha256"]) and header["created"], "missing identity"
    intents, done = {}, {}
    for e in entries:
        if e["event"] == "intent":
            payload = json.dumps([e["kind"], e["payload"]], sort_keys=True).encode()
            assert e["digest"] == hashlib.sha256(payload).hexdigest(), "operation payload mismatch"
            intents.setdefault(e["i"], []).append(e)
        elif e["event"] == "done":
            assert e["i"] not in done
            done[e["i"]] = e
    assert sorted(done) == sorted(intents) == list(range(complete["operations"]))
    assert all(len({i["digest"] for i in same}) == 1 for same in intents.values())
    operations = [{**intents[i][-1], "sent": intents[i][0]["at"], **{k: done[i].get(k) for k in ("value", "error", "calls", "at")}}
                  for i in range(complete["operations"])]
    stops = [e for e in entries if e["event"] == "stopped"]
    again = sum(len(same) - 1 for same in intents.values())
    return header, report["observations"], operations, {"stopped": len(stops), "sent_again": again}


def failed_call(entry):
    """The RPC that returned the recorded error. A schema change reports its error in the finished operation."""
    calls = [c for c in entry["calls"] if c["method"] != "Rollback"]
    if entry["kind"] == "ddl":
        return "operation" if calls[-1]["method"] == "result" else calls[-1]["method"]
    assert calls[-1]["code"] == entry["error"]["code"], calls[-1]
    # Number the statements only. The first write of a run also records CreateSession.
    statements = [c for c in calls if c["method"] == "ExecuteSql"]
    return "Commit" if calls[-1]["method"] == "Commit" else f"ExecuteSql{len(statements)}"


def target(node, tables):
    """Name a stored object that a Scan node reads, without table numbers or generated suffixes. A BatchScan reads
    rows that the plan produced earlier through a variable such as $v4, so it is kept apart as "batch"."""
    name, kind = node["metadata"]["scan_target"], node["metadata"]["scan_type"]
    if kind == "BatchScan":
        assert name.startswith("$"), "unexpected batch target"
        return "batch"
    if kind == "TableScan":
        return tables[name]
    assert kind == "IndexScan", kind
    for table, role in tables.items():
        if got := re.fullmatch(rf"IDX_{table}_((?:[A-D]|C[A-D])(?:_(?:[A-D]|C[A-D]))*)(_U)?_[0-9A-Fa-f]+", name):
            return f"{role}-index({got[1].replace('_', ',')}{',unique' if got[2] else ''})"
    raise AssertionError("unrecognized scan target")


def details(observations, operations):
    """Walk the journal in the order of the frozen sequence and require that every operation is accounted for."""
    plans, errors, ops = [], [], iter(operations)

    def take(kind):
        entry = next(ops)
        assert entry["kind"] == kind, (entry["i"], entry["kind"], kind)
        return entry

    def note(entry, where):
        if entry["error"]:
            errors.append(f"{where} {entry['error']['code']} {failed_call(entry)}")

    def schema(where):
        entry = take("ddl")
        if entry["value"]:
            errors.append(f"{where} {entry['value']['code']} {failed_call(entry)}")

    def base():
        return take("query"), take("query")

    for number, o in enumerate(observations):
        case, tables = o["case"], {f"P{number}": "parent", f"C{number}": "child"}

        def joins(phase):
            base()
            for name in ("count", "payload"):
                value = take("query")["value"]
                scans = [target(n, tables) for n in m.probe.nodes(value) if n["displayName"] == "Scan"]
                version = value["stats"]["queryStats"]["optimizer_version"]
                plans.append(f"{case} {phase} {name} v{version} {'+'.join(scans) or '-'}")

        def writes(phase):
            for i, step in enumerate(o[phase], 1):
                entry = take("dml" if step["api"] == "dml" else "commit")
                code = entry["error"]["code"] if entry["error"] else None
                assert code == step["outcome"].get("code")
                note(entry, f"{case} {phase} {i} {step['action']} {step['api']}")
                base()

        schema(case + " create")
        for _ in range(2 if o["held"] != "none" else 1):
            assert not take("commit")["error"]
        joins("before")
        schema(case + " add")
        joins("added")
        writes("steps")
        if "drop" in o:
            schema(case + " drop")
        joins("dropped")
        writes("after")
    assert next(ops, None) is None
    return plans, errors


def pilot_errors(observations, operations):
    """Name the write that failed. With when=empty the constrained parent insert comes before the child write."""
    errors, ops = [], iter(operations[1:])
    for o in observations:
        writes = 0
        label = f"{o['layout']} {o['action']} {o['when']} {o['tuple']} {o['api']}"
        for entry in ops:
            if entry["kind"] in ("dml", "commit"):
                field = "parent_insert" if o["when"] == "empty" and writes == 0 else "outcome"
                code = entry["error"]["code"] if entry["error"] else None
                assert code is None or o[field]["code"] == code
                if code:
                    errors.append(f"pilot {label} {field} {code} {failed_call(entry)}")
                writes += 1
            elif entry["kind"] == "ddl" and entry["value"]:
                errors.append(f"pilot {label} add {entry['value']['code']} {failed_call(entry)}")
            # The last request of a case is the payload join, or the child read of a case whose ADD was rejected.
            if entry["kind"] == "query" and ("SELECT c.Id, p.Id" in entry["payload"][0] or
                                             o["add"] is not None and "SELECT CA" in entry["payload"][0]):
                break
    assert next(ops, None) is None
    return errors


def one_set(lines):
    """Both repeats must agree. Keep one of them without the repeat number."""
    half = [re.sub(r"^((?:orig|pair|idpk)-\w+)-[12]\b", r"\1", line) for line in lines]
    middle = len(half) // 2
    assert half[:middle] == half[middle:] and len(half) % 2 == 0, "the two repeats differ"
    return half[:middle]


def main():
    """Fail before writing anything unless both series are complete."""
    state, out = map(Path, sys.argv[1:])
    capture, texts, errors = {"service": "managed Spanner", "dialect": "GoogleSQL", "series": {}}, {}, []
    # A path can be reused after deletion. Compare both identifiers before discarding them.
    database = None
    for series, compact, name in (("main", m.fk.compact, "fk.txt"), ("pilot", m.probe.compact, "fk-pilot.txt")):
        header, observations, operations, recovery = load(state, series)
        identity = (header["database_sha256"], header["created"])
        if database is None:
            database = identity
        assert identity == database, "series came from different databases"
        assert len(observations) == m.SERIES[series]
        printed = compact(observations)
        texts[name] = printed
        if series == "main":
            texts[name] = "\n".join(one_set(printed.splitlines())) + "\n"
            plans, main_errors = details(observations, operations[1:])
            texts["plans.txt"] = "\n".join(one_set(plans)) + "\n"
            errors += one_set(main_errors)
        else:
            errors += pilot_errors(observations, operations)
        capture["series"][series] = {
            "started": operations[0]["sent"], "finished": operations[-1]["at"], "cases": len(observations),
            "operations": dict(sorted(Counter(o["kind"] for o in operations).items())), **recovery,
            "source_sha256": header["source_sha256"], "output_sha256": hashlib.sha256(printed.encode()).hexdigest()}
    texts["errors.txt"] = "\n".join(errors) + "\n"
    capture["files"] = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in sorted(texts.items())}
    for name, text in [*texts.items(), ("capture.json", json.dumps(capture))]:
        assert not re.search(r"projects/|instances/|databases/|sessions/|@|\bq20[_-]|IDX_", text), name
    out.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (out / name).write_text(text)
    (out / "capture.json").write_text(json.dumps(capture, indent=1) + "\n")
    print(json.dumps(capture, indent=1))


if __name__ == "__main__":
    main()
