---
type: Research Note
title: Signed zero in right-side join predicates on managed Spanner and Spanner Omni
description: Which rewrites of an equality join keep a sign test on the named right column, compared across 2,896 cases on managed Spanner and two Spanner Omni builds.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, floating-point, signed-zero, joins, query-plan, optimizer, runtime-verification]
sources:
  - id: signed-right-managed
    resource: evidence/managed-signed-right-20261226/managed.py
    title: Producer for managed Spanner
  - id: signed-right-results
    resource: evidence/managed-signed-right-20261226/results.jsonl
    title: Observations on all three targets
  - id: signed-right-plans
    resource: evidence/managed-signed-right-20261226/plans.json
    title: Distinct plans with resolved conditions
  - id: signed-right-verification
    resource: evidence/managed-signed-right-20261226/verify.py
    title: Offline checks
---

# Signed zero in right-side join predicates on managed Spanner and Spanner Omni

**Adding `+ 0.0` to one join operand, replacing equality with paired inequalities, or filtering `R` before a `LIMIT` returned the expected pairs in every accepted case.** An `IF` guard on the right column still returned unexpected pairs in 112 of 216 main cases.

On 2026-12-26 UTC, managed Spanner and both Spanner Omni builds (`2026.r6.3` and `2026.r5.2` on `linux/arm64`) agreed on the returned rows, rejections and sign-test inputs in all 2,896 cases. The [earlier study](managed-signed-join-20261225.md) also tested an anti-join `DELETE`. Here we ran only `SELECT`, with 1,296 main cases per side and 304 additional cases on the right.

## Which rewrites hold

The tables have only a primary key on `Id`. Columns `F` (`FLOAT64`) and `G` (`FLOAT32`) hold the same values. We checked both signs using reciprocals from base-table reads.

| Table | Id 1 | Id 2 | Id 3 | Id 4 | Id 5 |
| --- | --- | --- | --- | --- | --- |
| `L` | `+0.0` | `-0.0` | `2.0` | `-2.0` | `NULL` |
| `R`, first seed | `+0.0` | absent | `2.0` | absent | absent |
| `R`, second seed | `+0.0` | `-0.0` | `2.0` | absent | absent |

The baseline query tests the sign of `r.F`.

```sql
SELECT l.Id, r.Id FROM L l JOIN R r ON l.F = r.F WHERE IEEE_DIVIDE(1.0, r.F) < 0
```

[Equality matches the two zeros](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types#floating_point_semantics) while [`IEEE_DIVIDE`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/mathematical_functions#ieee_divide) distinguishes their signs. Applying the sign test to the named right column therefore selects no pairs on the first seed and `(1, 2)` and `(2, 2)` on the second. Pairs list `(l.Id, r.Id)`. We compared them with multiplicity, ignoring order.

The table covers the main series **with both signs in `R`**. Apply includes plain `APPLY_JOIN` and both `BATCH_MODE` settings. The left control tests the original column of `L` instead.

| Main-series form, right predicate, both signs in `R` | Default join | Forced apply join | Forced hash or merge join |
| --- | --- | --- | --- |
| `l.F = r.F` | Wrong at v1 to v9 | Wrong at v1 to v9 | Wrong at v1 to v9 |
| `l.F = r.F + 0.0` or `l.F + 0.0 = r.F` | Expected | Expected | Expected |
| `l.F >= r.F AND l.F <= r.F` | Expected | Expected | Expected |
| `(SELECT * FROM R WHERE sign test LIMIT 1000000)` | Expected | Expected, `BATCH_MODE=TRUE` rejected | Expected |
| `IF(r.Id > 0, sign test, FALSE)` | **Wrong at v1 to v4** | **Wrong at v1 to v4 and v6 to v9** | Expected |

Across both seeds and column widths, each right-side main form had 216 cases.

- Adding `+ 0.0` on either side or using paired inequalities gave 216 of 216 expected results per form. Adding `0.0` to `-0.0` yielded `+0.0` as `FLOAT64` even for `G`. Only the join expression changed. The sign predicate still tested the original column.
- Filtering before `LIMIT` gave 180 of 180 expected results among accepted cases. The other 36 rejected `BATCH_MODE=TRUE`.
- The `IF` guard returned unexpected pairs in 112 cases.

In the left-side control every rewrite including `IF` returned the expected rows. The original equality differed from expectation at v5 to v9 by default, at v5 under apply and at every version under hash or merge.

### Correct rows can hide a test on both columns

When `R` contained `+0.0` and `2.0`, **52 of 108** right-side baseline cases returned the expected empty set even though the plan tested both columns. The other 56 tested only `L` and returned an extra `(2, 1)`. Adding `-0.0` to `R` exposed the discrepancy in **all 108** cases on the second seed. Overall, 164 of 216 differed from the direct test on `R`.

| Baseline plan | Sign tested on | Returned IDs for right predicate, both signs in `R` |
| --- | --- | --- |
| Direct sign test on `R` (expected) | `R` | `(1, 2)`, `(2, 2)` |
| Default at v1 to v4, apply except at v5 | `L` only | `(2, 1)`, `(2, 2)` |
| Default at v5 to v9, apply at v5, hash, merge | `L` and `R` | `(2, 2)` |

For each of the 216 baseline pairs, changing only the sign predicate from the left column to the right changed the expected rows. The ordered plan nodes excluding execution statistics and the returned IDs stayed identical. When checking a similar query, include rows where only the unnamed side holds `-0.0`.

## Where the sign test runs relative to `LIMIT`

A subquery alone does not keep the sign test on `R`. The 304 additional cases used `r.F` at v4, v5, v6 and v9. Of the 160 statement-level controls, including the reversed order of inequalities, 140 matched the expected pairs. All 20 discrepancies were in the original equality. The remaining 144 cases varied the position of the filter and `LIMIT`, leaving the join method open or specifying it at `JOIN`.

| Subquery on `R` (48 conditions each) | Outer predicate | Cases matching expectation | Cases differing | Rejected |
| --- | --- | --- | --- | --- |
| `WHERE sign test LIMIT 1000000` | None | 40 | 0 | 8 |
| `WHERE sign test` | None | 28 | 20 | 0 |
| `LIMIT 1000000` | Sign test on `r.F` | 17 | 23 | 8 |

At v9 with a plain `APPLY_JOIN` hint and both signs in `R`, the three plans tested different columns.

| Form | Where the sign comes from | Returned pairs |
| --- | --- | --- |
| Filter before `LIMIT` | The residual condition below `Limit` tests `R.F` | `(1, 2)`, `(2, 2)` |
| Filter alone | The seek on `R` uses `$batched_F` from `L.F` | `(2, 1)`, `(2, 2)` |
| Filter after `LIMIT` | The scan of `L` tests `L.F` and a filter above `Limit` tests `R.F` | `(2, 2)` |

A condition attached to a scan of `R` can read a value from `L`. Follow the denominator of `IEEE_DIVIDE` through the batch variable to its defining column. The [resolved plan conditions](evidence/managed-signed-right-20261226/plans.json) include the original expression and its inputs.

Forcing `BATCH_MODE=TRUE` with a `LIMIT` on `R` returned `INVALID_ARGUMENT` in 52 cases per target (36 main and 16 additional). The message began `Hint batch_mode results in no plan.` With `LIMIT` on `L` the hint was accepted. A limit of 1,000,000 can discard matches on a larger input. These runs use it as a diagnostic control.

## Scan counts

In the main series at v9 with plain `APPLY_JOIN` and both signs in `R`, the original equality scanned six rows of `R`. Each right-side rewrite that returned the expected pairs scanned 15, counting repeated reads of the three rows. The two inequalities also left hash and merge joins without an equality key on the data columns. We did not compare latency.

## How the targets agree

| Series per target | Cases matching expectation | Cases differing | Rejected in both modes | Total |
| --- | ---: | ---: | ---: | ---: |
| Main | 2,176 | 380 | 36 | 2,592 |
| Additional | 225 | 63 | 16 | 304 |
| Total | 2,401 | 443 | 52 | 2,896 |

- **Results.** Each target returned the same ID pairs or the same error for each case. Evaluating the resolved plan conditions on the seeded pairs reproduced all 2,844 accepted results, including the 443 that differed from the direct sign test. The offline check treats Bloom filters as passing and evaluates the join condition separately.
- **Plans.** Ordered nodes after removing `executionStats` matched across targets and between `PLAN` and `PROFILE`. The scan counters in `PROFILE` also matched across targets. `PROFILE` reported the requested optimizer version for every accepted case. `PLAN` did not report an effective version.
- **Statistics.** We ran no `ANALYZE` and pinned no package. Both Omni builds reported empty package names throughout. On managed Spanner, 2,434 successful profiles had an empty name and 410 reported an automatic package, all after we added `-0.0` to `R`. Twelve distinct requests ran in both states with the same rows and static plan nodes. We did not isolate the effect of package selection.

These checks show which column each plan tests for the sign of zero. They do not identify an internal optimizer rule or show that the behavior is intended.

## Reproduction and limits

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-signed-right-20261226/verify.py
```

The verifier reconstructs the 2,896 cases from the producers and checks the [recorded outcomes](evidence/managed-signed-right-20261226/results.jsonl) and [fixture controls](evidence/managed-signed-right-20261226/capture.json) offline. No Spanner client is needed. The reducer groups targets only when the compared outcomes match. The archive retains the compact plans and the digests of the full static nodes. Recomputing those digests and the comparison across targets requires the original captures.

For an authorized live replay, copy [`managed.py`](evidence/managed-signed-right-20261226/managed.py), [`run.py`](evidence/managed-signed-right-20261226/run.py), [`extra.py`](evidence/managed-signed-right-20261226/extra.py) and the earlier [`signed.py`](evidence/managed-signed-join-20261225/signed.py) into one directory two levels below the repository root, such as `.tmp/right/`. `signed.py` finds its [pinned client](evidence/omni-boundary-controls-20261225/probe.py) relative to that location. `run.py` and `extra.py` start their own Omni server. `managed.py TOKEN OUT_DIR` reads the path of an empty, disposable GoogleSQL database from standard input. Use an existing empty output directory and an 8 to 16 character lowercase alphanumeric token matching the end of the database ID. The caller creates and drops the database. The client was `google-cloud-spanner 3.72.3` on Python 3.13.7. [`reduce.py`](evidence/managed-signed-right-20261226/reduce.py) wrote the archive from private captures.

- The managed run used one temporary database, which was dropped and confirmed absent with `NOT_FOUND`.
- Each case ran once in `PLAN` and once in `PROFILE`. There were 2,824 distinct combinations of seed, SQL text and requested optimizer version. All 72 repetitions agreed on rows or rejections.
- `FLOAT32` and `FLOAT64` produced the same returned rows and sign-test sources in the main series.
- The tables hold at most five rows and primary keys only. Secondary indexes, query parameters, composite join keys, outer and semi joins, and `DELETE` were not tested with the right predicate in this `SELECT`-only study.
- `+ 0.0` was tested only for equality on finite values and `NULL`.
- Further work is [parked under Q21](optimizer-open-questions.md#q21) until a real workload is affected or new evidence appears.
