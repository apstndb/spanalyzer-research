---
type: Research Note
title: Four controls for optimizer versions, scans, and array bindings on Omni
description: Compare a false fifth UNION arm, timestamp pruning between writes, correlated arrays and scan histogram buckets on two Linux architectures.
tags: [spanner-omni, googlesql, optimizer, profile, compaction, split-points]
status: draft
sources:
  - id: matrix
    resource: evidence/omni-open-controls-20261220/recipes.sql
    title: Schema, seed recipes and query variants
  - id: v5
    resource: evidence/omni-open-controls-20261220/q8.csv
    title: Effective version and visible scans
  - id: time
    resource: evidence/omni-open-controls-20261220/q9.csv
    title: Commit timestamps, boundaries and counters
  - id: arrays
    resource: evidence/omni-open-controls-20261220/q11.json
    title: Ordered arrays and child links
  - id: buckets
    resource: evidence/omni-open-controls-20261220/q17.csv
    title: Bucket counts across historical and strong reads
---

# Four controls for optimizer versions, scans, and array bindings on Omni

On 2026-12-20 UTC, two independent GoogleSQL runs on Spanner Omni `2026.r4-lts.3` (`linux/amd64` and `linux/arm64`) agreed on the selected observations across 117 cases each. We compared results, selected plan fields, and counters. Timing and internal storage layout remain outside this comparison, and these observations do not establish managed Spanner behavior.

Each run used fresh local fixtures. Q9 and Q17 each pinned a fixed manual statistics package per database. The local harness imported `OmniProbe` from the [Omni helper](../../../tools/omni_probe.py) to handle `ANALYZE`, package pinning, and compaction. The Q9 and Q17 `amd64` reports embedded the full helper source, matching `tools/omni_probe.py` byte for byte. No separate `arm64` source hash was recorded. Only Q17 added manual splits and checked the number of `Scan` executions twice per table. Q8 and Q11 used default statistics. Client implementations and commit batching differed across runs.

## Q8

Under an API request for optimizer v5, four inline `MIN` arms reported v5. Adding a fifth arm with `WHERE FALSE` changed the reported effective version to v4 even though both queries still read 20 rows through four `Scan` nodes. The fifth arm left a `Unit Relation`. Because `MIN` over no qualifying rows contributes `NULL`, every positive control still returned `1`. Live scan count alone does not predict the reported version.

| Inline arms | 1 | 4 | 5 | 5, last false |
| --- | --- | --- | --- | --- |
| Effective version with API v5 | 5 | 5 | 4 | 4 |
| Rows scanned | 5 | 20 | 25 | 20 |

Reading a shared top-level CTE instead of the table reported v4, one `Scan`, and five rows scanned across all four shapes under API v5. A v5 statement hint with API v5 kept all eight shapes at v5, and API v9 kept all eight at v9. One view definition with `WITH` failed at DDL time. Two nested `WITH` forms each failed under all three query settings. All seven rejections reported `InvalidArgument`. These rejections do not describe how a valid view executes.

The retained 31 `amd64` cases come from the repeat run, which confirmed a single `127.0.0.1` port binding before seeding. The original run did not confirm a loopback-only binding. Both runs agreed after decoding the integer results. Only one set is counted per architecture. See [versions and scans](evidence/omni-open-controls-20261220/q8.csv).

## Q9

We set the statement hint `ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN` to `TRUE` and `FALSE` under optimizer v9. The first commit wrote 7,168 rows, and the second filled 1,024 gaps. We compacted between commits in one database and left the other untouched. After the second commit, we queried each database before and after a final compaction. Here `t1` and `t2` denote the first and second commit timestamps.

| Strict lower bound on `Stamp` | `t1` minus 1 µs | `t1` | `t2` minus 1 µs | `t2` |
| --- | --- | --- | --- | --- |
| Matching rows | 8,192 | 1,024 | 1,024 | 0 |
| Pushdown on, compacted between writes, before final compaction | 8,192 | 1,024 | 1,024 | 0 |
| Pushdown on, other three stages | 8,192 | 8,192 | 8,192 | 0 |
| Pushdown off, all four stages | 8,192 | 8,192 | 8,192 | 8,192 |

With pushdown enabled, the middle two bounds saved reads only in the database compacted between commits. Its final compaction erased that saving. At `t2`, all four stages skipped every row with pushdown enabled. Adding `SUM(BYTE_LENGTH(V))` to `COUNT(*)` preserved the scan totals. Each statement had one `Scan` execution and zero deleted rows scanned. See [64 timestamp controls per run](evidence/omni-open-controls-20261220/q9.csv).

## Q11

Under optimizer v9, reversing the projection order of two correlated `ARRAY` subqueries reversed the order of their input scans. The first `Compute Struct` kept `struct.PartC` pointing to `$PartC`, and the second kept `struct_1.PartC` pointing to `$PartC_2`. Both `Seek Condition` entries still referenced `$PartDigest` and `$PartB` from `GuardProbes`. A cut at `PartC < 120` followed `LeftEntries` across positions, removing 125 and leaving 115, while `RightEntries` kept 215 and 225. Probe IDs 1, 3, and 4 appeared in that order. In these plans, follow the links to the scan to identify the source because the suffix tracks position alone. See [bindings and ordered results](evidence/omni-open-controls-20261220/q11.json).

## Q17

Under optimizer v9 we alternated four short and four long intervals around 1,000 rows. We compacted once with 512-byte payloads and again after reducing them to 64 bytes, then saved a read timestamp. We then edited only an unprojected column at the first key of one long interval and later three more, ending each step with compaction. Both the saved snapshot and strong reads scanned 8,000 rows in eight executions and reported 18 samples. Samples in the table are bucket counts from the `Scan` operator's `executionStats.scanned_rows.histogram`.

| Long interval | Observed small bucket | Samples at the saved timestamp after 0, 1, 4 edits | Samples on strong reads |
| --- | --- | --- | --- |
| 1,003 | 1 to below 4 | 4, 3, 0 | 4, 4, 4 |
| 1,004 or 1,005 | 4 to below 16 | 4, 3, 0 | 4, 4, 4 |

The bucket starting at zero gained one sample for each edited interval on the saved snapshot, while the bucket starting at 256 kept eight. This is consistent with a boundary after 1,000 rows. The small buckets span several values, so the exact sample sizes remain unknown. The [histogram counts](evidence/omni-open-controls-20261220/q17.csv) use the lower bound in each `lo_*` column name. Blank counts indicate absent buckets.

## Reproduction

The image IDs for these two Linux runs were `sha256:d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab` (amd64) and `sha256:952455576a4c52aeafbb3136d43de8778dc35e3e38fa86b58297d3f4a8e2468a` (arm64). The two architectures used separate disposable containers. Every test container was removed.

Use the [schema and SQL](evidence/omni-open-controls-20261220/recipes.sql) for the case matrix. Run [the offline check](evidence/omni-open-controls-20261220/verify.py) to verify coverage and compare the retained fields. See [Open questions](optimizer-open-questions.md) for the next controls.
