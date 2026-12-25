"""Regression tests for the offline result comparison, including saved Q20 and Q21 cases."""
import copy
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import result_oracle as oracle

EVIDENCE = Path(__file__).resolve().parents[1] / "knowledge/research/runtime-verification/evidence"
MANAGED = {"engine": "managed", "build": "2026-12-24 UTC"}


def load(path):
    return json.loads((EVIDENCE / path).read_bytes())


INPUTS = load("omni-first-use-integrity-20261224/inputs.json")["experiments"]
OMNI = load("omni-first-use-integrity-20261224/records.json")
RECORDS = load("managed-first-use-20261224/measurements.json")


def rows(source, name):
    return {r["case"]: r for r in (dict(zip(source[name]["columns"], v)) for v in source[name]["rows"])}


def capture(case, sql, args, data, **stats):
    """Restore the paired-capture fields that the comparison reads."""
    return {"case": case, "sql": sql, "args": args, "data": data,
            "profile": {"queryStats": {k: str(v) for k, v in stats.items()}}}


def contract(*cases, runtime=MANAGED):
    return {"format": "result-contract-v0", "runtime": runtime, "cases": list(cases)}


def expected(case, sql, data, columns, params=None, **extra):
    return {"case": case, "sql": sql, "params": params or {}, "basis": "test", "ordered": False,
            "columns": columns, "rows": data, **extra}


INT = {"name": "Id", "type": "INT64"}
ZERO = {"z": {"type": "FLOAT64", "value": "-0.0"}}


def projection(compare="bits"):
    """Compare a managed row set with expectations taken from the Omni run."""
    ref = rows(OMNI, "unindexed")["n-project-4"]
    got = rows(RECORDS, "unindexed")["n-project-4"]
    sql = INPUTS["unindexed"]["sql"][ref["sql"]]
    floats = [{"name": n, "type": "FLOAT64", **({"compare": "bits"} if compare else {})} for n in ("V", "")]
    spec = expected("n-project-4", sql, OMNI["results"][ref["result"]], [INT, *floats], ZERO,
                    metrics={"rows_scanned": ref["scanned"]})
    raw = capture("n-project-4", sql, {"z": -0.0}, copy.deepcopy(RECORDS["results"][got["result"]]),
                  rows_scanned=got["scanned"])
    return contract(spec), raw


def join(child, parent, mapping):
    """Evaluate the logical foreign-key join from separately read base rows."""
    return [[c["Id"], p["Id"]] for c in child for p in parent
            if all(c[a] is not None and c[a] == p[b] for a, b in mapping)]


def mapping(ddl):
    child, parent = re.search(r"FOREIGN KEY \((.*?)\) REFERENCES \w+ \((.*?)\)", ddl).groups()
    return list(zip(child.split(", "), parent.split(", "), strict=True))


class SavedCases(unittest.TestCase):
    def issues(self, spec, raw, runtime=MANAGED):
        row, = oracle.inspect(spec, runtime, [raw])["cases"]
        return row["values"], row["issues"]

    def test_bound_and_projected_signs_are_independent(self):
        spec, raw = projection()
        self.assertEqual(self.issues(spec, raw), ("verified", []))
        bound = copy.deepcopy(raw)
        bound["args"]["z"] = 0.0
        self.assertEqual(self.issues(spec, bound), ("unchecked", ["input.args.z"]))
        # Binding, row count and scan count stay the same.
        projected = copy.deepcopy(raw)
        projected["data"][1][1:] = ["+0.0", "Infinity"]
        self.assertEqual(self.issues(spec, projected), ("mismatch", ["column[1].V.bits", "column[2]..value"]))
        projected["data"][1][2] = "-Infinity"
        self.assertEqual(self.issues(spec, projected), ("mismatch", ["column[1].V.bits"]))
        loose, _ = projection(compare=None)
        self.assertEqual(self.issues(loose, projected), ("verified", []))

    def test_signed_zero_controls(self):
        """Managed records keep the SQL and binding that were sent for each control."""
        reference = {c["sign"] + str(c["version"]): c for c in INPUTS["unindexed"]["server_controls"]}
        checked = 0
        for r in (dict(zip(RECORDS["controls"]["columns"], v)) for v in RECORDS["controls"]["rows"]):
            if r["series"] != "unindexed" or r["case"] not in reference:
                continue
            ref = reference[r["case"]]
            spec = contract(expected(r["case"], ref["sql"], [[ref["value"]]], [{"name": "", "type": "FLOAT64"}],
                                     {"z": {"type": "FLOAT64", "value": ref["bound"]}}))
            raw = capture(r["case"], r["sql"], r["args"], RECORDS["results"][r["result"]])
            self.assertEqual(self.issues(spec, raw), ("verified", []))
            self.assertEqual(self.issues(spec, {**raw, "args": {"z": -r["args"]["z"]}}), ("unchecked", ["input.args.z"]))
            checked += 1
        self.assertEqual(checked, 8)

    def test_changed_output_id(self):
        spec, raw = projection()
        raw["data"][2][0] = 4
        self.assertEqual(self.issues(spec, raw), ("mismatch", ["column[0].Id.value"]))

    def test_foreign_key_outcomes_against_base_rows(self):
        flagged = []
        for name, r in rows(RECORDS, "add").items():
            statements = INPUTS["add"]["statements"][name]
            fk, = [mapping(s) for s in statements if "FOREIGN KEY" in s]
            parent = [dict(zip(("A", "B", "C", "D", "Id"), v, strict=True)) for v in r["parent"]]
            child = [dict(zip(("CA", "CB", "CC", "CD", "Id"), v, strict=True)) for v in r["child"]]
            pairs = join(child, parent, fk)
            count, pair = statements[-2:]
            columns = [{"name": "Child", "type": "INT64"}, {"name": "Parent", "type": "INT64"}]
            spec = contract(expected("count", count, [[len(pairs)]], [INT]), expected("pairs", pair, pairs, columns))
            report = oracle.inspect(spec, MANAGED, [capture("count", count, {}, [[r["count"]]]),
                                                    capture("pairs", pair, {}, r["pairs"])])
            flagged += [(name, c["case"], c["issues"]) for c in report["cases"] if c["values"] != "verified"]
        self.assertEqual(flagged, [(n, "count", ["column[0].Id.value"]) for n in ("desc-f-p", "pk-f-p")])

    def test_join_count_after_adding_a_foreign_key(self):
        records, stages = rows(RECORDS, "orphan"), rows(RECORDS, "stages")
        fk = mapping(INPUTS["orphan"]["alter"][0]["sql"])
        flagged = []
        for name, r in records.items():
            if not name.endswith("-join"):
                continue
            stage = stages[name.removesuffix("-join")]
            parent = [dict(zip(("A", "B", "C", "Id"), v, strict=True)) for v in stage["parent"]]
            child = [dict(zip(("CA", "CB", "CC", "Id"), v, strict=True)) for v in stage["child"]]
            sql = INPUTS["orphan"]["sql"][rows(OMNI, "orphan")[name]["sql"]]
            spec = contract(expected(name, sql, [[len(join(child, parent, fk))]], [INT]))
            if self.issues(spec, capture(name, sql, {}, RECORDS["results"][r["result"]]))[0] != "verified":
                flagged.append(name)
        self.assertEqual(flagged, ["e-on-join", "e-hint-join", "i-on-join"])

    def test_reversed_key_pair(self):
        r = rows(RECORDS, "add")["pk-p-l"]
        sql = INPUTS["add"]["statements"]["pk-p-l"][-1]
        columns = [{"name": "Child", "type": "INT64"}, {"name": "Parent", "type": "INT64"}]
        spec = contract(expected("pair", sql, r["pairs"], columns))
        self.assertEqual(self.issues(spec, capture("pair", sql, {}, r["pairs"])), ("verified", []))
        reverse = [row[::-1] for row in r["pairs"]]
        self.assertEqual(self.issues(spec, capture("pair", sql, {}, reverse)),
                         ("mismatch", ["column[0].Child.value", "column[1].Parent.value", "tuple.reordered"]))


class Contract(unittest.TestCase):
    def result(self, want, got, columns=(INT,), ordered=False, **raw):
        spec = expected("q", "SELECT 1", want, list(columns), ordered=ordered)
        row, = oracle.inspect(contract(spec), MANAGED, [{**capture("q", "SELECT 1", {}, got), **raw}])["cases"]
        return row["issues"]

    def test_order_and_multiplicity(self):
        self.assertEqual(self.result([[1], [2]], [[2], [1]]), [])
        self.assertEqual(self.result([[1], [2]], [[2], [1]], ordered=True), ["rows.order"])
        self.assertEqual(self.result([[1], [1], [2]], [[1], [2], [2]]), ["column[0].Id.value"])
        self.assertEqual(self.result([[1], [1]], [[1]]), ["rows.count"])
        pair = (INT, {"name": "S", "type": "STRING"})
        self.assertEqual(self.result([[1, "a"], [2, "b"]], [[1, "b"], [2, "a"]], pair), ["rows.pairing"])

    def test_typed_values(self):
        self.assertEqual(self.result([[9007199254740993]], [["9007199254740993"]]), [])
        for bad in (True, 1.0, "01", 2**63):
            self.assertEqual(self.result([[1]], [[bad]]), ["rows.type"])
        self.assertEqual(self.result([[None]], [[0]]), ["column[0].Id.value"])
        for kind, value, bad in (("BOOL", True, 1), ("STRING", "1", 1), ("FLOAT64", 1.5, "0x1")):
            column = ({"name": "x", "type": kind},)
            self.assertEqual(self.result([[value]], [[value]], column), [])
            self.assertEqual(self.result([[value]], [[bad]], column), ["rows.type"])
        for compare in ({}, {"compare": "bits"}):
            column = ({"name": "x", "type": "FLOAT64", **compare},)
            self.assertEqual(self.result([["NaN"]], [["NaN"]], column), [])
            self.assertEqual(self.result([["-0"]], [[0.0]], column), ["column[0].x.bits"] if compare else [])

    def test_result_metadata(self):
        def typed(code):
            return {"metadata": {"rowType": {"fields": [{"name": "Id", "type": {"code": code}}]}}}
        self.assertEqual(self.result([[1]], [["1"]], profile=typed("INT64")), [])
        self.assertEqual(self.result([[1]], [["1"]], profile=typed("STRING")), ["columns"])

    def test_metric_states_and_runtime(self):
        names = ("rows_scanned", "deleted_rows_scanned", "remote", "planNodes.0.Seek Count", "planNodes.1.Seek Count")
        spec = expected("q", "SELECT 1", [[1]], [INT], metrics=dict.fromkeys(names))
        raw = capture("q", "SELECT 1", {}, [[1]], rows_scanned=0)
        raw["profile"]["queryStats"]["deleted_rows_scanned"] = None
        raw["profile"]["queryPlan"] = {"planNodes": [{"executionStats": {"Seek Count": {"total": "0"}}}, {"index": 1}]}
        raw["skipped"] = {"remote": "managed only"}
        report = oracle.inspect(contract(spec), MANAGED, [raw])
        self.assertTrue(report["ok"])
        self.assertEqual(report["runtime"], MANAGED)
        self.assertEqual(list(report["cases"][0]["metrics"].values()),
                         [{"state": "measured", "value": 0}, {"state": "unknown"},
                          {"state": "skipped", "reason": "managed only"}, {"state": "measured", "value": 0},
                          {"state": "missing"}])
        spec["metrics"] = dict.fromkeys(names, 0)
        report = oracle.inspect(contract(spec), MANAGED, [raw])
        self.assertFalse(report["ok"])
        self.assertEqual(report["cases"][0]["values"], "verified")
        self.assertEqual(report["cases"][0]["issues"],
                         ["metric.deleted_rows_scanned.unknown", "metric.remote.skipped",
                          "metric.planNodes.1.Seek Count.missing"])
        other = oracle.inspect(contract(spec), {**MANAGED, "engine": "omni"}, [raw])["cases"][0]
        self.assertEqual((other["values"], other["issues"][0]), ("unchecked", "runtime"))

    def test_load_and_case_stay_separate(self):
        spec = contract(expected("b", "SELECT 1", [[1]], [INT], load="a"), expected("a/b", "SELECT 1", [[2]], [INT]))
        loaded = {**capture("b", "SELECT 1", {}, [[1]]), "load": "a"}
        plain = capture("a/b", "SELECT 1", {}, [[2]])
        report = oracle.inspect(spec, MANAGED, [plain, loaded])
        self.assertTrue(report["ok"])
        self.assertEqual([(c.get("load"), c["case"]) for c in report["cases"]], [("a", "b"), (None, "a/b")])
        report = oracle.inspect(contract(spec["cases"][0]), MANAGED, [{**plain, "data": [[1]]}])
        self.assertEqual([(c.get("load"), c["case"], c["values"]) for c in report["cases"]],
                         [("a", "b", "missing"), (None, "a/b", "unchecked")])
        with self.assertRaises(oracle.Invalid):
            oracle.inspect(contract(spec["cases"][0]), MANAGED, [{**loaded, "load": ""}])

    def test_float_range(self):
        for compare in ({}, {"compare": "bits"}):
            column = ({"name": "x", "type": "FLOAT64", **compare},)
            for want, bad in (("Infinity", "1e9999"), ("-Infinity", "-1e9999"), ("Infinity", float("inf")),
                              ("Infinity", 10**400), ("0", "1e-9999")):
                self.assertEqual(self.result([[want]], [[bad]], column), ["rows.type"])
            self.assertEqual(self.result([["Infinity"]], [["Infinity"]], column), [])
            self.assertEqual(self.result([["5e-324"], ["0e-9999"]], [[5e-324], [0.0]], column), [])

    def test_float_strings_use_ascii_digits(self):
        # float() accepts Unicode decimal digits even in a nonzero significand
        # that would underflow to zero and escape the ASCII range check.
        for compare in ({}, {"compare": "bits"}):
            column = ({"name": "x", "type": "FLOAT64", **compare},)
            for want, bad in (("0", "\u0661e-400"), ("1", "\uff11.0"), ("1", "1e\u0660")):
                with self.subTest(compare=compare, value=bad):
                    self.assertEqual(self.result([[want]], [[bad]], column), ["rows.type"])
                    with self.assertRaises(oracle.Invalid):
                        self.result([[bad]], [[want]], column)
            self.assertEqual(self.result([["-0e-400"], ["+1.0"]], [["-0.0"], [1.0]], column), [])

    def test_failed_captures_never_pass(self):
        for fields, issue in (({"error": "aborted"}, "error"), ({"error": {"code": 10}}, "error"),
                              ({"code": "ABORTED", "error": ""}, "status"), ({"status": "rejected"}, "status"),
                              ({"code": 10}, "status"), ({"complete": False}, "incomplete")):
            with self.subTest(fields=fields):
                self.assertEqual(self.result([[1]], [[1]], **fields), ["capture." + issue])
        for fields in ({"error": "", "code": "OK"}, {"error": None, "code": 0}, {"status": "ok", "complete": True}):
            with self.subTest(fields=fields):
                self.assertEqual(self.result([[1]], [[1]], **fields), [])

    def test_ambiguous_plan_nodes(self):
        def seek(total, **index):
            return {**index, "executionStats": {"Seek Count": {"total": total}}}
        for nodes in ([seek("0", index=1), seek("15", index=1)], [seek("9"), seek("0", index=1), seek("15", index=1)],
                      [seek("9"), seek("0")], [seek("9"), seek("0", index=True)], [seek("0", index=1)]):
            for required in (0, None):
                with self.subTest(nodes=nodes, required=required):
                    spec = expected("q", "SELECT 1", [[1]], [INT], metrics={"planNodes.1.Seek Count": required})
                    raw = capture("q", "SELECT 1", {}, [[1]])
                    raw["profile"]["queryPlan"] = {"planNodes": nodes}
                    report = oracle.inspect(contract(spec), MANAGED, [raw])
                    self.assertFalse(report["ok"])
                    self.assertEqual(report["cases"][0]["issues"], ["metric.planNodes.1.Seek Count.invalid"])

    def test_malformed_metrics_keep_the_row_verdict(self):
        seek = "planNodes.0.Seek Count"
        profiles = [(seek, {"queryPlan": {"planNodes": [{"executionStats": {"Seek Count": bad}}]}})
                    for bad in (0, 5, "", "5", [], False, {"total": True}, {"total": []}, {"total": "-1"},
                                {"total": "1" * 5000}, {"total": 1.5})]
        profiles += [(seek, {"queryPlan": bad}) for bad in ("", [], 0, "x", {"planNodes": ""}, {"planNodes": {}},
                                                            {"planNodes": ["bad"]}, {"planNodes": [None]},
                                                            {"planNodes": [{"executionStats": []}]},
                                                            {"planNodes": [{"executionStats": "x"}]})]
        profiles += [("rows_scanned", {"queryStats": bad}) for bad in ("", [], 0, "x", {"rows_scanned": {}},
                                                                       {"rows_scanned": False})]
        for name, profile in profiles:
            for required in (0, None):
                for value, verdict in ((1, "verified"), (2, "mismatch")):
                    with self.subTest(profile=str(profile)[:80], required=required, value=value):
                        spec = expected("q", "SELECT 1", [[1]], [INT], metrics={name: required})
                        report = oracle.inspect(contract(spec), MANAGED,
                                                [{**capture("q", "SELECT 1", {}, [[value]]), "profile": profile}])
                        case = report["cases"][0]
                        self.assertFalse(report["ok"])
                        self.assertEqual(case["values"], verdict)
                        self.assertEqual(case["issues"][-1], f"metric.{name}.invalid")
                        self.assertEqual("column[0].Id.value" in case["issues"], value == 2)

    def test_malformed_profile_keeps_the_row_verdict(self):
        for profile in ("", [], "x", {"metadata": []}, {"metadata": {"rowType": "x"}}, {"metadata": {"rowType": {"fields": {}}}},
                        {"metadata": {"rowType": {"fields": ["x"]}}}, {"metadata": {"rowType": {"fields": [{"type": "INT64"}]}}}):
            for value, verdict in ((1, "unchecked"), (2, "mismatch")):
                with self.subTest(profile=profile, value=value):
                    spec = contract(expected("q", "SELECT 1", [[1]], [INT]))
                    raw = {**capture("q", "SELECT 1", {}, [[value]]), "profile": profile}
                    report = oracle.inspect(spec, MANAGED, [raw])
                    self.assertFalse(report["ok"])
                    self.assertEqual(report["cases"][0]["values"], verdict)
                    self.assertEqual(report["cases"][0]["issues"][0], "metadata.invalid")

    def test_metric_names_with_and_without_prefix(self):
        def check(requested, skipped, stats, required=None):
            spec = expected("q", "SELECT 1", [[1]], [INT], metrics={requested: required})
            raw = {**capture("q", "SELECT 1", {}, [[1]], **stats), "skipped": skipped}
            report = oracle.inspect(contract(spec), MANAGED, [raw])
            return report["ok"], report["cases"][0]["metrics"][requested]
        names = ("remote", "queryStats.remote")
        for requested in names:
            self.assertEqual(check(requested, {}, {"remote": 3}, 3), (True, {"state": "measured", "value": 3}))
            for skipped in names:
                with self.subTest(requested=requested, skipped=skipped):
                    reason = {skipped: "managed only"}
                    self.assertEqual(check(requested, reason, {}), (True, {"state": "skipped", "reason": "managed only"}))
                    self.assertEqual(check(requested, reason, {}, 0)[0], False)
                    ok, state = check(requested, reason, {"remote": 0})
                    self.assertEqual((ok, state["state"]), (False, "invalid"))
            for skipped in (dict.fromkeys(names, "managed only"), {"remote": ""}, "remote", []):
                ok, state = check(requested, skipped, {})
                self.assertEqual((ok, state["state"]), (False, "invalid"))
        for metrics in (dict.fromkeys(names), {"queryStats.": None}):
            with self.assertRaises(oracle.Invalid):
                oracle.inspect(contract(expected("q", "SELECT 1", [[1]], [INT], metrics=metrics)), MANAGED, [])

    def test_count_range(self):
        top = 2**63 - 1
        long = "9" * 5000
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.json"
            for name in ("rows_scanned", "planNodes.0.Seek Count"):
                for literal, fits in ((str(top), True), (str(top + 1), False), (long, False)):
                    for written in (literal, json.dumps(literal)):
                        for value, verdict in ((1, "verified"), (2, "mismatch")):
                            with self.subTest(name=name, written=written[:25], value=value):
                                raw = json.dumps({**capture("q", "SELECT 1", {}, [[value]]), "profile": {
                                    "queryStats": {"rows_scanned": "COUNT"},
                                    "queryPlan": {"planNodes": [{"executionStats": {"Seek Count": {"total": "COUNT"}}}]}}})
                                path.write_text(raw.replace('"COUNT"', written), encoding="utf-8")
                                spec = expected("q", "SELECT 1", [[1]], [INT], metrics={name: top if fits else None})
                                report = oracle.inspect(contract(spec), MANAGED, [oracle.read(path)])
                                case = report["cases"][0]
                                self.assertEqual(case["values"], verdict)
                                self.assertEqual(case["metrics"][name]["state"], "measured" if fits else "invalid")
                                self.assertEqual(report["ok"], fits and value == 1)
        for wanted in (top + 1, int("9" * 4000), float("inf"), str(top), True, -1):
            with self.assertRaises(oracle.Invalid):
                oracle.inspect(contract(expected("q", "SELECT 1", [[1]], [INT], metrics={"rows_scanned": wanted})),
                               MANAGED, [])

    def test_int64_string_range(self):
        def spec(value=1, param=1):
            return contract(expected("a", "SELECT @p", [[value]], [INT], {"p": {"type": "INT64", "value": param}},
                                     metrics={"rows_scanned": 1}))

        def check(want, value=1, arg=1):
            raw = capture("a", "SELECT @p", {"p": arg}, [[value]], rows_scanned=2)
            return oracle.inspect(want, MANAGED, [raw])["cases"][0]

        # The metric always differs, so each report must also name it.
        metric = "metric.rows_scanned.value"
        for end in (str(-2**63), str(2**63 - 1)):
            self.assertEqual([metric], check(spec(end, end), end, end)["issues"])
        for bad in (str(-2**63 - 1), str(2**63), "9" * 5000, "-" + "9" * 5000):
            with self.subTest(length=len(bad), sign=bad[0]):
                result = check(spec(), value=bad)
                self.assertEqual(("mismatch", ["rows.type", metric]), (result["values"], result["issues"]))
                result = check(spec(), arg=bad)
                self.assertEqual(("unchecked", ["input.args.p", metric]), (result["values"], result["issues"]))
                for wrong in (spec(value=bad), spec(param=bad)):
                    with self.assertRaises(oracle.Invalid):
                        oracle.validate(wrong)

    def test_long_plan_node_index(self):
        name = f"planNodes.{'9' * 5000}.Seek Count"
        for skipped, state in (({}, "missing"), ({name: "managed only"}, "skipped")):
            for required in (0, None):
                for value, verdict in ((1, "verified"), (2, "mismatch")):
                    with self.subTest(state=state, required=required, value=value):
                        spec = expected("q", "SELECT 1", [[1]], [INT], metrics={name: required})
                        raw = {**capture("q", "SELECT 1", {}, [[value]]), "skipped": skipped}
                        raw["profile"]["queryPlan"] = {"planNodes": [{}]}
                        report = oracle.inspect(contract(spec), MANAGED, [raw])
                        case = report["cases"][0]
                        self.assertEqual((case["values"], case["metrics"][name]["state"]), (verdict, state))
                        self.assertEqual(report["ok"], required is None and value == 1)

    def test_reordering_search_is_bounded(self):
        columns = tuple({"name": n, "type": "INT64"} for n in "abcdef")
        distinct = [[row * 6 + i for i in range(6)] for row in range(50)]
        self.assertIn("tuple.reordered", self.result(distinct, [row[::-1] for row in distinct], columns))
        # Every column holds the same values, so contents alone exclude no order.
        alike = [[(row * step) % 53 for step in (1, 2, 3, 4, 5, 6)] for row in range(53)]
        calls = []

        def same(want, got):
            calls.append(1)
            return False
        rows = [tuple(row) for row in alike]
        self.assertFalse(oracle.reordered(rows, rows, same))
        self.assertEqual(len(calls), oracle.REORDER_ATTEMPTS)

    def test_unchecked_and_missing_never_pass(self):
        inputs_only = {"case": "q", "sql": "SELECT 1", "params": {}, "unchecked": "No expected IDs yet"}
        raw = capture("q", "SELECT 1", {}, [[1]])
        for spec, captures, values in ((inputs_only, [raw], ["unchecked"]), (inputs_only, [], ["missing"]),
                                       (expected("q", "SELECT 1", [[1]], [INT]), [raw, {**raw, "case": "extra"}],
                                        ["verified", "unchecked"])):
            report = oracle.inspect(contract(spec), MANAGED, captures)
            self.assertFalse(report["ok"])
            self.assertEqual([c["values"] for c in report["cases"]], values)

    def test_invalid_contracts(self):
        good = expected("q", "SELECT 1", [[1]], [INT])
        for change in ({"basis": " "}, {"ordered": None}, {"rows": [[1, 2]]}, {"rows": [["x"]]}, {"unchecked": "why"},
                       {"columns": [{**INT, "compare": "bits"}]}, {"metrics": {"rows_scanned": "0"}},
                       {"metrics": {"planNodes.x.Seek Count": 0}}, {"rows": [[None], [None, 1]]}, {"load": ""}, {"typo": 1}):
            with self.subTest(change=change), self.assertRaises(oracle.Invalid):
                oracle.validate(contract({**good, **change}))
        with self.assertRaises(oracle.Invalid):
            oracle.validate(contract(good, good))

    def test_command(self):
        spec, raw = projection()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(capture_text):
                for name, body in (("contract", json.dumps(spec)), ("runtime", json.dumps(MANAGED)), ("raw", capture_text)):
                    (root / name).write_text(body)
                argv = ["result_oracle.py", str(root / "contract"), str(root / "raw"), "--runtime", str(root / "runtime")]
                with patch("sys.argv", argv), redirect_stdout(StringIO()) as output:
                    return oracle.main(), json.loads(output.getvalue())

            body = json.dumps(raw)
            self.assertEqual(run(body)[0], 0)
            # A JSON integer token also keeps its sign.
            self.assertEqual(run(body.replace('"z": -0.0', '"z": -0'))[0], 0)
            code, report = run(body.replace('"z": -0.0', '"z": 0'))
            self.assertEqual((code, report["cases"][0]["issues"]), (1, ["input.args.z"]))
            for bad in ("{", body.replace('"z": -0.0', '"z": NaN'), body.replace('"z": -0.0', '"z": 1e9999'),
                         body[:-1] + ',"case":"again"}'):
                code, report = run(bad)
                self.assertEqual((code, report["ok"], "cases" in report), (1, False, False))


if __name__ == "__main__":
    unittest.main()
