"""Reserve the next experiments on idle Project workers. No prompt submission."""
import argparse
import datetime as dt
import json
import math
import sys
from contextlib import nullcontext
from pathlib import Path

import grok_trials as trials
import trial_checks
from grok_trials import TrialError, identifier, instant, read_file, read_object, require


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def available(source, project, worker, previous):
    detail = trials.idle_run(source, project, worker)
    if detail is None:
        return False
    if previous:
        # A reserved prompt may never have been sent, or delivery may be unknown.
        # A stale IDLE state or an unrelated completed run cannot release that slot.
        if previous["previous_run"] == detail["id"]:
            return False
        try:
            trials.receipt_digest(detail, previous["artifact"])
        except TrialError:
            return False
    return True


def expand(queue):
    """Freeze tasks and their measurement checks before any assignment."""
    require(set(queue) == {"project", "batch", "common", "parallelism", "workers", "jobs"},
            "unexpected queue fields")
    identifier(queue["project"])
    identifier(queue["batch"])
    require(isinstance(queue["common"], str) and queue["common"].strip(), "missing common task")
    workers = queue["workers"]
    require(isinstance(workers, list) and workers and len(set(workers)) == len(workers),
            "need distinct allowed workers")
    for worker in workers:
        identifier(worker)
    limit = queue["parallelism"]
    require(type(limit) is int and 0 < limit <= len(workers), "invalid parallelism")
    jobs = queue["jobs"]
    require(isinstance(jobs, list) and jobs, "empty queue")
    require(all(isinstance(job, dict) and set(job) == {"artifact", "task", "check"}
                for job in jobs), "invalid queue entry")
    items = {}
    for job in trials.named_jobs([{**entry, "agent": workers[0]} for entry in jobs]):
        require(isinstance(job["task"], str) and job["task"].strip(), "invalid worker task")
        items[job["artifact"]] = {"task": job["task"], "check": job["check"]}
    trial_checks.validate({"version": 1, "experiments": {k: v["check"] for k, v in items.items()}})
    return items


def reserve(source, queue, folder):
    """Append a private assignment once. A collision or interrupted write stops this batch."""
    pending = expand(queue)
    project = trials.inventory(source, queue["project"])
    require(project["status"] == "ACTIVE", "inactive project")
    workers = queue["workers"]
    require(set(workers) <= project["workers"].keys(), "unknown worker")
    fingerprint = trials.policy_digest(queue)
    folder.mkdir(mode=0o700, exist_ok=True)
    require(folder.is_dir() and not folder.is_symlink(), "need private assignment directory")
    previous = {}
    files = set(folder.iterdir())
    sequence = [folder / f"wave-{i}.json" for i in range(1, len(files) + 1)]
    require(files == set(sequence), "unexpected or missing entry in wave journal")
    for i, path in enumerate(sequence, start=1):
        wave = read_object(read_file(path))
        require(wave["queue_sha256"] == fingerprint and wave["project"] == queue["project"]
                and wave["coordinator"] == project["coordinator"], "changed queue or coordinator")
        require(wave["request_id"] == f'{queue["batch"]}-{i}' and wave["common"] == queue["common"],
                "changed reservation")
        instant(wave["reserved_at"])
        owners = set()
        policy = {"version": 1, "experiments": {}}
        for job in trials.assignments(project, wave["jobs"]):
            name = job["artifact"]
            require(pending and name == next(iter(pending)) and job["agent"] in workers
                    and job["agent"] not in owners and job["task"] == pending[name]["task"],
                    "invalid reservation")
            identifier(job["previous_run"])
            owners.add(job["agent"])
            policy["experiments"][name] = pending.pop(name)["check"]
            previous[job["agent"]] = job
        require(len(owners) <= queue["parallelism"]
                and trials.policy_digest(policy) == trials.policy_digest(wave["policy"]),
                "changed assignment checks")
    if not pending:
        return {"reserved": 0, "remaining": 0}
    free = [w for w in workers if available(source, project, w, previous.get(w))]
    budget = queue["parallelism"] - len(set(previous) - set(free))
    jobs = []
    for worker, artifact in zip(free[:max(0, budget)], pending):
        jobs.append({"artifact": artifact, "task": pending[artifact]["task"],
                     "agent": worker, "previous_run": project["workers"][worker]["latest"]})
    result = {"reserved": len(jobs), "remaining": len(pending) - len(jobs)}
    if not jobs:
        return result
    wave = {"request_id": identifier(f'{queue["batch"]}-{len(files) + 1}'),
            "reserved_at": now(), "project": queue["project"], "coordinator": project["coordinator"],
            "common": queue["common"], "jobs": jobs, "queue_sha256": fingerprint,
            "policy": {"version": 1, "experiments":
                       {job["artifact"]: pending[job["artifact"]]["check"] for job in jobs}}}
    target = folder / f"wave-{len(files)+1}.json"
    payload = json.dumps(wave, indent=2).encode() + b"\n"
    require(len(payload) <= trials.MAX_BYTES, "assignment too large")
    with target.open("xb") as output:
        output.write(payload)
    return {**result, "wave": target.name, "request_id": wave["request_id"]}


def seconds(start, end):
    require(start <= end, "inconsistent event times")
    return round((end - start).total_seconds(), 3)


def usage_for_run(usage, run):
    """Select only this run. Agent lifetime totals may include other projects or turns."""
    entries = usage["runs"]
    require(len(entries) == 1 and entries[0]["runId"] == run, "wrong usage scope")
    record = entries[0]
    cost = record.get("cost")
    if cost is None:
        cost = {}
    require(isinstance(cost, dict), "invalid cost")
    tokens = record["usage"].get("totalTokens")
    require(type(tokens) is int and tokens >= 0, "invalid token count")
    measured = {"tokens": tokens, "raw_cents": cost.get("rawCostCents"),
                "charged_cents": cost.get("chargedCents")}
    for value in measured.values():
        require(value is None or type(value) in (int, float) and math.isfinite(value) and value >= 0,
                "invalid usage")
    return measured


def checked_decisions(manifest, jobs, reports):
    """Join disjoint original checks without moving acceptance time to a later replay."""
    policy = manifest["policy"]
    trial_checks.validate(policy)
    criteria = policy["experiments"]
    require(set(criteria) == {j["artifact"] for j in jobs}, "changed acceptance policy")
    decisions = {}
    for report in reports:
        require(manifest["project"] == report["project"], "assessment project mismatch")
        rows = report["decisions"]
        require(isinstance(rows, list) and rows and type(report["verified"]) is int
                and report["verified"] == len(rows), "incomplete assessment")
        subset = {}
        checked = instant(report["checked_at"])
        for row in rows:
            name = row["artifact"]
            require(name in criteria and name not in decisions, "unknown or repeated assessment")
            require(type(row["accepted"]) is bool and isinstance(row["issues"], dict)
                    and row["accepted"] == (not row["issues"]), "invalid verdict")
            subset[name] = criteria[name]
            decisions[name] = (row, checked)
        require(type(report["accepted"]) is int
                and report["accepted"] == sum(row["accepted"] for row in rows),
                "inconsistent assessment")
        require(trials.policy_digest({**policy, "experiments": subset}) == report["policy_sha256"],
                "changed acceptance policy")
    require(len(decisions) == len(jobs), "incomplete assessment")
    return decisions


def summarize(source, manifest, assessment, *others):
    """Attribute each worker and coordinator once, including rejected trials."""
    project = trials.inventory(source, manifest["project"], lifecycle=False)
    jobs = list(trials.assignments(project, manifest["jobs"]))
    decisions = checked_decisions(manifest, jobs, (assessment, *others))
    accepted = sum(row["accepted"] for row, _ in decisions.values())
    submitted = instant(manifest["submitted_at"])
    last = max(checked for _, checked in decisions.values())
    elapsed = seconds(submitted, last)
    seen = set()
    runs = []
    worker_updates = []
    for index, job in enumerate(jobs + manifest.get("coordinators", [])):
        agent, run = identifier(job["agent"]), identifier(job["run"])
        require(run not in seen, "duplicate billed run")
        seen.add(run)
        row = {"agent": agent, "run": run}
        if index < len(jobs):
            receipt, checked = decisions[job["artifact"]]
            require(all(receipt[k] == job[k] for k in ("agent", "run", "artifact", "sha256")),
                    "assessment pin mismatch")
            row.update(role="worker", artifact=job["artifact"], accepted=receipt["accepted"])
        else:
            require(agent == project["coordinator"], "unexpected coordinator")
            row["role"] = "coordinator"
        detail = trials.run_detail(source, job, snapshot=True)
        require(detail["status"] == "FINISHED", "incomplete run")
        created, updated = instant(detail["createdAt"]), instant(detail["updatedAt"])
        row.update(created=detail["createdAt"], updated=detail["updatedAt"],
                   seconds_to_last_update=seconds(created, updated),
                   seconds_to_start=seconds(submitted, created))
        if row["role"] == "worker":
            worker_updates.append(updated)
            row["checked_at"] = checked.isoformat()
            row["seconds_from_update_to_check"] = seconds(updated, checked)
        duration = detail.get("durationMs")
        require(duration is None or type(duration) is int and duration >= 0, "invalid duration")
        row["duration_ms"] = duration
        try:
            row.update(usage_for_run(source.usage(agent, run), run))
        except (OSError, TrialError, ValueError, TypeError, AttributeError, KeyError, IndexError):
            # A missing export or malformed response cannot turn into a free run.
            row.update(tokens=None, raw_cents=None, charged_cents=None, usage_unavailable=True)
        runs.append(row)
    totals = {}
    for key in ("tokens", "charged_cents", "raw_cents", "duration_ms"):
        items = [r[key] for r in runs if r[key] is not None]
        totals[key] = sum(items) if len(items) == len(runs) else None
        totals[key + "_reported"] = len(items)
    return {"project": project["project"], "runs": runs, "totals": totals, "observed_at": now(),
            "includes_coordinator": len(runs) > len(jobs), "submitted_at": manifest["submitted_at"],
            "seconds_to_last_worker_update": seconds(submitted, max(worker_updates)),
            "seconds_after_workers_to_check": seconds(max(worker_updates), last),
            "checked_at": last.isoformat(), "seconds_to_check": elapsed,
            "seconds_to_acceptance": elapsed if accepted == len(jobs) else None, "accepted": accepted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--captured", type=Path)
    inputs.add_argument("--live", action="store_true")
    commands = parser.add_subparsers(dest="action", required=True)
    next_wave = commands.add_parser("reserve", help="write the next request, never submit it")
    next_wave.add_argument("queue", type=Path)
    next_wave.add_argument("journal", type=Path)
    account = commands.add_parser("measure", help="time to acceptance and provider usage for specific runs")
    account.add_argument("manifest", type=Path)
    account.add_argument("assessment", type=Path, nargs="+")
    args = parser.parse_args()
    context = trials.live_source() if args.live else nullcontext(trials.Captured(args.captured))
    with context as source:
        if args.action == "reserve":
            result = reserve(source, read_object(read_file(args.queue)), args.journal)
        elif args.action == "measure":
            result = summarize(source, read_object(read_file(args.manifest)),
                               *(read_object(read_file(path)) for path in args.assessment))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except TrialError as exc:
        sys.exit(f"Batch operation failed. {exc}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        sys.exit(f"Batch operation failed ({type(exc).__name__}). Check inputs and retained state.")
