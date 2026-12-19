---
type: Research Note
title: Resource limits, scan work and client time on Spanner Omni
description: Paired contrasts of CPU limits, memory ceilings, active queries and populated databases with separate server, client and Hash Join observations.
tags: [spanner-omni, profile, hash-join, measurement, resource-limits]
status: draft
sources:
  - id: measurements
    resource: evidence/omni-profile-resources-20261219/cells.csv
    title: Per-statement measurements by configuration
  - id: resource-windows
    resource: evidence/omni-profile-resources-20261219/windows.csv
    title: Container counters over each cell including warmup
  - id: earlier-join
    resource: managed-hash-join-20261213.md
    title: Earlier Hash Join pass and disk usage controls
---

# Resource limits, scan work and client time on Spanner Omni

On December 19, 2026 (UTC), we ran two GoogleSQL experiments in a four-vCPU Linux `amd64` environment on Spanner Omni `2026.r4-lts.3`. In both runs we changed the server container's CPU and memory ceilings after startup. Neither establishes a dedicated VM, a hard database limit, or a prediction about managed Spanner. Client and server shared a VM in each `amd64` run, and container `cgroup v2` counters include warmups and any other container work during each cell.

## Same work, different timings

We loaded `1,000` rows with ten equally frequent keys and ran `19` ordered configurations varying CPU quota (`2` or `4` CPUs), memory limit (`4`, `8`, or `12 GiB`), concurrent requests (`1`, `2`, `4`, or `8`), and loaded databases (`1`, `16`, or `128`). Only the first database served queries. The sequence covered selected combinations. For each of six statements, every cell ran two warmup batches and `24` measured executions across all lanes, producing `2,736` measured `PROFILE`s and `528` warmups. All reported optimizer version `9` and an empty statistics package name.

At `12 GiB` with eight concurrent requests and one database, `ByK` still read `100` rows. Lowering the quota from `4` to `2` CPUs (cells `9` and `10`) coincided with median client completion time rising from `77.5745` to `123.382 ms` and nearest-rank `p95` rising from `84.514` to `179.483 ms`. Median server elapsed time moved from `0.535` to `0.52 ms`, while container throttled time across the cell jumped from `0` to `11,895,942` microseconds. This aggregate cannot explain a single request or attribute the gap to one component.

All six queries kept identical scan totals across the cells, and five had one plan digest each. The point lookup read one row with two digests. A separate `linux/arm64` Omni run matched those digests to a generated parameter and a literal. Over `100` measured executions per form, the generated parameter appeared `6` times by default, `7` times with `AUTO`, `100` times with `ON`, and never with `OFF`, while an explicit bind kept its own digest in all `100`. The `amd64` point lookups contained `30` parameterized and `426` literal forms. These counts describe these runs only.

The [statement summaries](evidence/omni-profile-resources-20261219/cells.csv) and [container windows](evidence/omni-profile-resources-20261219/windows.csv) use zero-based cell numbers, separately for each experiment. Each p95 uses the nearest rank over 24 observations. Medians include the average of the middle pair. Repeated observations on one VM are correlated.

| Small workload | Returned rows | Scanned rows | Additional observation |
| --- | ---: | ---: | --- |
| Point lookup | 1 | 1 | Two plan digests |
| Forced `ByK` | 100 | 100 | Covering index |
| Ordered top 50 | 50 | 1,000 | Base table |
| Hash Join | 1 | 2,000 | Aggregate |
| Apply Join | 1 | 200 | One batch and 100 seeks at the table scan |
| Forced base table | 100 | 1,000 | Same IDs as the `ByK` query |

## When fewer reads took longer

The second experiment fixed `20,000` rows and a `512`-byte payload, joining on expressions that repeated the payload `11`, `12`, or `24` times. Every execution explicitly requested optimizer version `9` and the same `ANALYZE` package, with returned settings verified. All `192` measured runs and `108` warmups returned `19,999` matches. Each of eight cells ran four measured executions per SQL after one warmup batch, and both modes shared the same digest at each expression width once execution statistics were cleared.

At width `24` with four CPUs, `12 GiB`, and one request (join cell `2`), `MULTI_PASS` scanned `80,000` rows in a median server elapsed time of `334.73 ms`. `ONE_PASS` scanned `40,000` rows and took `1,330 ms`, reporting `481111.1` for `Disk Usage (KBytes)` and `59,999` for `Rows Spooled`. With four concurrent requests and quotas of `4`, `2`, and `4` CPUs (cells `4` through `6`), `MULTI_PASS` medians were `574.16`, `1060`, and `516.555 ms`. These small samples describe this sequence only.

The pass and disk-use pattern held at each tested width even as timings varied. Across the [27 Linux measurement windows](evidence/omni-profile-resources-20261219/windows.csv), `memory.events` recorded no increases in `high`, `max` or `oom_kill`. Yet [Linux PSI](https://docs.kernel.org/accounting/psi.html) recorded some memory stalls in six windows (up to 1,684 microseconds). CPU stalls occurred in all 27 windows, with CPU throttling in seven. These are aggregate signals. The memory budget's scope remains unresolved. A follow-up should vary placement independently at fixed build bytes and check actual pressure during overlapping builds.

| Repeat count | Extra passes, multi | Probe executions, multi | Scanned rows, multi | Scanned rows, one | Disk Usage (KBytes), one | Rows Spooled, one |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 11 | 0 | 1 | 40,000 | 40,000 | 0 | 0 |
| 12 | 1 | 2 | 60,000 | 40,000 | 241111.1 | 59,999 |
| 24 | 2 | 3 | 80,000 | 40,000 | 481111.1 | 59,999 |

`ONE_PASS` had zero extra passes and a single Probe execution throughout. The corresponding disk and spool counters were absent for `MULTI_PASS`. Neither mode supplied `Rows Spilled`. The two query memory counters also differ. In join cell 2 at width 24, `MULTI_PASS` reported medians of 24,595 for `memory_peak_usage_bytes` and 118,498,868 for `total_memory_peak_usage_byte`. Keep both separate from the container's current memory reading. See [Q10](optimizer-open-questions.md#q10) and the [PROFILE field guide](profile-statistics.md).

## Recheck the evidence

Run from the research repository root. This step uses only the Python standard library.

```sh
d=knowledge/research/runtime-verification/evidence/omni-profile-resources-20261219
python3 -B "$d/verify.py"
```

The [verifier](evidence/omni-profile-resources-20261219/verify.py) checks complete lanes and rounds, settings, scan totals, node counters, plan groupings and both CSV files. The three compressed streams retain compact observations, excluding full results and routine command logs.

| Run | Source and inputs | Recorded stream | Uncompressed SHA-256 |
| --- | --- | --- | --- |
| Small queries | [small.go.txt](evidence/omni-profile-resources-20261219/small.go.txt) | [small.jsonl.gz](evidence/omni-profile-resources-20261219/small.jsonl.gz) | `f473d88610e550630b5555e51f5eee418d98ac3accdee20025757fa762e62823` |
| Hash joins | [joins.go.txt](evidence/omni-profile-resources-20261219/joins.go.txt) | [joins.jsonl.gz](evidence/omni-profile-resources-20261219/joins.jsonl.gz) | `9199663ea02bd83f8b64511a844182c0a72dd0eb4f6083af4a3826f832cf0bad` |
| Point controls | [point.go.txt](evidence/omni-profile-resources-20261219/point.go.txt) | [point.jsonl.gz](evidence/omni-profile-resources-20261219/point.jsonl.gz) | `55901324d41eac0046d68838cd76d43d949b85ff5048f8a862eb9822dd86e080` |

- The `v1` header names the observed platform, image ID, query fields and SQL or point treatments. `db` records setup in microseconds. Join setup includes statistics generation. `begin` lists CPU quota, GiB, lanes and populated databases. `begin` and `end` store cgroup snapshots for the Linux trials.
- A `q` entry stores cell, SQL ordinal, batch round, lane, and the sample. Negative rounds are warmups. A sample contains client start in Unix microseconds, first-row and completion durations in microseconds, returned row count, plan digest, query values in header order and selected node totals. Completion includes result decoding and validation. Each batch releases its lanes together and waits for all of them. Actual overlap can vary.
- Digests hash deterministic Go protobuf encodings of the returned query plan with node execution statistics removed. Compare like encodings from these probes. The point control additionally retains `text` and `plan` records. Only the join probe extracts executions from `execution_summary.num_executions`. A missing count in the other streams gives no evidence about executions.
- Each probe checks every returned value. A successful exit and a `closed` record are both required. Keep unsuccessful runs separately. One attempted launch of the join experiment stopped before runtime creation because less than 10 GiB was available. It supplied no query samples.

## Reproduce on disposable runtimes

Set `SPANALYZER_SOURCE` to the absolute path of a clean [spanalyzer checkout](https://github.com/apstndb/spanalyzer/tree/1ba256f14a33953083e12e3de3e843d56eadbdc2) at `1ba256f14a33953083e12e3de3e843d56eadbdc2`. The two `amd64` experiments specified Go `1.26.12` and need an idle disposable Linux amd64 Docker host with cgroup v2, at least four logical CPUs, 16 GiB of RAM and enough disk for spooling. Clear attached Spanner endpoints. Use a new output directory. These commands start their own pinned container, change only its limits and create synthetic databases inside it. The database count is a treatment, not a capacity recommendation.

```sh
set -eu
: "${SPANALYZER_SOURCE:?Set SPANALYZER_SOURCE to the pinned spanalyzer checkout}"
d="$PWD/knowledge/research/runtime-verification/evidence/omni-profile-resources-20261219"
out=$(mktemp -d)
export GOTOOLCHAIN=go1.26.12
export DOCKER_HOST=unix:///var/run/docker.sock
for kind in small joins
do
  cp "$d/$kind.go.txt" "$out/$kind.go"
  go -C "$SPANALYZER_SOURCE/tools" build -o "$out/$kind" "$out/$kind.go"
  "$out/$kind" > "$out/$kind.jsonl"
done
```

The separate point control used an ARM64 Linux container on a local Docker VM and a native client. Use a local Unix Docker socket, copy `point.go.txt` to a new `point.go`, build it the same way, and run the binary with the argument `smoke`. This path skips resource changes. Counts of literal and generated-parameter forms may differ on a repeat.
