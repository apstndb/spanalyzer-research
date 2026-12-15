---
type: Research Note
title: What does a public Spanner plan leave open?
description: Manual splits expose per-range sort work. Batched reads varied across statistics packages under identical plan nodes. Seventeen questions separate measured counters from implementation hypotheses.
tags: [spanner-omni, googlesql, query-plan, profile, statistics, splits]
status: draft
sources:
  - id: runs
    resource: evidence/optimizer-open-questions-20261215/runs.json
    title: Local images, effective statistics packages and plan fingerprints
  - id: sort
    resource: evidence/optimizer-open-questions-20261215/sort.csv
    title: Candidate counts and operator executions by split layout
  - id: join
    resource: evidence/optimizer-open-questions-20261215/join.csv
    title: Matched PLAN and PROFILE pairs by package and batch mode
  - id: growth
    resource: evidence/optimizer-open-questions-20261215/growth.csv
    title: Batch counts, means, standard deviations and histogram buckets
  - id: distributed
    resource: https://docs.cloud.google.com/spanner/docs/query-operators-distributed
    title: Distributed operators
  - id: unary
    resource: https://docs.cloud.google.com/spanner/docs/query-operators-unary
    title: Unary operators
  - id: stats
    resource: https://docs.cloud.google.com/spanner/docs/reference/rest/v1/ResultSetStats
    title: Query plan and execution statistics
---

# What does a public Spanner plan leave open?

For the latest questions and next tests, see [Open questions about Spanner query plans and execution](optimizer-open-questions.md). This note preserves the original experiments.

Two experiments on single-server Spanner Omni separate the work reported by an operator from the information visible in a `PLAN`. Splitting the input changed how many candidates the local sort emitted. A batched join scanned different row counts across statistics packages. Neither required a visible change in the plan for a fixed query.

We tested questions 1–7 and 17 on local GoogleSQL databases on 2026-12-15 JST. The [other questions](#other-open-questions) link to earlier investigations, including managed Spanner results. The new split and batch experiments have only run on Omni.

- [Local and global selection](#6-where-do-local-candidates-first-meet) and [batching under one plan](#7-how-can-an-unchanged-plan-accompany-different-scan-totals)
- [Parallelism, union and histogram counts](#4-5-and-17-which-observations-do-the-counters-summarize) and [seek boundaries](#seek-boundaries)
- [Reproduction steps](#how-to-repeat-the-checks)

## 6. Where do local candidates first meet?

The [sort description](https://docs.cloud.google.com/spanner/docs/query-operators-unary#sort) describes the work on each server. Even on one server, the ordinary `Local Sort Limit` behaved as if each occupied split had its own budget.

```text
C = LIMIT + OFFSET
local candidates = sum over splits of min(C, qualifying rows in that split)
```

The rule fit [5,076 earlier profiles](evidence/optimizer-open-questions-20261215/previous-sort.csv) with that operator. We tested it again on **675 full-sort profiles per build** on LTS and r6.1 by breaking individual rows out of the first group of equal keys. All matched. For `LIMIT 10 OFFSET 5`, two large ranges contributed 30 candidates. Seven additional singletons raised the total to 37 in nine local executions. A single top 15 over the whole server would have returned too few candidates.

The first **visible** combination depends on the plan. These [operator excerpts](evidence/optimizer-open-questions-20261215/sort-nodes.json) show LTS rows and executions in the nine-range layout. Read from bottom to top. Intermediate operators are omitted.

```text
ORDER BY V,Id                 default                merge disabled
                              rows / executions      rows / executions
Global Limit                    10 / 1                -
Global Sort Limit                -                    10 / 1
  Distributed Union             15 / 1                37 / 1
    Local Sort Limit            37 / 9                37 / 9
      Scan                  10,000 / 9            10,000 / 9
```

With ordered merging, `Distributed Union` has `preserve_subquery_order=true` and feeds a `Global Limit`. Disabling distributed merging lets `Global Sort Limit` select from all 37 candidates. The ordered path fits the [distributed merge description](https://docs.cloud.google.com/spanner/docs/query-operators-distributed#distributed-merge-union). The counters cannot locate the first physical merge or rule out earlier merging inside a server.

### What changes when the scan supplies the first sort key?

Ordering by `K,V,Id` produced `Global Minor Sort Limit`. In **45 of 675** profiles on each build, the local minor sort ran once fewer than the number of occupied ranges. The affected settings differed between builds. For each of these cases, the first number in `remote_server_calls` matched local executions and the second matched the occupied ranges. Counting every range as completed work would overstate demand.

Let each split offer at most `C` rows in local order. Count the offers through the last required `K` group, add one if a later candidate exists, and cap the result at all available offers. At `C = 15`, the two large splits each offer 15 rows. After five singleton cuts, all 20 rows in the first two groups are available, so the predicted demand stops growing at 21.

```text
Singleton cuts                      0   1   2   3   4   5   6   7
Full sort, local candidates         30  31  32  33  34  35  36  37
Minor sort, inferred demand         16  17  18  19  20  21  21  21
```

This model fit all five offsets using the accounting check below. The extra candidate is an inference from totals. The next test needs fixed split keys with known placement on one server and then several servers. Do local executions follow the occupied ranges after they move? Where can the engine stop a sorted stream early?

## 7. How can an unchanged PLAN accompany different scan totals?

On unchanged data, we created nine statistics packages and requested each by name in two opposite orders. For `@val=0` and literal `LIMIT 16`, all runs returned the same 16 rows in the same order. Within a version and batch mode, all nine packages produced identical public plan nodes.

| Optimizer | BATCH_MODE | Packages | SouthRows scanned | SouthMap scanned | Total scanned |
| --- | --- | ---: | ---: | ---: | ---: |
| v7 | TRUE | 9 | 13,600 | 17 | 13,617 |
| v8 and v9, each | TRUE | 5 | 726 | 17 | 743 |
| v8 and v9, each | TRUE | 4 | 13,600 | 17 | 13,617 |
| v7, v8 and v9, each | FALSE | 9 | 16 | 16 | 32 |

Both batched v9 groups reported **one** batch and emitted 19 rows from their batch scan. The child input accounted for the entire difference. Disabling batching changed the plan. See the [package groups](evidence/optimizer-open-questions-20261215/join.csv) and the [earlier two-package comparison](omni-optimizer-access-20261213.md).

### Force the join to exhaust the input

In another database we bound `@k=16` and used nine new packages at v9. With batching on, the [same PLAN](evidence/optimizer-open-questions-20261215/batch-plan.json) covered both values of `@val` below. These are [PROFILE excerpts](evidence/optimizer-open-questions-20261215/batch-profile.json) from the same two groups of packages.

| Packages | Child rows at 0 | Batches at 0 | Child rows at 25 | Batches at 25 |
| --- | ---: | ---: | ---: | ---: |
| 1–5 | 726 | 1 | 13,600 | 5 |
| 6–9 | 13,600 | 1 | 13,600 | 1 |

In this fixture no parent has `G=25`. Both groups read 13,600 rows from **each** table and returned no rows. Early satisfaction of the limit cannot explain this difference in batch counts.

A public plan can be a projection of a more detailed internal plan. An unreported initial batch size followed by adaptive growth would fit these observations. A package-specific result does not tell us whether execution looked up the statistics again. The [hash join controls](managed-hash-join-20261213.md) give another example of a hint changing work under identical normalized plans.

### Can the first read predict subsequent batches?

In a third r6.1 database, we paired 15 limits with seven packages. For each pair, let `b` be the rows read from `SouthRows` when `@val=0`. With `@val=25`, we compared two predictions for the rows emitted by the **batch scan**, either keeping the chunk size at `b` or starting at `b` and doubling each time, with the final chunk truncated at 13,600 rows.

For `b=726`, the doubling model predicts `726, 1452, 2904, 5808, 2710`, with a predicted mean of 2,720 and population standard deviation of 1,740.89. One observation falls in the 100–1,000 bucket and four fall in the 1,000–10,000 bucket, matching the reported values. Constant chunks would need 19 batches.

Across [105 paired conditions](evidence/optimizer-open-questions-20261215/growth.csv), **49 distinguished the models**, and all 49 favored doubling on batch count or available distribution statistics. Both models fit the other 56, including 52 where the first read already covered the entire input. Matching moments alone cannot recover batch order.

### Move the last required row across a predicted boundary

When `SouthMap.G=Id`, each value selects one parent with 17 consecutive children. For `@k <= 17`, the last required child is at one-based position `17 * @val + @k`. Using `b` measured at zero, the doubling model predicts the first cumulative boundary `b * (2^j - 1)` at or beyond that position, capped at 13,600. We tested the last parent at or before each boundary and the first after it and exhausted the input with a missing parent.

On LTS with `@k=1` and `b=2404`, changing the requested parent crossed two such boundaries. Each row below runs the same query with a different parameter.

| Parent | Last required position | Batches | SouthRows scanned |
| ---: | ---: | ---: | ---: |
| 141 | 2,398 | 1 | 2,404 |
| 142 | 2,415 | 2 | 7,212 |
| 424 | 7,209 | 2 | 7,212 |
| 425 | 7,226 | 3 | 13,600 |

Both the batch count and child reads matched the doubling prediction on all 124 LTS conditions beyond calibration. The constant model fit 92 of them.

On r6.1, we built the packages with `G=MOD(Id,25)`, then set `G=Id` on all parents without rebuilding statistics. The [initial reads at `@val=0`](evidence/optimizer-open-questions-20261215/calibration.csv) stayed identical in all 54 package/limit pairs. Two boundaries fell exactly on a required row.

| Limit | Initial read | Parent | Last required position | Batches | SouthRows scanned |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 16 | 726 | 298 | 5,082 | 3 | 5,082 |
| 16 | 726 | 299 | 5,099 | 4 | 10,890 |
| 1 | 100 | 747 | 12,700 | 7 | 12,700 |
| 1 | 100 | 748 | 12,717 | 8 | 13,600 |

In both exact matches, no extra batch was needed. Across both builds, the doubling model predicted both quantities in **636 of 636** [non-calibration cases](evidence/optimizer-open-questions-20261215/position.csv), including 512 on r6.1. The fixed-size model fit 168. The other 468 separated the two predictions. Several packages shared the same behavior, so the case counts do not measure statistical confidence.

**What remains open?** These observations constrain batch growth after the first read. They do not predict `b` from a PLAN or explain why it varies by package. Next tests should reuse the same statistics after a server restart, compare fresh sessions while varying only projected row width and the bound limit, and report the first read separately from later growth and any memory cap.

A [restart follow-up](optimizer-open-questions.md#q7) found different reads with a fixed package. The original comparison alone cannot separate package identity, creation order and server state.

## 4, 5 and 17. Which observations do the counters summarize?

**4. Does omitting the parallelism hint reproduce explicit FALSE?** The [statement hint reference](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/query-syntax#statement_hints) lists `FALSE` as the default for `USE_ADDITIONAL_PARALLELISM`. For a 32-range ordered top ten, the public PLAN was identical across all three settings. In `remote_server_calls=A/B`, the second number equaled the `Distributed Union` (DU) `remote_calls.total` in this test.

| Workload | Omitted | FALSE | TRUE |
| --- | ---: | ---: | ---: |
| Ordered top ten, B | 5 | 32 | 32 |
| First range only, B | 0 | 0 | 0 |
| Sum over all ranges, DU executions | 1 | 1 | 33 |

Each cell covers [120 profiles](evidence/optimizer-open-questions-20261215/parallel.csv). A and B differed in 310 of 360 unrestricted top-ten profiles. These counters cannot establish how many RPCs ran concurrently. Remaining work needs to vary the limit around a range boundary and observe in-flight work separately to test whether an explicit setting changes dispatch or how cancelled work is accounted.

**5. Does a DU combine statistics from multiple stages?** In the nine-range sort with distributed merge disabled, setting `USE_ADDITIONAL_PARALLELISM=TRUE` left the plan nodes unchanged, while DU reported ten executions and 74 rows. Subtracting 37 local candidates left 37. The same calculation gave 21 from 58 and 37 for the minor sort. We used DU output directly for one execution and subtracted local output for multiple executions. This is a consistency check on these shapes only. Can the service expose receiver-side input separately?

**17. What is a histogram observation?** For the full sum with explicit `TRUE`, both parts of `remote_server_calls` were 32. The [Scan operator on Singers](evidence/optimizer-open-questions-20261215/aggregate.json) reported the populations below. Both metrics totaled 65,536 rows.

| Run | Scan executions | Sum of counts for rows | Sum of counts for scanned_rows |
| --- | ---: | ---: | ---: |
| First LTS run, 30 repeats | 33 | 33 | 35 |
| Second LTS run and two r6.1 runs, 30 each | 32 | omitted | 33 |

In the first run, two `scanned_rows` observations fell in the 0–1 bucket. In the others, `rows` had a mean of 2,048 and zero standard deviation. Missing histograms must be kept distinct from zero. [ResultSetStats](https://docs.cloud.google.com/spanner/docs/reference/rest/v1/ResultSetStats) exposes a per-node structure without specifying how each metric samples work. Which events contribute zeros? Repeating with the same keys after restarts, including empty ranges, and comparing per-metric populations with execution counts would test this, while a stable list of names, units, and omission rules needs confirmation from the service.

The [Ranked fixture](evidence/optimizer-open-questions-20261215/samples.csv) gives counterexamples in both directions. A 10,000-row automatic scan reported one execution and two `scanned_rows` observations. A batched lookup of 81 existing keys in two ranges reported 81 Scan executions and three observations. Neither count can generally replace the other.

## Seek boundaries

**1. Does a missing key count at a boundary?** Eight requested positions returned eight rows, and adding two absent positions gave ten seeks before splitting. We then added boundaries in the gap and at either two absent or two present positions. [Each cell](evidence/optimizer-open-questions-20261215/boundaries.csv) covers 25 runs on an LTS base table and 25 on an r6.1 secondary index.

| Extra boundaries after 100 and 200 | Eight points | Add 35 and 295 | Add 36 and 296 |
| --- | ---: | ---: | ---: |
| 35 and 295, absent | 8 | 12 | 10 |
| 40 and 300, present | 10 | 12 | 12 |

The extra counts tracked the requested keys at boundaries, even when absent. This constrains [prefix-count explanations](seek-count-prefix-units-20261129.md) without identifying storage operations. Move a single boundary while holding the array fixed, then vary the leading prefix to test whether the extra count follows row position or prefix exhaustion.

**2. What does zero width exclude?** At width zero, a plan can still use a leading seek.

**3. Where does clipping occur?** With `SEEKABLE_KEY_SIZE` 0 or 1, the [Scan seek](evidence/optimizer-open-questions-20261215/predicates.json) for two disjoint ranges retained only `A=2`, while `Pos` appeared in the split range and residual. A single cut at 100 reduced reads from 230 to 8 for both `OR` and `IN UNNEST`, although the gap was never isolated between two cuts. An equivalent `IF` kept 230. None reported a Seek Count. At size 2, the [same eight results](evidence/optimizer-open-questions-20261215/seek.csv) needed two reported seeks for `OR` and eight for `IN UNNEST`.

These observations fit clipping each touched range separately before a residual sweep, leaving open which layer prepares the bounds. Compare [precomputed and correlated expressions](seek-boundary-controls-20261211.md) on the same partial key to test what changes the hint ceiling. Confirming whether a direct start key requires unreported physical positioning would also need storage-level instrumentation.

## Other open questions

These follow-ups extend the linked investigations. The observations retain their original runtime and date.

| Question | Evidence so far | What would distinguish explanations? |
| --- | --- | --- |
| 8. Why does requested v5 run as v4? | [22 of 60 API requests](omni-optimizer-controls-20261212.md) on each GoogleSQL engine used v4. An explicit v5 statement hint kept v5. [CTEs alone](omni-optimizer-access-20261213.md) do not explain all cases. | Match tree size across unused CTEs and UNION branches, vary one request layer at a time and check effective PROFILE versions. Can the service expose the fallback reason? |
| 9. Which unit can a Timestamp Condition skip? | [Zero matches](timestamp-condition-20261207.md) allowed 0 of 33,792 rows to be read. With 1,024 matches all rows were scanned. | Cluster or stripe the newer cohort across fixed splits. Test outside both timestamp extremes before and after updates, deletes and idle time. A maximum-only filter predicts asymmetry. |
| 10. Where is the hash memory budget enforced? | [Increasing LIMIT from 9,546 to 9,547](managed-hash-join-20261213.md) added a Probe pass at v9. | Vary key width, concurrent joins and placement independently. Compare extra build passes, Probe executions and missing versus zero disk counters. Can zero extra passes identify a strategy? |
| 11. Are plan variable names unique throughout a plan? | A [seek can reference an outer input](seek-boundary-controls-20261211.md). | Repeat an alias in sibling subqueries and a self-join. Trace typed input and map links before resolving a name. Which bindings survive a rewrite? |
| 12. What selects auto-parameterization? | [Prefix LIKE](seek-type-function-atlas-20261202.md) behaved differently under AUTO and ON. | Hold the SQL text fixed while switching statistics, then vary only the literal. Compare recorded query text with PLAN and PROFILE separately. |
| 13. What does index advice price in? | [A suggested stored column](query-advice-index-replacement-20261214.md) reduced reads but doubled mutations in one update. | Compare forcing, extending, adding and replacing the index. Measure backfill, coexistence and steady writes separately at known frequencies. Which costs enter the estimate? |
| 14. Which mutation rules are contractual? | A [stored value update](mutation-count-managed-20261110.md) cost five mutations whether changed or unchanged. Buffered and DML reversals differed. | Compare one transaction with two commits for the same changes. Cross scalar, key and stored columns with both APIs. Confirm which rules are guaranteed. |
| 15. Can tools depend on FK index identity? | [Constraint hints](fk-backing-index-resolution-20261118.md) can expose the physical target. | Drop and recreate shared constraints in reverse order. Compare catalog ownership and PLAN targets. Which names and aliases are supported? |
| 16. When can Omni predict managed work? | [54 of 60 initial scan totals](managed-optimizer-replay-20261213.md) matched at the same effective versions. | Align the seed, statistics build point and observed splits. Repeat across restarts and record placement where observable. Matching version labels cannot establish identical internals. |

## How to repeat the checks

[Run identities](evidence/optimizer-open-questions-20261215/runs.json) map `lts`, `r52` and `r61` to the linux/arm64 digests of Spanner Omni `2026.r4-lts.3`, `2026.r5.2` and `2026.r6.1` respectively. Use separate disposable single-server databases. The new probes used Go 1.26.12, the Spanner client v1.96.2 and spanemuboost v0.4.12. Use GoogleSQL, explicit `INT64` binds and the arrays described below. Consume the full ordered result. Check the effective version and package in PROFILE. For a fixed comparison, hash the `planNodes` array as compact JSON with sorted object keys and original array order, removing only each node's `executionStats` from PROFILE. The `nodes` identifiers are the first 12 hex digits of SHA-256. Comparisons use the complete hash.

For each named package, run `ANALYZE` after loading the data. Identify the new `analyze_*` entry in `INFORMATION_SCHEMA.SPANNER_STATISTICS`, set `allow_gc=false` for the test and pass its name as `optimizer_statistics_package`. A new run will produce different names and may produce different initial batch sizes. For manual splits use the database admin API's `AddSplitPoints`. Verify the keys in `SPANNER_SYS.USER_SPLIT_POINTS` and require two consecutive full-range checks with the expected Scan execution count before measurement.

<details>
<summary>Top-k selection and split placement</summary>

```sql
CREATE TABLE Ranked (K INT64 NOT NULL, Id INT64 NOT NULL, V INT64 NOT NULL) PRIMARY KEY(K, Id);
INSERT INTO Ranked (K,Id,V) SELECT MOD(i,1000),i,MOD(7*i,10000) FROM UNNEST(GENERATE_ARRAY(0,9999)) i;
SELECT SUM(Id) FROM Ranked WHERE K BETWEEN 0 AND 999;
SELECT Id FROM Ranked ORDER BY V,Id LIMIT 10 OFFSET 5;
SELECT Id FROM Ranked ORDER BY K,V,Id LIMIT 10 OFFSET 5;
```

[New cases](evidence/optimizer-open-questions-20261215/sort.csv) use LTS and r6.1 at v9 with one package per database. Start uncut (`single`), add `(500,500)` for `p0`, then add `(0,1000*j)` for `j=1..7`, one at a time. Physical rank starts at zero and equals `10*K + DIV(Id,1000)`. The sum check must return 49,995,000. For each order, use offsets 0, 5, 7, 11 and 18, taking PLAN once and PROFILE three times with the middle order reversed. Each query returned the expected ten IDs. The CSV groups equal observations and records the repeat counts in `lts` and `r61`. In the earlier fixture, `n` counts profiles across the listed settings.

Use no prefix for `default`, `@{USE_ADDITIONAL_PARALLELISM=FALSE}` for `less`, `TRUE` for `more`, `@{ALLOW_DISTRIBUTED_MERGE=FALSE}` for `off`, and `@{ALLOW_DISTRIBUTED_MERGE=FALSE,USE_ADDITIONAL_PARALLELISM=TRUE}` for `offMore`. The [earlier fixture](evidence/optimizer-open-questions-20261215/previous-fixture.json) also uses `on` for explicit merge and `offLess` for both hints set to false. Its groups record repeats per version and hint. A null package means no explicit pin.

For the histogram controls, use fresh copies of the same seed at v9 without a named package. Run the sum twice on an uncut table on LTS and r6.1, first as written and then with `@{SCAN_METHOD=ROW}` and `@{SCAN_METHOD=BATCH}` after the table name. For the second query add only the cut `(37,37)`. Repeat 12 times per batch mode on all three builds. The 81 keys split into groups of 27 and 54.

```sql
SELECT SUM(Id) FROM Ranked;
SELECT r.Id FROM UNNEST(GENERATE_ARRAY(10,90)) AS k0
JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=TRUE} Ranked AS r
ON r.K=k0 AND r.Id=k0+7000 ORDER BY r.K,r.Id;
```

</details>

<details>
<summary>Ordered apply join and batch boundaries</summary>

```sql
CREATE TABLE SouthMap (Id INT64 NOT NULL,G INT64 NOT NULL) PRIMARY KEY(Id);
CREATE TABLE SouthRows (Pid INT64 NOT NULL,N INT64 NOT NULL,Cost INT64 NOT NULL) PRIMARY KEY(Pid,N);
INSERT INTO SouthMap (Id,G) SELECT i,MOD(i,25) FROM UNNEST(GENERATE_ARRAY(0,799)) i;
INSERT INTO SouthRows (Pid,N,Cost) SELECT DIV(i,17),MOD(i,17),i*7 FROM UNNEST(GENERATE_ARRAY(0,13599)) i;

@{AUTO_PARAMETER='OFF',FORCE_JOIN_ORDER=TRUE}
SELECT c.Pid,c.N FROM SouthRows c
JOIN@{JOIN_METHOD=APPLY_JOIN,BATCH_MODE=TRUE} SouthMap p ON c.Pid=p.Id
WHERE p.G=@val ORDER BY c.Pid,c.N LIMIT @k;
```

Run both inserts as separate commits. Build packages on unchanged data. For each distinct set of packages, alternate oldest and newest toward the middle (1, 9, 2, 8, 3, 7, 4, 6, 5 for nine), then reverse the package and case orders. Run PLAN then PROFILE for each case in both rounds. Check row order as well as count. Each digit in `packages` is a one-based ordinal **within that fixture**. Identical ordinals in separate databases have no special relationship.

- `join` uses nine packages on r6.1, v7–v9 and both batch modes. Replace `@k` with the literal 1, 16, 17 or 18 at `@val=0`. Also use 16 at `@val=24`. This gives 540 profiles.
- `bound` uses another nine on r6.1, v9 and both modes. Bind 1, 16, 17, 18, 34 or 66 at 0 and 16 at 24 and 25. This gives 288 profiles.
- `growth` uses seven on r6.1, v9, batching on and both 0 and 25 at each of 1, 2, 3, 4, 8, 10, 15, 16, 17, 18, 24, 28, 34, 50 and 66. This gives 420 profiles. Read `Number of Batches` on Distributed Cross Apply and the `rows` statistics on the Scan of its batch variable.
- For the [position cases](evidence/optimizer-open-questions-20261215/position.csv), use v9 with batching on, and limits 1, 2, 3, 4, 8 and 16. With LTS, load `G=Id` from the start and make seven packages. For each package and limit, calibrate at zero. For every predicted cumulative boundary `e < 13600` test `DIV(e-@k,17)` and the following parent. Also request 799 and 800. For r6.1, build nine packages on the original seed, measure all 54 calibrations, commit `UPDATE SouthMap SET G=Id WHERE TRUE`, then repeat the position protocol with those packages, including recalibration. Both builds returned exactly the expected ordered pairs. Together, the two position rounds had 332 LTS and 1,132 r6.1 profiles in total, excluding the 54 pre-update controls.

</details>

<details>
<summary>Range routing, missing keys and parallelism</summary>

```sql
CREATE TABLE Steps (A INT64 NOT NULL, Pos INT64 NOT NULL, Marker INT64 NOT NULL)
  PRIMARY KEY (A, Pos, Marker);
@{OPTIMIZER_VERSION=9,AUTO_PARAMETER='OFF'}
SELECT Pos FROM Steps@{FORCE_INDEX=_BASE_TABLE,SEEKABLE_KEY_SIZE=0}
WHERE A=2 AND ((Pos BETWEEN 20 AND 50) OR (Pos BETWEEN 280 AND 310)) ORDER BY Pos;
```

Use `A=1..3`, `Pos=10*i` for `i=1..33` and `Marker=9`. For `A=2`, use marker 0 except at i of 1, 17 and 33 (markers 1, 2 and 3 respectively) and 7, 12 and 28 (marker 4). In a second commit add 200 rows at `(2,150)` with markers 1000 through 1199. For the alternate schema use `Mirror` with the same columns, `PRIMARY KEY (Marker,A,Pos)`, and `CREATE INDEX ByAP ON Mirror(A,Pos)`. Force `ByAP` on that table.

Use [all three predicates](evidence/optimizer-open-questions-20261215/predicates.json), sizes 0, 1 and 2, versions 6 and 9, both schemas, three images and two runs per combination. Leave the statistics package unset. Compare the uncut layout with a cut at `(2,100,0)` or index key `(2,100)`. For `IN UNNEST`, bind `ARRAY<INT64>[20,30,40,50,280,290,300,310]`. The separate v9 size-2 boundary experiment adds cuts at 100, 200 and either 35 and 295 or 40 and 300. Insert the two extra values in ascending order for the longer arrays. `hit` and `miss` refer to cuts on present and absent keys respectively.

```sql
CREATE TABLE Singers (SingerId INT64 NOT NULL, SingerInfo BYTES(256) NOT NULL)
  PRIMARY KEY (SingerId);
SELECT SingerId FROM Singers ORDER BY SingerId LIMIT 10;
SELECT SingerId FROM Singers WHERE SingerId BETWEEN 1 AND 1024 ORDER BY SingerId LIMIT 10;
SELECT SUM(SingerId) FROM Singers WHERE SingerId BETWEEN 1 AND 65536;
```

For `SingerId=i` from 1 through 65,536, concatenate four SHA-256 digests of big-endian unsigned 64-bit integers `4*i+j` for `j=0..3`. Commit in groups of 4,096. Pin one package and v9 in each of two LTS and two r6.1 runs. Double the range count from one to 32 using equal cuts at `1+j*65536/range_count` for interior boundaries. At 32 ranges rotate all six permutations of the three hint settings for six warmups and 30 measured rounds. The CSV names the queries `limit`, `one` and `range` in the order above. A blank population means the histogram was absent.

</details>

[Recalculate the comparisons offline](evidence/optimizer-open-questions-20261215/verify.py) with `python3 -B knowledge/research/runtime-verification/evidence/optimizer-open-questions-20261215/verify.py` from the repository root. The check uses retained measurements and does not contact either service.
