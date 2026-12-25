---
type: Research Note
title: CPU limits and adding a server to a single Spanner Omni zone
description: Startup cost, post-seed CPU quota, period and affinity controls, and the limits of remote call counters on a shared arm64 VM, with separate amd64 CLI controls.
tags: [spanner-omni, googlesql, profile, splits, performance, runtime-verification]
status: draft
sources:
  - id: fixture
    resource: evidence/omni-cpu-zone-20261224/inputs.json
    title: Runtime identity, startup milestones, SQL, split keys and memory checks
  - id: batches
    resource: evidence/omni-cpu-zone-20261224/batches.json.gz
    title: Per-call timings, per-batch counters and compact PROFILE observations
  - id: checks
    resource: evidence/omni-cpu-zone-20261224/verify.py
    title: Offline replay of query results, grouping and comparisons
  - id: lifecycle
    resource: evidence/omni-cpu-zone-20261224/lifecycle.json
    title: Go lifecycle checks, source digests and separate Docker and CLI controls
---

# CPU limits and adding a server to a single Spanner Omni zone

For a CPU pressure test, start and seed the database at the larger budget, then change the quota on the running server. Keep the CPU period and eligible CPUs fixed. For a routing test, start a joinable root and measure it **before** adding a non-root. A positive `remote_server_calls` count alone cannot tell you which machine served a read.

On December 24, 2026 UTC, we ran Spanner Omni `2026.r5.2` on a shared Colima VM with four arm64 vCPUs, 7.74 GiB of memory and no swap. The server and a separate Go client used a private Docker bridge. The client had a 1500m limit. Its throttled-period count did not increase in any recorded batch. These measurements do not set a supported minimum, a universal CPU cap or a latency target for managed Spanner.

## Startup and steady-state work

Nine interleaved launches used the cached single-server image. Each interval starts before Docker launch and ends after creating a database and a table and running `SELECT 12345`. Each 1000m represents one CPU equivalent. The three times per cap include the work needed to reach SQL readiness.

| Startup cap | Median seconds | Range in seconds |
| ---: | ---: | ---: |
| 3250m | 7.982 | 4.415–13.679 |
| 1000m | 9.101 | 8.928–11.331 |
| 500m | 40.100 | 34.343–42.251 |

The following trials started at 3250m. Each used the [same GoogleSQL fixture](evidence/omni-cpu-zone-20261224/inputs.json). Insert keys `K = 0…32767` in batches of 1,024, with `G = MOD(K, 29)`, `V = MOD(37 * K, 99991)` and 128 copies of `s` in `P`. Build `RankedByG ON Ranked(G) STORING (V)`. Run the plain controls, then add seven table split points at multiples of 4,096 with a three-hour expiry. Check `SPANNER_SYS.USER_SPLIT_POINTS`. Leave the index unsplit by hand.

The two forced paths for `G = 7` returned the same count and sums, `(1130, 18506575, 55999867)`. After splitting the base table, its scan covered 32,768 rows in eight executions. The covering index scanned 1,130 rows in one. The comparison changes both the amount of data and scan fan-out. Separate `PROFILE` calls requested and reported optimizer version 9. No statistics package was pinned and the reported name was empty. `NORMAL` calls provide no plan evidence.

### CPU pressure

The `pressure` trial used four closed-loop lanes. In each of four blocks, each cap occupied one position. Across blocks each cap appeared once in each position. After a change, wait 1.3 seconds, run four warm-up pings and warm each query with eight calls. At each cap per block measure 256 calls each for a point lookup, covering index and base table, plus 32 calls to the `UPPER` expression. That gives 12,800 `NORMAL` calls. Profile each query separately after the timed batches.

| Cap | Base median ms | Base p95 ms | Cover p95 ms | Base ≥50 ms | Cover ≥50 ms | Point ≥50 ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3250m | 5.928 | 11.389 | 2.798 | 0 | 0 | 0 |
| 2000m | 6.244 | 53.043 | 3.135 | 77 | 0 | 0 |
| 1000m | 5.988 | 80.562 | 47.305 | 213 | 46 | 20 |
| 500m | 101.891 | 400.524 | 120.398 | 837 | 344 | 277 |

Each count has a denominator of 1,024. The 50 ms threshold illustrates the tail. At 2000m the two paths separated while all point reads stayed below it. At 500m even 277 point reads crossed it. In the first 500m `UPPER` block, seven of 32 calls exceeded one second. Three took 1.108 to 1.191 seconds and four took 25.438 to 26.522 seconds. The other three blocks had no call above one second. The archive retains all four blocks.

### Period and CPU eligibility

Two separate trials held the quota-to-period ratio at one CPU. The base query used four lanes in each. In `periods` all six orders of three periods ran on the single server. In `masks` a manually configured one-server zone interleaved four windows per condition with a 100 ms period. CPU eligibility did not reserve a core.

| Trial | Eligible CPUs | Period ms | NORMAL calls | Median ms | Pooled p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| periods | 4 | 100 | 1,536 | 5.982 | 85.019 |
| periods | 4 | 25 | 1,536 | 26.427 | 96.318 |
| periods | 4 | 10 | 1,536 | 49.175 | 123.249 |
| masks | 4 | 100 | 96 | 5.542 | 80.890 |
| masks | 1 | 100 | 96 | 15.944 | 24.152 |

One eligible CPU cannot consume more than this quota. That condition limits parallelism and does not repeat the same quota pressure. In the timed `masks` base batches, the server's cgroup counted throttling in six of six elapsed 100 ms periods with four eligible CPUs and in zero of four with one. The `UPPER` expression, with 96 calls per condition, had medians of 92.871 ms with four eligible CPUs and 96.391 ms with one. The pooled p95 values were 189.866 and 169.434 ms, with 23 of 23 and 4 of 24 periods throttled.

**Hypothesis.** Several runnable threads can spend a period's quota in a short burst. Serial work may raise the median while reducing the tail. The small counts and lack of scheduler traces leave the explanation open. The `periods` results also show why shortening the period deserves a separate test.

## Single-zone controls

The [deployment configuration](https://docs.cloud.google.com/spanner-omni/deployment-configuration) distinguishes the deployment and zone settings. Compare the following on a private test network using insecure mode only there.

| Start | Growth | Use |
| --- | --- | --- |
| `start-single-server` | Fixed | Startup and ordinary CPU tests |
| `start` with a root and zone `single_server: true` | Fixed within this zone | Explicit deployment and CPU affinity controls |
| `start` with a root and both single-server settings false | Joinable | Same database before and after a second endpoint |

For the last two cases use `spanner deployment create` with only A listed as a root. To grow the last one, start B in the same zone with `--join-servers=omni-a:15000`. Verify both server roles and `READY` states with `deployment servers list`, then read the existing data through each endpoint. See [VM deployment steps](https://docs.cloud.google.com/spanner-omni/deploy-on-vms).

One root-only trial stopped with 3,408,068 KiB available, below its initial 3,500,000 KiB gate. A fresh trial capped A, B and the client at 2,304, 1,792 and 192 MiB. Take the lower of two available-memory readings and subtract B's entire cap plus the unused headroom of A and the client. That left 908,288 KiB, above this test's 786,432 KiB reserve. B reached ready membership in 2.91 seconds in this one trial. None of the six benchmark trials recorded a guest OOM-kill increase or Docker restart.

**Observed.** The full aggregate reported `0/0` before splitting and `8/8` afterward in all three one-server configurations. Both endpoints still reported `8/8` after B joined. For a separate query returning all keys and payloads, each endpoint served six batches of four `PROFILE` calls on one lane. The CPU pairs in milliCPU were `(3250,3250)`, `(1000,3250)` and `(3250,1000)`, then the reverse sequence. The endpoint that went first alternated. The table divides the queried server's interface RX delta by four.

| Queried endpoint | Range of batch means in received bytes per read |
| --- | ---: |
| Root A | 4,254.50–5,903.50 |
| Non-root B | 4,804,819.25–4,807,678.75 |

This is consistent with payload crossing the bridge for B. The received bytes can include execution statistics as well as rows, and interface counters also include background work. They cannot identify split placement, count physical RPCs or predict multi-VM latency. The [earlier participant controls](update-costs-20261224.md#single-zone-participant-controls) used separate measurement windows. See [dispatch](profile-statistics.md#dispatch) and [Q4](optimizer-open-questions.md#q4).

## Lifecycle checks

A [separate follow-up](evidence/omni-cpu-zone-20261224/lifecycle.json) exercised two experimental changes to [spanemuboost](https://github.com/apstndb/spanemuboost) on the same VM. The Go client ran on the host. The earlier `2026.r5.2` timing matrix applies only to its own runs.

**Live quota.** On `2026.r4-lts.5`, `2026.r5.2` and `2026.r6.3`, we kept the same client open and read `T(7)` after each `SetOmniCPULimit` call. A sequence of 1000m, 500m, 1000m and 0 produced `100000 100000`, `50000 100000`, `100000 100000` and `max 100000` in `cpu.max`. The Go test required the row, container ID, start time, memory limit and CPU affinity to stay unchanged. The archive keeps one combined flag for the container and row. It does not store the memory limit or affinity readings. On `2026.r6.3` a second run preserved a custom 25 ms period. A third started with Docker `--cpus=1`, rejected a request to clear it and changed to 500m and back to 1000m. Use an explicit positive value to restore a limit configured through `--cpus`.

**Joining a server.** We started the root with `WithOmniSingleZone()`, created `T` and inserted one row. After `AddOmniNonRoot` returned, we called `OpenClients` on the new endpoint. The peer read the pre-seeded value `before`. A write of `after` through the peer read back on both endpoints. The root kept its container and start time. Closing the peer clients and then the root removed both servers and their bridge. Canceling a separate `2026.r6.3` attempt after Docker started B removed B and left A running until teardown.

| Successful trial | A and B memory limits in MiB | Launch limit per server | Start through first row check (s) | Add B (s) |
| --- | ---: | ---: | ---: | ---: |
| `2026.r4-lts.5` | 2750 / 1536 | 3250m | 53.951 | 12.456 |
| `2026.r5.2` | 2304 / 1792 | 3250m | 72.380 | 7.901 |
| `2026.r6.3` | 2304 / 1792 | Uncapped | 22.409 | 7.378 |

These are individual successful checks under different resource limits. The join interval ends at the API return, before the peer read.

**Both changes together.** We used the same `Ranked` seed, index, split points and two forced aggregates as above. A started with 2750 MiB and B later with 1536 MiB, each at 3250m with a 100 ms period. We checked that the empty table was readable before seeding and cleared A's cap after indexing. Both paths ran on A before splitting, after splitting and at 1000m. We then cleared the cap, added B and cleared B's cap. Both paths ran through each endpoint at each step below.

| Step | A | B |
| --- | ---: | ---: |
| Joined | Uncapped | Uncapped |
| Limit B | Uncapped | 500m |
| Limit both | 1000m | 500m |
| Restore B | 1000m | Uncapped |
| Restore A | Uncapped | Uncapped |

We checked `cpu.max` on the queried server before each pair. The first completed run on each image has one profile for each of 26 conditions. Those runs used Go source snapshot `build_3` for `2026.r5.2` and `2026.r6.3`, and `build_4` for `2026.r4-lts.5`. All 78 returned the expected aggregate. For each condition, the three images agreed on scan rows, scan executions, dispatch counters, optimizer version and empty statistics package. On every image the split base scan reported `8/8` and the covering scan reported `0/0` throughout the quota and membership changes. This compares selected fields from one run per image, with no cross-version claim about complete plans or timings.

On the initial experimental builds we added a pre-start image check and repeated the 26 conditions on `2026.r5.2` and `2026.r6.3`. All 52 matched their respective first runs. Two further LTS attempts stopped before the peer joined. The archive lists eight interrupted initial trials separately.

Container image IDs matched OCI index digests. In the completed repeats, the root and peer also reported matching `linux/arm64` platform manifests. For each repeat the [offline check](evidence/omni-cpu-zone-20261224/verify.py) compares a SHA-256 digest of the ordered `profiles` array, encoded as compact JSON with sorted object keys. This covers only the selected fields.

**Probe the data path.** In a separate `2026.r5.2` attempt the zone reported `READY`. While the Go harness was still setting up the database, independent `spanner databases execute-sql` calls with `--timeout=5s` returned 12345 for `SELECT 12345` and timed out on `SELECT COUNT(*) FROM Ranked`. The database creation operation then showed `DONE`. A later check against the same database returned 12345, 0 and 12345 for constant, table and constant probes. Both plain paths subsequently succeeded, but `AddSplitPoints` exceeded its 180-second deadline before the peer launch. A fresh deployment completed the same sequence. The earlier read timeout occurred before `RunWithClients` returned.

In an incomplete `2026.r4-lts.5` attempt, the zone and root already showed `READY` and database creation showed `DONE`. Two probe sequences 81 seconds apart returned 12345, timed out reading the table and returned 12345 again, each with a five-second CLI deadline. The same database subsequently passed the empty-table preflight in Go and returned 32,768 to the CLI after seeding. Adding split points to that database then reached its 180-second deadline before B could join. On a fresh LTS deployment, `SELECT 12345` and `SELECT K FROM Ranked LIMIT 0` succeeded while the point lookup for key 1 and the count both timed out. An earlier count failed without a specific cause. After seeding, both plain paths succeeded. Docker reached the 420-second deadline polling the split command before peer startup. We did not establish whether the service had applied the split points. Keep constant queries and table reads as separate milestones.

**Failed attempts and limits.** A 2304 MiB uncapped root timed out during deployment creation at five minutes on both `2026.r4-lts.5` and `2026.r5.2`. The LTS startup log included five server process segmentation faults. One 3250m LTS run at the same memory cap also reached a shorter 115-second test deadline. Two uncapped `2026.r6.3` attempts at 2304 MiB also failed. In one, which predates the zone readiness check, database bootstrap returned `Unavailable` with EOF. The other completed both plain paths but ran out of time adding split points. Memory, CPU settings and deadlines varied. The observations do not identify a single cause. Check zone readiness, membership, the admin API and a read of the target table before timing a workload.

### Revised Go sources

Across all three images, the revised CPU patch alone reproduced the 18 quota steps. We tested the standalone join with the zone patch alone. With both patches applied to the same base, all 78 joint `PROFILE` observations matched the earlier runs. The archive keeps the individual quota readings and a digest of the selected profile fields for each image. The [source records](evidence/omni-cpu-zone-20261224/lifecycle.json) identify the patches and reconstructed source trees by SHA-256. We did not hash the executables. Earlier standalone probes and the first five interruptions lack exact source identities. We did not repeat the separate `2026.r5.2` startup and pressure trials.

With 2750 MiB for A, 1536 MiB for B and Docker `--cpus=3.25` per server, each join succeeded. After `peer.Close()` both servers still accepted separate limits of 1000m and 500m. A write through B remained visible at both endpoints. Both rejected changes after the owner closed.

| Image | Start through root data and membership checks (s) | Add B (s) |
| --- | ---: | ---: |
| `2026.r4-lts.5` | 77.078 | 16.086 |
| `2026.r5.2` | 71.595 | 7.836 |
| `2026.r6.3` | 25.524 | 6.303 |

With uncapped CPUs and 2304/1792 MiB, `2026.r5.2` and `2026.r6.3` joined. A canceled `2026.r6.3` join removed B. The LTS root reached the 300 s deployment deadline once, before the successful capped trial. Changing both limits prevents isolating either effect.

### Independent amd64 controls

Workers reported separate `linux/amd64` checks using Docker and the bundled CLI on single 2750 MiB roots. Their checkout differed from the requested revision. These commands did not exercise the Go patches.

- On `2026.r4-lts.5`, the worker ran three sequences of five probes. Each sequence began and ended with `SELECT 12345` and included three queries against the empty `Ranked` table. Each command took 105 to 137 ms. They used a five-second host deadline and the default CLI timeout.
- On `2026.r6.3`, the value 42 survived four quota changes without a restart.
- On LTS, creating the index and adding seven split points took 52.450 s and 2.882 s with an empty table, and 44.677 s and 2.682 s with 32,768 rows. Both forced paths agreed in each case. An earlier attempt reached its 70 s host deadline during index creation, before adding splits.
- On `2026.r5.2` the empty, unindexed table went from zero to seven split points in 1.830 s. A configuration copy failed in an earlier attempt. A final server-list command omitted the zone after a successful readiness check.

These outcomes leave the cause of the local timeouts open. Hosts, architectures and the scope of the deadlines differed.

## Offline replay

From the research repository root, run

```sh
python3 -B knowledge/research/runtime-verification/evidence/omni-cpu-zone-20261224/verify.py
```

The [598 retained batches](evidence/omni-cpu-zone-20261224/batches.json.gz) contain 28,040 `NORMAL` and 3,455 `PROFILE` calls, excluding warm-ups. The `measured` series has shorter interleaved batches. Keep it separate from `pressure`. The `roots` trial stops at the memory preflight and `paired` starts with a fresh database. Each `wall_us` value measures client time from `QueryWithOptions` through draining and decoding on a prepared single-use transaction. `batch_us` covers all lanes until completion. Startup fields `launch`, `zone_t`, `db_t` and `sql_t` are cumulative microseconds. For each launch, `attempts` counts calls to `spanner deployment zones list` up to and including the first successful poll showing one `READY` zone. Rates divide calls by the sum of batch wall times. Use a nearest-rank p95 over calls, with no inference of statistical independence across lanes.

Each batch records common decoded results. The payload check verified distinct keys and 128-character contents before retaining the count and key sum. For profiles, the collector verified common plan hashes after clearing execution statistics from each node, plus common scan, dispatch and optimizer fields. CPU and elapsed times are per call. Where available, `first_scan_executions` comes from the first plan in the batch. A missing sample is unknown. The [offline checks](evidence/omni-cpu-zone-20261224/verify.py) recompute the expected SQL values from the seed and compare the saved statistics. They cannot reconstruct full plans. Cgroup deltas bracket whole batches, so accumulated throttling includes background threads and cannot be charged to one query. Per-container memory peaks need not coincide.
