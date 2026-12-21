"""Check retained evidence locally. No database creation or replay of writes."""
import csv
import hashlib
import itertools
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "reverification-20261215"
MODES = ("default", "OFF", "ON", "AUTO")
REFERENCES = {
    "lts": "lts", "r61": "r61", "r62": "r61",
    "e61amd": "e61amd", "e62amd": "e61amd", "e62arm": "e61amd",
}
BUILDS = {"1.5.61": "e61amd", "1.5.62": "e62amd", "arm-1.5.62": "e62arm"}


def read_json(path):
    return json.loads(path.read_bytes())


def baseline(path):
    with (PREVIOUS / path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def verify_reads():
    focus = PREVIOUS / "focus"
    queries = focus / "queries.json"
    assert hashlib.sha256(queries.read_bytes()).hexdigest() in (HERE / "reads.go.txt").read_text()
    old = baseline("focus/cases.tsv")
    assert len(old) == 29 and {r["case"] for r in old} == set(read_json(queries))
    runtimes = read_json(focus / "runtimes.json")
    records = [json.loads(line) for line in (HERE / "reads.jsonl").read_bytes().splitlines()]
    assert len(records) == len(REFERENCES)
    by_target = {r["target"]: r for r in records}
    assert by_target.keys() == REFERENCES.keys()
    for target, control in REFERENCES.items():
        record = by_target[target]
        image = record["image"]
        assert image["Source"] == "container_inspect" and image["ObservedByThisProcess"] is True
        assert image["RequestedImage"].endswith("@" + image["ImageID"])
        assert image["Platform"] == ("linux/amd64" if target.endswith("amd") else "linux/arm64")
        if target in runtimes:
            assert image["ImageID"] == runtimes[target]["ImageID"]
        if target == "r62":
            assert image["ImageID"] == "sha256:3e0a92fe76faa8171a1fd0c73c4306bda40281ae1fb2ec672115014c7273edcb"
        results = record["results"]
        assert len(results) == 45
        for row in old:
            name = row["case"]
            assert results[name] == {
                "Code": row[control + "_code"],
                "Rows": int(row[control + "_rows"] or 0),
                "Value": "a" if name.startswith("agg/") and row[control + "_code"] == "OK" else "",
            }, (target, name)
        for mode, delimiter, key in itertools.product(MODES, ":|", ":|"):
            name = f"pair/{mode}/{delimiter}{key}"
            if target in BUILDS.values() and mode != "default":
                code = "InvalidArgument"
            else:
                code = "Internal" if delimiter == key else "OK"
            assert results[name] == {
                "Code": code, "Rows": int(code == "OK"),
                "Value": f"1{delimiter}2" if code == "OK" else "",
            }, (target, name)
    return by_target


def jsonl_bytes(header, results):
    # Recreate encoding/json.Encoder's compact output in the recorded field order,
    # including its default HTML escaping and a newline after every object.
    lines = [json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in [header, *results]]
    text = "\n".join(lines) + "\n"
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").encode()


def verify_archive(reads):
    capture = read_json(HERE / "emulator.json")
    runner = (HERE / "runner.go.txt").read_bytes()
    assert hashlib.sha256(runner).hexdigest() == capture["runner_sha256"]
    source = HERE.parent / "emulator-1.5.60-20261208" / "upstream-issue-observations.json"
    prior = read_json(PREVIOUS / "emulator/summary.json")
    assert hashlib.sha256(source.read_bytes()).hexdigest() == capture["steps_sha256"] == prior["source_sha256"]
    issues = read_json(source)["issues"]
    labels = [(str(i), r["label"]) for i in range(419, 429) for r in issues[str(i)]["steps"]]
    earlier = baseline("emulator/comparison.tsv")
    shared = capture["issues_61_62"]
    exceptions = {(r["issue"], r["step"]): r for r in capture["exceptions_60"]}
    assert len(labels) == len(earlier) == len(shared) == 46
    assert len(capture["exceptions_60"]) == 2 and set(exceptions) == {("424", "score-catalog"), ("424", "export")}
    original = [exceptions.get(label, row) for label, row in zip(labels, shared)]
    for label, base, old, latest in zip(labels, earlier, original, shared):
        assert label == (base["issue"], base["step"])
        for prefix, sample in (("v160", old), ("v161", latest)):
            assert label == (sample["issue"], sample["step"])
            assert sample["code"] == base[prefix + "_code"], label
            values = [sample[k] for k in ("rows", "affected", "ddl") if k in sample]
            raw = base[prefix + "_data"]
            assert values == ([json.loads(raw)] if raw else []), label

    # Every hash was taken from a distinct original stream before deduplication.
    runs = capture["runs"]
    assert set(runs) == {"1.5.60", *BUILDS}
    for name, run in runs.items():
        header = run["header"]
        assert header["version"] == name
        image = header["image"]
        reference = prior["v1.5.60"] if name == "1.5.60" else reads[BUILDS[name]]["image"]
        assert image["ObservedByThisProcess"] is True and image["Source"] == "container_inspect"
        assert image["ObservedAt"].startswith("2026-12-17T") and image["ObservedAt"].endswith("Z")
        for key in ("ImageID", "Platform", "RequestedImage"):
            assert image[key] == reference[key], (name, key)
        assert image["ImageID"].removeprefix("sha256:").encode() in runner
        stream = jsonl_bytes(header, original if name == "1.5.60" else shared)
        assert hashlib.sha256(stream).hexdigest() == run["jsonl_sha256"], name


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enable evidence checks.")
    verify_archive(verify_reads())
    print("Verified 6 x 45 local reads and four original Emulator streams of 46 steps each.")

