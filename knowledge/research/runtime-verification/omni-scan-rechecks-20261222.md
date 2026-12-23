---
type: Research Note
title: What a zero-match scan counts on Spanner Omni
description: Separate payload updates, NULL writes, timestamp predicates and compaction from scan counters, then test index coverage and repeated statistics packages.
tags: [spanner-omni, googlesql, profile, commit-timestamp, major-compaction, indexes, optimizer]
status: draft
sources:
  - id: runtime
    resource: evidence/omni-scan-rechecks-20261222/runtime.json
    title: Two Omni images, statistics packages and mask comparisons
  - id: inputs
    resource: evidence/omni-scan-rechecks-20261222/fixtures.json
    title: Schemas, timestamp bindings and SQL templates
  - id: lts
    resource: evidence/omni-scan-rechecks-20261222/lts.csv
    title: LTS observations across 19 series
  - id: r62
    resource: evidence/omni-scan-rechecks-20261222/r62.csv
    title: Independent replay of 15 series on r6.2
  - id: conditions
    resource: evidence/omni-scan-rechecks-20261222/expressions.json
    title: Selected timestamp and residual conditions
  - id: checks
    resource: evidence/omni-scan-rechecks-20261222/verify.py
    title: Offline comparisons and result checks
---

# What a zero-match scan counts on Spanner Omni

On Spanner Omni, updating 64 values of `P` and 64 of `Q` produced a deleted count of 96 when the updates overlapped on 32 keys. A query reading just `P` reported all 96, even though no row was deleted and no timestamp value changed.

On December 22, 2026 UTC we ran 2,812 GoogleSQL PLAN/PROFILE pairs on Omni 2026.r4-lts.3 and independently repeated 1,804 on 2026.r6.2. All 1,804 results agreed. Two audit queries chose different access paths and scanned different numbers of rows. The [earlier timestamp tests](timestamp-columns-20261222.md) and [two-package comparison](managed-observe-20261222.md) include managed Spanner. The new controls below cover Omni only.

A slash separates `rows_scanned / deleted_rows_scanned` from PROFILE. Both counters depend on the projected columns, the predicate shape, and compaction history. None of the timestamp fixtures used a SQL delete, and these counters cannot identify a physical storage unit or measure bytes reclaimed.

The [NULL controls](#sql-null-and-the-deleted-counter) test whether that counter can rise on insert-only data. [Competing lower bounds](#competing-lower-bounds) isolate a change in the selected timestamp column. [Grouping](#when-grouping-needs-the-stored-column) and [package selection](#repeated-statistics-packages) test two independent reasons for an index scan to disappear.

## Which writes count

All 4,096 rows start after compaction with the same non-null commit-timestamp value `C = c`. Update only `P` at commit `p` for keys `0` through `63`, and update only `Q` at commit `q` for keys `32` through `95` (near) or `2048` through `2111` (far). Leave `R` untouched and never modify `C`. Both tables share each commit. Every query filters on `C > @b` and matches zero rows. The table shows the results with `ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE`. The two columns for deleted counts give the near and far results separately. `P` and `Q` in the table below denote summing the byte lengths of those columns alongside `COUNT(*)`.

| Compaction between `p` and `q` | Lower bound `b` | Deleted for `P` only (near, far) | Deleted for `Q` only (near, far) | Rows scanned |
|---|---|---|---|---|
| No | `c`, `p` minus 1 microsecond, `p`, or `q` minus 1 microsecond | 96, 128 | 96, 128 | 0 |
| Yes | `c` or `p` minus 1 microsecond | 0, 0 | 0, 0 | 4,096 |
| Yes | `p` or `q` minus 1 microsecond | 0, 0 | 64, 64 | 0 |
| Either | `q` | 0, 0 | 0, 0 | 0 |

Projecting both `P` and `Q` matched the `Q`-only counts. Reading only `COUNT(*)`, adding the key sum, or projecting only `R` never raised `deleted_rows_scanned`. With timestamp pushdown disabled, every tested projection read `4,096 / 0`. In a separate table, applying only the first `P` update gave `0 / 64` when projecting `P` and `0 / 0` when projecting `Q`. Compacting after both writes gave `4,096 / 0` at `c`.

The union of updated keys contains 96 or 128 keys. Counting changes to just the projected column would predict 64 in both cases. At `b = p`, all changes to `P` were at or below the cutoff. A rule that independently discarded each such write would predict zero deleted for `P` even without compaction. That prediction failed in both tables. The exact storage unit remains unknown.

In a second post-compaction control, we updated `k` payloads (`1`, `64`, or `1,024` rows) and queried `C > @c` immediately afterward. The table shows `ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN=TRUE`. With pushdown disabled, all 18 post-update cases on each build scanned `4,096 / 0`.

| Post-compaction update on `k` rows | Query projection | Scan counts | Matched rows |
|---|---|---|---|
| Payload only | `COUNT(*)` | `0 / 0` | 0 |
| Payload only | `COUNT(*)`, key sum, and payload length | `0 / k` | 0 |
| Payload plus rewriting `C` to its original value | `COUNT(*)`, key sum, and payload length | `k / 0` | 0 |
| Payload plus a new pending commit timestamp on `C` | `COUNT(*)`, key sum, and payload length | `k / 0` | `k` |

## SQL NULL and the deleted counter

On insert-only tables with 2,048 non-null values and 2,048 `NULL`s, `IS NOT NULL` scanned `2,048 / 2,048` on a commit timestamp, a regular timestamp, an integer, and a string alike. Equality to the single non-null value and `IS NULL` each scanned `4,096 / 0`. Disabling timestamp pushdown did not remove the `2,048 / 2,048` split.

In a separate fixture, predicate order changed the counter split while returning the same 1,024 matching rows under the default scan method and the explicit row and batch hints.

| Predicate | Matched rows | Scan counts |
|---|---|---|
| `N IS NOT NULL AND S IS NOT NULL` | 1,024 | `2,048 / 2,048` |
| `S IS NOT NULL AND N IS NOT NULL` | 1,024 | `1,024 / 3,072` |

Testing `N IS NOT NULL AND N = 7` matched 2,048 rows and scanned `4,096 / 0`. The residual condition contained only the equality.

In the `priority` series, the query `D IS NOT NULL AND U >= @c` matched 2,048 rows in both cases. With pushdown enabled, `U` supplied the timestamp test and the scan read `4,096 / 0`. Disabling it gave `2,048 / 2,048`. Putting the `U` comparison first gave `4,096 / 0` in both modes.

When column `D` was omitted on insert for every row, `COUNT(*)` with `D IS NOT NULL` read `0 / 0`, while adding key and payload sums read `0 / 4,096`. Explicitly writing `NULL` or clearing a previously populated `D` column read `0 / 4,096` for both projections. In `H4`, changing NULL to a fixed non-null timestamp made all 4,096 rows match and the scan read `4,096 / 0`.

In a separate 60-case insert-only matrix on each build, every row had `NULL` in both `D` (commit timestamp) and `N` (ordinary integer). A single insert transaction per table explicitly wrote `NULL` to `D` and `N` in the first `k` rows and omitted both columns in the remaining rows, giving a total insert mutation count of `8,192 + 2k`.

| Rows with explicit `NULL` (`k`) | `IS NOT NULL` with `COUNT(*)` alone or with `SUM(Id)` | `IS NOT NULL` with count and payload length sum | `IS NULL` (all projections) |
|---|---|---|---|
| `0` | `0 / 0` | `0 / 4,096` | `4,096 / 0` |
| `1`, `64`, `2,048`, or `4,096` | `0 / 4,096` | `0 / 4,096` | `4,096 / 0` |

Because `D` and `N` varied together in this matrix, these runs do not isolate single-column storage. In a separate 96-case ordinary predicate matrix, repeating the same workload on LTS changed `data_bytes_read` in 35 cases despite identical SQL, binds, effective package, results, scan targets, and scan counters.

## Competing lower bounds

In `Events`, insert `CreatedAt` and `UpdatedAt` at `c`, update `UpdatedAt` at `u` for IDs congruent to `0` or `1` modulo four, write `DeletedAt` at `d` for residues `1` and `2` (leaving it `NULL` elsewhere), and compact. Let `z` be `d` plus one millisecond. In the table below, `U` denotes `UpdatedAt` and `D` denotes `DeletedAt`. Every query returned zero matches.

| Predicate | `Timestamp Condition` column | Rows scanned |
|---|---|---|
| `U > @c AND D > @d` | `U` | 4,096 |
| `D > @d AND U > @c` | `D` | 0 |
| `U BETWEEN @c AND @z AND D > @d` | `D` | 0 |
| `U >= @c AND U <= @z AND D > @d` | `U` | 4,096 |

The contrast between `BETWEEN` and expanded `>=` and `<=` held with explicit binds and with exact timestamp literals under `AUTO_PARAMETER='ON'`, `'OFF'`, and `'AUTO'`. Standalone `BETWEEN` emitted no `Timestamp Condition` in these tests. Wrapping the column in a zero-second `TIMESTAMP_ADD` also removed `Timestamp Condition`, whereas wrapping the bound in `TIMESTAMP_SUB` retained it. In the tested subquery and CTE forms, the inner lower bound won. The tested view kept its own `UpdatedAt` predicate.

With `U > @c AND U > @d AND D > @d`, explicit binds and literals under `AUTO_PARAMETER='ON'` left both U tests in the residual condition. The timestamp lower bound came from `c`, and the query scanned 4,096 rows. Under `'OFF'` and `'AUTO'` the stronger U bound at `d` survived in the residual and supplied the `Timestamp Condition`. The query scanned zero rows. Record the bound as well as the selected column. See the [condition expressions](evidence/omni-scan-rechecks-20261222/expressions.json).

With all three timestamp columns stored in `EventsByBucket`, the index scan itself carried a `Timestamp Condition`. At `Bucket = 1` and `DeletedAt > @d`, the forced index scan read `0` rows with pushdown enabled and `512` with pushdown disabled, compared with `0` and `4,096` for the corresponding forced base scan.

## Contiguous and striped gaps

Across two tables, the first shared commit inserted 7,168 of 8,192 keys. The second commit filled either one contiguous 1,024-key hole or every eighth key. The strict bounds at `t1` and one microsecond before `t2` each matched 1,024 rows.

With timestamp pushdown enabled, both layouts scanned 1,024 rows only when compaction ran between the two writes and before final compaction. In all other compaction states, both scanned all 8,192 rows. At `t2`, enabled scans read zero rows. At one microsecond before `t1`, all 8,192 rows matched. Disabling pushdown scanned 8,192 rows throughout. Neither key layout nor adding the payload aggregate changed these row counts.

## When grouping needs the stored column

On the 10,000-row `Ledger` table, an unhinted grouped `SUM(Amount)` chose `LedgerByBucket`, switched to `Ledger` immediately after `DROP STORED COLUMN Amount`, and returned to `LedgerByBucket` immediately after restoring the stored column. That transition held even when the preceding statistics package was explicitly reused across each schema change. The unhinted query scanned 10,000 rows across all tenants or 500 with `TenantId = 7` on either path.

| Forced uncovered `LedgerByBucket` query | `Amount` nullability | Full-table rows scanned | Single-tenant rows scanned |
|---|---|---|---|
| `SUM(Amount)` (back join) | `NOT NULL` or nullable | 20,000 | 1,000 |
| `COUNT(*)` | `NOT NULL` or nullable | 10,000 | 500 |
| `COUNT(Amount)` | Declared `NOT NULL` | 10,000 | 500 |
| `COUNT(Amount)` | Nullable (1 in 5 `NULL`) | 20,000 | 1,000 |

## Repeated statistics packages

In each run, we generated six distinct manual statistics packages before measuring any audit query, then explicitly selected `p3`, `p1`, `p5`, `p2`, `p6`, `p4`, and `p1` again. Each package covered two primary-key directions and two requested sort directions. Unhinted reads, forced base scans, and forced FK index scans ran under optimizer versions 4, 5, and 9. Each table kept its original 1,000 rows, and every ordered result was verified.

Across six LTS runs, `v4` kept the FK index on all four unhinted reads. Both `v5` and `v9` chose the FK index with `p1`, switched to the base table with `p5` and `p6`, and returned to the FK index when `p1` was selected again. With `p3` and `p4`, only `v5` switched to the base table for the two opposing sort directions, where the forced base scan read 100 rows and the forced FK index scan read 10 rows. At `p2`, `v9` still used the FK index for all four reads in every run. The count of `v5` base-table choices varied from zero to two across LTS runs.

For each package, the four unhinted queries combined a primary key ordered by `CreatedAt` ascending or descending with an ascending or descending request. Each selected one `EventId` with `TypeCode = @code` and `TenantId = @tenant` using `red` and `0` as strings. The two opposing orders picked different paths at `p2` in the `serial` runs on the two builds. There were no opposing-order differences at `p5` or `p6` between these builds.

The later switches also occurred in runs with no writes after setup and no requested compaction. Neither `Jobs` updates nor explicit compaction were required. These runs leave background activity and internal statistics unobserved.

## Running and reading the comparisons

Run `python3 -B knowledge/research/runtime-verification/evidence/omni-scan-rechecks-20261222/verify.py` from the repository root to check the saved matrices offline.

| Series | LTS pairs | r6.2 pairs | What changed |
|---|---:|---:|---|
| `null`, `omit`, `priority`, `ordinary` | 296 | 296 | Written cells, NULL filters, scan method and predicate order |
| `rewrite`, `overlap` | 156 | 156 | Values written and expressions projected |
| `uncompacted`, `intermediate` | 240 | 240 | No requested compaction between `p` and `q`, or one completed operation |
| `blocks`, `bounds`, `cover` | 276 | 276 | Query blocks, bound form and stored timestamp columns |
| `gaps` | 128 | 128 | Key layout and compaction timing |
| `ledger` | 204 | 204 | Stored column and nullability |
| `jobs1`, `serial` | 504 | 504 | Six packages with or without writes and manual compaction |
| `jobs2`, `sham`, `pause2`, `pause1` | 1,008 | — | Independent repeat, compaction alone and timing controls |

### Rebuild the fixtures

Use [fixture templates](evidence/omni-scan-rechecks-20261222/fixtures.json) on disposable Omni instances. Seed 0-based IDs with a 64-byte SHA-512 digest of the decimal ID for `Payload`. The two-column update tests use the same recipe with the column name prefixed and an extra `new` prefix on updates. SQL byte lengths are the lengths of the stored values. Use pending commit timestamps for time columns unless a fixed value is specified, capture the actual commit times, and regenerate all timestamp literals and bindings from those times. Use a plain timestamp of `2026-01-01 00:00 UTC`, integer `7`, and string `v` in the type controls. The null fixture uses even IDs for present cells. Case `H1` omits `D`, `H2` writes `NULL`, `H3` writes the commit timestamp then clears it, and `H4` changes `NULL` to the plain timestamp. For `priority` and `ordinary`, populate the non-null time columns on every key. Fill `D` and `N` on residues 0 and 1 modulo four, `O` on 2 and 3, and `T` and `S` on 0. Use 8 for the integer `O`. In Events set `Bucket` to `Id` modulo eight. For `rewrite`, use separate tables per treatment and size. Update keys 0 through `k - 1` after seed compaction. The modes `a`, `b` and `c` denote payload only, payload and original C, and payload and new commit timestamp. The phases are `base`, `touch` and `compact`. In `overlap` use the near ranges and read before any update, after each update and after final compaction. In `uncompacted` wait three seconds between the updates. In `intermediate` run `compact_all` between them. In both series read after `q`, using `pm` and `qm` for the respective one-microsecond predecessors.

The gap fixtures use a 128-byte value from `Python random.Random(Id).randbytes(128)`, omitting either residues `0` modulo eight or `[3584,4608)`. In separate databases use `early` for compaction after the first insert and `late` for no compaction at that point. Generate and pin the package after the first insert in each. Insert the remaining keys over one second after the first commit. Run the `pre` sweep, compact and repeat as `post`. Do not create manual splits.

After seeding, run `ANALYZE` and pin the resulting manual package with `allow_gc=false`. The timestamp and `NULL` fixtures run a completed `compact_all` after seeding, except for the gap control that omits it. Wait for each requested operation to complete. Run strong, single-use reads with identical SQL, options, and bindings for `PLAN` and `PROFILE`. Use optimizer version 9 outside the package series. Replace `{flag}` with `TRUE` for `t` and `FALSE` for `f` or when the suffix is absent. Compare sorted results and record effective package, optimizer version, rows scanned, deleted counts, data bytes, ordered scan targets, and `Timestamp Condition` columns. The CSV `timestamp` column gives the chosen column name, with an empty cell for no Timestamp Condition. Both the selected column and the sequence of scan targets agreed between each PLAN and PROFILE. A temporary scan variable appears as `BatchScan`. Replace each `{fk_AscAuditLogs}` or `{fk_DescAuditLogs}` with the catalog name of the backing index. Use [verify.py](evidence/omni-scan-rechecks-20261222/verify.py) for the mapping between case IDs and SQL keys.

`Ledger` uses the [group fixture](evidence/group-plan-20261222/cases.py) plus a nullable copy with `Seq % 5 = 0` set to `NULL` for `Amount`. Stages `init`, `drop`, `dropfresh`, `add`, and `addfresh` run with `p1`, `p1`, `p2`, `p2`, and `p3`. Drop and add run `ALTER INDEX` on each index to remove and restore stored `Amount`. The 24 `z` controls in each build omit the package, and the server returned no package field for them. Group digests use SHA-256 over compact JSON arrays of lexicographically sorted result rows.

Audit queries use the full [schema](evidence/storage-probes-20261222/schema.sql) and [initial seed](evidence/storage-probes-20261222/fixture.py) and discover real FK index names from the catalog. The `jobs1` and `jobs2` runs compacted after `p2` and `p5` and updated only `Jobs` between `p3` and `p4`, affecting 9,000 rows per update. For `JobId <= 9000`, set `DeletedAt` to `2026-04-15 04:15:00+00` and then `ActiveToken` to NULL in a separate transaction. CommitStats recorded 36,000 and 27,000 mutations respectively. The `sham` run omitted both updates. The `pause2` run waited 90 seconds after `p2` and compacted only after `p4`. The `serial` and `pause1` runs made no writes after seeding and requested no compaction, with `pause1` adding a 180-second wait after `p1`. These runs compare access paths and row counts. They do not measure latency effects.

### Scope of the comparison

Compare [LTS](evidence/omni-scan-rechecks-20261222/lts.csv) on `linux/amd64` and [r6.2](evidence/omni-scan-rechecks-20261222/r62.csv) on `linux/arm64` by series and case. Independent clients reproduced the same logical cases, though formatting, timestamp values, and some literal-versus-bound forms in the plain type controls differ. The `serial` run differed at `p2` under `v5` in both opposing sort directions, reading 100 base rows on LTS and 10 index rows on `r6.2`, matching the `p2` variability already seen within LTS. The builds and architectures differ. The two exceptions cannot be attributed to the build alone. In 816 of 1,804 comparisons `data_bytes_read` differed. Those byte counts describe individual executions. They give no estimate of the performance impact of a different build.

The [runtime record](evidence/omni-scan-rechecks-20261222/runtime.json) lists the pinned packages and sample inputs for the offline check that ran `spanalyzer observe mask --format profile` between two `spanalyzer plan inspect` calls. We inspected 140 LTS samples and all 1,804 r6.2 profiles this way. Beyond changes to expression strings and tree digests, masked back joins dropped the temporary `BatchScan` target alias `$v4` or `$v5` in 2 LTS samples and 12 r6.2 cases. Inspected table and index names remained intact. This check compares plan projections only and does not establish privacy guarantees.
