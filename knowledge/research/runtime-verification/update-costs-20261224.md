---
type: Research Note
title: Single-row updates, index maintenance and commit waits on managed Spanner and Spanner Omni
description: Matched mutation counts for four index layouts, two write APIs and six changes, with read-write overlap controls and transaction statistics on managed Spanner and arm64 Omni.
tags: [managed-spanner, spanner-omni, googlesql, mutations, indexes, statistics, locks, runtime-verification]
status: draft
sources:
  - id: update-replay
    resource: evidence/load-state-20261224/writes.py
    title: DDL, update inputs, reader SQL and expected counters
  - id: write-sample
    resource: evidence/load-state-20261224/writes.json
    title: Single-row commits, lock controls and tagged transaction statistics
  - id: participant-fixture
    resource: evidence/load-state-20261224/participants.py
    title: Split points, update keys, query controls and replay checks
  - id: participant-sample
    resource: evidence/load-state-20261224/participants.json
    title: Routed reads, confirmed writes and tagged transaction statistics
  - id: load-verifier
    resource: evidence/load-state-20261224/verify.py
    title: Offline integrity and coverage checks
  - id: earlier-sizes
    resource: managed-transaction-bytes-20261219.md
    title: Earlier tagged write and read sizes
---

# Single-row updates, index maintenance and commit waits on managed Spanner and Spanner Omni

On December 24, 2026 (UTC), we measured single-row GoogleSQL updates on managed Spanner and on Spanner Omni `2026.r5.2` (`arm64` and `amd64`). All three targets returned the same mutation count for each of 480 corresponding commits. A second test held a read open while another session wrote a single row. Each of 114 trials on managed Spanner had the same pending or completed outcome on Omni `arm64`. Adding an index or updating more columns increased some counts without a proportional increase in client commit time. The [earlier transaction size study](managed-transaction-bytes-20261219.md) used a different sequence of writes and tags.

## Scope and artifacts

The DDL, `seed(i)` generator, `UPDATES` payloads, statements, `READS` queries, `STATS_SQL`, and expected counts are archived in [writes.py](evidence/load-state-20261224/writes.py). Client timings rounded to microseconds, commit timestamps and mutation counts are archived in [writes.json](evidence/load-state-20261224/writes.json). Run `python3 -B verify.py` offline in the evidence directory using [verify.py](evidence/load-state-20261224/verify.py) to check the retained dataset.

The local `linux/arm64` runs used local image ID `sha256:09fbca681b5185bb223cae2b0d87276b47b7541f2a4901c4f28522f7ff27ce05`, and the independent `linux/amd64` runs used registry digest `sha256:7cc850b9f6a1846df120e66e2bfa75eb7d85d47ba13a711e2c189b5bab69a7a2`. These runtime identifiers were recorded outside the compact SQL and JSON evidence files and are not checked by `verify.py`. The hosts, clients and database layouts also varied.

Each test database held 2 `Parents` rows with keys `1` and `2` alongside 1,000 `Items` rows from `seed(1)` through `seed(1000)`. Four cumulative schema layouts were evaluated in sequence on managed Spanner and Omni `arm64`, and on a fresh database per layout on Omni `amd64`.

- `base` defines `Items` with a `STORED` generated `IsActive` `BOOL` column evaluating to `TRUE` or `NULL` from `DeletedAt`.
- `stored` adds secondary index `ByRef(RefKey) STORING (A, B)`.
- `active` adds `NULL_FILTERED` index `ItemsByActive(IsActive, RefKey)`, named `ByActive` on `amd64`. The archive normalizes the index name to `ItemsByActive`.
- `fk` adds an enforced foreign key on `Pid` referencing `Parents(Id)` with its service-managed backing index. Managed Spanner and Omni `arm64` reported `SPANNER_IS_MANAGED` on the same index. The `amd64` snapshot retained the index name only for that comparison. Treat the name as an observation.

## Standalone updates

Each target ran 480 standalone commits updating `Id = 1` across four layouts, six column changes and two APIs. For each combination, the harness alternated the change and its reversal five times, with no recorded transaction retries in the retained runs. The ten observations appear in this order in each `solo` group. `work_<api>_<layout>_<change>` doubles as a transaction tag on managed Spanner and Omni `arm64` and serves as a comparison label on `amd64`. The table gives the DML mutation count per commit in either direction. It does not test a service limit.

| Layout | `A` | `A+B` | Move `RefKey` | Flip `DeletedAt` | Change `Pid` | All five |
| --- | --- | --- | --- | --- | --- | --- |
| `base` | 2 | 3 | 2 | 3 | 2 | 7 |
| `stored` | 4 | 6 | 6 | 3 | 2 | 11 |
| `active` | 4 | 6 | 8 | 4 | 2 | 12 |
| `fk` | 4 | 6 | 8 | 4 | 4 | 14 |

Across all 1,440 commits the Mutation API matched DML for `A`, `A+B`, `RefKey` and `Pid`. It added one mutation for the `DeletedAt` change and for the update of all five columns in every layout. For example, these two cases cost 4 and 8 mutations on `base` and 5 and 15 on `fk` through the Mutation API.

On managed Spanner under `stored`, median elapsed client commit time across 10 commits each for `A` versus `A+B` was `15.424 ms` versus `15.2485 ms` for DML and `33.179 ms` versus `29.6585 ms` for Mutation API. DML execution completed before the commit timer started, whereas total elapsed time started before transaction begin. Treat all client timings as advisory only and do not rank hosts from them.

## Pending commits with a reader present

Managed Spanner and Omni `arm64` ran 114 separate lock probes each (38 read-update pairs repeated 3 times). A read-write holder ran one SQL read while a distinct writer session waited to commit a single-row Mutation API update. The harness checked the commit future right before holder rollback against a `550 ms` target measured from before the commit call (observed `550.097 ms` to `590.255 ms` combined across both targets), then checked the committed row afterwards and restored it.

Both targets produced 54 pending and 60 completed commits. These read and update combinations were pending in all three trials for every applicable layout.

| Read held open | Updates still pending |
| --- | --- |
| Base table `A`, row 1 | Change `A` |
| `ByRef` reading `A`, row 1 | Change `A`, change both stored columns or move `RefKey` |
| `ByRef` reading `B`, row 1 | Change both stored columns |
| `ItemsByActive` reading `Id`, row 1 | Flip `DeletedAt` |

With the `ByRef` read of `B`, the writer was pending in 0/9 trials for `A` alone and 9/9 for both columns per target. With the `Parents` read of `Id = 2`, the child `Pid` update was pending in 0/12 trials. Layouts without an enforced foreign key contribute nine of those twelve. These observations do not identify individual locks. See `lock_cases()` and `READS` for all controls.

## Transaction statistics

In `SPANNER_SYS.TXN_STATS_TOP_MINUTE` on managed Spanner and Omni `arm64`, every returned work tag reflected 10 attempts including restores with zero aborted transactions. Every returned work tag reported `AVG_PARTICIPANTS = 1` (all 48 managed tags and all 42 returned Omni `arm64` tags, with six Omni `arm64` tags absent from the view), so these runs cannot quantify incremental multi-participant commit costs or prove the absence of two-phase commit. Managed Spanner reported positive `AVG_BYTES` on all 48 rows. On Omni `arm64`, 6 DML groups reported zero `AVG_BYTES` and the corresponding 6 Mutation API groups had no visible tag (two distinct observations) covering `A`, `A+B`, `RefKey`, and `Pid` on `base`, plus `Pid` on `stored` and `active`. The counts above come directly from each commit. Neither a missing tag nor a zero average measures the bytes written by a particular commit. The `amd64` test did not collect these statistics.

The managed trials above did not separate multi-participant commits. [Q14](optimizer-open-questions.md#q14) tracks the separate question of intermediate writes within a transaction.

## Single-zone participant controls

We ran two independent local deployments of Spanner Omni `2026.r5.2` on `arm64` inside private containers sharing 4 vCPUs and 7.74 GiB of memory. These additional trials ran only on Omni. We recorded the image, shared VM resources and server startup order separately from the compact JSON receipts. Each deployment used one logical zone with `single_server=false`, starting with root server `A` and joining server `B` later with one container per server (see [Spanner Omni VM deployment](https://docs.cloud.google.com/spanner-omni/deploy-on-vms) and [Spanner transaction statistics](https://docs.cloud.google.com/spanner/docs/introspection/transaction-statistics)). Fixture SQL, named key lists, and verification checks live in [participants.py](evidence/load-state-20261224/participants.py), and compact receipts live in [participants.json](evidence/load-state-20261224/participants.json).

The `Ranked` table held 32,768 rows (`K = 0..32767`) with 128-byte `P` payloads over four measurement stages. Stage `earlya` ran on root `A` before splitting, stage `divideda` ran on `A` after adding seven manual split points spaced 4,096 keys apart, and the last two stages ran after `B` joined. The forward run issued writes through `A` then `B`, and the reverse run through `B` then `A` (labels `latea` and `lateb` refer to the client endpoint).

Read controls remained separate from write measurements. For the same full aggregate query at optimizer version `9`, `remote_server_calls` stayed `0/0` with `1` scan execution before splitting and rose to `8/8` with `8` scan executions after splitting even before `B` joined. We measured changes in the receiving container's `eth0` byte counter in three sets of three reads per endpoint and deployment. Across 18 full-payload reads per endpoint, the increase per read was 4,799,992 to 4,801,610 bytes via `B` and 0 to 149 bytes via `A`. On `B` each small control was below the 1,024-row read, which was below the full payload. NIC counters include background traffic. These measurements show payload-dependent traffic across the private bridge without identifying split owners or counting physical RPCs.

In each write stage, each key group ran ten rounds where DML updated `P` to 128 copies of `d` and Mutation API restored 128 copies of `s`, with confirmed readback after every commit. The forward deployment tested five key groups (400 commits) and the reverse deployment tested seven (560 commits). Both APIs reported two mutations per row in `CommitStats` regardless of participant count.

| Group after split | `AVG_PARTICIPANTS` | DML `AVG_BYTES` | Mutation API `AVG_BYTES` via `B` |
| --- | --- | --- | --- |
| 2 nearby keys | 1 | 0 | 304 |
| 2 far keys | 2 | 152 | 304 |
| 8 nearby keys (`local8`) | 1 | 0 | 1,216 |
| 8 keys across two ranges (`7+1` or `1+7`) | 2 | 152 to 424 | 1,216 |
| 8 spread keys (`spread8`) | 8 | 1,064 | 1,216 |

Before splitting, every returned statistics row reported one participant. For eight nearby keys versus eight spread keys after splitting, root `A` alone (`divideda`) reported mean DML commit times of 2.82 versus 7.38 ms in the forward deployment and 2.52 versus 5.26 ms in the reverse deployment (`AVG_COMMIT_LATENCY_SECONDS` converted to milliseconds). Each tag covered ten commits. Each commit cost 16 mutations. This association does not isolate the contribution of two-phase commit. The two-range groups ran only in the reverse deployment.

Every DML tag appeared in `SPANNER_SYS.TXN_STATS_TOP_MINUTE`. For the Mutation API, only writes submitted via `B` appeared, in both writer orders. The final poll via `A` saw 25/40 tags in the forward run and 35/56 in the reverse run. Polling both endpoints in the reverse run returned the same rows. The table compares reported averages for the same keys. A missing tag is distinct from a zero average and all writes were independently confirmed. The fixture does not explain why the reported bytes or tag coverage vary.
