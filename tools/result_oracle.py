"""Offline comparison of captured query results with a separately supplied contract."""
import argparse
from collections import Counter
from itertools import islice, permutations
import json
import math
from pathlib import Path
import re
import struct
import sys

TYPES = ("INT64", "FLOAT64", "BOOL", "STRING")
REORDER_ATTEMPTS = 8  # full row comparisons spent on naming a column reordering
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)


class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def fields(obj, needed, optional=()):
    require(isinstance(obj, dict) and set(needed) <= set(obj) <= {*needed, *optional}, "unexpected or missing fields")


def text(value):
    require(isinstance(value, str) and value.strip(), "need nonempty text")
    return value


def number(literal):
    """Parse a decimal literal. Reject one that only rounds to infinity or zero."""
    value = float(literal)
    require(math.isfinite(value) and (value or not re.search("[1-9]", re.split("[eE]", literal)[0])),
            "FLOAT64 out of range")
    return value


def read(path):
    def unique(items):
        require(len(dict(items)) == len(items), "duplicate JSON key")
        return dict(items)

    def constant(_):
        raise Invalid("write NaN and infinities as strings")

    def integer(literal):
        # Python reads the JSON number -0 as the integer 0 and loses its sign.
        if literal == "-0":
            return -0.0
        # It also refuses very long integers, which would discard the whole file.
        # float gives an infinity here, and every typed field rejects that.
        return int(literal) if len(literal) <= 400 else float(literal)

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique, parse_constant=constant,
                      parse_float=number,
                      parse_int=integer)


def decode(kind, value):
    """Return a value whose Python equality is numeric for FLOAT64."""
    if value is None:
        return None
    if kind == "INT64":
        # Bound the length first, because Python refuses to convert very long strings.
        if isinstance(value, str) and re.fullmatch(r"0|-?[1-9][0-9]{0,18}", value):
            value = int(value)
        require(type(value) is int and -2**63 <= value < 2**63, "bad INT64")
    elif kind == "FLOAT64":
        if isinstance(value, str):
            special = value in ("NaN", "Infinity", "-Infinity")
            require(special or NUMBER.fullmatch(value), "bad FLOAT64")
            value = float(value) if special else number(value)
        else:
            require(type(value) is int or type(value) is float and math.isfinite(value), "bad FLOAT64")
            value = number(str(value))
    else:
        require(type(value) is {"BOOL": bool, "STRING": str}[kind], "bad " + kind)
    return value


def count(value):
    """Read a counter from 0 through the INT64 maximum, as a number or a decimal string."""
    # Bound the length first, because Python refuses to convert very long strings.
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        value = int(value)
    require(type(value) is int and 0 <= value < 2**63, "bad counter")
    return value


def key(value, bits):
    """Compare FLOAT64 as numbers, or by bits when asked. NaN equals NaN.

    JSON carries no NaN payload, so neither mode can compare payloads.
    """
    if type(value) is float:
        if math.isnan(value):
            return "NaN"
        return ("bits", struct.pack(">d", value)) if bits else ("number", value)
    return type(value).__name__, value


def arguments(params):
    """Bindings are inputs, so FLOAT64 values always compare by bits."""
    require(isinstance(params, dict), "bad params")
    decoded = {}
    for name, param in params.items():
        fields(param, ("type", "value"))
        require(param["type"] in TYPES, "unsupported type")
        decoded[name] = param["type"], key(decode(param["type"], param["value"]), True)
    return decoded


def validate(contract):
    fields(contract, ("format", "runtime", "cases"))
    require(contract["format"] == "result-contract-v0", "unknown format")
    identity(contract["runtime"])
    require(isinstance(contract["cases"], list) and contract["cases"], "empty contract")
    seen = set()
    for case in contract["cases"]:
        fields(case, ("case", "sql", "params"), ("load", "basis", "columns", "ordered", "rows", "metrics", "unchecked"))
        name = identify(case)
        require(name not in seen, "duplicate case")
        seen.add(name)
        text(case["sql"])
        arguments(case["params"])
        metrics = case.get("metrics", {})
        require(isinstance(metrics, dict), "bad metrics")
        for metric_name, wanted in metrics.items():
            require(wanted is None or type(wanted) is int and count(wanted) == wanted, "bad metrics")
            text(metric_name)
            require(not metric_name.startswith("planNodes.") or
                    metric_key(metric_name)[0] == "planNodes", "bad metric name")
            text(metric_key(metric_name)[-1])
        require(len({metric_key(metric_name) for metric_name in metrics}) == len(metrics), "duplicate metric")
        if "unchecked" in case:
            # An inputs-only entry must say why nobody can check its values.
            text(case["unchecked"])
            require(not {"basis", "columns", "ordered", "rows"} & set(case), "unchecked case has expected values")
            continue
        fields(case, ("case", "sql", "params", "basis", "columns", "ordered", "rows"), ("load", "metrics"))
        text(case["basis"])
        require(type(case["ordered"]) is bool, "state whether order matters")
        require(isinstance(case["columns"], list) and case["columns"], "need columns")
        for column in case["columns"]:
            fields(column, ("name", "type"), ("compare",))
            require(isinstance(column["name"], str) and column["type"] in TYPES, "bad column")
            require("compare" not in column or column["type"] == "FLOAT64" and column["compare"] == "bits",
                    "only FLOAT64 supports a bits comparison")
        table(case["rows"], case["columns"])


def identity(runtime):
    # `build` is an image digest for Omni or an observation window for managed Spanner.
    fields(runtime, ("engine", "build"))
    text(runtime["engine"])
    text(runtime["build"])
    return runtime


def identify(entry):
    """Keep load and case apart, because either may contain a separator."""
    return text(entry["load"]) if "load" in entry else None, text(entry["case"])


def named(name, **result):
    load, case = name
    return {**({} if load is None else {"load": load}), "case": case, **result}


def table(rows, columns):
    require(isinstance(rows, list), "bad rows")
    decoded = []
    for row in rows:
        require(isinstance(row, list) and len(row) == len(columns), "bad row width")
        decoded.append([decode(column["type"], v) for column, v in zip(columns, row)])
    return decoded


def compare_rows(expected, actual, columns, ordered):
    """Name the kind of discrepancy without printing row values."""
    def keyed(rows, bits):
        return [tuple(key(v, bits and c.get("compare") == "bits") for c, v in zip(columns, row)) for row in rows]

    def same(a, b):
        return a == b if ordered else Counter(a) == Counter(b)

    want, got = keyed(expected, True), keyed(actual, True)
    if same(want, got):
        return []
    if Counter(want) == Counter(got):
        return ["rows.order"]
    if len(want) != len(got):
        return ["rows.count"]
    issues = []
    loose_want, loose_got = keyed(expected, False), keyed(actual, False)
    for i, column in enumerate(columns):
        def cells(rows):
            return [row[i] for row in rows]
        if not same(cells(want), cells(got)):
            what = "bits" if same(cells(loose_want), cells(loose_got)) else "value"
            issues.append(f"column[{i}].{column['name']}.{what}")
    if reordered(want, got, same):
        issues.append("tuple.reordered")  # such as a reversed key pair
    # Every column can match while values belong to the wrong rows.
    return issues or ["rows.pairing"]


def reordered(want, got, same):
    """Report whether swapping columns explains a mismatch, within a fixed budget.

    This only names a known mismatch. Giving up early never accepts a row.
    """
    width = len(want[0])
    if width > 6:
        return False
    wanted, found = ([Counter(row[i] for row in rows) for i in range(width)] for rows in (want, got))
    # Matching column contents rule out most orders without comparing rows.
    fits = [[wanted[i] == found[j] for j in range(width)] for i in range(width)]
    orders = (order for order in permutations(range(width))
              if order != tuple(range(width)) and all(fits[i][j] for i, j in enumerate(order)))
    return any(same(want, [tuple(row[j] for j in order) for row in got])
               for order in islice(orders, REORDER_ATTEMPTS))


def metric_key(name):
    """Return one key for each metric, whether or not it has the optional queryStats prefix."""
    node = re.fullmatch(r"planNodes\.(0|[1-9][0-9]*)\.(.+)", name)
    return ("planNodes", *node.groups()) if node else ("queryStats", name.removeprefix("queryStats."))


def member(container, name, kind=dict):
    """Read an optional container. Null counts as absent, but another type is an error."""
    value = container.get(name)
    require(value is None or isinstance(value, kind), "bad " + name)
    return kind() if value is None else value


def plan_node(nodes, index):
    """Find a node only in a plan whose indexes match their positions."""
    for i, node in enumerate(nodes):
        require(isinstance(node, dict), "bad plan node")
        # ProtoJSON omits the zero index of the root and no other.
        found = node.get("index", 0)
        require(type(found) is int and found == i, "plan node index does not match its position")
    # Compare text, because a contract may name an index too long to convert.
    return next((node for i, node in enumerate(nodes) if str(i) == index), {})


def metric(capture, name):
    try:
        return read_metric(capture, name)
    except Invalid as exc:
        return {"state": "invalid", "reason": str(exc)}


def read_metric(capture, name):
    """Read [queryStats.]NAME or planNodes.INDEX.COUNTER. Absent is not zero."""
    wanted = metric_key(name)
    reasons = [text(reason) for other, reason in member(capture, "skipped").items() if metric_key(other) == wanted]
    require(len(reasons) < 2, "metric is skipped under two names")
    profile = member(capture, "profile")
    if wanted[0] == "planNodes":
        node = plan_node(member(member(profile, "queryPlan"), "planNodes", list), wanted[1])
        counters = member(node, "executionStats")
        value = member(counters, wanted[2]).get("total")
    else:
        counters = member(profile, "queryStats")
        value = counters.get(wanted[1])
    present = wanted[-1] in counters
    if reasons:
        require(not present, "metric is both skipped and present")
        return {"state": "skipped", "reason": reasons[0]}
    if value is None:
        return {"state": "unknown" if present else "missing"}
    return {"state": "measured", "value": count(value)}


def declared_columns(capture):
    """Return the reported (name, type) pairs, or None without metadata."""
    row_type = member(member(capture, "profile"), "metadata").get("rowType")
    if row_type is None:
        return None
    require(isinstance(row_type, dict), "bad rowType")
    columns = []
    for field in member(row_type, "fields", list):
        require(isinstance(field, dict), "bad field")
        columns.append((field.get("name", ""), member(field, "type").get("code")))
    return columns


def failed(capture):
    """Name the evidence that a call failed or stopped early, whatever rows it kept."""
    def ok(status):
        return status is None or type(status) is int and status == 0 or isinstance(status, str) and status.upper() == "OK"

    if any(capture.get(name) for name in ("error", "msg", "message")):
        return "capture.error"
    if not all(ok(capture.get(name)) for name in ("code", "status")):
        return "capture.status"
    if capture.get("complete", True) is not True:
        return "capture.incomplete"
    return None


def check(case, capture, same_runtime):
    result = named(identify(case), values="unchecked", issues=[])
    issues = result["issues"]
    failure = failed(capture)
    if failure:
        # Neither its rows nor its counters describe a finished query.
        issues.append(failure)
        return result
    if not same_runtime:
        issues.append("runtime")
    if capture["sql"] != case["sql"]:
        issues.append("input.sql")
    want = arguments(case["params"])
    require(isinstance(capture["args"], dict), "bad args")
    for name in sorted(want.keys() | capture["args"].keys()):
        try:
            same = want[name][1] == key(decode(want[name][0], capture["args"][name]), True)
        except (KeyError, Invalid):
            same = False
        if not same:
            issues.append("input.args." + name)

    if "unchecked" in case:
        result["reason"] = case["unchecked"]
    else:
        columns = case["columns"]
        found = []
        try:
            declared = declared_columns(capture)
        except Invalid:
            # Still compare the rows, so that a mismatch stays visible.
            declared = None
            issues.append("metadata.invalid")
        # A capture without metadata only shows that values fit the expected types.
        result["types"] = "values-only" if declared is None else "metadata"
        if declared is not None:
            if declared != [(c["name"], c["type"]) for c in columns]:
                found.append("columns")
        try:
            rows = table(capture["data"], columns)
        except Invalid:
            found.append("rows.type")
        else:
            found += compare_rows(table(case["rows"], columns), rows, columns, case["ordered"])
        issues += found
        # Matching rows from another input or runtime verify nothing about this case.
        result["values"] = "mismatch" if found else "unchecked" if issues else "verified"

    metrics = {}
    for name, expected in case.get("metrics", {}).items():
        metrics[name] = metric(capture, name)
        if metrics[name]["state"] == "invalid" or expected is not None and metrics[name] != {"state": "measured", "value": expected}:
            what = "value" if metrics[name]["state"] == "measured" else metrics[name]["state"]
            issues.append(f"metric.{name}.{what}")
    if metrics:
        result["metrics"] = metrics
    return result


def inspect(contract, runtime, captures):
    validate(contract)
    identity(runtime)
    observed = {}
    for capture in captures:
        require(isinstance(capture, dict), "bad capture")
        name = identify(capture)
        require(name not in observed, "duplicate capture")
        observed[name] = capture
    rows = []
    for case in contract["cases"]:
        name = identify(case)
        capture = observed.pop(name, None)
        if capture is None:
            rows.append(named(name, values="missing", issues=["capture"]))
            continue
        try:
            rows.append(check(case, capture, runtime == contract["runtime"]))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            rows.append(named(name, values="unchecked", issues=["capture.invalid"]))
    rows += [named(name, values="unchecked", issues=["contract"]) for name in observed]
    totals = Counter(row["values"] for row in rows)
    return {"ok": all(row["values"] == "verified" and not row["issues"] for row in rows),
            # The caller's receipt. This comparison cannot prove where the captures ran.
            "runtime": runtime, "totals": dict(sorted(totals.items())), "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path)
    parser.add_argument("captures", type=Path, nargs="+")
    parser.add_argument("--runtime", type=Path, required=True, help="engine and build recorded with the captures")
    args = parser.parse_args()
    try:
        report = inspect(read(args.contract), read(args.runtime), [read(path) for path in args.captures])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        report = {"ok": False, "error": str(exc) if isinstance(exc, Invalid) else type(exc).__name__}
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
