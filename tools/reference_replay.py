"""Check saved GoogleSQL controls or inspect a single byte stream offline."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

from execute_query_ext import FEATURES, LEX_STAGES, STAGES, ProbeError, Reference

HINT_MODES = ("default", "MAXIMUM", "DEV", "NONE", "NONE,+MEASURE_CONTEXT_SHIFT")
EVIDENCE = Path(__file__).resolve().parents[1] / "knowledge/research/runtime-verification/evidence"


def _rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def hints(ref):
    folder = EVIDENCE / "optimizer-hints-20261214"
    exceptions = _rows(folder / "parser-modes.csv")
    changes = {(r["context"], r["form"]): r for r in exceptions}
    if len(changes) != len(exceptions):
        raise ProbeError("Duplicate hint exception")
    seen = set()
    accepted = controls = 0
    for row in _rows(folder / "positions.csv"):
        for form, token in [("bare", ""), ("named", row["token"]), ("unknown", row["unknown"])]:
            key = (row["context"], form)
            if key in seen:
                raise ProbeError("Duplicate hint control")
            seen.add(key)
            sql = row["template"].replace("{{H}}", token).strip().encode()
            for mode in HINT_MODES:
                expected = changes[key][mode] if key in changes else "ok"
                if mode == "default" and expected != row["parse_" + form]:
                    raise ProbeError("Inconsistent hint baseline")
                result = ref.parse(sql, mode)
                if ("ok" if result["ok"] else "reject") != expected:
                    raise ProbeError(f"Hint result changed at {key}, {mode}")
                accepted += result["ok"]
                if mode == "NONE,+MEASURE_CONTEXT_SHIFT" and row["context"] == "p10-context":
                    if not result["context_shift"] or result["hint"] != (form != "bare"):
                        raise ProbeError(f"Context shift changed at {key}")
                    controls += 1
    if len(seen) != 222 or not changes.keys() <= seen or controls != 3:
        raise ProbeError("Incomplete hint controls")
    return {"accepted": accepted, "rejected": len(seen) * len(HINT_MODES) - accepted,
            "ast_controls": controls, "features": HINT_MODES}


def q22(ref):
    folder = EVIDENCE / "omni-counterprobes-20261226"
    baseline = json.loads((folder / "reference.json").read_bytes())
    fixture = json.loads((folder / "fixtures.json").read_bytes())["nan"]["sql"]
    # Compare the archived invocation without forwarding arbitrary saved flags.
    if (baseline["args"] != ["--product_mode=external", "--mode=execute", "--output_mode=box", "--sql_mode=query"]
            or baseline["bind"] != "--parameters=n=CAST('nan' AS FLOAT64)"):
        raise ProbeError("Q22 invocation changed")
    comparisons = {}
    for name, path in (("managed", EVIDENCE / "managed-nan-bounds-20261227/pairs.csv"),
                       ("omni", folder / "nan.csv")):
        rows = [r for r in _rows(path) if r["mode"] == "PROFILE" and r["case"].startswith("v9-default-")]
        if len(rows) != 12 or {r["case"][3:] for r in rows} != set(baseline["cases"]):
            raise ProbeError("Incomplete Q22 runtime controls")
        comparisons[name] = {r["case"][3:]: r for r in rows}
    if len(set(baseline["cases"])) != 12 or len(baseline["cases"]) != 12:
        raise ProbeError("Incomplete Q22 reference controls")
    differences = {name: [] for name in comparisons}
    for case in baseline["cases"]:
        _, bound, variant, form = case.split("-")
        expr = fixture[form + "_" + bound].replace("X", fixture[variant])
        for mode, expected, column in [("project", "project", "values"), ("not", "kept", "kept")]:
            sql = baseline["seed"] + "\n" + fixture[mode].replace("expr", expr)
            rows = ref.nan_rows(sql.encode(), variant == "bind")
            header = ["Id", "b"] if mode == "project" else ["Id"]
            if rows != [header, *baseline[expected]]:
                raise ProbeError(f"Q22 reference changed at {case}, {mode}")
            values = [json.loads(row[1].lower()) if mode == "project" else int(row[0]) for row in rows[1:]]
            for name, cases in comparisons.items():
                if json.dumps(values) != json.dumps(json.loads(cases[case][column])):
                    differences[name].append([case, mode])
    return {"matches_reference": 2 * len(baseline["cases"]), "differences_from_saved_profile": differences}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="Path to the extracted execute_query_ext")
    parser.add_argument("mode", choices=("lex", "parse", "ddl", "hints", "q22"))
    parser.add_argument("--features", choices=FEATURES, help="Language features for lex or parse")
    parser.add_argument("--stages", choices=LEX_STAGES, nargs="+", help="Lexer stages to compare")
    parser.add_argument("--script", action="store_true", help="Use script mode for the attached lexer")
    args = parser.parse_args()
    if (args.stages or args.script) and args.mode != "lex":
        parser.error("--stages and --script apply only to lex")
    if args.script and "attached" not in (args.stages or STAGES):
        parser.error("--script requires --stages attached")
    if args.features and args.mode not in ("lex", "parse"):
        parser.error("--features applies only to lex and parse")
    ref = Reference(args.binary)
    report = {"binary": ref.identity, "mode": args.mode}
    if args.mode in ("hints", "q22"):
        report["result"] = {"hints": hints, "q22": q22}[args.mode](ref)
    else:
        source = sys.stdin.buffer.read()
        report["input_sha256"] = hashlib.sha256(source).hexdigest()
        if args.mode == "ddl":
            report["result"] = ref.ddl(source)
        else:
            features = args.features or ("NONE" if args.mode == "lex" else "default")
            report["features"] = features
            if args.mode == "lex":
                report["script"] = args.script
                report["result"] = ref.lex(source, features, args.stages or STAGES, script=args.script)
            else:
                report["result"] = ref.parse(source, features)
    print(json.dumps(report, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except ProbeError as error:
        sys.exit(str(error))
    except (OSError, ValueError, KeyError):
        sys.exit("Check the extracted package, input files and reference format.")
