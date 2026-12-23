---
type: Research Note
title: When an index saves work on Spanner Omni
description: Compare plan choices, early stops, deleted entries, child writes, generated columns, backing indexes and nullable keys on two Omni builds.
tags: [spanner-omni, googlesql, profile, indexes, foreign-key, mutation-count, optimizer]
status: draft
sources:
  - id: fixture
    resource: evidence/storage-probes-20261222/schema.sql
    title: Tables, index keys and physical layouts
  - id: runs
    resource: evidence/storage-probes-20261222/runtime.json
    title: Spanner Omni image identities, statistics packages and completed compactions
  - id: boundaries
    resource: evidence/storage-probes-20261222/boundary-runs.json
    title: One-table optimizer version and seek controls
  - id: generated
    resource: managed-index-shapes-20261217.md
    title: Earlier index and expression controls
  - id: deleted
    resource: omni-deleted-rows-20261220.md
    title: Deleted rows under point-in-time reads
---

# When an index saves work on Spanner Omni

On 2026-12-22 UTC, we tested six storage and index questions on local `linux/arm64` single-server Spanner Omni containers, `2026.r4-lts.3` (LTS) and `2026.r6.2` (r6.2), using `google-cloud-spanner` `3.72.3` and Python `3.13.7`. These are local observations. This run did not test managed Spanner or benchmark throughput.

The two original runs used the same schema (19 tables), seed fixture, and execution order. After loading data, each run executed `ANALYZE`, froze the new `analyze_*` package with `ALTER STATISTICS ... SET OPTIONS (allow_gc=false)`, and passed `optimizer_statistics_package` explicitly for every `PLAN` and `PROFILE` pair while recording the requested package and effective optimizer version.

Combined across all experiments, the runs total 1,250 `PLAN` and `PROFILE` pairs (265 original pairs per build, 48 additional r6.2 unhinted repeats, 240 separate `AscSeries` hint pairs per build, and 96 new ordered-read pairs per build) plus 12 separate rejected hint cases (all `INVALID_ARGUMENT`).

Sorted row digests agreed across builds on all 265 original pairs. In those runs, `PLAN` and `PROFILE` matched on reduced relational shapes (node numbers, relational names, scan targets and types, and relational child links) within every pair. Eight original pairs changed access paths between builds, and six changed `rows_scanned`. Each container generated its own statistics. These comparisons cannot isolate a build effect. The tables separate live `rows_scanned`, `deleted_rows_scanned`, and returned rows.

A [separate managed replay](managed-observe-20261222.md#replaying-the-storage-suite) matched the LTS projection. [Alternating two statistics packages](managed-observe-20261222.md#audit-reads-under-two-statistics-packages) on one managed database reproduced both unhinted audit access paths.

## Logical deletes

Extending [prior checks](omni-deleted-rows-20261220.md), we compacted 10000 `Jobs` rows with `DeletedAt` `NULL` and unique `ActiveToken` values `t00001` through `t10000`. Initially, both forced index queries read 10000 live and 0 deleted rows. `UPDATE Jobs SET DeletedAt = @ts WHERE JobId <= @cutoff` with `@cutoff=9000` cost 36000 mutations and left `JobsByDeletedCreated` on `(DeletedAt, CreatedAt)` reading 1000 live plus 9000 deleted rows for `DeletedAt IS NULL`, with `JobsByActiveToken` unchanged. `UPDATE Jobs SET ActiveToken = NULL WHERE JobId <= @cutoff` with the same cutoff cost 27000 mutations and left the `NULL_FILTERED` index on `(ActiveToken, CreatedAt)` reading 1000 live plus 9000 deleted rows for `ActiveToken IS NOT NULL`. After the second `CALL compact_all()` completed, both paths read 1000 live and 0 deleted rows.

| Pre-compaction v9 slice (two index orders) | `DeletedAt IS NULL` equality path | `NULL_FILTERED` `ActiveToken IS NOT NULL` path |
| --- | --- | --- |
| Whole active set (1000 rows) | 1000 live, 9000 deleted | 1000 live, 9000 deleted |
| Survivor tail (1000 IDs) | 1000 live, 0 deleted | 1000 live, 9000 deleted |
| Changed `CreatedAt` slice (0 rows) | 0 live, 9000 deleted | 1000 live, 9000 deleted |

Because `CreatedAt` follows a fixed equality in the first index and a range over distinct tokens in the second, do not attribute the tail difference solely to `NULL_FILTERED`, and draw no inference about physical reclamation or history.

## Interleaving and writes

`INTERLEAVE IN PARENT Parents ON DELETE CASCADE` on `StrictChildren` required the parent row, while `INTERLEAVE IN Parents` on `LooseChildren` did not. A missing parent returned `NOT_FOUND` on `StrictChildren` and committed with 3 mutations on `LooseChildren`. With a parent present, both cost 3 mutations, and both joins used `Cross Apply` reading 1 parent plus 10 children.

Each build ran four baseline writes and 42 transaction pairs in separate multiplexed sessions. For each pairing we ran three rounds without retries. After the first transaction executed its statements, we started the second, sampled its status at 550 ms, then committed or rolled back the first.

A second child `INSERT` into either layout finished before release with 3 mutations in all 30 runs during a blind parent `Note` update (commit or rollback), a `CONCAT(Note,'x')` read-modify-write (commit), or a parent `DELETE` (commit or rollback). After a committed parent `DELETE`, parent and strict child were absent while the loose child remained. Blind same-row `SET Note='changed'` pairs also finished before release (3/3). In all nine positive controls (concurrent `CONCAT` appends, `MAX(Seq)+1` allocators, or counter increment-read-insert), the second transaction stayed outstanding in commit at 550 ms and returned `ABORTED`. Each allocator computed 1 on both sides, committed holders cost 2 or 4 mutations respectively, and one allocation remained. Avoid generalizing locks or throughput.

## Generated columns

Across 10000 `Docs` rows, expression predicates and stored-column equivalents returned identical results, extending [earlier shapes](managed-index-shapes-20261217.md).

| Predicate (`Docs`, 10000 rows) | v4 to v6 | v7 to v8 | v9 | Direct column (v4 to v9) |
| --- | --- | --- | --- | --- |
| `LENGTH(Code)=@len`, `Code<=@code ORDER BY Code DESC LIMIT 1` | 10000 (`DocsByCodeLen`, `Sort Limit`) | 9900 (`DocsByCodeLen`, `Sort Limit`) | 1 (no sort) | 1 (`CodeLen`) |
| `FORMAT_TIMESTAMP` Tokyo two-day range | 10000 (`Docs`) | 10000 (`Docs`) | 192 (index) | 192 (`DayJst`) |
| `STARTS_WITH(LOWER(Email), @prefix)` | 10000 (`Docs`) | 10000 (`Docs`) | 117 (index) | 117 (`EmailLower`) |
| `LOWER(Email)` equality | 10000 (`Docs`) | 10000 (`Docs`) | 1 (index) | 1 (`EmailLower`) |

Distinguish scanning an index from seeking a narrow bound, and assume no universal expression rewrite guarantee.

## Ordered reads

A separate two-table run loaded only `AscSeries` on `(GroupId ASC, Seq ASC)` and `DescSeries` on `(GroupId ASC, Seq DESC)`, each with 20 groups of 500 rows (`Seq` 1 to 500) where `Flag` is true exactly when `Seq` is a multiple of 13. Both Omni builds (`2026.r4-lts.3` and `2026.r6.2`), each using its own frozen package, produced identical reduced projections across 96 `LIMIT 1` `PLAN` and `PROFILE` pairs per build over optimizer versions v4 through v9.

Aligned scans (1, 13, and 7 rows) used no sort. Whole-table queries that read 501 rows used two `Minor Sort Limit` nodes. Queries that read 10,000 or 500 rows used one `Sort Limit` node except on v5 with a fixed `GroupId`, `Flag = TRUE`, and opposite `Seq` order, which used two `Sort Limit` nodes. These counts do not establish physical scan direction.

| Scope and `ORDER BY` (`LIMIT 1`, v4 to v9) | `AscSeries` scanned | `DescSeries` scanned |
| --- | --- | --- |
| Whole table, `GroupId ASC, Seq ASC` | 1 | 501 |
| Whole table, `GroupId ASC, Seq DESC` | 501 | 1 |
| Whole table, `GroupId DESC, Seq ASC` | 10000 | 10000 |
| Whole table, `GroupId DESC, Seq DESC` | 10000 | 10000 |
| `GroupId = 7`, `Seq ASC` | 1 | 500 |
| `GroupId = 7`, `Seq DESC` | 500 | 1 |
| `GroupId = 7 AND Flag = TRUE`, `Seq ASC` (`Seq = 13`) | 13 | 500 |
| `GroupId = 7 AND Flag = TRUE`, `Seq DESC` (`Seq = 494`) | 500 | 7 |

Mixed `GroupId ASC, Seq DESC` over `AscSeries` used `Minor Sort Limit`, reading 501 rows for up to 500 outputs and 1001 rows for 501 or 1000 outputs. With `Flag`, the first 38 outputs fit one group at 513 reads, and 39 or 76 outputs read 1013 rows. For `(GroupId=1 OR (GroupId>@gap AND Flag))` with `LIMIT 1`, reads held at 513 across gaps 1, 2, 4, and 9, consistent with checking for one eligible row in the next visited group.

For `GroupId=1 OR Seq >= @first` on `AscSeries`, the `500 + @first` and `1000 + @first` gap counts (for `LIMIT + OFFSET` up to 500 and at 501 respectively) apply at v9 width 0 in the 48 original disjunctions per build (v4, v5, and v9) and at widths 0 and 1, including forced widths, in the supplementary `OFFSET 0` and `OFFSET 500` controls. When `@first=1` there is no gap, so width 2 gives the same counts. Separate end-of-range controls capped reads at the range size.

A separate run with only `AscSeries` used a fresh frozen package per build and matched across both builds on all 240 pairs per build (versions v4 to v9, variants `nohint`, `base`, `0`, `1`, `2`, `@first` in `1`, `7`, `13`, `103`, `OFFSET` `0`, `500`), while `SEEKABLE_KEY_SIZE=0` without `FORCE_INDEX` returned `INVALID_ARGUMENT` across all 12 negative controls (`@first=1`, `OFFSET 0`, v4 to v9, both builds).

```sql
SELECT GroupId, Seq FROM AscSeries@{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=2}
WHERE GroupId=1 OR Seq >= @first
ORDER BY GroupId, Seq DESC LIMIT 1 OFFSET 500
```

Each successful `@first` disjunction case used two `Minor Sort Limit` nodes and a `Split Range`. Unhinted queries (`nohint`) and `FORCE_INDEX=_BASE_TABLE` alone (`base`) both reported a `Filter Scan.seekable_key_size` of `2` on v4 to v6 and `0` on v7 to v9. The numeric variants add `SEEKABLE_KEY_SIZE` to `base` as shown above. At `@first=103`, `OFFSET 500` always returned `(2, 500)`.

| Reported width (`@first=103`) | `OFFSET 0` scanned | `OFFSET 500` scanned | `OFFSET 500` scan emitted | Condition and `Seek Count` (`OFFSET 500`) |
| --- | --- | --- | --- | --- |
| `2` (`nohint`/`base` on v4 to v6) | 501 (`Seek Count` 4) | 899 (`500+398+1`) | 899 | `Seek Condition`, `Seek Count` 6 |
| `0` (`nohint`/`base` on v7 to v9) | 603 | 1103 (`1000+103`) | 899 | Residual, `Seek Count` absent |
| `1` (v4 to v6) | 603 | 1103 | 1103 | `Seek Condition`, `Seek Count` 1 |
| `1` (v7 to v9) | 603 | 1103 | 899 | Residual, `Seek Count` 1 |

At `@first=103` and offset 500, forcing width 2 on v7 through v9 recovered the 899 reads seen on v4 through v6. Forcing width 0 on the earlier versions reproduced the 1103 reads. Width 1 changed the placement of the condition and the number of rows emitted by `Scan` while scanning 1103 rows in both cases. This model is local to this disjunction and data, with no claim about split counts, general reverse-scan support, or transport.

## Descending keys

`INFORMATION_SCHEMA` listed only `TypeCode ASC` as the explicit key of each managed child index on `AscAuditLogs` and `DescAuditLogs`. For `TypeCode='red'` and `TenantId='0'`, `ORDER BY CreatedAt` with `EventId` `LIMIT 1` forced onto the observed backing index read 1 row with no sort when matching base primary-key direction and 10 rows with `Sort Limit` in the opposite direction, consistent with inherited suffix direction without catalog proof. `DescFirst`, `AscFirst`, and `DescTail` each had `TypeCode` as a primary-key prefix and no distinct managed child index, and `DescParent` with a descending primary-key reference showed no managed parent index.

Unhinted at v4, both builds picked the backing index. At v5 and v9, LTS picked the backing index while r6.2 picked the table, shifting `AscAuditLogs` (`ASC`/`DESC`) and `DescAuditLogs` (`ASC`/`DESC`) from `1/10/10/1` on LTS to `10/100/100/1` on r6.2 with identical top IDs. Forty-eight extra r6.2 pairs with two explicit packages in `A/B/A/B` order confirmed those 12 unhinted cases afterward. Look up the generated name in each database. These service-managed indexes do not support `STORING`. The test does not establish a general prediction rule.

## Nullable primary keys

`NullableKeyItems` and `HiddenKeyItems` both used `(Bucket, ItemId)` with no default across 24 successful writes per build. On DML and buffered `INSERT`, buffered `INSERT_OR_UPDATE` and `REPLACE` of fresh rows, and buffered `UPDATE` of existing rows, omitting `Bucket` cost 2 mutations while supplying explicit `NULL` cost 3. DML `INSERT` with `DEFAULT` and DML `UPDATE` setting `Val` with `Bucket IS NULL` and matching `ItemId` each cost 3 mutations. Readback of `Bucket`, `ItemId`, and `Val` verified the intended null or value including `HIDDEN`, with no general billing or byte-size conclusion.

## Reproduction

1. On a disposable Omni instance, create an empty GoogleSQL database for each run and apply [schema.sql](evidence/storage-probes-20261222/schema.sql) in statement order.
2. Run [fixture.py](evidence/storage-probes-20261222/fixture.py) to print 55 replayable Mutation API insert batches as one JSON line per batch, interpreting `CreatedAt` timestamps as UTC. Apply only `initial` batches first, and stage `rollback`, `commit`, and `rmw` batches immediately before their corresponding concurrent controls.
3. Generate and pin a fresh `ANALYZE` statistics package per run as described above. Use separate runs with fresh packages for the hint controls (`AscSeries` only) and matched orders (`AscSeries` and `DescSeries` only).
4. Query live backing-index names on the target database with the lookup statements in [catalog.json](evidence/storage-probes-20261222/catalog.json) and avoid reusing recorded physical names.
5. For each row in [lts-measurements.json](evidence/storage-probes-20261222/lts-measurements.json), look up `query` in [queries.json](evidence/storage-probes-20261222/queries.json) for `sql` and `params`, binding `STRING` for text, `INT64` for integers, and `TIMESTAMP` for `fromTs`, `toTs`, and `ts`. Execute `PLAN` and then `PROFILE` via `ExecuteSql` in separate single-use snapshots with the row's requested optimizer version. Read `optimizer_version` and `optimizer_statistics_package` from `PROFILE` `queryStats`, and map each row's `plan` and `profile` keys into [relations.json](evidence/storage-probes-20261222/relations.json).
6. For the `before`, `partial`, `after`, and `compacted` job phases, measure the initial state after compaction, after each of the two updates in [updates.json](evidence/storage-probes-20261222/updates.json), and again after the second compaction completes.
7. For [keys.json](evidence/storage-probes-20261222/keys.json), use independent transactions with no retries. Use `id` as the DML parameter `cid` or as the buffered `ItemId`. Before every `UPDATE` trial, commit a row with `Bucket = NULL`, `ItemId = id`, and `Val = 0`, then set `Val = 1`. On all other trials, start with a fresh key and `Val = 1`.
8. Reconstruct the r6.2 baseline by substituting the r6.2 statistics package from [runtime.json](evidence/storage-probes-20261222/runtime.json) into each LTS row and replacing the eight changed rows by `case` from [r6-delta.json](evidence/storage-probes-20261222/r6-delta.json). Per-build SHA-256 digests cover compact JSON with sorted object keys, and data hashes sort rows as well.

## Evidence

From the repository root, run the [offline verifier](evidence/storage-probes-20261222/verify.py).

```sh
python3 knowledge/research/runtime-verification/evidence/storage-probes-20261222/verify.py
```

| Data | Files |
| --- | --- |
| Schema and seed | [schema.sql](evidence/storage-probes-20261222/schema.sql), [fixture.py](evidence/storage-probes-20261222/fixture.py), [seed.json](evidence/storage-probes-20261222/seed.json), [catalog.json](evidence/storage-probes-20261222/catalog.json) |
| Statistics, build identities, compactions and digests | [runtime.json](evidence/storage-probes-20261222/runtime.json), [boundary-runs.json](evidence/storage-probes-20261222/boundary-runs.json) |
| SQL, trees and measurement deltas | [queries.json](evidence/storage-probes-20261222/queries.json), [relations.json](evidence/storage-probes-20261222/relations.json), [lts-measurements.json](evidence/storage-probes-20261222/lts-measurements.json), [r6-delta.json](evidence/storage-probes-20261222/r6-delta.json), [r6-repeat.json](evidence/storage-probes-20261222/r6-repeat.json) |
| Matched orders and run metadata | [ordered-inputs.json](evidence/storage-probes-20261222/ordered-inputs.json), [ordered-reads.json](evidence/storage-probes-20261222/ordered-reads.json) |
| Original disjunctions and supplementary optimizer controls | [boundary-sql.json](evidence/storage-probes-20261222/boundary-sql.json), [boundary-cases.json](evidence/storage-probes-20261222/boundary-cases.json), [boundary-paths.json](evidence/storage-probes-20261222/boundary-paths.json), [boundary-hints.json](evidence/storage-probes-20261222/boundary-hints.json), [boundary-errors.json](evidence/storage-probes-20261222/boundary-errors.json) |
| Writes and ordered transaction requests | [updates.json](evidence/storage-probes-20261222/updates.json), [keys.json](evidence/storage-probes-20261222/keys.json), [lts-actors.json](evidence/storage-probes-20261222/lts-actors.json), [r6-actors.json](evidence/storage-probes-20261222/r6-actors.json) |

The original suite used 75 SQL and binding combinations and 29 reduced trees. Actor timings use milliseconds.

The 96 matched ordered-read pairs come from a separate two-table run on `2026.r4-lts.3` and `2026.r6.2` that loaded only `AscSeries` and `DescSeries` with a fresh frozen package per build. Run metadata, 16 SQL and binding combinations, and 12 reduced trees live in `ordered-inputs.json`, and the 96 pairs live in `ordered-reads.json`. Sorted result digests from the original suite do not establish output order.

In the boundary files, `boundary-cases.json` is derived from the original 48 disjunctions per build to retain returned row order, scan emissions, and seek counts without adding executions, while `boundary-hints.json` records 240 new pairs per build from a separate one-table run with a fresh package per build. `boundary-sql.json` is keyed by `variant-offset`. Supplementary case IDs use `version-variant-first-offset`. Use the `first` component as the `INT64` binding. The `boundary-paths.json` keys identify projections of width, condition owners, method, target, sort count, and full-scan marker. Both boundary series record requested and effective versions plus separate `PLAN` and `PROFILE` keys.

Where both builds produced identical measurements across catalog, nullable writes, updates, boundaries, and ordered reads, the shared projection is stored once after comparison alongside per-build digests, while `r6-repeat` retains measurements by digest. Offline verification checks retained evidence and cannot reconstruct original RPCs. Local job `history_recorded` markers confirm event order only. The retained error codes do not establish why the hint failed.
