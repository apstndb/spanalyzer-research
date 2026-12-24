---
type: Research Note
title: Optimizer Paths, CTE Spools, Pipe Queries, and Latest-Row Plans on Managed Spanner and Omni
description: Managed Spanner and Omni 2026.r5.2 GoogleSQL comparison on 2026-12-24 UTC across 9 distributions and optimizer versions 1 through 9 (1,539 PLAN/PROFILE pairs plus 225 v9 PROFILE-only samples per engine).
status: draft
tags:
  - spanner
  - googlesql
  - optimizer
  - plan
  - profile
  - apply-join
  - cte
  - pipe-syntax
  - runtime-verification
sources:
  - id: optimizer-paths-loads
    resource: evidence/optimizer-paths-20261224/loads.json
    title: Per-engine load row counts, statistics packages, timestamps, and Python client versions
  - id: optimizer-paths-cases
    resource: evidence/optimizer-paths-20261224/cases.py
    title: Schema DDL, nine distribution seeds, and 19 GoogleSQL queries
  - id: optimizer-paths-matrix
    resource: evidence/optimizer-paths-20261224/matrix.csv
    title: Per-run matrix of effective versions, plan/result IDs, scans, seeks, and CPU timings
  - id: optimizer-paths-plans
    resource: evidence/optimizer-paths-20261224/plans.json
    title: Projected operator graphs indexed by zero-based shape ID
  - id: optimizer-paths-results
    resource: evidence/optimizer-paths-20261224/results.json
    title: SHA-256 digests of sorted row multisets
  - id: optimizer-paths-project
    resource: evidence/optimizer-paths-20261224/project.py
    title: Projection script from private raw exports to retained evidence
  - id: optimizer-paths-verify
    resource: evidence/optimizer-paths-20261224/verify.py
    title: Offline verification script for retained evidence
  - id: spanner-optimizer-versions
    resource: https://docs.cloud.google.com/spanner/docs/query-optimizer/versions
    title: Spanner query optimizer version history (context only)
---

# Optimizer paths, CTE spools, pipe queries, and latest-row plans

This note records a 2026-12-24 UTC GoogleSQL comparison between one disposable managed Spanner database (deleted and verified absent after the run) and standalone Spanner Omni `2026.r5.2`. Both engines ran the same 19 queries across optimizer versions `v1` through `v9` on nine data distributions (`1,539` `PLAN`/`PROFILE` pairs plus `225` `v9` `PROFILE`-only samples per engine).

## Method and scope

The single-server Omni image was `linux/arm64 us-docker.pkg.dev/spanner-omni/images/spanner-omni@sha256:09fbca681b5185bb223cae2b0d87276b47b7541f2a4901c4f28522f7ff27ce05`.

For each distribution, the runner uses [cases.py](evidence/optimizer-paths-20261224/cases.py) to reset the schema (`Orders`, `Versions`, interleaved `Details`, plus `OrdersByFlags` and `VersionsByStartAt`), insert rows in commits of up to 500 per table, run `ANALYZE`, and retain the freshly generated `analyze_*` statistics package with `allow_gc=false`. Every run uses the standard Python Spanner client (`3.72.3` on Python `3.13.7`, see [loads.json](evidence/optimizer-paths-20261224/loads.json)) and passes both the selected package name and the requested optimizer version in `QueryOptions` to separate strong read-only snapshots for `PLAN` and `PROFILE`. `PROFILE` reports the effective optimizer version and statistics package. `PLAN` supplies only the plan.

The main sweep records `sample 0` for all `19 × 9 × 9 = 1,539` pairs per engine. After the sweep on each load, the runner collects `samples 1..5` (`PROFILE`-only) at `v9`, rotating five statements (`225` runs per engine). Reported `v9` CPU medians exclude `sample 0`. Neither environment was isolated for timing comparisons.

[matrix.csv](evidence/optimizer-paths-20261224/matrix.csv) references zero-based IDs in [plans.json](evidence/optimizer-paths-20261224/plans.json) and [results.json](evidence/optimizer-paths-20261224/results.json) (sorted row JSON SHA-256 digests including duplicates). Each projected plan retains operator names, selected metadata, and typed child links to relational ordinals or `Seek Condition`, `Residual Condition`, and `Split Range` text. When `details_scanned` is present, a blank `details_seeks` (`-` below) means the counter was unavailable. Both fields are blank for queries without a `Details` scan. Matching projections do not claim full raw plan identity.

## Cross-engine agreement, CTE spools, and pipe queries

Across all `1,539` pairs (`26` projected plan shapes), managed Spanner and Omni `2026.r5.2` agreed on effective optimizer version, row counts, observed result multisets, `Details` scanned-row counts, and reported `Details` seek counts. Projected `PLAN` and `PROFILE` matched on every pair, and all `1,539` operator structures matched across engines.

- **Effective `v4` on `v5` requests:** Requesting `v5` reported effective `v4` for six `WITH` shapes (`single`, `shared`, `shared_pipe`, `join`, `left_apply`, and `right_apply`) on all nine loads (`54` pairs per engine). All other pairs matched the requested version.
- **Predicate-text differences (`81` pairs):** Every projected plan difference occurred on `unordered_pipe` (`9` versions × `9` loads), where flag predicates rendered literals in Omni and `@_auto_p...` automatic parameters in managed Spanner. Observed outputs matched, though `LIMIT` without `ORDER BY` has no deterministic membership guarantee.
- **Pipe parity:** `ordered` and `ordered_pipe` had identical projected plans (shape `6`). `shared` and `shared_pipe` differed only in a residual variable suffix (`$FlagA_1` versus `$FlagA_2`, shapes `8` and `9`).
- **CTE spool counts (`SpoolBuild` / `SpoolScan`):** `shared` and `shared_pipe` recorded `1/2` across all versions. `single`, `join`, `left_apply`, and `duplicate` recorded `0/0`. `right_apply` recorded `1/1` with `TopKeys` on the right input of a forced `APPLY_JOIN` even though `TopKeys` was referenced once.

No causal claim is inferred from published optimizer version notes ([Spanner optimizer version history](https://docs.cloud.google.com/spanner/docs/query-optimizer/versions) is cited as context only).

## `APPLY_JOIN` seek transition between `v6` and `v7`

`Details` is interleaved in `Versions` with primary key `(TenantId, GroupId, StartAt, ItemCode, Scheme)`. In `apply`, `TenantId`, `GroupId`, and `StartAt` are bound, `ItemCode` is an unconstrained gap, and the two `OR` arms on `Scheme` and the flags appear as `IN [@s1, @s2]` on this path. `Split Range` on `Distributed Outer Apply` already included `Scheme IN [@s1, @s2]` at `v6`. On `s32` and `wide` at `v7`–`v9`, `($Scheme IN [@s1, @s2])` moved from `Residual Condition` on `Filter Scan` into `Seek Condition` on `Scan` (removing `KeyRangeAccumulator` above the `$v5` `BatchScan`):

```text
v6 (shape 0, and v7-v9 on all loads except s32/wide):
Distributed Outer Apply [Split Range: ... AND ($Scheme IN [@s1, @s2])]
+- Map -> Cross Apply
   +- KeyRangeAccumulator -> Scan ($v5, BatchScan)
   +- Map -> Distributed Union (Local)
      +- Filter Scan [Residual Condition: ($Scheme IN [@s1, @s2])]
         +- Scan (Details, TableScan)
            [Seek Condition: ($TenantId_1 = $batched_TenantId) AND ($GroupId_1 = $batched_GroupId) AND ($StartAt = @start_at)]

v7-v9 on s32 and wide (shape 25):
Distributed Outer Apply [Split Range: ... AND ($Scheme IN [@s1, @s2])]
+- Map -> Cross Apply
   +- Scan ($v5, BatchScan)
   +- Map -> Distributed Union (Local)
      +- Filter Scan
         +- Scan (Details, TableScan)
            [Seek Condition: (($TenantId_1 = $batched_TenantId) AND ($GroupId_1 = $batched_GroupId) AND ($StartAt = @start_at)) AND ($Scheme IN [@s1, @s2])]
```

On `s16`, `apply` stayed at `5,120` rows scanned on `Details` with no reported seek count. On `s32` it moved from `10,240` to `640` rows scanned and on `wide` from `20,480` to `640` rows scanned, both reporting `965` seeks at `v7`–`v9`. `balanced` (`8` groups × `1,024` items × `4` schemes = `32,768` `Details` rows, matching `wide`'s `Details` row count) stayed unchanged at `20,480` scans with no reported seek count.

Control queries on `s32` and `wide` at `v7`–`v9` tracked the pushed-down `Scheme` seek:
- `absent_scheme` (`@s1='98'`, `@s2='99'`): `0` rows scanned on `Details` and `965` seeks, returning `5` null-extended outer rows.
- `same_scheme` (`@s1='00'`, `@s2='00'`): `320` rows scanned on `Details` and `645` seeks.
- `bound_item` (`ItemCode = 'i00000'`): `10` rows scanned on `Details` and `10` seeks at both `v6` and `v7`.

These observations do not establish a universal threshold or scheme-to-item ratio.

## Comparison across all nine loads

Each load tuple `(groups, versions/group, items, schemes)` defines the seeded table shape. `apply` columns show `Details` `rows scanned/seeks` (`-` = seek count unavailable). `v9` columns list `array` / `any` / `correlated` / `subset` total scanned rows and `v9` CPU medians in ms (samples `1..5`, excluding sample `0`).

| Load | Seed `(g, v, i, s)` | `Details` rows | `apply` `v6` | `apply` `v7` | `v9` scans (`arr / any / corr / sub`) | Omni `v9` CPU ms (`arr / any / corr / sub`) | Managed `v9` CPU ms (`arr / any / corr / sub`) |
| --- | --- | ---: | --- | --- | --- | --- | --- |
| `tiny` | `(8, 5, 4, 8)` | 256 | `160/-` | `160/-` | `56 / 56 / 32 / 25` | `0.55 / 0.64 / 0.46 / 0.52` | `18.08 / 11.75 / 10.51 / 0.83` |
| `many` | `(256, 16, 8, 8)` | 16,384 | `10,240/-` | `10,240/-` | `7,424 / 7,424 / 3,840 / 2,560` | `8.59 / 7.63 / 3.75 / 2.22` | `40.15 / 18.52 / 20.11 / 17.19` |
| `deep` | `(16, 256, 128, 8)` | 16,384 | `10,240/-` | `10,240/-` | `8,144 / 8,144 / 4,080 / 2,560` | `12.46 / 16.16 / 2.31 / 2.79` | `23.89 / 29.97 / 13.67 / 3.66` |
| `dense` | `(256, 16, 32, 2)` | 16,384 | `10,240/-` | `10,240/-` | `7,424 / 7,424 / 3,840 / 2,560` | `8.54 / 5.30 / 3.73 / 2.31` | `32.12 / 25.77 / 11.87 / 17.51` |
| `wide` | `(8, 32, 64, 64)` | 32,768 | `20,480/-` | `640/965` | `488 / 488 / 248 / 160` | `1.86 / 1.25 / 0.82 / 0.84` | `2.73 / 12.54 / 9.96 / 11.58` |
| `s08` | `(8, 32, 64, 8)` | 4,096 | `2,560/-` | `2,560/-` | `488 / 488 / 248 / 160` | `1.02 / 1.04 / 0.49 / 0.46` | `18.46 / 12.95 / 1.35 / 12.53` |
| `s16` | `(8, 32, 64, 16)` | 8,192 | `5,120/-` | `5,120/-` | `488 / 488 / 248 / 160` | `1.33 / 0.99 / 0.90 / 0.93` | `18.87 / 1.90 / 11.75 / 12.11` |
| `s32` | `(8, 32, 64, 32)` | 16,384 | `10,240/-` | `640/965` | `488 / 488 / 248 / 160` | `1.28 / 1.05 / 0.68 / 1.41` | `2.94 / 12.15 / 1.09 / 11.44` |
| `balanced` | `(8, 32, 1024, 4)` | 32,768 | `20,480/-` | `20,480/-` | `488 / 488 / 248 / 160` | `1.21 / 0.96 / 0.61 / 0.62` | `2.76 / 12.52 / 10.18 / 12.09` |

## Latest-row formulations at `v9`

`array`, `any`, and `correlated` returned identical filtered results on every load with a unique eligible maximum `CreatedAt` per `(TenantId, GroupId)` (no ties), `CreatedAt IS NOT NULL`, and validity/deletion predicates (`EndAt > CURRENT_TIMESTAMP()` and `DeletedAt IS NULL`) applied after selecting the latest row. The seed supplies exactly one `Orders` row per `Versions` group. Only `OrderId` is a key in `Orders`. The correlated form starts from `Orders`, so a missing order can omit a group and duplicate orders can repeat its result.

- `array` (shape `20`) uses `Aggregate (Stream)` with `Sort Limit (Global)` over `Array Unnest` after scanning `VersionsByStartAt` and back-joining `Versions`.
- `any` removes that `Sort Limit (Global)` (shape `21`), while on `deep` (shape `24`) it retains an extra `Sort` and `Aggregate (Local, Stream)`.
- `correlated` (shape `13`) runs a full `TableScan` of `Orders` (`Full scan: true`) with `Cross Apply` seeking `Versions` per `(TenantId, GroupId)`. No `Hash Join` was observed at `v9`, and total scanned rows were smaller than both `array` and `any` on all nine loads with one order per group.
- Of these three, `correlated` had the lowest CPU median on all nine Omni loads. On managed Spanner the lowest median varied by load (`correlated` on five, `any` on two, `array` on two). The runs were not isolated, so these medians do not support a general ranking.
- `subset` filters `Orders` via `OrdersByFlags` and omits the validity/deletion predicates. It is a separate, non-equivalent workload.

Retest with duplicate and missing orders, `CreatedAt` ties, skewed group distributions, non-forced controls, and future optimizer versions before generalizing these shapes.

## Offline verification and retained artifacts

The retained files are [loads.json](evidence/optimizer-paths-20261224/loads.json), [cases.py](evidence/optimizer-paths-20261224/cases.py), [matrix.csv](evidence/optimizer-paths-20261224/matrix.csv), [plans.json](evidence/optimizer-paths-20261224/plans.json), [results.json](evidence/optimizer-paths-20261224/results.json), [project.py](evidence/optimizer-paths-20261224/project.py) (projects private raw exports only), and [verify.py](evidence/optimizer-paths-20261224/verify.py). Recheck the stored artifacts offline without cloud credentials.

```sh
python3 -B knowledge/research/runtime-verification/evidence/optimizer-paths-20261224/verify.py
```

## References

- [Spanner query optimizer version history](https://docs.cloud.google.com/spanner/docs/query-optimizer/versions) (context only)
