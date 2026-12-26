---
type: Research Note
title: Signed zero in join predicates and anti-join deletes on managed Spanner and Spanner Omni
description: Replay on 2026-12-25 UTC of joins on a floating-point column with a predicate that depends on the sign of zero, showing lost pairs, added pairs and deleted matched rows, with the plan condition behind each result.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, floating-point, signed-zero, joins, dml, optimizer, profile, runtime-verification]
sources:
  - id: managed-signed-join-producers
    resource: evidence/managed-signed-join-20261225/signed.py
    title: Producer for the joins, controls and PROFILE deletes
  - id: managed-signed-join-results
    resource: evidence/managed-signed-join-20261225/results.jsonl
    title: SQL, result rows and reduced plan of each statement
  - id: managed-signed-join-capture
    resource: evidence/managed-signed-join-20261225/capture.json
    title: Times, runtimes and digests of the three targets
  - id: managed-signed-join-verification
    resource: evidence/managed-signed-join-20261225/verify.py
    title: Offline checks of rows, plans and surviving table contents
---

# Signed zero in join predicates and anti-join deletes on managed Spanner and Spanner Omni

**An equality join lost a valid pair or added an invalid one, depending on which column the query tested.** In a `LEFT JOIN ... WHERE r.Id IS NULL`, the missing match also caused a `DELETE` to remove a row that had a partner. Managed Spanner and Spanner Omni `2026.r6.3` and `2026.r5.2` agreed on result rows, error codes and surviving IDs on 2026-12-25 UTC.

To diagnose this case, follow the sign test to its input column. With a predicate on `l.F`, plans that also tested `r.F` dropped the valid `(-0.0, +0.0)` match. With the predicate on `r.F`, plans that tested only `l.F` kept that pair even though its right value was positive zero.

In the unhinted inner join, v4 returned the pair for both queries and v5 returned it for neither. In the unhinted anti-join delete, **v4 already removed the matched row**. The same deletion occurred at v5, v6, v8 and v9.

## Expected results

The [query optimizer overview](https://docs.cloud.google.com/spanner/docs/query-optimizer/overview) states that query optimization preserves the meaning of the SQL statement, so different join methods and optimizer versions should return the same rows.

Spanner [compares `-0.0` and `0.0` as equal](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types#floating_point_semantics). With a positive numerator, [`IEEE_DIVIDE`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/mathematical_functions#ieee_divide) returns negative infinity for a denominator of `-0.0` and positive infinity for `0.0`. The expected rows follow from applying [the join and `WHERE` conditions](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/query-syntax) to the columns named in each query.

| Table | Stored `F` values by `Id` |
| --- | --- |
| `L` | 1 (`0.0`), 2 (`-0.0`), 3 (`2.0`), 4 (`-2.0`), 5 (`NULL`) |
| `R` | 1 (`0.0`), 3 (`2.0`) |

In the join fixture, both tables have `PRIMARY KEY (Id)`, `F FLOAT64` and `G FLOAT32`. We inserted the same values into `F` and `G` using mutations. Neither table had a secondary index. Base-table reads with `IEEE_DIVIDE(1.0, F)` confirmed every stored sign. The equality `l.F = r.F` pairs `(1, 1)`, `(2, 1)` and `(3, 3)`. ID 5 holds `NULL` and never passes the sign predicate. Among the two negatively signed rows in `L` (IDs 2 and 4), only ID 4 lacks an equal partner in `R`.

## The predicate moved to the other side

These two queries differ only in which table's column the sign predicate names.

```sql
-- Expected: (2, 1)
SELECT l.Id, r.Id FROM L l JOIN R r ON l.F = r.F WHERE IEEE_DIVIDE(1.0, l.F) < 0;
-- Expected: no rows
SELECT l.Id, r.Id FROM L l JOIN R r ON l.F = r.F WHERE IEEE_DIVIDE(1.0, r.F) < 0;
```

| Plan | Sign condition evaluated on | Rows for either query | Predicate on `l.F` | Predicate on `r.F` |
| --- | --- | --- | --- | --- |
| Default, v1 to v4 | `L` only | `(2, 1)` | Correct | Extra pair |
| Default, v5 to v9 | `L` and `R` | None | Lost pair | Correct |
| Apply join, v1 to v4 and v6 to v9 | `L` only | `(2, 1)` | Correct | Extra pair |
| Apply join, v5 | `L` and `R` | None | Lost pair | Correct |
| Hash or merge join, v5 and v9 | `L` and `R` | None | Lost pair | Correct |

The [optimizer version history](https://docs.cloud.google.com/spanner/docs/query-optimizer/versions) describes cost-based selection between hash and apply joins in v5. The unhinted plan here switched from `Cross Apply` to `Hash Join`. Forcing `APPLY_JOIN` kept `Cross Apply` in both versions and still changed the result. The difference is visible in the right input of the plan.

| Forced `APPLY_JOIN`, predicate on `l.F` | Residual on the `Filter Scan` of `R` | Sign test on the `R` seek | Rows scanned / emitted by `R` |
| --- | --- | --- | --- |
| v4 | `R.F = L.F` | Absent | 4 / 1 |
| v5 | `R.F = L.F AND IEEE_DIVIDE(1, R.F) < 0` | Absent | 4 / 0 |
| v6 to v9 | `R.F = L.F` | `IEEE_DIVIDE(1, L.F) < 0` | 4 / 1 |

The table and archived summaries resolve plan variables to their source columns. In the raw v9 plan, `$F_1` comes from `R` and `$batched_F` in the seek condition on `R` comes from `L`. Changing just the SQL predicate to `r.F` still left the seek testing `L.F`. In the second query this admits a row even though neither value in `R` passes the test.

With the predicate on `l.F`, forced hash and merge joins lost `(2, 1)` at all nine versions. At v9 the default hash join filtered `R` with `(IEEE_DIVIDE(1, R.F) < 0) AND BLOOM_FILTER_MATCH(...)`. The scan read two rows and emitted none. Merge join lost the pair even without a Bloom filter. Changing the hash build side or apply batching did not resolve the mismatch. We ran the `r.F` form with forced hash and merge joins at v5 and v9 only.

On each target we compared 33 pairs of queries that differed only in naming `l.F` or `r.F`. In every pair the ordered `planNodes` were identical after removing `executionStats`. The result rows were identical too, despite different expected answers. This covered 25 pairs on the initial seed and eight after inserting `(2, -0.0)` into `R`.

With both signs in `R`, the expected ID pairs are `(2, 1), (2, 2)` for the left predicate and `(1, 2), (2, 2)` for the right predicate. Plans testing both sides kept only `(2, 2)`. Plans testing only `L` returned `(2, 1), (2, 2)`. All eight right-side queries now returned incorrect rows.

Requiring opposite signs with `IEEE_DIVIDE(1.0, l.F) < 0 AND IEEE_DIVIDE(1.0, r.F) > 0` returned no rows in all 16 cases at v5 and v9, missing the expected `(2, 1)` pair.

### The plan explains the rows

For 404 inner-join observations with recognizable sign tests, we started from the equal ID pairs and applied each sign test to the column indicated by the plan. This reproduced the observed rows in all 404, including the incorrect results. This check uses the recorded predicates and the small fixture. It cannot identify which internal optimizer rule produced them.

## Query forms and rewrites

The main series covered 572 queries, 14 forms, two column types and four join settings. Most forms ran at v5 and v9. All 64 `TO_JSON_STRING` cases returned `UNIMPLEMENTED` for the floating-point inputs. Of the 508 successful queries, 213 returned incorrect rows. Every one of those 213 plans had a sign-sensitive residual on `R` referencing its own column. None of the other 295 did.

The 213 discrepancies included 133 with `IEEE_DIVIDE`, 40 with `CAST(... AS STRING)` and 40 with `FORMAT('%g', ...)`. The controls `SIGN(l.F) < 0` and `l.F < 0` treat the two zeros alike and returned the expected rows.

The table counts the sign-sensitive expressions on `L` for both `F` and `G` before the rewrite tests. The first row includes queries with the input tables swapped.

| Form with a sign-sensitive predicate on `L` | Wrong results | Effect |
| --- | --- | --- |
| Inner join, predicate in `WHERE` or `ON` | 101 of 124 | Lost `(2, 1)` |
| `LEFT JOIN`, predicate in `WHERE` | 26 of 32 | Returned `(2, NULL)` for the matched row |
| `LEFT JOIN`, predicate in `ON` | 0 of 32 | None observed |
| `IN` | 26 of 32 | Lost ID 2 |
| `EXISTS` | 16 of 32 | Lost ID 2 |
| `NOT EXISTS` | 16 of 32 | Added ID 2 |

These totals reflect the tested mix of join methods and versions. `EXISTS` and `NOT EXISTS` returned wrong rows only under a forced hash or merge join.

With the predicate on `L`, the following changes each preserved the expected rows on this fixture.

- `ON l.F = r.F + 0.0` or `ON l.F + 0.0 = r.F`
- `ON l.F <= r.F AND l.F >= r.F`
- filtering `L` in a subquery with a large `LIMIT`
- `IF(l.Id > 0, IEEE_DIVIDE(1.0, l.F) < 0, FALSE)`

Keeping the original equality and adding `ABS(l.F) = ABS(r.F)` still lost `(2, 1)` in 14 of 16 cases. Computing the sign in a subquery column also lost it in 14 of 16 cases.

The `IF` guard failed when moved to the right column at v9. `IF(r.Id > 0, IEEE_DIVIDE(1.0, r.F) < 0, FALSE)` returned no rows by default yet still returned the extra `(2, 1)` under a forced apply join, where the plan placed `IF((R.Id > 0), (IEEE_DIVIDE(1, L.F) < 0), false)` on `R`. The other rewrites were not tested with a right-column predicate in this run. [A later replay](managed-signed-right-20261226.md) covers them.

## Deletes

Each `DELETE` used a freshly seeded table `T` with the five `Id` and `F` values from `L`. The sign predicate selects IDs 2 and 4. ID 2 already has a match in `R`, so only ID 4 should be deleted.

```sql
DELETE FROM T d WHERE d.Id IN (
  SELECT l.Id FROM T l LEFT JOIN R r ON l.F = r.F
  WHERE IEEE_DIVIDE(1.0, l.F) < 0 AND r.Id IS NULL);
```

| Form | v4 | v5 | v6 | v8 | v9 |
| --- | --- | --- | --- | --- | --- |
| Default join | 2 and 4 | 2 and 4 | 2 and 4 | 2 and 4 | 2 and 4 |
| Hash or merge join | 2 and 4 | 2 and 4 | 2 and 4 | 2 and 4 | 2 and 4 |
| Apply join | 4 | 2 and 4 | 4 | 4 | 4 |
| `ON l.F = r.F + 0.0` | 4 | 4 | 4 | 4 | 4 |
| `NOT EXISTS`, no hint | 4 | 4 | 4 | 4 | 4 |

The cells list deleted IDs. Hash and merge share a row in this table. In 16 of 30 `PROFILE` deletes, the plan tested the sign of `R.F` and the committed table contained IDs `1, 3, 5`. The remaining 14 retained `1, 2, 3, 5`. We checked the affected count on the actual `DELETE` and read the base table after commit. The matching `SELECT` chose the same IDs in all 30 cases, so using it alone to preview the delete would have missed the error.

At v4 both the unhinted `LEFT JOIN` and the `+ 0.0` variant used a `Hash Join` with `join_type=BUILD_ANTI_SEMI` inside the subquery. With the original equality, the sign test discarded the positive-zero partner and the scan of `R` emitted zero of two rows. With `+ 0.0`, the scan emitted one of two rows and ID 2 survived.

Six `NORMAL` replays at v8 and v9 confirmed the same survivors for the unhinted `LEFT JOIN`, `+ 0.0` and `NOT EXISTS` forms. An unversioned `NOT EXISTS` also deleted only ID 4. A separate statement-level `JOIN_METHOD` hint on `DELETE` returned `INVALID_ARGUMENT` and left all five rows intact. The forced methods in the table put the hint on the join inside the subquery.

## Checking a query

Check for an equality on `FLOAT32` or `FLOAT64` combined with a test that distinguishes the signs of zero. If you want only numbers strictly below zero, `F < 0` excluded both zeros here.

If the sign matters, read the base rows without the suspect predicate. Check the signs and the set of matching keys independently before deleting. The unhinted v4 inner join and some forced apply joins returned the expected rows for the left predicate and extra rows for the right predicate. At v9 the `IF` guard also failed on the right under forced apply. This run tested `+ 0.0`, the two inequalities and the `LIMIT` subquery only with the left predicate. In [a later replay](managed-signed-right-20261226.md), these rewrites returned the expected pairs with the right predicate whenever the query was accepted.

## Relation to Q21

[Q21](optimizer-open-questions.md#q21) also tracks post-update disagreements between a table and a covering index, and projections that take the sign of a bound zero. These joins used no secondary index. With no sign filter, the unhinted equality join projected the original signs on both sides at v4, v5, v6 and v9. Propagating a predicate or substituting an equal column across the join would explain the observations. The public plan does not expose the transformation itself.

## Reproduction and limits

Run the offline checks from the repository root with Python 3.10 or newer. No Spanner client or credentials are needed.

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-signed-join-20261225/verify.py
```

[`signed.py`](evidence/managed-signed-join-20261225/signed.py) ran first, followed by [`normal.py`](evidence/managed-signed-join-20261225/normal.py) and [`right.py`](evidence/managed-signed-join-20261225/right.py). To rerun them, copy all three scripts into a directory two levels below the repository root, such as `.tmp/signed/`. They import the pinned client from the [Omni boundary controls](omni-boundary-controls-20261225.md). [`reduce.py`](evidence/managed-signed-join-20261225/reduce.py) produced the retained archive files from private captures. For managed Spanner, start with one empty, disposable GoogleSQL database. The three producers share it and leave creation and deletion to the caller. On Omni each producer starts and removes its own local server. The Python client version was `google-cloud-spanner 3.72.3`.

- The managed run used one temporary GoogleSQL database, which was dropped afterward and confirmed absent with `NOT_FOUND`. No manual `ANALYZE` or pinned statistics package was used in this run.
- [`results.jsonl`](evidence/managed-signed-join-20261225/results.jsonl) holds 1,015 observations for managed Spanner, including checks of stored signs. [`differences.jsonl`](evidence/managed-signed-join-20261225/differences.jsonl) replaces six zero-based records, three per Omni build, to reconstruct those builds. The summary records join operators, resolved conditions and `[scanned_rows.total, rows.total]` per scan. A missing counter stays `null`. The paired-query digests cover ordered plan nodes without execution statistics. Raw plans and environment identifiers are excluded.
- The [ordered operator trees](evidence/managed-signed-join-20261225/delete-trees.jsonl) preserve more detail than the join summaries. Each array starts with the operator name followed by its relational children. The managed tree differed from each Omni build in 26 of 30 `PROFILE` deletes. Removing the unary `Serialize Result` node made 23 of those trees identical. Only the forced apply cases at v6, v8 and v9 still differed. All surviving IDs agreed.
- Each case ran once per target on small tables with only primary keys. Larger tables, query parameters, query-dependent mutations and composite join keys were not tested.
