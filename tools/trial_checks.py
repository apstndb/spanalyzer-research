"""Offline measurement checks. The policy comes from the caller, never the worker."""
from collections import Counter
import hashlib
import json
import re


MISSING = object()


def field(obj, path):
    parts = path.split(".")
    for index, part in enumerate(parts):
        if isinstance(obj, dict):
            # A PlanNode can use either ProtoJSON or original proto field names.
            # Do not alias arbitrary observation keys or resolve ambiguous input.
            if (index == 2 and parts[0] == "plan" and parts[1].isascii() and parts[1].isdecimal()
                    and part in ("displayName", "display_name")):
                names = [k for k in ("displayName", "display_name") if k in obj]
                if len(names) != 1:
                    return MISSING
                part = names[0]
            obj = obj.get(part, MISSING)
        elif isinstance(obj, list) and part.isascii() and part.isdecimal() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return MISSING
    return obj


def matches(value, rule):
    # JSON true and 1 compare equal in Python. Do not accept one for the other.
    if not isinstance(rule, dict):
        return type(value) is type(rule) and value == rule
    if set(rule) == {"json_sha256"}:
        if value is MISSING:
            return False
        # Verify the returned data independently of a worker's claimed digest.
        raw = json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
        return hashlib.sha256(raw.encode()).hexdigest() == rule["json_sha256"]
    if set(rule) == {"prefix"}:
        return isinstance(value, str) and value.startswith(rule["prefix"])
    if set(rule) == {"length"}:
        return isinstance(value, list) and len(value) == rule["length"]
    if rule["type"] == "count":
        return type(value) is int and value >= 0
    if rule["type"] == "text":
        return isinstance(value, str) and bool(value.strip())
    if rule["type"] == "sha256":
        return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))
    return value is not MISSING and value is not None


def valid_rule(rule):
    if not isinstance(rule, dict):
        return rule is None or type(rule) in (bool, int, float, str)
    if set(rule) == {"json_sha256"}:
        return matches(rule["json_sha256"], {"type": "sha256"})
    if set(rule) == {"prefix"}:
        return isinstance(rule["prefix"], str) and bool(rule["prefix"])
    if set(rule) == {"length"}:
        return type(rule["length"]) is int and rule["length"] >= 0
    return set(rule) == {"type"} and rule["type"] in ("text", "count", "sha256", "present")


def validate(policy):
    """Reject unknown keys and unconstrained successes, including unused groups."""
    def check(ok):
        if not ok:
            raise ValueError("invalid acceptance policy")

    def rules(items):
        check(isinstance(items, dict))
        for path, rule in items.items():
            check(isinstance(path, str) and path and all(path.split(".")) and valid_rule(rule))

    check(isinstance(policy, dict) and set(policy) == {"version", "experiments"})
    check(type(policy["version"]) is int and policy["version"] == 1)
    check(isinstance(policy["experiments"], dict) and policy["experiments"])
    for spec in policy["experiments"].values():
        check(isinstance(spec, dict) and {"expect", "groups"} <= set(spec) <= {"expect", "groups", "dimensions"})
        rules(spec["expect"])
        check(any(key.startswith("cleanup.") and type(value) in (bool, str, int)
                  for key, value in spec["expect"].items()))
        dims = spec.get("dimensions", [])
        check(isinstance(dims, list) and all(isinstance(k, str) and all(k.split(".")) for k in dims))
        check(len(set(dims)) == len(dims))
        check(isinstance(spec["groups"], list) and spec["groups"])
        for group in spec["groups"]:
            check(isinstance(group, dict) and "expect" in group and set(group) <= {"where", "expect", "count", "cases"})
            rules(group.get("where", {}))
            rules(group["expect"])
            check(bool(group["expect"]))
            check("count" in group or "cases" in group)
            if "cases" in group:
                cases = group["cases"]
                check(isinstance(cases, list) and cases and all(isinstance(k, str) and k.strip() for k in cases))
                check(len(set(cases)) == len(cases))
                # A named group covers every case. An explicit larger count can
                # require additional rows distinguished by their dimensions.
                count = group.get("count", len(cases))
                check(type(count) is int and (count == len(cases) or (dims and count > len(cases))))
            if "count" in group:
                check(type(group["count"]) is int and group["count"] > 0)
            status = group.get("where", {}).get("status", "ok")
            check(isinstance(status, str) and status in ("ok", "rejected", "failure", "error", "unexecuted"))
            # A negative control must give a specific reason. An arbitrary error is not evidence.
            if status != "ok":
                check(any(k in ("error", "error_code", "reason") and
                          ((isinstance(v, str) and v) or (isinstance(v, dict) and "prefix" in v))
                          for k, v in group["expect"].items()))


def evaluate(record, spec):
    """Report counts and policy paths, never raw values or arbitrary worker messages."""
    issues = Counter()
    groups = spec["groups"]
    counts = [0] * len(groups)
    cases = [set(group.get("cases", [])) for group in groups]
    seen = set()
    covered = [set() for _ in groups]

    def expect(obj, rules, prefix):
        for path, rule in rules.items():
            if not matches(field(obj, path), rule):
                issues[f"{prefix}.{path}"] += 1

    expect(record, spec["expect"], "record")
    commands = record.get("commands")
    if not isinstance(commands, list) or not commands or not matches(field(commands[-1], "exit"), 0):
        issues["final_command"] += 1
    rows = record.get("observations")
    if not isinstance(rows, list):
        rows = []
    for row in rows:
        if not isinstance(row, dict):
            issues["invalid_observation"] += 1
            continue
        case = row.get("case_id", row.get("case"))
        if not isinstance(case, str) or not case.strip() or row.get("case", case) != case:
            issues["invalid_case"] += 1
            continue
        # Some studies repeat a case for each path or phase.
        identity = (case, *(field(row, key) for key in spec.get("dimensions", [])))
        if not all(x is MISSING or type(x) in (str, int) for x in identity):
            issues["invalid_dimension"] += 1
            continue
        if identity in seen:
            issues["duplicate_case"] += 1
        seen.add(identity)
        status = row.get("status")
        if not isinstance(status, str):
            issues["missing_status"] += 1
            continue
        row = {**row, "case": case, "status": status.lower()}
        selected = [i for i, g in enumerate(groups)
                    if (not cases[i] or case in cases[i]) and
                    all(matches(field(row, k), v)
                        for k, v in {"status": "ok", **g.get("where", {})}.items())]
        if len(selected) != 1:
            issues["unmatched" if not selected else "ambiguous"] += 1
            continue
        index = selected[0]
        counts[index] += 1
        covered[index].add(case)
        expect(row, groups[index]["expect"], f"group[{index}]")
    for i, group in enumerate(groups):
        if cases[i] and cases[i] != covered[i]:
            issues[f"group[{i}].cases"] += 1
        if counts[i] != group.get("count", len(cases[i])):
            issues[f"group[{i}].count"] += 1
    return {"accepted": not issues, "observations": len(rows),
            "group_counts": counts, "issues": dict(sorted(issues.items()))}
