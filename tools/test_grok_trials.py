"""Exercise the research workflow offline. No API key, service, or database required."""
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

import grok_trials as trials


def encoded(value):
    return json.dumps(value).encode()


class Trials(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.target = self.root / "verified"
        self.source = trials.Captured(self.root)
        self.info = dict(id="project", coordinator="lead", status="ACTIVE", children=[
            dict(id="worker", status="IDLE", latestRunId="later"),
        ])
        self.write("project.json", self.info)
        self.project = trials.inventory(self.source, "project")
        self.job = dict(agent="worker", run="earlier", artifact="trial.json")
        self.raw = b'{"rows":42}\n'
        self.digest = sha256(self.raw).hexdigest()
        self.pin = dict(self.job, sha256=self.digest)
        self.message = self.digest + "  trial.json"
        self.record(self.message)

    def write(self, name, data):
        (self.root / name).write_bytes(encoded(data))

    def record(self, text, content=None, **changes):
        detail = dict(agentId="worker", id="earlier", status="FINISHED")
        detail.update(changes)
        self.write("times-worker-earlier.json", dict(detail=detail))
        self.write("result-worker-earlier.json", dict(result=text))
        (self.root / "measurement-trial.json").write_bytes(self.raw if content is None else content)

    def test_prepare_has_no_dispatch(self):
        job = dict(self.job, task="Count rows")
        manifest = dict(common="Report counts.", jobs=[job], request_id="sample")
        prompt = trials.prepare(self.project, manifest)
        self.assertIn("worker writes trial.json\nCount rows", prompt)
        self.assertIn("sample", prompt)
        for change in [dict(agent="lead"), dict(artifact="../trial.json"), dict(artifact="Receipts.json")]:
            with self.assertRaises(ValueError):
                trials.prepare(self.project, dict(manifest, jobs=[dict(job, **change)]))
        for jobs in [[], [job, dict(job, artifact="other.json")], [job, job]]:
            with self.assertRaises(ValueError):
                trials.prepare(self.project, dict(manifest, jobs=jobs))
        self.project["workers"]["worker"]["status"] = "ACTIVE"
        with self.assertRaises(ValueError):
            trials.prepare(self.project, manifest)

    def test_wrong_or_partial_inventory(self):
        for change in [dict(id="unexpected"), dict(truncated=True), dict(children=self.info["children"] * 2)]:
            self.write("project.json", dict(self.info, **change))
            with self.assertRaises(ValueError):
                trials.inventory(self.source, "project")

    def test_pinned_earlier_run_and_legacy_receipt(self):
        self.record("**Artifact:** `trial.json`  \n**Bytes:** 12  \n**SHA-256:** `" + self.digest + "`")
        resolved = trials.resolve(self.source, self.project, [self.job])
        self.assertEqual(resolved, {"project": "project", "jobs": [self.pin]})
        index = trials.collect(self.source, self.project, resolved["jobs"], self.target)
        self.assertEqual(index["receipts"], [dict(self.pin, bytes=len(self.raw))])
        self.assertEqual((self.target / "trial.json").read_bytes(), self.raw)
        self.assertEqual(json.loads((self.target / "receipts.json").read_bytes()), index)
        with self.assertRaises(ValueError):
            trials.collect(self.source, self.project, [self.pin], self.target)

    def test_saved_batch_no_api_responses_needed(self):
        trials.collect(self.source, self.project, [self.pin], self.target)
        pins = {"project": "project", "jobs": [self.pin]}
        self.assertEqual(trials.verify(pins, self.target),
                         {"project": "project", "verified": 1, "bytes": len(self.raw)})
        for wrong in (dict(pins, project="other"), dict(pins, jobs=[dict(self.pin, run="later")]),
                      dict(pins, jobs=[dict(self.pin, sha256="0" * 64)]), dict(pins, jobs=[])):
            with self.assertRaises(ValueError):
                trials.verify(wrong, self.target)
        extra = self.target / "unverified.json"
        extra.write_bytes(self.raw)
        with self.assertRaises(ValueError):
            trials.verify(pins, self.target)
        extra.unlink()
        (self.target / "trial.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            trials.verify(pins, self.target)

    def test_saved_batch_rejects_swapped_receipt(self):
        trials.collect(self.source, self.project, [self.pin], self.target)
        pins = {"project": "project", "jobs": [self.pin]}
        receipt = self.target / "receipts.json"
        index = json.loads(receipt.read_bytes())
        index["receipts"][0]["agent"] = "different"
        receipt.write_bytes(encoded(index))
        with self.assertRaises(ValueError):
            trials.verify(pins, self.target)

    def test_no_partial_results_on_failure(self):
        for change in [dict(agentId="wrong"), dict(status="ACTIVE"), dict(id="later")]:
            self.record(self.message, **change)
            with self.assertRaises(ValueError):
                trials.collect(self.source, self.project, [self.pin], self.target)
        for message in [None, "trial.json\n" + self.digest + "  other.json",
                        self.message + ".old", self.message + "\n" + "0" * 64 + "  trial.json"]:
            self.record(message)
            with self.assertRaises(ValueError):
                trials.resolve(self.source, self.project, [self.job])
        self.record(self.message, b"{}")
        with self.assertRaises(ValueError):
            trials.collect(self.source, self.project, [self.pin], self.target)
        self.record(self.message)
        with self.assertRaises(ValueError):
            trials.collect(self.source, self.project, [self.pin, dict(self.pin, artifact="bad.json")], self.target)
        self.assertFalse(self.target.exists())
        self.assertFalse(any(p.is_dir() for p in self.root.iterdir()))

        # A second collector reserves the path while the download runs.
        def competing_download(agent, name):
            self.target.mkdir()
            return self.raw

        with patch.object(self.source, "artifact", side_effect=competing_download):
            with self.assertRaisesRegex(trials.TrialError, "destination exists"):
                trials.collect(self.source, self.project, [self.pin], self.target)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_pending_results(self):
        for state in ("RUNNING", "FINISHED"):
            self.record(None, status=state)
            (self.root / "result-worker-earlier.json").unlink()
            row, = trials.status(self.source, self.project, [self.job])["runs"]
            self.assertEqual(row["status"], state)
            self.assertFalse(row["has_result"])
            with self.assertRaises(ValueError):
                trials.resolve(self.source, self.project, [self.job])

        self.record("  ")
        row, = trials.status(self.source, self.project, [self.job])["runs"]
        self.assertFalse(row["has_result"])

    def test_image_digest_is_not_the_artifact(self):
        self.record("Image digest sha256:" + "1" * 64 + "\n```\n" + self.message + "\n```")
        self.assertEqual(trials.resolve(self.source, self.project, [self.job])["jobs"], [self.pin])
        with self.assertRaises(ValueError):
            trials.resolve(self.source, self.project, [dict(self.pin, sha256="1" * 64)])
        with self.assertRaises(ValueError):
            trials.collect(self.source, self.project, [dict(self.pin, sha256="1" * 64)], self.target)

    def test_size_limit_and_duplicate_names(self):
        with self.assertRaises(ValueError):
            trials.read_object(b"{}" + b" " * trials.MAX_BYTES)
        for name in ("TRIAL.json", "receipts.json", "/tmp/x.json", "trial..json/other.json"):
            with self.assertRaises(ValueError):
                list(trials.assignments(self.project, [self.job, dict(self.job, artifact=name)]))

    def test_bad_artifact_even_with_matching_hash(self):
        for raw in [b'{"a":1,"a":2}', b'{"v":NaN}', b'{"v":1e999}', b"[]", b""]:
            digest = sha256(raw).hexdigest()
            self.record(digest + "  trial.json", raw)
            with self.assertRaises(ValueError):
                trials.collect(self.source, self.project, [dict(self.pin, sha256=digest)], self.target)
        self.assertFalse(self.target.exists())


class LiveTests(unittest.TestCase):
    """Keep the live SDK contract testable without a package, credentials or a server."""

    def setUp(self):
        self.blob = b'{"rows":42}\n'
        self.job = dict(agent="bc-worker", run="earlier", artifact="trial.json")
        self.pin = dict(self.job, sha256=sha256(self.blob).hexdigest())
        self.row = dict(id="bc-worker", status="IDLE", latestRunId="later")
        self.detail = SimpleNamespace(id="earlier", agent_id="bc-worker", status="finished",
                                      result=self.pin["sha256"] + "  trial.json")
        self.projects = Mock(spec=["get", "list_agents"])
        self.projects.get.return_value = SimpleNamespace(
            id="project", status="ACTIVE", coordinator_agent_id="lead")
        self.projects.list_agents.return_value = SimpleNamespace(
            items=[SimpleNamespace(agent_id="bc-worker")], next_cursor=None)
        self.agents = Mock(spec=["get_run", "resume"])
        self.agents.get_run.return_value = self.detail
        self.handle = Mock(spec=["list_artifacts"])
        self.handle.list_artifacts.return_value = [SimpleNamespace(path="results/x&y/trial.json")]
        self.agents.resume.return_value = nullcontext(self.handle)
        self.client = SimpleNamespace(agents=self.agents)
        self.fetch = Mock(side_effect=AssertionError("unexpected HTTP request"))
        self.source = trials.Live("fake", self.client, self.projects, self.fetch)
        self.headers = {"Authorization": "Bearer fake"}
        self.project = trials.inventory(self.source, "project", lifecycle=False)

    def test_inventory_reads_lifecycle_and_latest_run_from_rest(self):
        self.fetch.side_effect = [encoded(dict(items=[], nextCursor="p/2")),
                                  encoded(dict(items=[self.row]))]
        project = trials.inventory(self.source, "project")
        self.assertEqual(project["workers"], {"bc-worker": {"status": "IDLE", "latest": "later"}})
        self.assertEqual(self.fetch.call_args_list, [
            call("api.cursor.com", "/v1/projects/project/agents", self.headers),
            call("api.cursor.com", "/v1/projects/project/agents?cursor=p%2F2", self.headers)])
        self.projects.get.assert_called_with("project", api_key="fake", client=self.client)
        self.projects.get.return_value.id = "different"
        with self.assertRaises(trials.TrialError):
            trials.inventory(self.source, "project")

    def test_membership_uses_paged_sdk_ids_only(self):
        page = self.projects.list_agents.return_value
        empty = SimpleNamespace(items=[], next_cursor="p/2")
        self.projects.list_agents.side_effect = [empty, page]
        self.assertIn("bc-worker", trials.inventory(self.source, "project", lifecycle=False)["workers"])
        self.projects.list_agents.assert_called_with("project", cursor="p/2", api_key="fake",
                                                     client=self.client)
        for pages in ([empty, empty], [SimpleNamespace(items=page.items, next_cursor="next"), page]):
            self.projects.list_agents.side_effect = pages
            with self.assertRaises(trials.TrialError):
                trials.inventory(self.source, "project", lifecycle=False)
        self.fetch.assert_not_called()

    def test_one_snapshot_preserves_exact_state_and_times(self):
        for state in ("CREATING", "RUNNING", "WAITING_FOR_BACKGROUND_WORK", "FINISHED",
                      "ERROR", "CANCELLED", "EXPIRED", "FUTURE_STATE"):
            self.fetch.side_effect = [encoded(dict(
                agentId="bc-worker", id="earlier", status=state, createdAt="a", updatedAt="b"))]
            row, = trials.status(self.source, self.project, [self.job])["runs"]
            self.assertEqual(row, dict(self.job, status=state, has_result=False, created="a", updated="b"))
            self.fetch.assert_called_once_with("api.cursor.com", "/v1/agents/bc-worker/runs/earlier",
                                               self.headers)
            self.fetch.reset_mock()
        self.agents.get_run.assert_not_called()

    def test_check_sdk_reports_gaps_without_exposing_inputs(self):
        inventory = encoded(dict(items=[self.row]))
        record = encoded(dict(agentId="bc-worker", id="earlier", status="FINISHED",
                              updatedAt="2026-12-19T00:00:00Z", result="private"))
        self.fetch.side_effect = [inventory, inventory, record, record]
        report = trials.check_sdk(self.source, dict(project="project", jobs=[self.job]))
        self.assertEqual(report, [{"job": 1, "agent_status": "sdk_missing",
                                   "latest_run_id": "sdk_missing", "run_status": "match",
                                   "updated_at": "sdk_missing"}])
        self.agents.get_run.assert_called_once_with("earlier", {
            "agentId": "bc-worker", "runtime": "cloud", "apiKey": "fake"})
        self.agents.resume.assert_not_called()

    def test_check_sdk_separates_stable_differences_and_changes(self):
        sdk_worker, = self.projects.list_agents.return_value.items
        sdk_worker.status, sdk_worker.latest_run_id = "IDLE", "later"
        self.detail.updated_at = "t1"
        listing = dict(items=[self.row])
        record = dict(agentId="bc-worker", id="earlier", status="EXPIRED", updatedAt="t1")
        self.detail.status = "error"
        for other_list, other_run, expect in (
            (listing, record, ("match", "match", "different", "match")),
            (dict(items=[dict(self.row, status="ACTIVE")]), dict(record, updatedAt="t2"),
             ("changed", "changed", "changed", "changed")),
            (listing, dict(record, status="FINISHED"), ("match", "match", "changed", "changed")),
        ):
            self.fetch.side_effect = list(map(encoded, [listing, other_list, record, other_run]))
            row, = trials.check_sdk(self.source, dict(project="project", jobs=[self.job]))
            self.assertEqual(tuple(row[k] for k in
                                   ("agent_status", "latest_run_id", "run_status", "updated_at")), expect)
        self.assertEqual(trials.compare_fields({}, {}, {}, ("latest",)), ["no_reference"])

    def test_check_sdk_missing_run_status_is_not_a_finished_run(self):
        listing = encoded(dict(items=[self.row]))
        record = encoded(dict(agentId="bc-worker", id="earlier", status="FINISHED"))
        self.fetch.side_effect = [listing, listing, record, record]
        self.detail.status = None
        row, = trials.check_sdk(self.source, dict(project="project", jobs=[self.job]))
        self.assertEqual(row["run_status"], "sdk_missing")
        self.assertEqual(row["updated_at"], "no_reference")
        with self.assertRaisesRegex(trials.TrialError, "not finished"):
            trials.receipt(self.source, self.job)

    def test_check_sdk_is_live_only(self):
        argv = ["grok_trials.py", "--captured", "unknown", "check-sdk", "runs.json"]
        with patch.object(sys, "argv", argv), patch.object(sys, "stderr") as err, \
                patch.object(trials, "live_source") as live:
            with self.assertRaises(SystemExit) as raised:
                trials.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("check-sdk requires --live", str(err.write.call_args_list))
        live.assert_not_called()

    def test_check_sdk_rejects_unknown_workers_and_mismatched_runs(self):
        listing = encoded(dict(items=[self.row]))
        self.fetch.side_effect = [listing]
        bad = dict(self.job, agent="other")
        with self.assertRaisesRegex(trials.TrialError, "unknown worker"):
            trials.check_sdk(self.source, dict(project="project", jobs=[bad]))
        self.fetch.side_effect = [listing, listing, encoded(dict(id="later", agentId="bc-worker"))]
        with self.assertRaisesRegex(trials.TrialError, "wrong worker or run"):
            trials.check_sdk(self.source, dict(project="project", jobs=[self.job]))
        self.agents.get_run.assert_not_called()

    def test_sdk_receipt_and_listing_with_bounded_download(self):
        self.fetch.side_effect = [encoded(dict(url="https://files.googleapis.com/trial?temporary=yes")),
                                  self.blob]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "results"
            pins = trials.resolve(self.source, self.project, [self.job])
            self.assertEqual(pins["jobs"], [self.pin])
            trials.collect(self.source, self.project, pins["jobs"], target)
            self.assertEqual((target / "trial.json").read_bytes(), self.blob)
            self.assertEqual(trials.verify(pins, target)["verified"], 1)
        self.agents.get_run.assert_called_with("earlier", {
            "agentId": "bc-worker", "runtime": "cloud", "apiKey": "fake"})
        self.agents.resume.assert_called_once_with("bc-worker", {"apiKey": "fake"})
        self.handle.list_artifacts.assert_called_once_with()
        self.assertEqual(self.fetch.call_args_list, [
            call("api.cursor.com", "/v1/agents/bc-worker/artifacts/download?path=results%2Fx%26y%2Ftrial.json",
                 self.headers),
            call("files.googleapis.com", "/trial?temporary=yes", {})])

    def test_sdk_run_must_match_pin_and_be_finished(self):
        for change in (dict(agent_id="another"), dict(id="later"), dict(status="error"),
                       dict(status="running"), dict(result="")):
            self.agents.get_run.return_value = SimpleNamespace(**{**vars(self.detail), **change})
            with self.assertRaises(trials.TrialError):
                trials.resolve(self.source, self.project, [self.job])
        self.fetch.assert_not_called()

    def test_reject_local_agent_ambiguous_listing_and_invalid_origin(self):
        with self.assertRaises(trials.TrialError):
            self.source.artifact("local", "trial.json")
        self.agents.resume.assert_not_called()
        for paths in ([], ["a/trial.json", "b/trial.json"]):
            self.handle.list_artifacts.return_value = [SimpleNamespace(path=p) for p in paths]
            with self.assertRaises(trials.TrialError):
                self.source.artifact("bc-worker", "trial.json")
        self.fetch.assert_not_called()
        self.handle.list_artifacts.return_value = [SimpleNamespace(path="trial.json")]
        self.fetch.side_effect = [encoded(dict(url="https://files.googleapis.com.example.org/trial"))]
        with self.assertRaises(trials.TrialError):
            self.source.artifact("bc-worker", "trial.json")
        self.fetch.assert_called_once()

    def test_live_errors_are_private_and_do_not_fall_back(self):
        bridge = MagicMock()
        bridge.__enter__.return_value = self.client
        launch = Mock(return_value=bridge)
        sdk = SimpleNamespace(CursorClient=SimpleNamespace(launch_bridge=launch), Project=self.projects)
        self.projects.get.side_effect = RuntimeError("sensitive URL and token")
        with patch.dict(os.environ, CURSOR_API_KEY="fake"), patch.dict(sys.modules, cursor_sdk=sdk):
            with self.assertRaisesRegex(trials.TrialError, r"^Live read failed \(RuntimeError\)$"):
                with trials.live_source() as source:
                    self.assertNotIn("CURSOR_API_KEY", os.environ)
                    source.fetch = self.fetch
                    trials.inventory(source, "project")
        self.fetch.assert_not_called()
        self.assertFalse(launch.call_args.kwargs["allow_api_key_env_fallback"])
        self.assertEqual(launch.call_args.kwargs["max_retries"], 0)
        bridge.__exit__.assert_called_once()
        self.assertFalse(Path(launch.call_args.kwargs["state_root"]).exists())

    def test_missing_sdk_only_affects_live_mode(self):
        with patch.dict(os.environ, CURSOR_API_KEY="fake"), patch.dict(sys.modules, cursor_sdk=None):
            with self.assertRaisesRegex(trials.TrialError, "requires the official cursor-sdk"):
                with trials.live_source():
                    self.fail("missing SDK must not silently use direct HTTP")


if __name__ == "__main__":
    unittest.main()
