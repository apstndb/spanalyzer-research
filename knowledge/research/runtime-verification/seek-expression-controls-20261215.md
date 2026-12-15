---
type: Research Note
title: Controlled seekable key width and expression probes on Spanner Omni
description: Controlled extension of seek-boundary-controls-20261211 comparing PLAN and PROFILE seekable_key_size, Seek Condition, Residual Condition, Seek Count, and rows scanned across optimizer versions 4, 5, and 9 on Spanner Omni 2026.r4-lts.3 and 2026.r5.2.
tags: [spanner-omni, query-plan, profile, seek-key, optimizer]
status: draft
sources:
  - id: inputs
    resource: evidence/seek-expression-controls-20261215/inputs.json
    title: Runtime identities, DDL, SQL and bindings
  - id: observations
    resource: evidence/seek-expression-controls-20261215/observations.csv
    title: Matched scan projections and PROFILE counters
---

# Controlled seekable key width and expression probes on Spanner Omni

This note extends [the earlier boundary-control study](seek-boundary-controls-20261211.md) on local Spanner Omni (`linux/arm64`) across `2026.r4-lts.3` and `2026.r5.2` on `2026-12-15` JST. Across 35 SQL and binding combinations plus 3 repeated after `ALTER INDEX ByRoute ADD STORED COLUMN RankVal`, all 38 stage cases ran at effective optimizer versions 4, 5, and 9 on both images (228 `PLAN`/`PROFILE` pairs with `AUTO_PARAMETER='OFF'`). The selected scan target, width and seek and residual expressions agreed between PLAN and PROFILE for every pair. No managed Spanner tests were run.

### Summary of controlled probes

| Probe area | Tested contrast | Widths (`v4 / v5 / v9`) | Key read and `Seek Count` observation |
| --- | --- | --- | --- |
| `Routes` join (`r.Code > @cut`) | Plain `Jobs` vs `ByRoute` with `RankVal` | `0 / 0 / 2` vs `0 / 3 / 3` | Reads `4900` vs `100` (plain), `98` vs `2` (covering) |
| `Routes` exclusion (`r.Code != '0000'`) | Plain `Jobs` (`v9`) | `2` (`v9`) | `batched_Code` in `Seek`, `4900` rows, `49` seeks |
| `Entries` 3-key equality | Direct/`CAST` vs `+0`, `+1`, `LENGTH` | `0` vs `3` | Direct/`CAST`/`+0` read `20`, `+1` reads `19`, seeks `-` vs `20` |
| Correlated `ARRAY` (`p=1, 2, 3`) | Zero vs one or two outer guards | All versions, `0` vs `2, 3, 3` by prefix length | Second guard drops groups `10` to `9`, full prefix has `-` seeks |
| Inequality (`a.G=1 AND a.K!=4`) | Unbounded vs lower `2` or upper `7` | `2 / 2 / 0` vs `2 / 2 / 2` | Unbounded reads `18 / 18 / 20`, `14` one bound, `10` both bounds |
| `SpanIdx` (`Lo BETWEEN @x AND Hi`) | `BETWEEN` vs `>= AND <=` (`@x=30`) | `2 / 2 / 0` vs `2 / 2 / 1` | Both read `70`, `141` seeks on `v4`/`v5` |
| `SpanIdx` (`@x BETWEEN Lo AND Hi`) | `BETWEEN` vs `<= AND <=` (`@x=30`) | `0 / 0 / 0` vs `2 / 2 / 1` | Both return `6`, read `100` vs `31` (`v9`), `100` vs `6` (`v4`/`v5`) |
| `ByText` (`STRING NULL @s`) | `=` vs `IS NOT DISTINCT FROM` vs `IS NULL` | `0` vs `0` vs `1` | `=` removes both (`2` read), null-safe returns both, `ByTextNN` reads `0` |

Width is the reported `Filter Scan.seekable_key_size`. A dash marks an absent `Seek Count`. Reads count rows at the named scan.

### Probe details and scope bounds

- **Outer selectivity and covering (`Routes` and `ByRoute`).** Filtering `r.Code > @cut` selected 49 outer rows versus 1 outer row (49 vs 1 seeks when reported). Plain `Jobs` read 4,900 vs 100 rows, while covering `RankVal` on `ByRoute` read 98 vs 2 rows with matching output counts (98 vs 2). For `r.Code != '0000'`, plain `v9` `Jobs` kept outer exclusion on `batched_Code` in `Seek` and `Code` equality in residual, reading 4,900 rows across 49 seeks. Outer selectivity alone did not toggle widths, and no optimizer threshold is claimed.
- **Expression-wrapped keys (`Entries`).** Across all three keys, direct `grp.Id` and same-type `CAST` gave width 0 and absent `Seek Count`, whereas `grp.Id + 0`, `grp.Id + 1`, and `LENGTH(grp.Name)` gave width 3 and `Seek Count` 20 under both `BATCH_MODE` `true` and `false`. Direct, `CAST`, and `+ 0` each read 20 inner rows, while `+ 1` read 19. `Seek Count` did not track match counts, and no universal function rule is claimed.
- **Correlated `ARRAY` prefixes (`p=1, 2, 3`).** With zero outer guards, width stayed 0. With either one or two outer guards, the widths for prefixes of length 1, 2 and 3 were 2, 3 and 3 respectively. Adding the second guard changed accepted groups from 10 to 9 without changing width. The full prefix with a guard reached width 3 with absent `Seek Count`. Guard expressions appear in `Seek` and do not identify another key.
- **Inequality and explicit bounds (`a.G=1 AND a.K!=4`).** Versions 4 and 5 used width 2, `Seek Count` 2, and 18 scanned rows, while version 9 used width 0, 20 scanned rows, and 18 returned rows. Adding either lower bound 2 or upper bound 7 alone restored width 2, `Seek Count` 2, and 14 reads across all versions, and adding both bounds reduced reads to 10 across all versions.
- **Asymmetric `BETWEEN` directions (`SpanIdx`, `@x=30`).** Comparing `Lo BETWEEN @x AND Hi` with `Lo >= @x AND Lo <= Hi` read 70 rows either way, with `v9` widths 0 vs 1 (`v4` and `v5` both used width 2 and 141 seeks). In a distinct test on the same fixture, `@x BETWEEN Lo AND Hi` versus `Lo <= @x AND @x <= Hi` both returned six rows while reading 100 vs 31 rows on `v9` and 100 vs 6 rows on `v4`/`v5`. Never conflate the two predicate directions.
- **Nullable `STRING` index (`ByText` and `ByTextNN`).** With `STRING NULL @s`, equality and `IS NOT DISTINCT FROM` both read two rows at width 0 (`=` removed both in the residual, while `IS NOT DISTINCT FROM` returned both). `IS NULL` reached width 1 and read two rows, and `NULL_FILTERED` `ByTextNN` equality read zero rows. The `null3` control (`TextVal = 's3'`) had width 0, an `IS_NOT_DISTINCT_FROM` seek, no equality residual, and one read and match across all three versions, showing that width 0 also occurs for a non-null literal.

### Reproduction procedure

[Inputs](evidence/seek-expression-controls-20261215/inputs.json) · [Seed](evidence/seek-expression-controls-20261215/seed.py) · [Observations](evidence/seek-expression-controls-20261215/observations.csv) · [Offline checks](evidence/seek-expression-controls-20261215/verify.py)

1. Create the tables and indexes in an empty database, then insert the six batches printed by `python3 seed.py` in order. Use `evidence/seek-expression-controls-20261215/inputs.json` for DDL, SQL, bindings, runtime IDs, and stage statistics packages.
2. Run one manual `ANALYZE` after seeding and another after `ALTER INDEX ByRoute ADD STORED COLUMN RankVal`, explicitly setting `optimizer_statistics_package` via query options to the new run-local `analyze_*` name for each stage. Identify it by comparing `INFORMATION_SCHEMA.SPANNER_STATISTICS` before and after each run. Set `allow_gc=false` on that package for the duration of the test.
3. Run all 35 cases before the alteration and only `repeat_after_alter` afterward. Replace `{version}` in `prefix` with 4, 5 or 9 and prepend it to each SQL statement. Capture `PLAN` then `PROFILE`, and verify effective `PROFILE` version and package match.
4. For offline verification, run `python3 -B verify.py` in the evidence directory against the shared 114-row `evidence/seek-expression-controls-20261215/observations.csv`. Both builds agreed on selected target, `Filter Scan.seekable_key_size`, `Scan.Seek Condition`, `Filter Scan.Residual Condition`, `Seek Count`, `scanned_rows` totals at that `Scan`, query `rows_scanned`, and result counts. Whole plans and latency were not compared.

Both raw streams were compared before reduction to the common CSV, and raw streams are excluded from the repository. The offline checker verifies retained observations only and cannot independently establish cross-build or `PLAN` versus `PROFILE` agreement from the single retained copy.

### Next discriminating check

Rerun the existing `span2` and `span3` pair (`@x BETWEEN Lo AND Hi` and `Lo <= @x AND @x <= Hi`) at `@x=30` while varying the distribution of `Lo` independently of `Hi`, and then vary split layouts separately. Regenerate and explicitly pin statistics per distribution, comparing reads and seeks within optimizer version 9.
