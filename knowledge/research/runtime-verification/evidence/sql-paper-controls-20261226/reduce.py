"""Reduce private runs of paper.py and signs.py to one line per observation.

Usage: reduce.py OUT 2026.r6.3=RUN.json,... 2026.r5.2=RUN.json,...
OUT/results.jsonl holds the first build. OUT/differences.jsonl holds the lines of the second build that are not identical.
"""
import hashlib
import json
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Run without Python optimization to enable the checks")


def load(files):
    lines, runs = {}, []
    for file in files:
        run = json.loads(Path(file).read_text())
        assert run["removed"] is True and not run["failures"], file
        runs.append({"source_sha256": run["source_sha256"], "runtime": run["runtime"]})
        for row in run["observations"]:
            row = {k: v for k, v in row.items() if v is not None and (k != "conditions" or row["series"] == "pairs")}
            assert lines.setdefault((row["series"], row["case"]), row) is row, "repeated case"
    assert len({r["runtime"]["image_id"] for r in runs}) == 1
    return lines, {"runtime": runs[0]["runtime"], "sources": sorted({r["source_sha256"] for r in runs}), "observations": len(lines)}


def main():
    out, first, second = sys.argv[1:]
    out = Path(out)
    (name, a), (other, b) = ((n, f.split(",")) for n, f in (x.split("=", 1) for x in (first, second)))
    assert (name, other) == ("2026.r6.3", "2026.r5.2"), "unexpected build order"
    left, capture = load(a)
    right, capture2 = load(b)
    assert left.keys() == right.keys()
    assert capture["runtime"]["image"].endswith(":" + name) and capture2["runtime"]["image"].endswith(":" + other)
    targets = {name: capture, other: capture2}

    def encode(rows):
        return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)

    outputs = {"results.jsonl": encode(left.values()),
               "differences.jsonl": encode(right[k] for k in left if left[k] != right[k])}
    capture = {"targets": targets}
    capture["files"] = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in outputs.items()}
    outputs["capture.json"] = json.dumps(capture, indent=1) + "\n"
    # Check all outputs before writing any of them. Server errors can include resource names.
    for name, text in outputs.items():
        if re.search(r"projects/|instances/|databases/|sessions/|/Users/|/home/|[\w.+-]+@[\w-]+\.\w", text):
            raise ValueError(f"Possible private path or email in {name}")
    for name, text in outputs.items():
        (out / name).write_bytes(text.encode())


if __name__ == "__main__":
    main()
