---
type: Research Note
title: Choosing a Timestamp Condition across multiple columns
description: Test predicate order, timestamp boundaries and NULL density in PROFILE on managed GoogleSQL and two Spanner Omni builds.
tags: [managed-spanner, spanner-omni, googlesql, commit-timestamp, profile, major-compaction]
status: draft
sources:
  - id: inputs
    resource: evidence/timestamp-columns-20261222/timeline.py
    title: Table declarations, predicate matrix and independent expected results
  - id: runtime
    resource: evidence/timestamp-columns-20261222/runtime.json
    title: Commit times, builds, statistics and completed compactions
  - id: three
    resource: evidence/timestamp-columns-20261222/probes.csv
    title: Same 942 pairs on three runtimes
  - id: density
    resource: evidence/timestamp-columns-20261222/density.csv
    title: Additional insert-only controls on two Omni builds
  - id: docs
    resource: https://docs.cloud.google.com/spanner/docs/commit-timestamp#optimize
    title: GoogleSQL commit timestamp optimization
---

# Choosing a Timestamp Condition across multiple columns

On 2026-12-22 UTC, we ran 942 `PLAN` and `PROFILE` pairs per engine across managed Spanner and local Spanner Omni `2026.r4-lts.3` (LTS) and `2026.r6.2`, plus 258 separate insert-only pairs on each Omni build, testing non-key `CreatedAt`, `UpdatedAt` and nullable `DeletedAt` commit-timestamp columns. When pushdown was enabled or omitted, the first eligible lower bound in the tested conjunctions supplied the single `Scan.Timestamp Condition`. The residual filter kept both tests in the two-column example below. Reversing the column declaration order did not change that choice, whereas reordering the SQL predicates changed scan counters for the same logical result.

## Same matches, different scan counters

These v9 queries ran on `EventsForward` after the first compaction, with the pushdown hint omitted. Here `@c`, `@u` and `@d` hold actual insert, update and logical-deletion commit times in chronological order. A buffered update set `DeletedAt`. No row was deleted. The `rows_scanned` and `deleted_rows_scanned` columns are query-level `PROFILE` metrics. Each aggregate query returned a single output row.

| `WHERE` clause | `Timestamp Condition` column | Matches | `rows_scanned` | `deleted_rows_scanned` |
| --- | --- | --- | --- | --- |
| `UpdatedAt > @c AND DeletedAt > @u` | `UpdatedAt` | 1,024 | 4,096 | 0 |
| `DeletedAt > @u AND UpdatedAt > @c` | `DeletedAt` | 1,024 | 2,048 | 2,048 |
| `UpdatedAt > @c AND DeletedAt > @d` | `UpdatedAt` | 0 | 4,096 | 0 |
| `DeletedAt > @d AND UpdatedAt > @c` | `DeletedAt` | 0 | 0 | 0 |
| `UpdatedAt > @c OR DeletedAt > @u` | absent | 3,072 | 4,096 | 0 |

For the first two queries, one lower bound supplied `Scan.Timestamp Condition` while the residual filter still kept both tests. The `Scan` operator emitted 1,024 matching rows and filtered 3,072 rows in the first query or 1,024 rows in the second, and both queries produced the same single aggregate output row `(1024, 2096128, 49152)` for the count, ID sum and total payload length in bytes.

Reported `data_bytes_read` was 115,245 versus 74,000 on managed Spanner, 25,374 versus 12,687 on LTS and 25,478 versus 12,739 on `r6.2`. Neither `rows_scanned` nor the sum of `rows_scanned` and `deleted_rows_scanned` establishes real byte cost or latency, so do not infer a twofold performance gain.

We repeated the first four predicates with [`observe plan` on managed Spanner](evidence/managed-observe-20261222/observe.json) after the second compaction. Masking retained the chosen column, for example `($DeletedAt >= ?)`. For `DeletedAt > @u`, the [raw condition](evidence/timestamp-columns-20261222/predicates.json) uses `>=` with a guarded `TIMESTAMP_ADD(@u, 1, NANOSECOND)`. A masked `>= ?` alone cannot distinguish that strict bound from `DeletedAt >= @u`. Scan counts come from the separate `PROFILE` runs at each stage.

The [documentation](https://docs.cloud.google.com/spanner/docs/commit-timestamp#optimize) covers `>` and `>=` against constant bounds, conjunctions and the `OR` restriction. These tests record observed behavior and do not guarantee a fixed preference rule across multiple columns.

A top-level disjunction dropped `Timestamp Condition`, whereas `UpdatedAt > @d AND (DeletedAt IS NULL OR CreatedAt > @c)` retained the independent lower bound. When an ordinary timestamp, upper bound or null check preceded an eligible lower bound, the lower bound was selected. After recompaction, we tested whether the strongest lower bound would win on the same column. The results below held at v4 through v9. All four predicates matched zero rows.

| Predicate | Selected bound | `rows_scanned` | `deleted_rows_scanned` |
| --- | --- | --- | --- |
| `UpdatedAt > @c AND UpdatedAt > @p` | `@c` | 4,096 | 0 |
| `UpdatedAt > @p AND UpdatedAt > @c` | `@p` | 0 | 0 |
| `UpdatedAt > @x AND DeletedAt > @y` with `x=c, y=p` | `@x` | 4,096 | 0 |
| Same SQL with `x=p, y=c` | `@x` | 0 | 0 |

Here `@p` is the later payload-only commit described below. Neither the tighter bound nor a fixed column preference explains the selection. Reversing conjunctions is a diagnostic comparison. Keep the SQL and bind values with the plan when repeating it.

## The payload control

All three runtimes returned zero matching rows for these predicates. Each cell reports `rows_scanned / deleted_rows_scanned` as query metrics. Only `Payload` on `Id = 0` changed in commit `@p`, after `@d`.

| Predicate | Fresh | Compacted | Payload update | Recompacted |
| --- | --- | --- | --- | --- |
| `CreatedAt > @d` | 0 / 0 | 0 / 0 | 0 / 1 | 4,096 / 0 |
| `DeletedAt > @d` | 0 / 0 | 0 / 0 | 0 / 1 | 2,048 / 2,048 |
| `UpdatedAt >= @p` | — | — | 0 / 1 | 4,096 / 0 |
| `UpdatedAt > @p` | — | — | 0 / 0 | 0 / 0 |

The scan boundary shifted after a write that touched none of the commit-timestamp columns. That observation rules out an explanation based solely on the maximum visible value of the selected column, without identifying a physical pruning unit. See [earlier single-column controls](major-compaction-20261216.md) and [Q9](optimizer-open-questions.md#q9).

## Does a deleted count require a delete?

On the two local Omni builds only, we ran 258 additional `PLAN` and `PROFILE` pairs per build. One insert loaded 4,096 rows. Of the ten commit-timestamp columns, five (`D0` through `D4`) contained 0%, 25%, 50%, 75% or 100% non-NULL values, all written at commit time `@c`, with no updates and no deletes. `Opposite` inverts the `D2` mask, `Mixed` replaces its NULLs with an earlier timestamp and `Earlier` holds only that older value. `CreatedAt` and `UpdatedAt` are non-nullable. For each default `Dn >= @c`, `rows_scanned` equaled the non-NULL count and `deleted_rows_scanned` equaled the NULL count, both before and after compaction. Placing `UpdatedAt >= @c` ahead of `Dn >= @c` or disabling pushdown for the lower bound produced `4,096 / 0`. `Dn IS NOT NULL` showed the same split as the pushed comparison even with pushdown disabled and no `Timestamp Condition`.

| Column and predicate, omitted hint | Matches | `rows_scanned` | `deleted_rows_scanned` |
| --- | --- | --- | --- |
| `D0 >= @c` | 0 | 0 | 4,096 |
| `D1 >= @c` | 1,024 | 1,024 | 3,072 |
| `D2 >= @c` | 2,048 | 2,048 | 2,048 |
| `D3 >= @c` | 3,072 | 3,072 | 1,024 |
| `D4 >= @c` | 4,096 | 4,096 | 0 |
| `Mixed >= @c` | 2,048 | 4,096 | 0 |
| `Earlier >= @c` | 0 | 4,096 | 0 |

The `D2` and `Mixed` predicates matched the same 2,048 IDs at the same bound, yet their counters were `2,048 / 2,048` for `D2` and `4,096 / 0` for `Mixed`. This rules out treating `deleted_rows_scanned` as a count of SQL deletes. This dedicated density sweep was not replicated on managed Spanner and does not identify a specific storage mechanism.

## Reproduction and evidence

1. Load the [DDL and predicates](evidence/timestamp-columns-20261222/timeline.py) on an authorized disposable GoogleSQL database. Both tables use key `Id` from 0 to 4,095 and declare the same three `allow_commit_timestamp=true` columns in opposite orders. Write both tables in the same commit at each stage. At commit `@c`, set `CreatedAt` and `UpdatedAt` to the commit timestamp, leave `DeletedAt` NULL, set ordinary `PlainAt` to `2026-01-01 00:00 UTC` and write a 48-byte `Payload` (64 ASCII `a` characters in the Python client’s base64 input). At `@u`, update `UpdatedAt` where `Id` modulo 4 is in `(0, 1)`. At `@d`, set `DeletedAt` for residues `(1, 2)`. Record each returned commit timestamp.
2. Run `ANALYZE` and pin the fresh statistics package per engine, then pass that package and optimizer v9 explicitly. Run `PLAN` and `PROFILE` in separate strong read-only snapshots using typed `TIMESTAMP` bindings. Verify the effective version and package on `PROFILE`, and read all rows back at each stage. For example, swap the two conjuncts while keeping the same bindings.

```sql
SELECT COUNT(*), COALESCE(SUM(Id), 0), COALESCE(SUM(BYTE_LENGTH(Payload)), 0)
FROM EventsForward
WHERE UpdatedAt > @c AND DeletedAt > @u
```

3. Repeat the sweep after `CALL compact_all()` completes, after updating only `Payload` on `Id = 0` in both tables at commit `@p` (64 ASCII `b` characters in base64), and after a second completed compaction. In [the timeline](evidence/timestamp-columns-20261222/runtime.json), `count` is `CommitStats.mutation_count` for that commit. The `@plus` binding is one microsecond after `@d`. Test `ALLOW_TIMESTAMP_PREDICATE_PUSHDOWN` omitted, `TRUE` and `FALSE`. Two stages of 33 predicates plus two stages of 37 predicates across both tables and all three hint settings yield 840 pairs per engine. Adding the [17 order and binding contrasts](evidence/timestamp-columns-20261222/ordercases.py) across v4 through v9 after recompaction brings the three-runtime matrix to 942 `PLAN` and `PROFILE` pairs per engine. All six permutations of three lower bounds selected the first. Omitted and `TRUE` agreed on chosen column and row counters across all 280 setting pairs, while `FALSE` kept all 280 scans at `4,096 / 0`.

## Checking the retained evidence

The [main projections](evidence/timestamp-columns-20261222/probes.csv) (942 pairs per engine) and [density projections](evidence/timestamp-columns-20261222/density.csv) (258 pairs per Omni build only) match across participating engines on the retained fields, with separate byte counters per runtime. See the [density generator](evidence/timestamp-columns-20261222/null_fixture.py), [per-runtime digests and timeline](evidence/timestamp-columns-20261222/runtime.json) and [condition descriptions](evidence/timestamp-columns-20261222/predicates.json). The `plan` and `profile` keys record only ordered condition projections (`Split Range`, `Residual Condition` and optional `Timestamp Condition`) and do not establish complete plan equality. Even a scan with both row counters at zero retained `Full scan=true`. When comparing queries, record the selected column, both row counters and `data_bytes_read` together. Verify recorded counts and expected aggregates offline without database calls.

```sh
python3 -B knowledge/research/runtime-verification/evidence/timestamp-columns-20261222/verify.py
```
