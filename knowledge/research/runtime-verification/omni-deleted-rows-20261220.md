---
type: Research Note
title: How old deletions return in a historical scan
description: Compare strong and fixed-time reads across compactions and test which changes affect the deleted-row count on single-server Spanner Omni.
tags: [spanner-omni, googlesql, profile, compaction, timestamp, split-points]
status: draft
sources:
  - id: fixed
    resource: evidence/omni-deleted-rows-20261220/fixed-time.csv
    title: Strong and historical reads before and after two compactions
  - id: bands
    resource: evidence/omni-deleted-rows-20261220/bands.csv
    title: Counts per band around individual write timestamps
  - id: runs
    resource: evidence/omni-deleted-rows-20261220/runs.csv
    title: PROFILE totals, completed compactions and cleanup
  - id: queries
    resource: evidence/omni-deleted-rows-20261220/recipes.sql
    title: GoogleSQL probe inputs and write order
---

# How old deletions return in a historical scan

In these Spanner Omni tests, pre-compaction deletions can appear again in `deleted_rows_scanned` at the same read timestamp `T` after later writes and another major compaction. In the late-split control, splitting an index changed a full-scan sweep's execution count immediately, while historical `deleted_rows_scanned` values stayed unchanged until the next compaction. Version retention, scan counters, and the underlying physical layout remain distinct.

We profiled GoogleSQL on single-server Spanner Omni `2026.r4-lts.3` and `2026.r6.2` on `linux/arm64` on December 20, 2026 (optimizer version 9, each database's own `ANALYZE` package), comparing `deleted_rows_scanned`, per-Scan `deleted_rows.total`, plan shape without execution stats, and visible rows. Scan and deletion counts matched across [4,758 pairs of observations](evidence/omni-deleted-rows-20261220/runs.csv), including 3,744 pairs with explicit read timestamps. All 46 major compactions completed successfully. Each trial uses its own fixed time `T`.

## Splitting an already compacted index

In the `later` trial on both builds, we split two indexes after compacting each as a single range. Each index covered six key groups (bands 0 through 5), and each band held 4,096 deleted keys before its first surviving key. We kept the read timestamp `T` from the end of those deletes, before three later writes. Immediately after splitting, a full-scan sweep showed six executions instead of one, yet every band still reported 4,096 in `deleted_rows_scanned` at `T` on both indexes. Without new application writes, another major compaction produced the same pattern as the six-range column of the separate `paired` trial below. In this test, the split changed execution counts immediately while historical `deleted_rows_scanned` counts followed the ranges present at compaction time, without uniquely identifying a physical unit.

## Same timestamp and same 100 rows

Under seven-day retention, we moved 40,000 pending entries to `DONE` and deleted those keys from another table. Both scans read the first 100 remaining keys in order with no timestamp predicate, comparing exact reads at `T` (the commit containing the 40,000th change) with strong reads in the fixed-time probe.

| Stage | At `T` | Strong |
| --- | ---: | ---: |
| 40,000 changes | 40,000 | 40,000 |
| After major compaction | 0 | 0 |
| 100 more changes | 0 | 100 |
| After another major compaction | 40,000 | 0 |

Both columns report `deleted_rows_scanned`. At the last two stages, the strong read returned the next 100 visible keys. Every read at `T` returned the same 100 visible rows and plan per path. A halfway snapshot reported 20,000 in `deleted_rows_scanned` throughout, and one-second stale reads during quiet periods matched strong reads.

In a table-based workload adapted from [the Tasks example](https://zenn.dev/sinmetal/articles/spanner-tombstone) (seven-day retention, no cursor, no `Timestamp Condition`), both builds returned 100 pending visible rows while `deleted_rows_scanned` fell from 1,000,000 to 0. A pre-update snapshot still returned 1,000,100 pending tasks. A cursor on the first remaining creation time let the index seek skip those deleted entries before compaction, even with timestamp predicate pushdown disabled.

## Which writes shift the boundary

Six bands each began with 4,096 deleted keys and 200 surviving rows. Initial compaction dropped `T`'s `deleted_rows_scanned` (taken just after those deletes) from 4,096 to 0. After `T`, we updated only `Txt` on band 1's last surviving key, moved band 3's last key out of the index prefix, and deleted band 5's last key (all outside the 100 returned rows). The next compaction produced these counts at `T` for the same table with four indexes. Each cell lists bands reporting 4,096 in `deleted_rows_scanned` (others reported 0).

| Index | Three ranges (0–1, 2–3, 4–5) | Six ranges (one per band) |
| --- | --- | --- |
| Ordinary | 2, 3, 4, 5 | 3, 5 |
| With `STORING (Txt)` | 0, 1, 2, 3, 4, 5 | 1, 3, 5 |

In this four-index trial (`paired`), the uncut base table reported 4,096 per band. In touched ranges, exact reads one microsecond before the last relevant change reported 4,096, reads at commit reported 0, and each returned the same 100 IDs in one Scan execution. In earlier controls, modifying four middle bands left the two outer bands of the split table at 0, while its unsplit secondary index reported 4,096 everywhere. Repeated compaction and a separate-table write alone kept the count at 0. In the separate `clocks3` trial, each index had three ranges and the query omitted `Id>=0`. The same bands reported 4,096 as in the three-range column above.

## Where the effect stops

In the interleaved control (`family`), we split the parent at bands 2 and 4. We measured both children and a separate control table. We did not profile the parent itself. Its two [interleaved children](https://docs.cloud.google.com/spanner/docs/schema-and-data-model) each showed three full-scan executions. After initial deletes and compaction, we edited unprojected text fields on a parent row in band 1, a row of child B in band 3, and a row of child A in band 5. At the original snapshot after another compaction, the parent edit left both children at 0 in bands 0 and 1. Only child B reported 4,096 in each of bands 2 and 3, and only child A reported 4,096 in each of bands 4 and 5. Each child edit affected one neighboring band of the same child, and no child inherited the other child's change.

The separate control table stayed at 0 after initial compaction. Its boundaries at `(2,0)` and `(4,0)` fell inside the two corresponding band queries with unbounded `Id`, which reported two Scan executions each, while each interleaved child reported one per band. The wide-row control used an uncut table of 147,456 rows with 1,024 ASCII characters per payload at load time. After payload edits in bands 5 and 18 and another compaction, all 24 bands tracked the later commit.

## Interpretation

The one-hour and 30-day controls reported 2,048 in `deleted_rows_scanned` per tested hard-delete path before compaction and 0 after, and both retained the old snapshot. The database awaiting its own compaction stayed at 2,048. `version_retention_period` governs the historical window for visible rows, and `deleted_rows_scanned` can still shift inside that window.

These observations separate retention, scan counters, and physical layout. Visible-row selection depends on the read timestamp for each key and column (governed by [timestamp bounds](https://docs.cloud.google.com/spanner/docs/timestamp-bounds)). Skipping old entries in `deleted_rows_scanned` appears to depend on the latest relevant write included in a compacted range of the table or index, so a read earlier than that write may count older deletions again. Fresh, uncompacted changes can contribute separately. Visible rows stayed correct in every case, and a zero counter alone cannot establish that older records have been physically removed.

[Spanner's 2017 Ressi description](https://storage.googleapis.com/gweb-research2023-media/pubtools/3851.pdf#page=11) describes active and inactive files for recent and older versions of row-key/column values in a layered store. These Omni results support range-local cutoffs, without identifying files, proving physical erasure, or guaranteeing that splits map to one file.

## Reproduction

[Reproduction SQL](evidence/omni-deleted-rows-20261220/recipes.sql) specifies schemas, seed keys, reads, and commit points. [Runtime details](evidence/omni-deleted-rows-20261220/runtimes.json) record the local Docker image ID (`ImageID`) checked against each running container's `.Image` field. Compare package names within a database. Two independent runs can generate the same name in the same second. Compare [fixed reads](evidence/omni-deleted-rows-20261220/fixed-time.csv), [pending tasks](evidence/omni-deleted-rows-20261220/pending.csv), [retention windows](evidence/omni-deleted-rows-20261220/deletes.csv), [key bands](evidence/omni-deleted-rows-20261220/bands.csv), and [wider rows](evidence/omni-deleted-rows-20261220/wide.csv). For the retention comparison, only the 30-day database on LTS and only the one-hour database on `r6.2` had been compacted at `step1`. Match by treatment. The [offline verifier](evidence/omni-deleted-rows-20261220/verify.py) checks compact observations, keeping the original server runs separate.

The raw checks also compared query and Scan counters, results, returned timestamps, effective version, and statistics package. Follow `current` in `before` and `after`, then `prior-end` in `delta` and `twice` to keep the read timestamp fixed. The CSV files group repetitions of the same observation. The plan and result identifiers are SHA-256 prefixes compared within a build and access path. Whole-range sweeps, split readiness and 400 additional snapshot checks are outside the 4,758 pairs. The archive excludes raw logs and does not time the queries. Run `make check` in the repository root.
