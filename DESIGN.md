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

## Offline reference checks

Use Python 3.10 or newer and the extracted [execute_query_ext 0.20261203.0-rc.2 package](https://github.com/apstndb/execute-query-ext/releases/tag/v0.20261203.0-rc.2). Keep the companion inspector beside the binary. The adapter verifies the version and both upstream revision files and records binary digests. Pass SQL over stdin and keep raw output private. For a single input, a completed negative result is valid evidence. Always check the returned status, because a missing stage or unexpected process failure invalidates the probe. The hint replay checks syntax and three context-shift controls. The Q22 replay checks the reference rows and reports differences from the saved v9 results. Neither the packaged tool nor a database is required for `make check`.

The text tree can echo input on a new line. For multiline SQL, `parse` checks raw token spans and stops without a verdict for tokens spanning lines (except comments) or a macro body. Incomplete lexing, such as an unclosed quote, can also leave `parse` inconclusive while `lex` reports the failed stage and any preceding tokens. A failed probe says nothing about SQL validity.

Use the lexer for byte ranges, the parser for feature-sensitive syntax, and the Emulator helper to separate DDL tokenization, parsing, and proto conversion. `Q22` exercises the local reference evaluator against archived inputs. Offline replays cannot establish target-service behavior, replace catalog resolution, or determine whether the service truncated a valid token. Retain the original controls for historical comparisons, alternative keyword policies, and exhaustive prefix sweeps.

```sh
tool=/absolute/path/to/execute_query_ext
python3 -B tools/reference_replay.py --binary "$tool" hints
python3 -B tools/reference_replay.py --binary "$tool" q22
printf '%s' "SELECT 'unfinished" | python3 -B tools/reference_replay.py --binary "$tool" lex
printf '%s' 'FROM T |> SELECT *' | python3 -B tools/reference_replay.py --binary "$tool" parse --features NONE,+PIPES
printf '%s' 'CREATE TABLE T (Id INT64) PRIMARY KEY (Id)' | python3 -B tools/reference_replay.py --binary "$tool" ddl
```

Use `lex --features default --stages attached --script` for the script parser token stream. The default five-stage lexer comparison uses `NONE`. The CLI still reserves all reservable keywords. Lexer reports retain byte ranges, kinds and status, including tokens emitted before an error. Input hashes and ranges can still be sensitive. Keep them local unless reviewed for publication.

## Prepare and verify external research trials

Use `tools/grok_trials.py` to render prompt text for synthetic Omni requests in an existing Grok Build Project and to verify individual JSON artifacts. Keep all inputs and outputs in a private work directory. No routine check contacts the service. The tool never creates Projects, submits prompts or retries submissions. Review the prompt, send it with the existing authenticated client and record the run ID of each worker. The coordinator has its own run ID.

A request file names `project`, `request_id`, `common` instructions, and a `jobs` list. Give each job an idle `agent`, a distinct `artifact` basename ending in `.json`, and a `task`. For collection, supply `project` and `jobs` with the same `agent` and `artifact` plus the explicit `run` for each job. Each worker should report its lowercase SHA-256, two spaces, and the filename on a single line. Check each pinned run with `status`. A finished run can still lack its final message. Inspect the resolved hashes before collection. Refresh the inventory before dispatch because a saved copy can become stale. A matching hash checks which bytes arrived. It does not prove that the worker ran the requested experiment. The tool checks the finished run, filename, digest, and JSON object before saving the entire batch to a new local directory. Use the [measurement checks](#schedule-experiments-and-check-their-results) below to test the evidence against a separate policy before interpreting it.

Use `--captured DIR` to replay exported responses offline (Python 3.10 or later, standard library only). The directory contains `project.json` (including `id`, `coordinator`, `status`, `children`, and `truncated`), `times-AGENT-RUN.json` (with `detail`), `result-AGENT-RUN.json` (with `result`), and `measurement-NAME.json` for each downloaded artifact. Neither `--captured` nor `verify` requires the SDK or an API key.

For authorized live reads, install the unmodified [official Python SDK](https://docs.grok.com/build/agents-window/sdk/python) in an isolated environment with `python -m pip install cursor-sdk==1.7.0`. Replace `--captured DIR` with `--live` and pass `CURSOR_API_KEY` only to that process. One local SDK Bridge starts per invocation.

[Python SDK 1.7.0](https://forum.cursor.com/t/181080/14) exposes cloud agent lifecycle, latest run IDs and run update times.

- Project details, membership checks, artifact lists, and per-run usage come from the SDK.
- `Project.list_agents` and `agents.get` supply `lifecycle_status` and `latest_run_id`. Cloud `agent.status` can be empty. Both `reserve` and `prepare` for a reserved wave recheck the individual worker. An `IDLE` worker whose latest run ended in `ERROR` stays ineligible.
- `get_run` supplies `status`, `created_at`, `updated_at`, `duration_ms` and `result` together. `status` reports `has_result: false` for both a missing result and an empty string.

Outside `check-sdk`, only three operations use the [cloud REST API](https://docs.grok.com/build/agents-window/cloud-agent/api/endpoints) directly. When a run needs a second read, the entire REST snapshot replaces the SDK snapshot so a status and its result stay together.

- `status` requests the exact state when the SDK reports `running` or `error`. The SDK maps `CREATING`, `RUNNING` and `WAITING_FOR_BACKGROUND_WORK` to `running` and maps unrecognized states to `error`.
- `measure` checks a finished run with `duration_ms` equal to zero because the SDK also uses zero for an absent duration.
- `collect` requests a signed URL so it can verify the download origin before connecting and enforce an 8,000,000-byte read limit.

When upgrading the SDK, optionally run `python3 -B tools/grok_trials.py --live check-sdk "$work/runs.json"` on a small authorized manifest. The command reads the REST worker list before and after `Project.list_agents`. It also reads each pinned run over REST before and after `get_run`. It compares the SDK values before any correction. It prints only the SDK version, 1-based job numbers, and outcomes for `agent_status`, `latest_run_id`, `run_status`, and `updated_at`.

- `changed` skips both fields of a pair if either REST value moved between the two reads.
- `no_reference` marks a field where REST supplied no usable value. `sdk_missing` marks a field where only the SDK lacked the value.
- `match` and `different` apply to the tested sample. Include idle and active workers and relevant run states when available.

The check leaves ordinary routing unchanged and skips artifact downloads. Verify download origin and size limits separately.

Live verification with SDK 1.7.0 covered `IDLE` workers and `FINISHED` or `ERROR` runs. Tests using the official SDK with a mock transport covered additional run states, an unrecognized state, and missing durations.

No command submits work or retries a failed SDK request via REST. Errors stop collection. Missing usage leaves affected totals unknown. Keep keys, signed URLs, project IDs, and raw reports out of the repository.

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

### Schedule experiments and check their results

Use `tools/trial_batch.py` to reserve jobs for existing Project workers. Keep one private directory per queue.

**1. Define the queue and independent checks**

Prepare one queue per set of experiments with `project`, a unique `batch`, approved `workers`, a positive `parallelism` limit, `common` instructions, and `jobs`. Each job needs an `artifact`, a `task`, and a `check`. Define `check` independently of the worker before dispatch, and include the runtime, fixture, and cleanup in both the task and its record checks. The example below checks two successful controls and an expected rejection.

```json
{
  "expect": {
    "cleanup.removed": true,
    "runtime": "2026.r4-lts.3",
    "binding_check.host_ip": "127.0.0.1",
    "binding_check.confirmed_before_seed": true,
    "binding_check.published_count": 1
  },
  "groups": [
    {"cases": ["before", "after"], "expect": {"rows": {"type": "count"}}},
    {"cases": ["invalid"], "where": {"status": "rejected"},
     "expect": {"error_code": "InvalidArgument"}}
  ]
}
```

For Docker trials, inspect the published host address before inserting data. A client connected to localhost cannot establish which interfaces the container exposes.

Each worker artifact contains a `commands` array ending in an integer `exit` of zero and an `observations` array. Each observation needs a `case` or `case_id` and a `status`. For repeated cases, give the check a list of `dimensions` such as `["phase", "path"]` to form a unique identity with the case name. Each row must match exactly one group.

- With `cases`, each named case must appear once by default. When case names repeat, define `dimensions` and set `count` to the total observations in the group. Every listed name must occur, and no combination of name and dimension values may repeat. A missing dimension differs from a supplied value, so require paths separately in `expect` when presence matters. Use `count` alone only to check cardinality. The total alone cannot guarantee every combination. To require both table and index measurements for every case, use two groups with the same `cases` and set `where` to `{"path": "table"}` in one and `{"path": "index"}` in the other.
- Groups match `status` equal to `ok` by default. Accept other statuses only with a specific error or reason.
- A missing path differs from an explicit `null`. Use dotted paths with zero-based array indexes. In `plan.0.displayName`, the PlanNode may use `displayName` or `display_name`. Supplying both fails the check.
- Match a scalar exactly, or use a `type` of `count`, `text`, `sha256`, or `present`, a string `prefix`, or an array `length`.
- To check the actual ordered values, use `{"json_sha256": "<digest>"}` on their path. Compute the expected SHA-256 from the UTF-8 bytes of Python's `json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)`. A `sha256` type check alone only checks the format of a reported digest.

**2. Refresh state, reserve a wave, and render the prompt**

Refresh the Project, worker, and latest run records before reserving and preparing. For offline checks, add `agent-AGENT.json` with `id`, `status`, and `latestRunId` to the captures. Both the Project and worker records must report the worker idle, agree on the latest run, and link to a finished run with an update time.

```sh
python3 -B tools/trial_batch.py --captured "$captures" reserve "$work/queue.json" "$work/waves"
python3 -B tools/grok_trials.py --captured "$captures" prepare "$work/waves/wave-1.json" > "$work/prompt.txt"
```

Keep only numbered wave files in the wave directory. A successful reservation writes a new numbered wave in the same private directory. A reserved worker holds one assignment at a time and stays unavailable until a new finished run supplies the expected receipt. Run `reserve` again as workers finish. With no free worker, the command writes no wave. A zero remaining count means every job has a reservation. Check completion and acceptance separately.

**3. Submit separately**

Review and submit the rendered prompt outside these tools. Investigate ambiguous delivery before retrying.

**4. Pin, collect, assess, and measure**

For each wave, pin and collect the worker results in the same order as the assignments above. Use a fresh destination named `download` for this example. Retain the first decision for each attempt. Record the actual submission time in `submitted_at` with its UTC offset, copy the wave's `policy` to the pins, and add `coordinators` as an array of agent and run pairs for every attributable coordinator turn.

```sh
python3 -B tools/grok_trials.py assess "$work/pins.json" "$work/download" "$work/waves/wave-1.json" > "$work/check.json"
python3 -B tools/trial_batch.py --captured "$captures" measure "$work/pins.json" "$work/check.json"
```

When given a wave file, `assess` requires its policy and rejects the pre-reservation run ID. A different run ID alone does not prove attribution, so pin the actual run from dispatch.

`assess` returns `0` if every artifact passes, `2` if any verified artifact fails its checks, and a separate error on invalid files. Inspect the JSON before interpreting an exit code of `2` because argument errors can also return it. An accepted artifact still needs scientific review.

`measure` tracks elapsed time from submission through the saved check, and time to acceptance stays unknown until all checks pass. For a batch, combine the pins, checks and coordinator runs in one manifest. Supply the original assessments as separate arguments to `measure`, covering each artifact once. It uses the latest of those check times for the batch and preserves each worker’s own check time. The elapsed time to the last worker update comes from the latest pinned `updatedAt`. The remaining interval includes collection and verification. Summed run durations can overlap. Clocks must agree on event order. `measure` rejects a worker update after its saved assessment or a run created before `submitted_at`.

Store `usage-AGENT-RUN.json` for each scoped SDK usage response. An absent amount stays unknown even if another run reports zero. The [usage endpoint](https://docs.grok.com/build/agents-window/cloud-agent/api/endpoints#get-agent-usage) reports model cost and charges separately in cents. Provider usage can arrive late. Only explicitly listed turns contribute to totals. Include each coordinator follow-up once. Keep rejected trials in the ledger when computing the cost of a retry. Recheck usage against the same saved assessment.

### Compare captured values with a separate contract

A capture can pass structural intake with a wrong value. `tools/result_oracle.py` compares its rows with expectations you write separately. It reads paired-capture fields (`case`, optional `load`, `sql`, `args`, `data` and `profile`) offline and needs only the Python 3.10 standard library.

```sh
python3 -B tools/result_oracle.py contract.json --runtime runtime.json captures/*.json
```

Store the runtime receipt with the captures, as in `{"engine": "omni", "build": "sha256:..."}`. Use the image digest for Omni and the observation window for managed Spanner. The contract names the same runtime. The tool cannot prove where a capture ran.

```json
{
  "format": "result-contract-v0",
  "runtime": {"engine": "managed", "build": "2026-12-24 UTC"},
  "cases": [
    {
      "case": "stored-zero",
      "sql": "SELECT Id, V FROM Z WHERE V=@z",
      "params": {"z": {"type": "FLOAT64", "value": "-0.0"}},
      "basis": "Seed rows read from the base table before this query",
      "columns": [
        {"name": "Id", "type": "INT64"},
        {"name": "V", "type": "FLOAT64", "compare": "bits"}
      ],
      "ordered": false,
      "rows": [[1, "-0.0"], [2, "+0.0"]],
      "metrics": {"rows_scanned": 2, "planNodes.3.Seek Count": null}
    }
  ]
}
```

- Derive `rows` from the seed, a logical key mapping or a separate read, and record that source in `basis`. Expectations copied from the capture verify nothing.
- Supported types are `INT64`, `FLOAT64`, `BOOL` and `STRING`. Without `profile.metadata.rowType` the report says `values-only`, because the values fit the expected types but the returned types are unknown.
- Bound `FLOAT64` values always compare by bits. Result columns compare as numbers unless `compare` is `bits`. NaN payloads are not compared.
- Unordered comparison keeps multiplicity. Set `ordered` to `true` only when the query guarantees an order.
- `load` and `case` identify a case together. A `case` without a `load` is separate from every loaded one.
- A capture with an error, a `code` or `status` other than OK, or `complete: false` stays `unchecked` even if its rows match.
- `FLOAT64` literals must fit the type. Write infinities as `"Infinity"` or `"-Infinity"`.
- A metric is `measured` (including zero), `unknown` (null), `missing`, `skipped` or `invalid`. Counts range from 0 through the `INT64` maximum. An integer in the contract requires that measured value. A capture may write it as a JSON number or a decimal string. `null` accepts every state except `invalid`.
- Name a metric `rows_scanned` or `queryStats.rows_scanned` for query statistics, and `planNodes.3.Seek Count` for a node. The prefix `queryStats.` is optional in the contract and in the capture's `skipped` object, which gives the reason for each skipped metric.
- A metric is `invalid` if its container or counter has the wrong JSON type, if a count is out of range, if it is both skipped and present, or if `skipped` lists it under both names. Node counters are also `invalid` when any node index differs from its position. Only the first node may omit its index. An invalid metric fails the case, and its rows are still compared.
- For a case with no expected rows yet, replace `basis`, `columns`, `ordered` and `rows` with an `unchecked` reason. Its inputs are still compared.

Each case reports `values` as `verified`, `mismatch`, `unchecked` or `missing`, with issue names such as `input.args.z`, `column[1].V.bits` and `tuple.reordered`. The search for reordered columns is bounded, so a missing `tuple.reordered` does not rule one out. The exit status is `0` only if every case is `verified` without issues and no capture lacks a contract. That means the captured inputs, rows and required metrics agree with your contract. It does not show that the server or the contract is correct, and it says nothing about other queries or plans. Keep structural intake and scientific review as separate steps. The [regression tests](tools/test_result_oracle.py) apply the comparison to saved foreign-key and signed-zero observations.

### Control a disposable Omni database

Use `tools/omni_probe.py` with a separately provisioned, seeded local GoogleSQL database. The caller owns the container and cleanup. The helper connects only to a loopback port and uses `google-cloud-spanner==3.72.3`.

- Call `analyze()` to create and pin a fresh manual statistics package, then pass the returned name to `query()`. Check the effective optimizer version in the returned `PROFILE`.
- For a table with a single `INT64` primary key, `split()` requires two consecutive full scans with the expected row count and `Scan` executions. Test specific boundaries separately.
- `compact()` waits for the named operation to finish and checks its error and metadata.
- Close the probe before removing the container. Confirm the container was removed independently.

## Publishing from a clean revision

`make publication` builds and validates a local manifest at the checked Git revision. The pinned checker runs with `--repository spanalyzer-research`. The [publication inventory](tools/okf-check/publication-inventory.json) uses the full owner URL `https://github.com/apstndb/spanalyzer-research`. References outside the bundle resolve to commit-pinned paths. A source link to the program keeps its own revision.
