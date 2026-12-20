# Research ownership and reproduction

The [source snapshot](https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2) preserves the history before the split. Follow the linked program revision for the probe and prerequisites. Commands in earlier reports may assume the original combined layout. Reconstruct that layout in a new directory for historical replays. The original repository remains the home of implementation contracts.

Keep new work in the [OKF v0.3 bundle](knowledge/index.md). Record the date, image digest and platform or managed observation window, requested and effective settings, seed, SQL and binds, relevant results and a trigger for the next test. Preserve enough raw PLAN or PROFILE data for independent inspection. Name the previous result when a behavior changes.

## Upstream constraints and workarounds

A current release or documentation page cannot reconstruct a prior rollout. The [source snapshot](https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2) retains original inputs. Keep digests and paths for material available only in that revision. Exclude routine logs, local paths, account and database identifiers, credentials, and third-party dumps from new contributions. Treat a matching checksum as evidence about the file, not proof of execution.

Publication inventories in the two repositories have separate owners. Never synchronize this bundle over the program catalog. A local publication manifest does not authorize a cloud operation.

## Recover the source and verify the split

The [import ledger](provenance/import.tsv) identifies the 3,207 paths assigned to the research archive at the split. It records their original SHA-256 values. An `imported` path may have repaired local or external links, redactions of paths and disposable database names, run instructions or an updated verifier. Use the original commit to check historical input hashes, including the plan vocabulary catalog's source digests. The [evidence manifest](knowledge/research/runtime-verification/evidence/artifact-sha256.json) hashes the retained files. `upstream-snapshot`, `empty-stream` and `routine-log` paths remain in the original commit. The guard checks those exact source-only paths. A producer may share the same bytes with another retained input, so review new copies by content as well. [Program links](provenance/program-links.tsv) record SHA-256 for linked files and Git tree IDs for directories at that commit.

For a historical investigation, use a full local clone of [spanalyzer](https://github.com/apstndb/spanalyzer) with the original commit available. The checker reads Git objects without checking out a branch. The optional restore command requires a **new directory outside all registered worktrees of both repositories** under an existing parent. Use the parent’s canonical path without symlinks. Its output includes historical material omitted from this archive. Keep that copy local.

```sh
export SPANALYZER_SOURCE=/path/to/spanalyzer
make source-check
python3 -B tools/verify.py --source "$SPANALYZER_SOURCE" --restore /path/to/new-directory
```

Follow the individual note for any older producer revision or patch. The recovered tree is the combined snapshot at the split. It cannot recreate cloud state or an earlier rollout.

## Offline checks

`make check` validates the register, the pinned OKF and language checks, the December 15 comparisons and the self-contained historical verifiers. `make source-check` also checks the original hashes, the survey column and documentation projections, and two verifiers that read earlier Git objects. The replay runs an enumerated list of offline assertion scripts on a temporary copy of the evidence. It does not start any database. The optional `make fk-check` uses `uv` and the retained Python requirements to verify the FarmHash observations and repeat the bounded prefix test.

The [JSON comparison](knowledge/research/runtime-verification/evidence/json-cross-engine-20261010/verify.py) follows the recorded pre-publication and retained digests for the two path-redacted files. The [FK name controls](knowledge/research/runtime-verification/evidence/fk-name-analysis-20261113/verify.py) use the lowercase function name exported by the pinned Python package. These are replay repairs. The original measurements stand.

## Prepare and verify external research trials

Use `tools/grok_trials.py` to render prompt text for synthetic Omni requests in an existing Grok Build Project and to verify individual JSON artifacts. Keep all inputs and outputs in a private work directory. No routine check contacts the service. The tool never creates Projects, submits prompts or retries submissions. Review the prompt, send it with the existing authenticated client and record the run ID of each worker. The coordinator has its own run ID.

A request file names `project`, `request_id`, `common` instructions, and a `jobs` list. Give each job an idle `agent`, a distinct `artifact` basename ending in `.json`, and a `task`. For collection, supply `project` and `jobs` with the same `agent` and `artifact` plus the explicit `run` for each job. Each worker should report its lowercase SHA-256, two spaces, and the filename on a single line. Check each pinned run with `status`. A finished run can still lack its final message. Inspect the resolved hashes before collection. Refresh the inventory before dispatch because a saved copy can become stale. A matching hash checks which bytes arrived. It does not prove that the worker ran the requested experiment. The tool checks the finished run, filename, digest, and JSON object before saving the entire batch to a new local directory. Inspect measurements and cleanup separately before preparing any evidence for OKF.

Use `--captured DIR` to replay exported responses offline (Python 3.10 or later, standard library only). The directory contains `project.json` (including `id`, `coordinator`, `status`, `children`, and `truncated`), `times-AGENT-RUN.json` (with `detail`), `result-AGENT-RUN.json` (with `result`), and `measurement-NAME.json` for each downloaded artifact. Neither `--captured` nor `verify` requires the SDK or an API key.

For authorized live reads, install the unmodified [official Python SDK](https://docs.grok.com/build/agents-window/sdk/python) in an isolated environment with `python -m pip install cursor-sdk==1.6.1`. Replace `--captured DIR` with `--live` and supply `CURSOR_API_KEY` only to that process. The local SDK Bridge starts once per command. The SDK supplies project details, membership checks, pinned run results for `resolve` and `collect`, and artifact lists.

These commands also use the [cloud REST API](https://docs.grok.com/build/agents-window/cloud-agent/api/endpoints).

- `inventory` and `prepare` read worker lifecycle states (`IDLE` or `ACTIVE`) and the latest run IDs (`latestRunId`).
- `status` reads the exact run state, `updatedAt`, and result availability in one snapshot per run.
- `collect` requests a signed URL so it can check the download origin before connecting and enforce an 8,000,000-byte limit while reading.

The [Python SDK report](https://forum.cursor.com/t/181080) covers live checks with `cursor-sdk` 1.6.1. It lacked the worker's lifecycle state and latest run ID, and the pinned run lacked `updatedAt`. The [TypeScript SDK report](https://forum.cursor.com/t/181081) used synthetic fixtures with `@cursor/sdk` 1.6.1. A simulated `EXPIRED` snapshot mapped to `error` and the stream omitted a simulated `WAITING_FOR_BACKGROUND_WORK` status. These fixtures establish neither what the service streams nor how Python handles those states. Keep the raw status and update time together in one REST read.

When upgrading the SDK, optionally run `python3 -B tools/grok_trials.py --live check-sdk "$work/runs.json"` on a small authorized manifest. The check reads the REST list before and after `Project.list_agents` and repeats this comparison for each pinned run. It prints only the SDK version, 1-based job numbers, and outcomes for `agent_status`, `latest_run_id`, `run_status` and `updated_at`.

- `changed` skips both fields of a pair if either REST value changed between reads.
- `no_reference` means REST supplied no usable value. `sdk_missing` means only the SDK lacked the value.
- `match` and `different` describe this sample. Repeat on idle and active workers and relevant run states before retiring a workaround.

The check leaves ordinary routing unchanged and skips artifact downloads. Check download origin and size limits separately.

An SDK error stops the command with no fallback so failures remain visible, and none of these commands submits work. Keep keys, signed URLs, project IDs, and raw reports out of the repository.

An example `request.json` with placeholder identifiers follows. Set `work` and `captures` to separate private directories and `project` to the Project ID. The captures must come from an authorized client. For `runs.json`, keep `project` and the job's `agent` and `artifact`, and supply `run` in place of `task`.

```json
{
  "project": "project-id",
  "request_id": "trial-01",
  "common": "Use the specified Omni build and report its image digest.",
  "jobs": [
    {"agent": "worker-id", "artifact": "counts.json", "task": "On Omni 2026.r4-lts.3, compare one-row inserts with and without an index."}
  ]
}
```

```sh
python3 -B tools/grok_trials.py --captured "$captures" inventory "$project"
python3 -B tools/grok_trials.py --captured "$captures" prepare "$work/request.json" >"$work/prompt.txt"
# After dispatch, supply the worker IDs and exact runs in runs.json.
python3 -B tools/grok_trials.py --captured "$captures" status "$work/runs.json"
python3 -B tools/grok_trials.py --captured "$captures" resolve "$work/runs.json" >"$work/pins.json"
# Inspect pins.json before collecting. The destination must not exist.
python3 -B tools/grok_trials.py --captured "$captures" collect "$work/pins.json" "$work/verified"
# Keep the reviewed pins separately. Later checks require only these two inputs.
python3 -B tools/grok_trials.py verify "$work/pins.json" "$work/verified"
```

## Publishing from a clean revision

`make publication` builds and validates a local manifest at the checked Git revision. The pinned checker runs with `--repository spanalyzer-research`. The [publication inventory](tools/okf-check/publication-inventory.json) uses the full owner URL `https://github.com/apstndb/spanalyzer-research`. References outside the bundle resolve to commit-pinned paths. A source link to the program keeps its own revision.
