"""Local trial workflow regression tests. No service, account or DB access."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import grok_trials as trials
import omni_probe as omni
import trial_batch as batch
import trial_checks


def experiment():
    return {"version": 1, "experiments": {"trial.json": {
        "expect": {"cleanup.removed": True, "split.ranges": 2, "compact.done": True},
        "groups": [{"cases": ["cut", "lower"], "expect": {"scanned": {"type": "count"}}},
                   {"where": {"status": "rejected"}, "count": 1,
                    "expect": {"error_code": "InvalidArgument", "case": "bad"}}]}}}


def measurement():
    return {"commands": [{"exit": 1}, {"exit": 0}], "cleanup": {"removed": True},
            "split": {"ranges": 2}, "compact": {"done": True},
            "observations": [{"case": "lower", "status": "ok", "scanned": 0},
                             {"case_id": "cut", "status": "OK", "scanned": 7},
                             {"case": "bad", "status": "rejected", "error_code": "InvalidArgument"}]}


def collection(root, record):
    job = dict(agent="worker", run="run-1", artifact="trial.json")
    raw = json.dumps(record).encode()
    job["sha256"] = hashlib.sha256(raw).hexdigest()
    (root / job["artifact"]).write_bytes(raw)
    (root / "receipts.json").write_text(json.dumps(
        {"project": "project", "receipts": [{**job, "bytes": len(raw)}]}))
    return {"project": "project", "jobs": [job]}


class Assessment(unittest.TestCase):
    def test_pin_and_policy_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = measurement()
            pins = collection(root, data)
            report = trials.verify(pins, root, policy=experiment())
            self.assertEqual(report["accepted"], 1)
            self.assertEqual(report["decisions"][0]["group_counts"], [2, 1])
            data["compact"]["done"] = False
            new_pins = collection(root, data)
            with self.assertRaises(trials.TrialError):
                trials.verify(pins, root, policy=experiment())
            second = trials.verify(new_pins, root, policy=experiment())
            self.assertEqual(second["verified"], 1)
            self.assertEqual(second["accepted"], 0)
            self.assertEqual(second["decisions"][0]["issues"], {"record.compact.done": 1})
            policy = experiment()
            policy["experiments"]["extra.json"] = policy["experiments"]["trial.json"]
            with self.assertRaises(trials.TrialError):
                trials.verify(new_pins, root, policy=policy)

    def test_assess_wave_requires_policy_and_a_new_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reports = root / "download"
            reports.mkdir()
            pins = collection(reports, measurement())
            (root / "pins.json").write_text(json.dumps(pins))
            job = dict(agent="worker", artifact="trial.json", previous_run="old")
            wave = dict(project="project", queue_sha256="1" * 64, jobs=[job], policy=experiment())

            def assess(doc):
                (root / "policy.json").write_text(json.dumps(doc))
                args = ["grok_trials.py", "assess", str(root / "pins.json"), str(reports),
                        str(root / "policy.json")]
                with patch("sys.argv", args), patch("builtins.print") as output:
                    trials.main()
                    return json.loads(output.call_args.args[0])

            self.assertEqual(assess(wave)["accepted"], 1)
            self.assertEqual(assess(experiment())["accepted"], 1)
            for bad in (dict(wave, policy=None), dict(wave, project="other"),
                        dict(wave, jobs=[dict(job, agent="other")]),
                        dict(wave, jobs=[dict(job, previous_run="run-1")])):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    assess(bad)

    def test_measurement_failures_even_with_successful_command(self):
        for mutator in (
            lambda r: r["observations"].pop(),
            lambda r: r["observations"][0].pop("scanned"),
            lambda r: r["observations"][0].update(scanned=False),
            lambda r: r["observations"][0].update(scanned=-1),
            lambda r: r["observations"][0].update(status="unexecuted"),
            lambda r: r["observations"][0].update(case="cut"),
            lambda r: r["observations"][0].update(case="other"),
            lambda r: r["observations"][2].update(error_code="Unavailable"),
            lambda r: r["cleanup"].update(removed=1),
            lambda r: r["commands"][-1].update(exit=False),
            lambda r: r.pop("commands"),
            lambda r: r.pop("split"),
        ):
            record = measurement()
            mutator(record)
            self.assertFalse(trial_checks.evaluate(record, experiment()["experiments"]["trial.json"])["accepted"])

    def test_repeated_paths_and_unexpected_overlap(self):
        spec = experiment()["experiments"]["trial.json"]
        group = {"where": {"status": "ok"}, "count": 2, "expect": {"scanned": 0}}
        spec["groups"].append(group)
        self.assertIn("ambiguous", trial_checks.evaluate(measurement(), spec)["issues"])
        spec["groups"].pop()
        spec["dimensions"] = ["path"]
        row = measurement()
        row["observations"][0].update(case="cut", path="table")
        row["observations"][1]["path"] = "index"
        self.assertIn("group[0].cases", trial_checks.evaluate(row, spec)["issues"])
        spec["groups"][0] = {"count": 2, "expect": {"case": "cut"}}
        self.assertTrue(trial_checks.evaluate(row, spec)["accepted"])

    def test_named_cases_with_repeated_dimensions(self):
        policy = experiment()
        spec = policy["experiments"]["trial.json"]
        group = spec["groups"][0]
        group["count"] = 3
        with self.assertRaises(ValueError):
            trial_checks.validate(policy)  # More rows than cases require dimensions.
        spec["dimensions"] = ["path"]
        trial_checks.validate(policy)
        record = measurement()
        record["observations"][1]["path"] = "index"
        record["observations"].append({"case": "cut", "path": "table", "status": "ok", "scanned": 10})
        self.assertTrue(trial_checks.evaluate(record, spec)["accepted"])
        record["observations"][-1]["path"] = "index"
        self.assertIn("duplicate_case", trial_checks.evaluate(record, spec)["issues"])
        record["observations"][0].update(case="cut", path="table")
        record["observations"][-1]["path"] = "other"
        self.assertIn("group[0].cases", trial_checks.evaluate(record, spec)["issues"])
        group["count"] = 1
        with self.assertRaises(ValueError):
            trial_checks.validate(policy)

    def test_where_requires_each_path_for_every_case(self):
        policy = experiment()
        spec = policy["experiments"]["trial.json"]
        spec["dimensions"] = ["path"]
        spec["groups"] = [dict(spec["groups"][0], where={"path": path})
                          for path in ("table", "index")]
        trial_checks.validate(policy)
        record = measurement()
        record["observations"] = [dict(row, path=path)
                                  for row in record["observations"][:2]
                                  for path in ("table", "index")]
        self.assertTrue(trial_checks.evaluate(record, spec)["accepted"])
        # The total and the names are unchanged, but one path was substituted.
        record["observations"][-1].update(case_id="lower", path="other")
        result = trial_checks.evaluate(record, spec)
        self.assertFalse(result["accepted"])
        self.assertIn("unmatched", result["issues"])
        self.assertIn("group[1].cases", result["issues"])

    def test_actual_port_binding_is_separate_from_client_address(self):
        spec = experiment()["experiments"]["trial.json"]
        spec["expect"].update({"binding_check.host_ip": "127.0.0.1",
                               "binding_check.confirmed_before_seed": True,
                               "binding_check.published_count": 1})
        record = dict(measurement(), loopback_host="127.0.0.1")
        self.assertFalse(trial_checks.evaluate(record, spec)["accepted"])
        for ip in ("", "0.0.0.0", "127.0.0.1"):
            record["binding_check"] = dict(host_ip=ip, confirmed_before_seed=True, published_count=1)
            self.assertEqual(trial_checks.evaluate(record, spec)["accepted"], ip == "127.0.0.1")

    def test_worker_digest_cannot_substitute_for_array_contents(self):
        policy = experiment()
        spec = policy["experiments"]["trial.json"]
        expected = hashlib.sha256(b'[[115],[125]]').hexdigest()
        spec["groups"][0]["expect"]["values"] = {"json_sha256": expected}
        trial_checks.validate(policy)
        record = measurement()
        for r in record["observations"][:2]:
            r.update(values=[[115], [125]], digest=expected)
        self.assertTrue(trial_checks.evaluate(record, spec)["accepted"])
        record["observations"][0]["values"].reverse()
        self.assertFalse(trial_checks.evaluate(record, spec)["accepted"])
        del record["observations"][0]["values"]
        self.assertFalse(trial_checks.evaluate(record, spec)["accepted"])
        spec["groups"][0]["expect"]["values"] = {"json_sha256": "not-a-digest"}
        with self.assertRaises(ValueError):
            trial_checks.validate(policy)

    def test_bad_rules_fail_closed(self):
        for patch in ({"count": True}, {"expec": {}}, {"expect": {"v": {"type": "number"}}},
                      {"expect": {}}, {"where": {"status": "error"}}):
            policy = experiment()
            policy["experiments"]["trial.json"]["groups"][0].update(patch)
            with self.assertRaises(ValueError):
                trial_checks.validate(policy)

    def test_policy_digest_rejects_non_finite_numbers(self):
        with self.assertRaises(ValueError):
            trials.policy_digest({"v": float("nan")})

    def test_plan_display_names(self):
        for name in ("display_name", "displayName"):
            self.assertEqual(trial_checks.field({"plan": [{name: "Scan"}]}, "plan.0.displayName"), "Scan")
        self.assertIs(trial_checks.field({"plan": [{"name": "Scan"}]}, "plan.０.name"),
                      trial_checks.MISSING)
        record = {"plan": [{"displayName": "Scan", "display_name": "Sort"}]}
        self.assertIs(trial_checks.field(record, "plan.0.displayName"), trial_checks.MISSING)
        self.assertIs(trial_checks.field({"display_name": "Scan"}, "displayName"), trial_checks.MISSING)


class Scheduler(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "waves"
        self.source = trials.Captured(self.root)
        self.info = dict(id="p", coordinator="c", status="ACTIVE", children=[])
        self.queue = dict(project="p", batch="check", workers=["a", "b"], parallelism=2,
                          common="Run on disposable Omni", jobs=[
                              dict(artifact=f"{i}.json", task=f"Measure {i}",
                                   check=experiment()["experiments"]["trial.json"]) for i in range(4)])
        self.snapshot("a", "old-a")
        self.snapshot("b", "old-b")

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value))

    def snapshot(self, worker, run, status="FINISHED", result=None):
        children = [x for x in self.info["children"] if x["id"] != worker]
        agent = dict(id=worker, latestRunId=run, status="IDLE")
        self.info["children"] = children + [agent]
        self.write("project.json", self.info)
        self.write(f"agent-{worker}.json", agent)
        self.write(f"times-{worker}-{run}.json", dict(detail=dict(
            id=run, agentId=worker, updatedAt="2026-12-17T00:00:00.009Z", status=status,
            result=result)))

    def reserve(self):
        return batch.reserve(self.source, self.queue, self.folder)

    def test_reuse_only_when_finished_and_receipted(self):
        self.assertEqual(self.reserve()["reserved"], 2)
        self.assertEqual(self.reserve(), {"reserved": 0, "remaining": 2})
        for status in ["WAITING_FOR_BACKGROUND_WORK", "EXPIRED", "RUNNING", "FINISHED"]:
            self.snapshot("b", "new-b", status, "a" * 64 + "  unrelated.json")
            self.assertEqual(self.reserve()["reserved"], 0)
        self.snapshot("b", "new-b", result="a" * 64 + "  1.json")
        second = self.reserve()
        self.assertEqual(second["reserved"], 1)
        manifest = trials.read_object((self.folder / second["wave"]).read_bytes())
        self.assertEqual(manifest["jobs"][0], dict(agent="b", previous_run="new-b",
                                                  task="Measure 2", artifact="2.json"))
        self.assertEqual(self.reserve()["reserved"], 0)
        self.snapshot("a", "new-a", result="b" * 64 + "  0.json")
        self.assertEqual(self.reserve()["reserved"], 1)
        self.assertEqual(self.reserve()["remaining"], 0)

    def test_concurrent_work_and_missing_fields(self):
        self.write("agent-a.json", dict(id="a", lifecycle="IDLE", latestRunId="old-a",
                                        status="FINISHED", activeRunIds=["elsewhere"]))
        self.write("agent-b.json", dict(id="b", status="IDLE", latestRunId="other"))
        self.assertEqual(self.reserve()["reserved"], 0)
        self.snapshot("b", "new-b")
        self.write("times-b-new-b.json", dict(detail=dict(id="new-b", agentId="b", status="FINISHED")))
        self.assertEqual(self.reserve()["reserved"], 0)
        self.snapshot("b", "new-b")
        self.write("agent-b.json", dict(id="b", status="FINISHED", lifecycle="IDLE",
                                        latestRunId="new-b", activeRunIds=[]))
        self.assertEqual(self.reserve()["reserved"], 1)

    def test_conflicting_activity_signals_block_dispatch(self):
        self.write("agent-a.json", dict(id="a", status="RUNNING", lifecycle="IDLE",
                                        latestRunId="old-a", activeRunIds=[]))
        self.write("agent-b.json", dict(id="b", status="IDLE", latestRunId="old-b",
                                        activeRunIds=["new-b"]))
        self.assertEqual(self.reserve()["reserved"], 0)
        self.assertFalse(list(self.folder.iterdir()))

    def test_reserved_prompt_requires_fresh_snapshot(self):
        first = self.reserve()
        wave = trials.read_object((self.folder / first["wave"]).read_bytes())
        project = trials.inventory(self.source, "p")
        self.assertIn("a writes 0.json", trials.prepare(project, wave, source=self.source))
        self.snapshot("a", "later")
        for state in (project, trials.inventory(self.source, "p")):
            with self.assertRaisesRegex(ValueError, "stale reservation"):
                trials.prepare(state, wave, source=self.source)

    def test_frozen_queue_and_journal(self):
        self.queue["parallelism"] = 1
        self.assertEqual(self.reserve()["reserved"], 1)
        self.assertEqual(self.reserve()["reserved"], 0)  # b is idle but capacity is reserved.
        self.queue["parallelism"] = 2
        with self.assertRaises(trials.TrialError):
            self.reserve()
        self.queue["parallelism"] = 1
        target = self.folder / "wave-1.json"
        data = json.loads(target.read_bytes())
        data["jobs"][0]["task"] = "changed"
        target.write_text(json.dumps(data))
        with self.assertRaises(trials.TrialError):
            self.reserve()
        target.write_text("{")
        with self.assertRaises(ValueError):
            self.reserve()

    def test_unexpected_journal_entry_stops_reservation(self):
        self.reserve()
        (self.folder / ".DS_Store").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "journal"):
            self.reserve()
        self.assertFalse((self.folder / "wave-2.json").exists())

    def test_bad_inputs_never_reserve(self):
        for spec in [dict(parallelism=True), dict(parallelism=0), dict(workers=["a", "x"]),
                     dict(workers=["a", "a"]), dict(extra=True),
                     dict(jobs=[self.queue["jobs"][0]] * 2)]:
            with self.assertRaises(ValueError):
                batch.reserve(self.source, dict(self.queue, **spec), self.folder)
        self.assertFalse(self.folder.exists())


class Measurement(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = trials.Captured(self.root)
        pins = collection(self.root, measurement())
        self.assessment = trials.verify(pins, self.root, policy=experiment())
        self.assessment["checked_at"] = "2026-12-17T00:01:12Z"
        self.manifest = dict(pins, submitted_at="2026-12-17T00:00:00Z", policy=experiment(),
                             coordinators=[dict(agent="lead", run="turn")])
        self.write("project.json", dict(id="project", status="ACTIVE", coordinator="lead",
                                        children=[dict(id="worker", status="ACTIVE")]))
        for agent, run in [("lead", "turn"), ("worker", "run-1")]:
            self.write(f"times-{agent}-{run}.json", dict(detail=dict(
                id=run, agentId=agent, status="FINISHED", durationMs=1400,
                createdAt="2026-12-17T00:00:10.000000001Z", updatedAt="2026-12-17T00:00:17.5Z")))
            self.write(f"usage-{agent}-{run}.json", dict(runs=[dict(
                runId=run, usage=dict(totalTokens=4), cost=dict(rawCostCents=0.125, chargedCents=0))]))

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data))

    def report(self):
        return batch.summarize(self.source, self.manifest, self.assessment)

    def test_timings_include_coordination_and_review(self):
        result = self.report()
        self.assertEqual(result["seconds_to_acceptance"], 72)
        self.assertEqual(result["runs"][0]["seconds_from_update_to_check"], 54.5)
        self.assertEqual(result["totals"]["duration_ms"], 2800)
        self.assertEqual(result["totals"]["tokens"], 8)
        self.assertEqual(result["totals"]["charged_cents"], 0)
        self.assertEqual(result["totals"]["raw_cents"], 0.25)
        self.assertTrue(result["includes_coordinator"])

    def test_measure_distinguishes_missing_duration_from_reported_zero(self):
        # The SDK reports zero in both cases. Only the worker needs a raw read.
        worker = self.source.run("worker", "run-1")
        coordinator = self.source.run("lead", "turn")
        del worker["durationMs"]
        for raw, reported, total in (({}, 1, None), ({"durationMs": 0}, 2, 1400)):
            with self.subTest(raw=raw):
                live = trials.Live("fake", None, None)
                live.project = self.source.project
                live.usage = self.source.usage
                live.run = Mock(side_effect=[dict(worker, durationMs=0), coordinator])
                live.reference.run = Mock(return_value={**worker, **raw})

                report = batch.summarize(live, self.manifest, self.assessment)
                self.assertEqual(report["runs"][0]["duration_ms"], raw.get("durationMs"))
                self.assertEqual(report["totals"]["duration_ms_reported"], reported)
                self.assertEqual(report["totals"]["duration_ms"], total)
                live.reference.run.assert_called_once_with("worker", "run-1")

    def test_disjoint_checks_preserve_each_acceptance_time(self):
        pin = dict(self.manifest["jobs"][0], run="run-2", artifact="later.json")
        self.manifest["jobs"].append(pin)
        rules = self.manifest["policy"]["experiments"]
        rules["later.json"] = rules["trial.json"]
        self.write("times-worker-run-2.json", dict(detail=dict(
            id="run-2", agentId="worker", status="FINISHED", durationMs=3100,
            createdAt="2026-12-17T00:01:15Z", updatedAt="2026-12-17T00:01:25Z")))
        next_report = dict(self.assessment, checked_at="2026-12-17T00:01:30Z",
                           decisions=[{**self.assessment["decisions"][0], **pin}],
                           policy_sha256=trials.policy_digest({"version": 1, "experiments":
                                                              {"later.json": rules["later.json"]}}))
        result = batch.summarize(self.source, self.manifest, next_report, self.assessment)
        self.assertEqual(result["seconds_to_acceptance"], 90)
        self.assertEqual(result["seconds_to_last_worker_update"], 85)
        self.assertEqual(result["seconds_after_workers_to_check"], 5)
        self.assertEqual([r["seconds_from_update_to_check"] for r in result["runs"][:2]], [54.5, 5])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.report()
        with self.assertRaisesRegex(ValueError, "repeated"):
            batch.summarize(self.source, self.manifest, self.assessment, self.assessment)
        for change in (dict(checked_at="2026-12-17T00:01:24Z"),
                       dict(policy_sha256=self.assessment["policy_sha256"])):
            with self.assertRaises(ValueError):
                batch.summarize(self.source, self.manifest, self.assessment, dict(next_report, **change))

    def test_delayed_usage_does_not_move_the_saved_check(self):
        before = self.report()
        self.write("usage-worker-run-1.json", dict(runs=[dict(
            runId="run-1", usage=dict(totalTokens=9), cost=dict(rawCostCents=0.25, chargedCents=0))]))
        after = self.report()
        self.assertEqual(after["checked_at"], before["checked_at"])
        self.assertEqual(after["seconds_to_acceptance"], before["seconds_to_acceptance"])
        self.assertEqual(after["totals"]["tokens"], 13)
        self.assertEqual(after["totals"]["raw_cents"], 0.375)
        self.assertEqual(after["totals"]["charged_cents"], 0)

    def test_rejected_evidence_still_costs_time_and_usage(self):
        self.assessment["decisions"][0].update(accepted=False, issues={"bad": 1})
        self.assessment["accepted"] = 0
        result = self.report()
        self.assertEqual(result["seconds_to_check"], 72)
        self.assertIsNone(result["seconds_to_acceptance"])
        self.assertEqual(result["totals"]["raw_cents"], 0.25)

    def test_incomplete_usage_never_means_free(self):
        path = "usage-lead-turn.json"
        for data in (None, dict(runs=[]), dict(runs=[{"runId": "wrong"}]),
                     dict(runs=[dict(runId="turn", usage=dict(totalTokens=0))]),
                     dict(runs=[dict(runId="turn", usage=dict(totalTokens=True))])):
            if data is None:
                (self.root / path).unlink()
            else:
                self.write(path, data)
            result = self.report()
            self.assertIsNone(result["totals"]["charged_cents"])
            self.assertEqual(result["totals"]["raw_cents_reported"], 1)

    def test_malformed_cost_is_not_a_missing_field(self):
        for cost in (0, False, [], ""):
            with self.subTest(cost=cost):
                entry = dict(runId="turn", usage=dict(totalTokens=5), cost=cost)
                with self.assertRaisesRegex(ValueError, "invalid cost"):
                    batch.usage_for_run(dict(runs=[entry]), "turn")

    def test_usage_only_for_the_pinned_cloud_run(self):
        client = Mock()
        context = MagicMock()
        client.agents.resume.return_value = context
        handle = context.__enter__.return_value
        handle.get_usage.return_value.to_json.return_value = {"runs": []}
        live = trials.Live("fake", client, None)
        self.assertEqual(live.usage("bc-test", "turn"), {"runs": []})
        handle.get_usage.assert_called_once_with(run_id="turn")
        handle.get_usage.side_effect = RuntimeError("provider private error")
        with self.assertRaisesRegex(trials.TrialError, "^usage unavailable$"):
            live.usage("bc-test", "turn")
        with self.assertRaisesRegex(ValueError, "cloud agent"):
            live.usage("local", "turn")

    def test_misleading_inputs(self):
        for bad in ("missing", "2026-12-17T00:01:13Z", "2026-12-17T00:00:00"):
            with self.assertRaises(ValueError):
                batch.summarize(self.source, dict(self.manifest, submitted_at=bad), self.assessment)
        for invalid in ({"project": "other"}, {"verified": 0}, {"policy_sha256": "0" * 64}):
            with self.assertRaises(ValueError):
                batch.summarize(self.source, self.manifest, dict(self.assessment, **invalid))
        self.manifest["coordinators"].append(dict(agent="lead", run="turn"))
        with self.assertRaisesRegex(ValueError, "duplicate billed"):
            self.report()
        self.manifest["jobs"][0]["run"] = "stale"
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            self.report()


class OmniControls(unittest.TestCase):
    def test_split_needs_consecutive_samples(self):
        sample = Mock(side_effect=[2, 1, 2, 2])
        with patch.object(omni.time, "sleep"):
            self.assertEqual(omni.split_barrier(sample, 2, 5), {"consecutive": 2, "ranges": 2})
            self.assertEqual(sample.call_count, 4)
            with self.assertRaises(TimeoutError):
                omni.split_barrier(sample, 2, 0)

    def test_pinned_manual_package(self):
        probe = object.__new__(omni.OmniProbe)
        probe.ddl = Mock()
        before = [["analyze_prior", False]]
        after = before + [["auto_1", True], ["analyze_2", True]]
        probe.read = Mock(side_effect=[before, after, [["analyze_2", False]]])
        self.assertEqual(probe.analyze(), "analyze_2")
        self.assertIn("ALTER STATISTICS analyze_2", probe.ddl.call_args.args[0])
        for invalid in [before, before + [["auto_1", False]], after + [["analyze_3", True]]]:
            probe.read = Mock(side_effect=[before, invalid])
            with self.assertRaises(ValueError):
                probe.analyze()
        probe.read = Mock(side_effect=[before, after, after])
        with self.assertRaises(ValueError):
            probe.analyze()

    def test_compaction_follows_exact_operation(self):
        name = "instances/default/databases/sample/operations/op"

        def op(done, kind="CompactDatabaseMetadata", name=name, error=False):
            return SimpleNamespace(name=name, done=done, HasField=lambda _: error,
                                   metadata=SimpleNamespace(type_url="db." + kind))

        fetch = Mock(side_effect=[op(False), op(True, name="projects/default/" + name)])
        with patch.object(omni.time, "sleep"):
            self.assertTrue(omni.wait_for_operation(name, fetch, 10, compact=True)["done"])
        for response in [op(True, "Unrelated"), op(True, name="wrong"), op(True, error=True)]:
            with self.assertRaises(ValueError):
                omni.wait_for_operation(name, Mock(return_value=response), 10, compact=True)
        with self.assertRaises(TimeoutError):
            omni.wait_for_operation(name, fetch, 0)

    def test_reject_untrusted_targets_before_importing_the_client(self):
        for port, db in [(True, "userdb"), (65536, "userdb"), ("example.com", "userdb"),
                         (8080, "other/db")]:
            with self.assertRaises(ValueError):
                omni.OmniProbe(port, db)
        probe = object.__new__(omni.OmniProbe)
        for table, cuts in [("People;UPDATE", [5]), ("People", [2, 1]), ("People", [True])]:
            with self.assertRaises(ValueError):
                probe.split(table, cuts, 100, "analyze_fixture")


if __name__ == "__main__":
    unittest.main()
