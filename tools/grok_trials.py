"""Prepare research requests and verify JSON measurements from an existing Grok Build Project.

Only --live reads from Grok Build. The coordinator owns dispatch.
Keep all manifests, captures, and outputs outside the published evidence tree.
"""
import argparse
from contextlib import contextmanager, nullcontext
import datetime as dt
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlencode, urlsplit

MAX_BYTES = 8_000_000
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,118}\.json")
SHA = re.compile(r"[0-9a-f]{64}")


class TrialError(ValueError):
    """Only fixed messages and already validated filenames are safe to print."""


def require(condition, reason):
    if not condition:
        raise TrialError(reason)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,126}", value),
            "invalid identifier")
    return value


def read_object(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result

    def invalid_number(_):
        raise ValueError("non-finite number")

    def finite_number(token):
        number = float(token)
        require(math.isfinite(number), "non-finite number")
        return number

    require(len(raw) <= MAX_BYTES, "file too large")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number,
                      parse_float=finite_number)
    require(isinstance(data, dict), "expected a JSON object")
    return data


def read_file(path):
    require(not path.is_symlink() and path.is_file(), "expected regular file")
    with path.open("rb") as stream:
        return stream.read(MAX_BYTES + 1)


def get(host, path, headers):
    """No redirects or ambient credentials, including on the signed download."""
    conn = http.client.HTTPSConnection(host, timeout=30)
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        require(response.status == 200, f"HTTP {response.status}")
        raw = response.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, "oversize response")
        return raw
    finally:
        conn.close()


def pages(fetch_page):
    """Follow short and empty pages, with the same bounds for both interfaces."""
    cursor = None
    seen = set()
    while True:
        rows, cursor = fetch_page(cursor)
        require(isinstance(rows, list), "invalid page")
        yield from rows
        if cursor is None or cursor == "":
            return
        require(isinstance(cursor, str) and cursor not in seen and len(seen) < 99,
                "incomplete pagination")
        seen.add(cursor)


@contextmanager
def live_source():
    # Keep offline replay independent of both the SDK and the user's credentials.
    key = os.environ.pop("CURSOR_API_KEY", None)
    require(key and key.isascii() and key.isprintable(), "missing or invalid process credential")
    try:
        import cursor_sdk
    except ImportError:
        raise TrialError("--live requires the official cursor-sdk (tested with 1.6.1)") from None

    try:
        with tempfile.TemporaryDirectory() as workspace:
            with cursor_sdk.CursorClient.launch_bridge(
                workspace=workspace, state_root=workspace, client_timeout=30,
                max_retries=0, allow_api_key_env_fallback=False,
            ) as client:
                yield Live(key, client, cursor_sdk.Project)
    except TrialError:
        raise
    except Exception as exc:
        # Provider exceptions can include credentials, signed URLs or private output.
        raise TrialError(f"Live read failed ({type(exc).__name__})") from None


class Live:
    """Read existing Project data. Never retry an SDK failure through REST."""
    def __init__(self, key, client, projects, fetch=get):
        self.key = key
        self.client = client
        self.projects = projects
        self.fetch = fetch

    def api(self, path):
        return read_object(self.fetch("api.cursor.com", "/v1/" + path,
                                      {"Authorization": "Bearer " + self.key}))

    def project(self, project_id, *, lifecycle=True):
        identifier(project_id)
        info = self.projects.get(project_id, api_key=self.key, client=self.client)
        require(info.id == project_id, "unexpected project")

        def fetch_page(cursor):
            if lifecycle:
                # Always ask REST for lifecycle fields. SDKAgentInfo 1.6.1
                # drops IDLE/ACTIVE and latestRunId (DESIGN.md, forum 181080).
                query = "?" + urlencode({"cursor": cursor}) if cursor else ""
                page = self.api(f"projects/{project_id}/agents" + query)
                return page["items"], page.get("nextCursor")
            page = self.projects.list_agents(project_id, api_key=self.key,
                                             client=self.client, cursor=cursor)
            # Only IDs are authoritative on this path. The extra fields are
            # for check-sdk only, including on a future SDK with richer data.
            return [{"id": a.agent_id, "status": getattr(a, "status", None),
                     "latestRunId": getattr(a, "latest_run_id", None)}
                    for a in page.items], page.next_cursor

        return {"id": info.id, "coordinator": info.coordinator_agent_id,
                "status": info.status, "children": list(pages(fetch_page))}

    def agent(self, agent):
        return self.api(f"agents/{identifier(agent)}")

    def run(self, agent, run, *, snapshot=False):
        identifier(agent)
        identifier(run)
        if snapshot:
            # Keep updatedAt and the raw state together (DESIGN.md, forum
            # 181080 and 181081). No status inference from agent idle time.
            # Combining two reads can pair a final status with an earlier result.
            return self.api(f"agents/{agent}/runs/{run}")
        detail = self.client.agents.get_run(run, {
            "runtime": "cloud", "agentId": agent, "apiKey": self.key,
        })
        state = getattr(detail, "status", None)
        record = {"agentId": detail.agent_id, "id": detail.id,
                  "status": state.upper() if isinstance(state, str) else None,
                  "result": detail.result}
        if getattr(detail, "updated_at", None) is not None:
            record["updatedAt"] = detail.updated_at
        return record

    def usage(self, agent, run):
        require(identifier(agent).startswith("bc-"), "expected cloud agent")
        identifier(run)
        try:
            with self.client.agents.resume(agent, {"apiKey": self.key}) as handle:
                return handle.get_usage(run_id=run).to_json()
        except Exception:
            # Usage can lag behind a finished run. Keep its cost unknown, and
            # never copy provider diagnostics into an accounting report.
            raise TrialError("usage unavailable") from None

    def artifact(self, agent, name):
        # resume() routes non-bc- identifiers to a local agent. Only reattach
        # to a cloud worker already associated with this Project.
        require(identifier(agent).startswith("bc-"), "expected a cloud worker")
        with self.client.agents.resume(agent, {"apiKey": self.key}) as handle:
            matches = [a.path for a in handle.list_artifacts() if a.path.split("/")[-1] == name]
        require(len(matches) == 1, "missing or ambiguous artifact")
        # download_artifact() returns materialized bytes. We need to validate
        # the signed origin before following it and bound the read itself.
        path = f"agents/{agent}/artifacts"
        url = self.api(path + "/download?" + urlencode({"path": matches[0]}))["url"]
        dest = urlsplit(url)
        require(dest.scheme == "https" and dest.port in (None, 443) and dest.hostname
                and dest.hostname.endswith((".amazonaws.com", ".googleapis.com",
                                            ".cursor.com", ".r2.cloudflarestorage.com"))
                and dest.username is None and dest.password is None and not dest.fragment,
                "unexpected download origin")
        return self.fetch(dest.hostname, dest.path + ("?" + dest.query if dest.query else ""), {})


class Captured:
    """Replay an inventory, run details, result texts and files exported by a private client."""
    def __init__(self, folder):
        self.folder = folder

    def project(self, project_id, *, lifecycle=True):
        return read_object(read_file(self.folder / "project.json"))

    def agent(self, agent):
        raw = read_object(read_file(self.folder / f"agent-{identifier(agent)}.json"))
        if "lifecycle" in raw:
            # A private client snapshot uses status for the most recent run.
            # Never treat a running turn as idle even if lifecycle is stale.
            idle_snapshot = raw.get("activeRunIds") == [] and raw.get("status") == "FINISHED"
            status = raw["lifecycle"] if idle_snapshot else None
            return {**raw, "status": status}
        return raw

    def usage(self, agent, run):
        key = f"usage-{identifier(agent)}-{identifier(run)}.json"
        return read_object(read_file(self.folder / key))

    def run(self, agent, run, *, snapshot=False):
        key = f"{identifier(agent)}-{identifier(run)}.json"
        details = read_object(read_file(self.folder / ("times-" + key)))["detail"]
        report = self.folder / ("result-" + key)
        if report.exists():
            return {**details, "result": read_object(read_file(report))["result"]}
        return details

    def artifact(self, agent, name):
        return read_file(self.folder / ("measurement-" + name))


def inventory(source, project_id, *, lifecycle=True):
    project = source.project(identifier(project_id), lifecycle=lifecycle)
    require(project["id"] == project_id and not project.get("truncated"), "wrong or truncated project")
    coordinator = identifier(project["coordinator"])
    workers = {}
    for item in project["children"]:
        agent = identifier(item["id"])
        require(agent not in workers and agent != coordinator, "ambiguous worker identity")
        workers[agent] = {"status": item["status"], "latest": item.get("latestRunId")}
    return {"project": project_id, "status": project["status"],
            "coordinator": coordinator, "workers": workers}


def named_jobs(jobs):
    require(isinstance(jobs, list) and jobs, "no assignments")
    names = {"receipts.json"}
    for job in jobs:
        identifier(job["agent"])
        name = job["artifact"]
        require(isinstance(name, str) and FILE.fullmatch(name) and name.casefold() not in names,
                "bad or repeated filename")
        names.add(name.casefold())
        yield job


def assignments(project, jobs):
    for job in named_jobs(jobs):
        require(job["agent"] in project["workers"], "unknown worker")
        yield job


def instant(value):
    require(isinstance(value, str) and value, "missing timestamp")
    # Support Python 3.10, including nanoseconds from the service.
    parts = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", value)
    require(parts, "expected timestamp with offset")
    base, fraction, offset = parts.groups()
    micros = (fraction or "").ljust(6, "0")[:6]
    return dt.datetime.fromisoformat(base + "." + micros + offset.replace("Z", "+00:00"))


def idle_run(source, project, worker):
    """Check the listing, current lifecycle and one raw run snapshot together."""
    listed = project["workers"][worker]
    if listed["status"] != "IDLE" or not listed["latest"]:
        return None
    agent = source.agent(worker)
    run = identifier(listed["latest"])
    if (agent.get("id") != worker or agent.get("status") != "IDLE"
            or agent.get("latestRunId") != run or agent.get("activeRunIds", []) != []):
        return None
    detail = run_detail(source, {"agent": worker, "run": run}, snapshot=True)
    if detail.get("status") != "FINISHED" or not detail.get("updatedAt"):
        return None
    instant(detail["updatedAt"])
    return detail


def prepare(project, manifest, *, source=None):
    require(project["status"] == "ACTIVE", "inactive project")
    request_id = identifier(manifest["request_id"])
    require(isinstance(manifest["common"], str) and manifest["common"].strip(), "missing common instructions")
    lines = [f"Research request {request_id}. Use only the named existing Project workers.",
             "Run synthetic tests on disposable local Spanner Omni only. Do not use credentials or "
             "managed services. Do not change a repository or publish anything.",
             "When publishing an Omni port with Docker, bind only to 127.0.0.1. Inspect the single "
             "published address before seeding. Report binding_check with host_ip, published_count "
             "and confirmed_before_seed. Stop and clean up if you cannot confirm the binding.",
             "Record the exact source, runtime image and platform, inputs, actual measurements, "
             "rejections, missing fields, command exit codes and cleanup in each JSON object. "
             "Return a line with its lowercase SHA-256, two spaces and its filename.",
             manifest["common"]]
    reserved = "queue_sha256" in manifest
    if reserved:
        require(source is not None and manifest["coordinator"] == project["coordinator"],
                "coordinator changed")
    owners = set()
    for job in assignments(project, manifest["jobs"]):
        worker = job["agent"]
        require(worker not in owners and project["workers"][worker]["status"] == "IDLE",
                "duplicate or busy worker")
        require(isinstance(job["task"], str) and job["task"].strip(), "missing worker task")
        if reserved:
            previous = identifier(job["previous_run"])
            current = idle_run(source, project, worker)
            require(current and current["id"] == previous, "stale reservation")
        owners.add(worker)
        lines.append(f"{worker} writes {job['artifact']}\n{job['task']}")
    return "\n\n".join(lines) + "\n"


def run_detail(source, job, *, snapshot=False):
    agent, run = job["agent"], identifier(job["run"])
    detail = source.run(agent, run, snapshot=snapshot)
    require(detail["agentId"] == agent and detail["id"] == run, "wrong worker or run")
    return detail


def status(source, project, jobs):
    """One read per pinned run. Completion can precede delivery of the result."""
    rows = []
    for job in assignments(project, jobs):
        detail = run_detail(source, job, snapshot=True)
        result = detail.get("result")
        rows.append({"agent": job["agent"], "run": job["run"], "artifact": job["artifact"],
                     "status": detail["status"], "has_result": isinstance(result, str) and bool(result.strip()),
                     "created": detail.get("createdAt"), "updated": detail.get("updatedAt")})
    return {"project": project["project"], "runs": rows}


def compare_fields(before, projected, after, keys):
    """Only compare a stable REST observation. Absence on both sides proves nothing."""
    if any(before.get(k) != after.get(k) for k in keys):
        return ["changed"] * len(keys)
    outcomes = []
    for key in keys:
        reference, value = before.get(key), projected.get(key)
        if reference in (None, ""):
            outcomes.append("no_reference")
        elif value in (None, ""):
            outcomes.append("sdk_missing")
        elif value == reference:
            outcomes.append("match")
        else:
            outcomes.append("different")
    return outcomes


def check_sdk(source, manifest):
    """Read both interfaces on demand. Never change routing based on sampled data."""
    project = manifest["project"]
    before = inventory(source, project)
    jobs = list(assignments(before, manifest["jobs"]))
    for job in jobs:
        identifier(job["run"])
    sdk = inventory(source, project, lifecycle=False)
    after = inventory(source, project)
    require(before["coordinator"] == sdk["coordinator"] == after["coordinator"],
            "project coordinator changed")
    require(all(j["agent"] in sdk["workers"] and j["agent"] in after["workers"] for j in jobs),
            "worker missing from comparison")

    # Check the same pinned run even when the agent has a newer one. Report
    # only equivalence, never private IDs, timestamps, or result text.
    rows = []
    for position, job in enumerate(jobs, 1):
        agent = job["agent"]
        state, latest = compare_fields(before["workers"][agent], sdk["workers"][agent],
                                       after["workers"][agent], ("status", "latest"))
        first = run_detail(source, job, snapshot=True)
        item = run_detail(source, job)
        last = run_detail(source, job, snapshot=True)
        status, updated = compare_fields(first, item, last, ("status", "updatedAt"))
        rows.append({"job": position, "agent_status": state, "latest_run_id": latest,
                     "run_status": status, "updated_at": updated})
    return rows


def receipt(source, job):
    """Extract one filename/digest pair from the specified completed run."""
    return receipt_digest(run_detail(source, job), job["artifact"])


def receipt_digest(detail, name):
    require(detail["status"] == "FINISHED", "run is not finished")
    result = detail.get("result")
    require(isinstance(result, str), "missing final result")

    # Older workers used a compact artifact/size/SHA-256 block or sentence.
    # Do not pair a filename with an unrelated digest elsewhere in the message.
    text = result.replace("`", "").replace("**", "")
    filename = re.escape(name)
    digests = set(re.findall(r"(?m)^[ \t]*(" + SHA.pattern + r")  " + filename + r"[ \t]*\r?$", text))
    legacy = (r"(?<![\w./-])" + filename +
              r"(?:\s+is written\.|(?:\s+is |,\s*| \()\d+ bytes,|\s+(?:Size|Bytes):\s*\d+(?: bytes)?)"
              r"\s+SHA-256:?\s*(" + SHA.pattern + r")(?![\w-])")
    digests.update(re.findall(legacy, text))
    require(len(digests) == 1, "missing or conflicting receipt for " + name)
    return digests.pop()


def resolve(source, project, jobs):
    """Expose run-reported hashes for inspection before a separate collection."""
    pins = []
    for job in assignments(project, jobs):
        digest = receipt(source, job)
        require(job.get("sha256", digest) == digest, "unexpected receipt digest")
        pins.append({"agent": job["agent"], "run": job["run"], "artifact": job["artifact"],
                     "sha256": digest})
    return {"project": project["project"], "jobs": pins}


def checked_record(job, raw):
    expected = job["sha256"]
    require(isinstance(expected, str) and SHA.fullmatch(expected), "invalid SHA-256")
    require(hashlib.sha256(raw).hexdigest() == expected, "artifact SHA-256 mismatch")
    read_object(raw)
    return {"agent": job["agent"], "run": identifier(job["run"]), "artifact": job["artifact"],
            "sha256": expected, "bytes": len(raw)}


def verify(manifest, directory, *, policy=None):
    """Check an existing collection using separate, trusted pins. No API or transcripts."""
    require(directory.is_dir() and not directory.is_symlink(), "expected collection directory")
    index = read_object(read_file(directory / "receipts.json"))
    project = identifier(manifest["project"])
    require(index["project"] == project, "unexpected project")
    jobs = list(named_jobs(manifest["jobs"]))
    if policy is not None:
        import trial_checks
        trial_checks.validate(policy)
        require(set(policy["experiments"]) == {j["artifact"] for j in jobs},
                "policy does not cover this collection")
    records, decisions = [], []
    for job in jobs:
        raw = read_file(directory / job["artifact"])
        records.append(checked_record(job, raw))
        if policy is not None:
            name = job["artifact"]
            verdict = trial_checks.evaluate(read_object(raw), policy["experiments"][name])
            decisions.append({**records[-1], **verdict})
    require(index["receipts"] == records, "collection receipts differ from pins")
    expected = {"receipts.json"} | {r["artifact"] for r in records}
    require({p.name for p in directory.iterdir()} == expected, "unexpected collection contents")
    result = {"project": project, "verified": len(records), "bytes": sum(r["bytes"] for r in records)}
    if policy is not None:
        result.update(accepted=sum(row["accepted"] for row in decisions), decisions=decisions,
                      checked_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                      policy_sha256=policy_digest(policy))
    return result


def policy_digest(policy):
    raw = json.dumps(policy, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def collect(source, project, jobs, destination):
    # A worker can finish several trials. Never substitute latestRunId for a pinned run.
    requested = list(assignments(project, jobs))
    require(not destination.exists() and not destination.is_symlink(), "destination exists")
    records = []
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        folder = Path(tmp)
        for job in requested:
            require(receipt(source, job) == job["sha256"], "pinned receipt mismatch")
            raw = source.artifact(job["agent"], job["artifact"])
            records.append(checked_record(job, raw))
            (folder / job["artifact"]).write_bytes(raw)
        index = {"project": project["project"], "coordinator": project["coordinator"], "receipts": records}
        (folder / "receipts.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
        # POSIX rename can replace an empty directory created by another
        # collector after our initial check. Reserve the name exclusively
        # and publish receipts last so an interrupted batch cannot verify.
        try:
            destination.mkdir(mode=0o700)
        except FileExistsError:
            raise TrialError("destination exists") from None
        for name in [r["artifact"] for r in records] + ["receipts.json"]:
            with (destination / name).open("xb") as out:
                out.write((folder / name).read_bytes())
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--captured", type=Path, help="offline directory of recorded responses")
    sources.add_argument("--live", action="store_true", help="read via cursor-sdk and REST with process-scoped CURSOR_API_KEY")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("inventory").add_argument("project")
    for name, help_text in (
        ("prepare", "render a request for idle workers without submitting it"),
        ("status", "check pinned runs once without printing the result text"),
        ("check-sdk", "compare SDK fields with REST for pinned runs (extra reads, --live only)"),
        ("resolve", "parse the artifact digests reported by finished runs"),
        ("collect", "verify a pinned batch and save it in a new directory"),
    ):
        cmd = actions.add_parser(name, help=help_text)
        cmd.add_argument("manifest", type=Path)
        if name == "collect":
            cmd.add_argument("destination", type=Path, help="new private directory under an existing parent")
    audit = actions.add_parser("verify", help="recheck a saved collection offline using trusted pins")
    audit.add_argument("pins", type=Path)
    audit.add_argument("directory", type=Path)
    assess = actions.add_parser("assess", help="verify the bytes, then test every experiment against a policy")
    assess.add_argument("pins", type=Path)
    assess.add_argument("directory", type=Path)
    assess.add_argument("policy", type=Path)
    args = parser.parse_args()
    if args.action in ("verify", "assess"):
        if args.live or args.captured:
            parser.error("offline checks take no remote or captured source")
        policy = read_object(read_file(args.policy)) if args.action == "assess" else None
        pins = read_object(read_file(args.pins))
        if policy is not None and "queue_sha256" in policy:
            jobs = list(named_jobs(policy["jobs"]))
            pinned = list(named_jobs(pins["jobs"]))
            require(policy["project"] == pins["project"] and
                    [(j["agent"], j["artifact"]) for j in jobs] ==
                    [(j["agent"], j["artifact"]) for j in pinned], "assignment mismatch")
            # Reusing a worker must not let its pre-reservation run pass the new check.
            for job, pin in zip(jobs, pinned):
                require(identifier(job["previous_run"]) != pin["run"], "stale run")
            policy = policy["policy"]
            # None selects verify-only mode. Never silently skip checks in assess.
            require(isinstance(policy, dict), "missing wave policy")
        report = verify(pins, args.directory, policy=policy)
        print(json.dumps(report, indent=2))
        if policy is not None and report["accepted"] != report["verified"]:
            sys.exit(2)
        return
    if args.action == "check-sdk" and not args.live:
        parser.error("check-sdk requires --live to compare both interfaces")
    if not args.live and not args.captured:
        parser.error("choose --captured or --live")
    source_context = live_source() if args.live else nullcontext(Captured(args.captured))
    with source_context as source:
        if args.action == "inventory":
            result = inventory(source, args.project)
        elif args.action == "check-sdk":
            from importlib.metadata import version
            result = {"cursor_sdk": version("cursor-sdk"),
                      "checks": check_sdk(source, read_object(read_file(args.manifest)))}
        else:
            manifest = read_object(read_file(args.manifest))
            project = inventory(source, manifest["project"], lifecycle=args.action == "prepare")
            if args.action == "prepare":
                print(prepare(project, manifest, source=source), end="")
                return
            if args.action == "status":
                result = status(source, project, manifest["jobs"])
            elif args.action == "resolve":
                result = resolve(source, project, manifest["jobs"])
            else:
                result = collect(source, project, manifest["jobs"], args.destination)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except TrialError as exc:
        sys.exit(f"Trial operation failed. {exc}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, http.client.HTTPException) as exc:
        # Provider error bodies, signed URLs and run texts stay private.
        sys.exit(f"Trial operation failed ({type(exc).__name__}). Check the project, run, filename and digest.")
