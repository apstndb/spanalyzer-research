"""Rebuild the pinned experiment in a new scratch directory. No database calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "reverification-20261215"
SOURCE = "846e64e02691318d258ebcedc9bed820be58e478"


def prepare(program, work):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=program, text=True).strip()
    if head != SOURCE or subprocess.check_output(["git", "status", "--porcelain"], cwd=program):
        raise SystemExit(f"Use a clean spanalyzer checkout at {SOURCE}")
    readers = PRIOR / "readers"
    work.mkdir(mode=0o700)
    subprocess.run([sys.executable, "-B", readers / "fixture.py", work], check=True)
    config = work / "config.yaml"
    if config.read_bytes() != (readers / "config.yaml").read_bytes():
        raise SystemExit("Unexpected reader configuration")
    shutil.copyfile(PRIOR / "differential/runtimes.json", work / "runtimes.json")
    shutil.copyfile(HERE / "measure.go.txt", work / "measure.go")
    for tool in ("spanner-query-gen", "spanner-analyzer"):
        subprocess.run(["go", "build", "-mod=readonly", "-o", work / tool, "./cmd/" + tool],
                       cwd=program, env=dict(os.environ, GOWORK=str(program / "go.work")), check=True)
    for op in ("vet", "generate", "check"):
        subprocess.run([work / "spanner-query-gen", op, "--config", config], cwd=work, check=True)
    generated = work / "readers.go"
    digest = hashlib.sha256(generated.read_bytes()).hexdigest()
    if digest != json.loads((readers / "summary.json").read_bytes())["generated_sha256"]:
        raise SystemExit("Generated source changed")
    inferred = {}
    for q in json.loads(config.read_bytes())["queries"]:
        data = subprocess.check_output([work / "spanner-analyzer", "--output", "json",
                                        "--ddl", q["catalog"] + ".sql", "--sql", q["sql"]], cwd=work)
        inferred[q["name"]] = json.loads(data)
    (work / "inferred.json").write_text(json.dumps(inferred, indent=2) + "\n", encoding="utf-8")
    report = json.loads((HERE / "observations.json").read_bytes())
    for group, schema in report["schemas"].items():
        if hashlib.sha256((work / (group + ".sql")).read_bytes()).hexdigest() != schema["source"]:
            raise SystemExit(f"Unexpected DDL for {group}")

    # These are the only nested protobuf keys in this fixed set of result types.
    def json_names(obj):
        names = {"array_element_type": "arrayElementType", "struct_type": "structType"}
        return {names.get(k, k): v for k, v in obj.items()}

    for name, row_type in json.loads(json.dumps(inferred), object_hook=json_names).items():
        q = report["queries"][name]
        if row_type != q.get("inferred", q["both_phases"]["rowType"]):
            raise SystemExit(f"Local inference changed for {name}")
    subprocess.run(["go", "build", "-mod=readonly", "-modfile=" + str(readers / "replay.mod"),
                    "-o", work / "measure", work / "measure.go", generated],
                   cwd=program / "cmd/spanner-query-gen", env=dict(os.environ, GOWORK="off"), check=True)
    print(f"Prepared 11 readers in {work}. Generated SHA-256 {digest}")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("program", type=Path)
    args.add_argument("scratch", type=Path)
    opt = args.parse_args()
    prepare(opt.program.resolve(), opt.scratch.resolve())

