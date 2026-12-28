"""Run selected offline assertion scripts on a disposable copy of the archive."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("knowledge/research/runtime-verification/evidence")

# An evidence folder may also contain producers that contact a database.
# Only run the offline checks enumerated here.
LOCAL = [
    "catalog-projections-20261219/verify.py",
    "catalog-projections-20261219/verify_managed.py",
    "docs-diff-20261010/verify.py",
    "emulator-1.5.60-20261208/verify.py",
    "engine-controls-20261221/verify.py",
    "fk-index-resolution-20261118/verify.py",
    "fk-key-permutations-20261221/verify.py",
    "fts-index-choice-20260915/verify.py",
    "group-access-20261224/verify.py",
    "group-plan-20261222/verify.py",
    "join-matrix-20260916/verify.py",
    "json-cross-engine-20261010/verify.py",
    "latest-index-20261224/verify.py",
    "load-state-20261224/verify.py",
    "major-compaction-20261216/verify.py",
    "managed-dml-plan-20261224/verify.py",
    "managed-first-use-20261224/verify.py",
    "managed-fk-writes-20261225/verify.py",
    "managed-generated-reads-20261215/verify.py",
    "managed-index-shapes-20261217/verify.py",
    "managed-index-shapes-20261217/verify_keys.py",
    "managed-integrity-20261222/verify.py",
    "managed-nan-bounds-20261227/verify.py",
    "managed-observe-20261222/verify.py",
    "managed-recheck-20260929/verify.py",
    "managed-recheck-20261005/verify.py",
    "managed-recheck-20261007/verify.py",
    "managed-recheck-20261009/verify.py",
    "managed-recheck-20261011/verify.py",
    "managed-signed-join-20261225/verify.py",
    "managed-signed-right-20261226/verify.py",
    "managed-transaction-bytes-20261219/verify.py",
    "omni-boundary-controls-20261225/verify.py",
    "omni-counterprobes-20261226/verify.py",
    "omni-cpu-zone-20261224/verify.py",
    "omni-deleted-rows-20261220/verify.py",
    "omni-first-use-integrity-20261224/verify.py",
    "omni-node-clocks-20261217/verify.py",
    "omni-open-controls-20261220/verify.py",
    "omni-open-review-20261222/verify.py",
    "omni-operator-controls-20261221/verify.py",
    "omni-optimizer-counterprobes-20261217/verify.py",
    "omni-plan-questions-20261222/verify.py",
    "omni-predicate-options-20261219/verify.py",
    "omni-profile-resources-20261219/verify.py",
    "omni-r3-20260926/verify.py",
    "omni-r4-20261004/verify.py",
    "omni-scan-rechecks-20261222/verify.py",
    "omni-split-compaction-20261216/verify.py",
    "operator-corpus-20261228/verify.py",
    "optimizer-open-questions-20261215/verify.py",
    "optimizer-paths-20261224/verify.py",
    "optimizer-paths-20261224/cli_matrix.py",
    "queues-20260918/verify-catalog.py",
    "queues-20260918/verify-plan.py",
    "queues-20260918/verify.py",
    "release-notes-20260922/verify.py",
    "seek-expression-controls-20261215/verify.py",
    "self-join-access-20261228/verify.py",
    "self-join-access-20261228/verify_axes.py",
    "sql-docs-controls-20261226/verify.py",
    "sql-paper-controls-20261226/verify.py",
    "storage-probes-20261222/verify.py",
    "timestamp-columns-20261222/verify.py",
    "update-index-mutation-counts-20261220/verify.py",
    "vector-rebuild-20260921/verify.py",
]
HISTORY = ["fk-backing-index-20261112/verify.py", "research-retention-20261112/verify.py"]
FARMHASH = "fk-name-analysis-20261113"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=("local", "history", "fk"), default="local", nargs="?")
    args = parser.parse_args()
    commands = LOCAL
    env = os.environ.copy()
    if args.group == "history":
        if not env.get("SPANALYZER_SOURCE"):
            raise SystemExit("Set SPANALYZER_SOURCE to a local clone with history.")
        env["SPANALYZER_SOURCE"] = str(Path(env["SPANALYZER_SOURCE"]).resolve())
        commands = HISTORY
    elif args.group == "fk":
        commands = [FARMHASH + "/verify.py", FARMHASH + "/check_prefix.py"]

    with tempfile.TemporaryDirectory() as tmp:
        here = Path(tmp)
        evidence = here / BASE
        shutil.copytree(ROOT / BASE, evidence)
        for name in commands:
            path = evidence / name
            cmd = [sys.executable, "-E", "-s", "-B", str(path)]
            if name == "emulator-1.5.60-20261208/verify.py":
                cmd.extend([str(path.parent), str(here / "emulator")])
            result = subprocess.run(cmd, cwd=here, env=env, timeout=120, stdout=subprocess.PIPE)
            if result.returncode:
                sys.stderr.buffer.write(result.stdout)
                raise SystemExit(f"{name} failed ({result.returncode})")
            if name == FARMHASH + "/check_prefix.py":
                expected = json.loads(path.with_name("prefix-result.json").read_bytes())
                if json.loads(result.stdout) != expected:
                    raise SystemExit("FK prefix results changed")
            print(f"Checked {name}")


if __name__ == "__main__":
    main()
