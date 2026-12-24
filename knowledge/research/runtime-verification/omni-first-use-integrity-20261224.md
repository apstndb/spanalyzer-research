---
type: Research Note
title: Foreign key validation, signed zero, package first use, and optimizer controls on Spanner Omni
description: Spanner Omni GoogleSQL measurements on 2026-12-24 UTC testing composite foreign key validation, signed-zero index keys and predicates, statistics package first-use timing, optimizer path transitions, and grouped extrema.
status: draft
tags: [spanner-omni, googlesql, optimizer, foreign-keys, profile, runtime-verification]
sources:
  - id: omni-first-use-inputs
    resource: evidence/omni-first-use-integrity-20261224/inputs.json
    title: Input statements, fixtures, schedules and image digests
  - id: omni-first-use-records
    resource: evidence/omni-first-use-integrity-20261224/records.json
    title: Results, selected paths and counters across 17 series
  - id: omni-first-use-verification
    resource: evidence/omni-first-use-integrity-20261224/verify.py
    title: Offline verification of the observations and earlier comparison matrices
---

# Foreign key validation, signed zero, package first use, and optimizer controls on Spanner Omni

On 2026-12-24 UTC, a set of focused GoogleSQL controls ran on disposable Spanner Omni `linux/amd64` containers. Most series used `2026.r4-lts.3`, while the access-path matrix, automatic-parameter and right-apply spool controls, and a second signed-zero index-choice check used `2026.r5.2`. No new managed Spanner measurements were collected in this batch.

Value correctness comes first. Two new results extend earlier findings from [December 22 Omni controls](omni-plan-questions-20261222.md) and [managed integrity checks](managed-integrity-20261222.md). First, four-column composite foreign keys with a four-cycle child primary key rejected the valid row and admitted an unmatched row, while `NOT EXISTS` and `LEFT` anti-joins caught a three-key orphan even when `COUNT(*)` masked it. Second, signed-zero mismatches appeared before any update when the floating-point column lived in an index key, and even without indexes when `V = @z` was combined with `IEEE_DIVIDE(1.0, V) < 0`.

## Q20

Across 32 DDL cases on populated tables, parent `P` held `(A, B, C, D) = (1, 2, 3, 4)` and child `C` added `FOREIGN KEY (CA, CB, CC, CD) REFERENCES P (B, C, D, A)`. Under child primary key `(CB, CC, CD, CA)` with the leading key declared either `ASC` or `DESC`, `ADD` rejected the logical match `(2, 3, 4, 1)`, admitted the unmatched row `(4, 1, 2, 3)`, and rejected `(3, 4, 1, 2)`. For every incorrectly admitted child, a direct join `COUNT(*)` returned `1` while projecting payload pairs returned no rows.

| Child layout or declaration change | Validation outcome on populated tables |
| --- | --- |
| Original four-cycle on `PRIMARY KEY (CB, CC, CD, CA)` (`ASC` or `DESC` lead) | Rejected `(2, 3, 4, 1)`, accepted `(4, 1, 2, 3)`, rejected `(3, 4, 1, 2)` |
| Reordered lists `(CD, CA, CB, CC) REFERENCES P (A, B, C, D)` | No mismatch (created a separate managed child index `(CD, CA, CB, CC)` for both `ASC` and `DESC` primary-key leads) |
| `PRIMARY KEY (Id)` with separate managed child index `(CD, CA, CB, CC)` | No mismatch |
| Self-inverse swap and `NULL` controls | Agreed with independent base checks |

These observations record which layouts failed without identifying the internal validation mechanism.

A separate 64-read check held base rows unchanged across stages for a three-key orphan. Direct join `COUNT(*)` returned `0` before `ADD`, `1` after `ADD`, and `0` after `DROP`, with the parent scan absent only after `ADD`. Setting `USE_UNENFORCED_FOREIGN_KEY=FALSE` prevented that count change only for the informational constraint. Both `LEFT` anti-joins and `NOT EXISTS` detected the orphan in all 24 checks. Audit both base tables directly rather than relying on join counts alone.

## Q21

On `(K, J) STORING (V, W)` across ordinary and `UNIQUE` indexes, flipping zero signs in both directions produced `22/32` after-write ID differences. Supplying unchanged `K`, unchanged `J`, or both, upserts, and DML updates supplying `V`, `K`, and `J` all produced mismatches. Supplying `K` alongside a changed `W` differed only on the `UNIQUE` index. Updating `V` alone and `REPLACE` agreed on this fixture.

Placing `V` in the index key changed the picture before any update occurred. Across 64 sequences, `32/64` mismatches already appeared on the initial read and `32/64` after flipping the sign, so index-key discrepancies are not evidence of stale updates alone.

Without any updates, seeding `K = 77` and `V = (-0.0, +0.0, -2.0, +2.0, -0.0)` for IDs `1` through `5` separated base and covering paths from key-index paths under `IEEE_DIVIDE(1.0, V) < 0`.

| Read path or predicate (IDs `1..5`, no updates) | Returned IDs | Notes |
| --- | --- | --- |
| `FORCE_INDEX=_BASE_TABLE` or `(K) STORING (V)` | `1, 3, 5` | Matches stored negative signs |
| `(K, V)` or `(K, V DESC)` | `3` | Omits negative-zero rows `1` and `5` |
| Unindexed `V = @z` alone (`v1, v4, v5, v9` on `r4-lts.3`) | `1, 2, 5` | Matches both zero signs |
| Unindexed `IEEE_DIVIDE(1.0, V) < 0` alone | `1, 3, 5` | Matches negative values |
| Unindexed `V = @z AND IEEE_DIVIDE(1.0, V) < 0` (either order, `@z = +0.0`) | None | `0` rows scanned |
| Unindexed `V = @z AND IEEE_DIVIDE(1.0, V) < 0` (either order, `@z = -0.0`) | `1, 2, 5` | Includes positive-zero row `2` |
| Unindexed `ABS(V) = @z` in conjunction, or `IF` equality guard (either sign) | `1, 5` | Same IDs for both bind signs |

For the unhinted negative-reciprocal predicate on `2026.r4-lts.3`, `v4` chose the `STORING` index and `v9` chose the key index both with indexes created before inserting the seed and with indexes backfilled afterward. A separate `2026.r5.2` run on fresh data chose `(K, V)` across `v1` through `v9`. Do not infer a universal version boundary for index choice.

In the unindexed table `Z(Id, V)` at one snapshot on `2026.r4-lts.3`, the client bind sign was verified on the server and `Seek Condition` referenced `IEEE_DIVIDE(1, @z)`. These measurements establish neither internal index storage rules nor a generally safe SQL rewrite.

```sql
SELECT Id FROM Z WHERE V=@z AND IEEE_DIVIDE(1.0, V)<0
```

The separate predicates intersect at IDs `1, 5`, while the conjunction returned a different set for each bind sign. The projected signs also depended on query shape and access path.

- In eight unindexed `2026.r4-lts.3` checks (two bind signs at `v1`, `v4`, `v5`, and `v9`), `SELECT Id, V, IEEE_DIVIDE(1.0, V) FROM Z WHERE V = @z` returned IDs `1, 2, 5` all with the bind sign. An unfiltered base scan at the same snapshot returned signs `-`, `+`, `-` for those IDs.
- In 20 indexed projections with `K = 77` and no equality on `V`, the base and `STORING` paths preserved the seeded signs. The `(K, V)` and `(K, V DESC)` paths returned `+0.0` for IDs `1` and `5`. Each of the two index creation schedules used its own snapshot.

Audit stored zero signs with an unfiltered base-table read at the same snapshot before attributing a discrepancy to an index update. An equality predicate on `V` can mask the sign in the projection itself.

## Q7

Reusing the 800-row `SouthMap` and 13,600-row `SouthRows` fixture from [December 22 Omni controls](omni-plan-questions-20261222.md#q7), three staggered packages became visible `24.6` and `24.9` seconds apart. Rotating direct first filters in `PLAN` or `PROFILE` across columns placed the last large child scan (`13,600` rows) at a first-filter age of `56` seconds and the first small scan (`726` rows) at `58` seconds. The time here is the age at the first direct filter, measured from first observed visibility. The join ran later, after at least 180 seconds.

Two more databases delayed `ALTER STATISTICS ... SET OPTIONS (allow_gc=false)` by `0` or `30` seconds. Valid `PLAN` filters at `57` versus `58` seconds again yielded `13,600` versus `726` child rows, and that split persisted at `630` seconds or later. One `10`-second request before freezing returned `INVALID_ARGUMENT`. Its two later joins remain in the records and are excluded from the first-filter boundary. Every valid run returned the same 16 pairs. Do not infer a fixed internal TTL from these samples.

First-use timing also tracked the unhinted audit-table drift seen earlier in [zero-match scan and package rechecks](omni-scan-rechecks-20261222.md#repeated-statistics-packages). Across six delayed packages on 1,000-row `AscAuditLogs` and `DescAuditLogs`, all `96` unhinted `v4`, `v5`, and `v9` reads selected the foreign key backing index. In a two-database crossover between older package `A` and newer package `B`, probing one package within `10` to `15` seconds and repeating after `180` seconds gave the same choices. Optimizer `v5` and `v9` used the base table (`100` rows scanned against the table order) on both the early read and the replay, while the untouched peer first read after `180` seconds chose the foreign key index (`10` rows scanned against the table order) regardless of package ordinal. Across six earlier sweeps, `123/432` unhinted access paths differed from the delayed run, compared with `0/864` forced paths. In the unforced audit checks, `v4` always chose the foreign key index. Keep this first-use behavior separate from [Q15](optimizer-open-questions.md#q15) foreign key naming.

## Access paths

On `2026.r5.2` (`linux/amd64`), 72 measurements reused four queries from the [optimizer paths study](optimizer-paths-20261224.md) (originally run on `linux/arm64`) across `s16`, `s32`, and `many` at `v6` and `v9` in early, repeat, and late-first passes. All 72 reads matched the earlier row counts, scan totals, and available `Details` seeks. On `many`, `apply` moved `Distributed Union` relative to `Serialize Result` only in the late-first pass compared with early reads in both versions.

Across 90 scheme-cardinality tests on `2026.r5.2`, `v7` and `v9` pushed `Scheme` into `Seek Condition` at `24`, `32`, and `64` schemes (not at `16`) over `64` items for two-way `OR` and `IN` lists with `1`, `2`, `4`, or `8` values, and the sweep also varied item counts across `8` and `256` at `32` schemes. Optimizer `v6` never pushed `Scheme` into `Seek Condition`. On `s16` at `v9` with `IN` of two schemes, forcing the base table alone scanned `5,120` `Details` rows, whereas adding `SEEKABLE_KEY_SIZE=5` cut `Details` rows scanned to `640`. These cases establish no universal threshold and no timing claim.

In the repeat with fresh packages, the `Details` scan emitted `Seek Count` in all 50 cases where `Scheme` moved into `Seek Condition` and omitted the counter in the remaining 40 cases. With five outer drivers, `Details rows scanned + 5 * (items + 1)` matched all 50 recorded counters (for example, `640` scanned rows and `965` seeks on `s32` with two-value `IN` at `v9`, cross-checked against the sampled raw scan statistics). In two separate `s16` forced controls with two-value `IN` at `v9`, forcing the base table alone omitted `Seek Count` while adding `SEEKABLE_KEY_SIZE=5` reported `965` seeks. This relationship is a bounded observation for these inputs and does not establish a general seek formula.

## Q8

Extending [operator controls](omni-operator-controls-20261221.md#q8) and [saved Omni controls](omni-open-review-20261222.md#q8), a referenced constant-only CTE with no table scan still reported `v4` on an API `v5` request. Adding two unused table references (even referencing the same table twice) shifted the `UNION ALL` transition from five arms down to three arms. Unused constant-only CTEs did not change the threshold. With no CTE or `UNION ALL`, the four-table join reported `v5` and the five-table join reported `v4`. The referenced `UNNEST([1,2])` CTE also fell back without scanning a base table. All `26` controls carrying a `v5` statement hint stayed at `v5`.

## Q12

On `2026.r5.2` at `v9`, checking automatic parameter names in visible scalar expressions across 16 query shapes separated syntax gating under `AUTO_PARAMETER=AUTO`.

| Setting | Shapes with visible automatic parameters | Pattern observed |
| --- | --- | --- |
| `AUTO` | `5/16` | All four unordered unlimited queries plus only the flat `SELECT` with `LIMIT` and no `ORDER BY` |
| `ON` | `16/16` | Every tested query shape |
| `OFF` | `0/16` | None of the tested shapes |

### Right APPLY CTE spool

On `2026.r5.2` at `v4`, `v6`, and `v9`, placing the CTE on the right side of a forced `APPLY_JOIN` produced `1` `SpoolBuild` and `1` `SpoolScan` with `12` total rows scanned, whereas inlining the same subquery produced no spool and `42` total rows scanned. Hash-join controls scanned `12` rows in both forms, and every variant returned the same `5` rows. No conclusion is drawn about execution speed.

## Grouped extrema

A failed seed containing `FLOAT64` `NaN` keys made the original sweep incomplete. We excluded it in full and separated key admission from the finite-data runs on `2026.r4-lts.3`. Single `FLOAT64` `NaN` keys were rejected through both the Mutation API and DML, whereas non-key `NaN` values stored normally and positive and negative infinities were accepted as keys. No claim is made about `NaN` key aggregates.

On matched finite data (`8` groups of `500` rows, `4,000` rows total) across `FLOAT64` and `INT64` at `v9`, `GROUPBY_SCAN_OPTIMIZATION` depended on declared nullability as well as sort direction, extending [grouping and DML plans](group-plan-20261222.md).

| Column nullability and query setting (`4,000` finite rows, `v9`) | Rows scanned |
| --- | ---: |
| `NOT NULL`, ascending `MIN` or descending `MAX`, hint omitted or `TRUE` | `8` |
| Nullable DDL with identical non-null rows, hint omitted or `TRUE` | `4,000` |
| Opposite sort direction or `GROUPBY_SCAN_OPTIMIZATION=FALSE` | `4,000` |

An all-`NULL` group was retained with a `NULL` aggregate result. Separate join-elimination controls agreed across `48` checks. The parent tables rejected `NaN` keys.

## Reproduction and offline verification

Compact inputs and measured tables are retained in [inputs.json](evidence/omni-first-use-integrity-20261224/inputs.json), [records.json](evidence/omni-first-use-integrity-20261224/records.json), and [verify.py](evidence/omni-first-use-integrity-20261224/verify.py). Run the offline checker from the repository root without starting a database.

Each series in `records.json` pairs its `columns` with positional `rows`. Resolve `sql` and `package` by zero-based index into the matching experiment in `inputs.json`, and `result` into the shared `results` array in `records.json`. A null package field means no package was recorded. The `add` series stores each DDL and query sequence under `statements` by case name. Use the indexed package to identify a measurement within its original database. Live reruns need newly generated packages.

The tables contain 1,539 primary cases and two forced controls. The 90 scheme cases and two controls were repeated. Each keeps the original detail count and result digest alongside the second measurement. The `samples` dictionary retains both sets of scan counters for eight of these cases. Missing `Seek Count` values are unknown.

```sh
python3 -B knowledge/research/runtime-verification/evidence/omni-first-use-integrity-20261224/verify.py
```

Live replays belong on disposable local Omni containers (`2026.r4-lts.3` or `2026.r5.2` as noted per section). For package comparisons, run `ANALYZE`, record first observed visibility, pin the selected package and verify its name and the effective optimizer version in `PROFILE`. The integrity checks also include runs without an explicit package. Read base tables directly when auditing foreign keys or signed-zero values.

### Next tests

The [managed follow-up](managed-first-use-20261224.md) covers the first two items below. It distinguishes the observed ANALYZE commit from first catalog visibility. The service did not expose the point at which individual column statistics became ready.

- Replay the four-column foreign key controls, initial signed-zero index-key reads, and unindexed `V = @z AND IEEE_DIVIDE(1.0, V) < 0` predicates on an authorized disposable managed Spanner database.
- Repeat the early-versus-delayed statistics package crossover on managed Spanner while recording server package creation timestamps alongside first visibility.
- Test nested subqueries at the four-to-five input boundary for `v5` fallback, and compare equality, `STARTS_WITH`, and `LIKE` alongside the 16-shape `AUTO_PARAMETER=AUTO` matrix on managed Spanner.
- Change the number of outer drivers and vary the number of matching schemes independently to challenge the observed `Seek Count` relation.
