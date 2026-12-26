---
type: Research Note
title: Predictions from the 2017 Spanner SQL paper tested on Spanner Omni
description: Local controls on 2026-12-26 UTC for adjacent key ranges, disjunctions on composite keys, split dispatch, generated filters and joins, literal NaN bounds, set operations over signed zeros and scan partitioning.
status: draft
tags: [spanner-omni, googlesql, seek, optimizer, nan, signed-zero, joins, set-operations, profile, runtime-verification]
sources:
  - id: sql-paper-producers
    resource: evidence/sql-paper-controls-20261226/paper.py
    title: Producer for the predictions and the generated queries
  - id: sql-paper-follow-up
    resource: evidence/sql-paper-controls-20261226/signs.py
    title: Producer for the NaN, signed-zero and partitioning controls
  - id: sql-paper-results
    resource: evidence/sql-paper-controls-20261226/results.jsonl
    title: Observations on 2026.r6.3
  - id: sql-paper-verification
    resource: evidence/sql-paper-controls-20261226/verify.py
    title: Offline checks of the counts and rows
---

# Predictions from the 2017 Spanner SQL paper tested on Spanner Omni

**Most range predictions held. Comparing query forms exposed differences involving `NaN` and signed zero.** [Spanner: Becoming a SQL System](https://research.google/pubs/spanner-becoming-a-sql-system/) (SIGMOD 2017) describes how Spanner turned predicates into key ranges, dispatched work and tested equivalent plans. We translated five passages into predictions and ran them on Spanner Omni `2026.r6.3` and `2026.r5.2` (`linux/arm64`, one server each) on 2026-12-26 UTC.

The predictions below are our hypotheses. The paper does not define current `PROFILE` counters or guarantee current behavior. Section 7 describes the treatment of large values. The proposed effect on scan execution counts is our extrapolation.

| Paper | Prediction | Result |
| --- | --- | --- |
| Section 4.3 | Adjacent discrete keys merge into one range | [Seek counts consistent with merging](#adjacent-keys) for `INT64` and `DATE`, with two fewer seeks in dense runs when the trailing key lay outside the stored range |
| Section 4.2 | `(K1=1 AND K2='a') OR (K1=2 AND K2='b')` reads two rows | [Held](#disjunctions-on-a-composite-key) for pure key pairs by default. `SEEKABLE_KEY_SIZE=1` read ten |
| Section 3.2 | A range over the whole table may be dispatched per server | [Not testable](#dispatch) with one server. `SUM(V)` scan counts matched the requested split layout |
| Section 6 | Equivalent forms and plans return equal rows | [Rejected](#generated-filters-and-joins) for literal `NaN` upper bounds and for the sign of zero |
| Section 7 | Large values change how a scan is divided | [Inconclusive](#scan-partitioning) |

## Adjacent keys

**For a run of two or more adjacent `INT64` or `DATE` keys, we predicted `2 × stored values + 1` seeks.** For `K IN UNNEST(@k)` with an additional condition on `Id`, we counted the distinct stored values of `K` in each run and added one seek per isolated key. With all keys present and `Id = 2`, nine consecutive keys took 19 seeks. Nine alternating keys took nine. `STRING` keys took one seek per value.

This formula, written before the first run, matched 354 of 378 cases. Among the 72 `INT64` and `DATE` cases with at least one run and `Id = 9` (above every stored `Id`), only the 24 dense (fully stored) cases were two seeks lower. All 24 sparse cases (every third key stored) and all 24 empty-range cases (no requested keys stored) matched the prediction.

A dense-only follow-up varied the run length from 2 to 17, rows per key from 1 to 64 and the position of `Id`. **All 45 requests outside the stored `Id` range took two fewer seeks, and the other 55 inside the bounds matched the formula**, including `Id` values in a gap between stored ones. The counts are consistent with merging adjacent keys, but do not reveal the internal ranges or explain the two missing seeks.

## Disjunctions on a composite key

**With `FORCE_INDEX=_BASE_TABLE` and the default seekable key width, the scans read only the matching rows for pure key-pair `OR` clauses and `STRUCT` lists across all tested versions, whereas `K1 IN (1, 2) AND K2 IN ('a', 'b')` increased from 4 scanned rows to 10 at v7 and v9.** The table held 16 `K1` values with eight `K2` values each. We disabled `AUTO_PARAMETER` and confirmed the effective versions v1, v4, v5, v6, v7 and v9.

| Predicate | Matching rows | Default | `SEEKABLE_KEY_SIZE=1` | `SEEKABLE_KEY_SIZE=2` |
| --- | --- | --- | --- | --- |
| `(K1=1 AND K2='a') OR (K1=2 AND K2='b')` | 2 | 2 | 10 | 2 |
| Four such pairs | 4 | 4 | 31 | 4 |
| `STRUCT(K1, K2) IN UNNEST([...])` | 2 | 2 | 2 | 2 |
| `K1 IN (1, 2) AND K2 IN ('a', 'b')` | 4 | **4 up to v6, 10 at v7 and v9** | 10 | 4 |

Only the last row changed with optimizer version. At v7 and v9, the default matched width 1, and setting `SEEKABLE_KEY_SIZE=2` restored four rows. In an additional residual-filter control (`mixed_miss`) that adds a non-key predicate, default plans scanned 3 rows and returned 2. Whether ten rows cost more than additional seeks on a larger table was not measured.

## Dispatch

**The per-server dispatch prediction was not testable with one server. `SUM(V)` scan execution counts matched the requested split layout.** We compared eight predicates across tables with one, eight and 32 requested splits and three settings of `USE_ADDITIONAL_PARALLELISM`. In all 216 `SUM(V)` profiles, scan executions equaled the number of requested splits intersecting the key range, and a range over the whole table gave the same count as one omitting its first, last or a middle row. Under `ORDER BY Id LIMIT 3`, execution counts varied between repeats. We did not observe split locations.

## Generated filters and joins

**Across 7,300 comparisons of 500 generated filters and 150 generated joins, results differed from the model only for literal `NaN` upper bounds under `NOT`, signed zero read from index keys and sign predicates across equality joins.** A seeded generator and a Python model with three-valued logic supplied the expected IDs. Each filter ran in 11 combinations of access path and requested optimizer version (v1, v5 or v9). Each join ran in four forms with three requested join methods at v9. The `NORMAL` queries did not record the effective versions or physical join methods.

| Pattern | Queries differing from model | Where |
| --- | --- | --- |
| `BETWEEN` with a literal `NaN` upper bound under `NOT` | 2 filters | All 11 tested combinations, base table included |
| Sign of zero read from an index key | 93 filters | Only the three indexes with `F` in the key |
| Sign predicate across an equality join | 7 joins | Only `EXISTS` and `NOT EXISTS` with a hash or merge join hint |

No other generated query differed, and no internal cause is established here for any difference. The second row is the known [loss of the sign in index keys](optimizer-open-questions.md#q21), and the third prompted [the join and delete study](managed-signed-join-20261225.md).

### Literal NaN bounds

**On Omni, `BETWEEN` with a literal `NaN` upper bound returned `FALSE` for a stored `NULL` in `F` where the expanded form returned `NULL`, causing `NOT (... BETWEEN ...)` to admit the `NULL` row.** [`X BETWEEN Y AND Z`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/operators#comparison_operators) is documented as equivalent to `Y <= X AND X <= Z`.

```sql
-- F is NULL in the row with Id 1, 1.5 in Id 2 and -2.5 in Id 3. Expected: 2, 3.
SELECT Id FROM A WHERE NOT (F BETWEEN 0.0 AND CAST('nan' AS FLOAT64));  -- Omni: 1, 2, 3
SELECT Id FROM A WHERE NOT (F >= 0.0 AND F <= CAST('nan' AS FLOAT64));  -- 2, 3
```

The `BETWEEN` mismatch also occurred with `F + 1`, with a column or `NULL` as the lower bound and with `NOT BETWEEN`, at v1, v5 and v9. No isolated lower-bound literal `NaN` case was tested. A literal `NULL` input returned `NULL` at v1, v5 and v9. The `NULL`-supplied side of a `LEFT JOIN` gave the expected empty result under `NOT` at v5 and v9. `IEEE_DIVIDE(0.0, 0.0)` and the `NaN` parameter in the linked comparison gave the expected result. `F IN (CAST('nan' AS FLOAT64))` had the same error at v1 and v5 and was correct at v9. These `NORMAL` queries record requested optimizer versions only.

**Managed Spanner returned the expected `NULL` for `BETWEEN`, and shared the `IN` error at v1 and v5.** See the [managed comparison](sql-docs-controls-20261226.md#literal-nan-bounds-on-managed-spanner).

### Set operations over signed zeros

**An outer sign filter caused `N1 EXCEPT DISTINCT P1` to return `-0` on both engines even though the inner query alone returned no rows, and flipped or dropped rows on `INTERSECT DISTINCT`, `UNION DISTINCT` and `GROUP BY`.** `N1` holds only `-0.0` and `P1` holds only `0.0`. Because the two are equal, `N1 EXCEPT DISTINCT P1` is empty.

| Inner query | Rows | Rows with an outer `WHERE IEEE_DIVIDE(1.0, F) < 0` |
| --- | --- | --- |
| `N1 EXCEPT DISTINCT P1` | None | **`-0`** |
| `N1 INTERSECT DISTINCT P1` | `-0` | None |
| `P1 UNION DISTINCT N1` | `0` | `-0` |
| `GROUP BY F` over `0.0, -0.0, 2.0` | `0`, `2` | `-0` |

A filter alone cannot add a row to an empty result. Interpret the other rows with care. We found no documented rule for which of two equal zeros represents the group. Results were the same at requested v5 and v9, and [on managed Spanner](sql-docs-controls-20261226.md#results-shared-by-managed-spanner-and-omni).

### Signed zero in keys

**Primary-key and secondary-index scans returned `0` for rows inserted as `-0.0`, and after a sign-only update a secondary index still returned the pre-update sign in its `STORING` column.** Inserting `-0.0` and `0.0` collided with `ALREADY_EXISTS` in both a primary key and a `UNIQUE` index. A primary-key scan (ascending and descending) returned `0` for a row inserted as `-0.0`, yet `WHERE F = -0.0` projected `-0`, matching the predicate value. A secondary-index scan returned `0` where the base-table scan returned `-0`, and after an update that changed only signs, the secondary index returned the pre-update sign in its `STORING` column. The projections do not reveal the physical encoding.

## Scan partitioning

**The payload-width test was inconclusive because scan execution counts differed across identically loaded tables and changed after compaction.** Tables with payloads of 1 KiB, 8 KiB and 64 KiB at total payload sizes of 16 MiB and 64 MiB were each created twice, and the scan ran between 1 and 5 times. We cannot attribute any difference to payload width or infer physical storage layout from these counts.

## Reproduction and limits

```sh
python3 -B knowledge/research/runtime-verification/evidence/sql-paper-controls-20261226/verify.py
```

To rerun the producers on Omni, copy [`paper.py`](evidence/sql-paper-controls-20261226/paper.py) and [`signs.py`](evidence/sql-paper-controls-20261226/signs.py) into one directory two levels below the repository root. They use Docker, `google-cloud-spanner 3.72.3` and the pinned client of the [Omni boundary controls](omni-boundary-controls-20261225.md). Each run starts and removes its own server and records its producer SHA-256 digest at runtime. [`reduce.py`](evidence/sql-paper-controls-20261226/reduce.py) regenerates the archive from the private runs.

- The predictions predate a first run on 2026-12-25 UTC. The `tail`, `nan`, `group`, `keys` and `bytes` series were added after seeing its results, and the archive holds one complete rerun per build with the final scripts.
- 172 of 1,894 observations differed between the two Omni builds. The changes were in scan, union and call counters for 124 `LIMIT` cases and in scan execution counts for 48 payload tests.
- The managed comparison covered selected `NaN` and set-operation cases. Optimizer versions for `NORMAL` queries are requests. The retained `PROFILE` versions for the adjacent-key and disjunction series matched their requests.
- The generated queries cover one table of 80 rows and one of 40, with three nullable columns and no `NaN` stored.
- A match between `SUM(V)` scan counts and the requested split layout does not establish where the data was physically split.
