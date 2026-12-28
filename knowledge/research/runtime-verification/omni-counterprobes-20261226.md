---
type: Research Note
title: Local sort output, index advice and NaN bounds on Spanner Omni
description: Paired controls separate a change in returned rows from variation in local sort work and an unchanged recommendation during short write histories.
tags: [spanner-omni, googlesql, optimizer, profile, query-advice, null-semantics]
status: draft
sources:
  - id: inputs
    resource: evidence/omni-counterprobes-20261226/fixtures.json
    title: Image digests, seeds, splits, SQL templates, statistics packages and original file digests
  - id: profiles
    resource: evidence/omni-counterprobes-20261226/profiles.jsonl
    title: Selected counters, scalar descriptions and query advice from PROFILE
  - id: replay
    resource: evidence/omni-counterprobes-20261226/verify.py
    title: Offline checks for all three experiments
  - id: evaluator
    resource: evidence/omni-counterprobes-20261226/reference.json
    title: Local GoogleSQL reference evaluator controls with temporary tables
  - id: prior
    resource: sql-docs-controls-20261226.md
    title: Earlier managed Spanner and Omni controls for NaN upper bounds
---

# Local sort output, index advice and NaN bounds on Spanner Omni

**A stored `NULL` survived `NOT` in 16 of 144 projection and filter pairs.** The outcome depended on how the query supplied a NaN bound. In the other two experiments the local sort emitted different numbers of candidates for the same answer, and index advice stayed unchanged for each probe within a database as writes accumulated.

These are **December 26, 2026 UTC** observations on single-server Spanner Omni, GoogleSQL, Linux amd64, Python `google-cloud-spanner` 3.72.3. The [fixtures](evidence/omni-counterprobes-20261226/fixtures.json) give image digests, SQL, bind templates and the `analyze_*` packages reported by PROFILE. Generate a fresh package with `ANALYZE` for each new fixture and select it explicitly in query options. The recorded names identify the original runs.

| Question | Image | Effective optimizer version | Main cases | Separate controls |
| --- | --- | --- | ---: | --- |
| [Q6](optimizer-open-questions.md#q6) | 2026.r4-lts.3 | 9 | 198 | 12 intermediate widths, 72 matched observations |
| [Q13](optimizer-open-questions.md#q13) | 2026.r4-lts.3 | 5 | 72 | 4 covering-index probes |
| [Q22](optimizer-open-questions.md#q22) | 2026.r6.3 | 1, 5, 8, 9 | 144 pairs | 32 NORMAL pairs |

The total is **414 main cases**. Each Q22 case contains two statements. Calibration scans, history writes and superseded reports are outside that count. This batch did not run on managed Spanner.

## Q22

Create `A` with `CREATE TABLE A (Id INT64 NOT NULL, F FLOAT64) PRIMARY KEY (Id)` and insert `(1,NULL), (2,1.5), (3,-2.5)`. Check both the projected Boolean and the primary keys returned by a negated filter. A plain `WHERE` discards both `FALSE` and `NULL`.

```sql
SELECT Id, (F BETWEEN 0.0 AND CAST('nan' AS FLOAT64)) AS b
FROM A ORDER BY Id;

SELECT Id FROM A
WHERE NOT (F BETWEEN 0.0 AND CAST('nan' AS FLOAT64))
ORDER BY Id;
```

Move NaN to the lower bound and `0.0` to the upper bound. For both orientations compare `F BETWEEN L AND H` with `F >= L AND F <= H`. Supply NaN as the literal cast above, a typed `FLOAT64` parameter `@n` with wire value `NaN`, or `IEEE_DIVIDE(0.0,0.0)`. Omit the statement hint or prefix both queries with `@{AUTO_PARAMETER='ON'}` or `@{AUTO_PARAMETER='OFF'}`. Omission is a separate test from an explicit setting.

| Predicate and input | Pairs | Projected values in ID order | IDs kept by `NOT` |
| --- | ---: | --- | --- |
| `BETWEEN`, literal, omitted or OFF | 16 | FALSE, FALSE, FALSE | 1, 2, 3 |
| `BETWEEN`, literal, ON | 8 | NULL, FALSE, FALSE | 2, 3 |
| `BETWEEN`, bound or computed NaN | 48 | NULL, FALSE, FALSE | 2, 3 |
| Two comparisons, any input | 72 | NULL, FALSE, FALSE | 2, 3 |

[Both PROFILE statements](evidence/omni-counterprobes-20261226/nan.csv) scanned three rows in every pair. Requested and reported optimizer versions matched. In the 16 exceptions the projection's scalar descriptions contained `false` and neither statement retained a `$F` reference. Both retained `$F` in the other 128 pairs. This is consistent with expression simplification. The plan does not identify the optimizer pass.

The [GoogleSQL comparison rules](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/operators#comparison_operators) describe equivalent results for `BETWEEN` and the two comparisons when the input is a stored column. The ID difference matters even if a consumer never displays nullable Booleans. All 32 NORMAL controls matched the corresponding PROFILE values and IDs. These used omitted hints, literal or bound NaN, both bounds and both predicates across the four requested versions. NORMAL gave no effective version to compare.

[Earlier managed controls](sql-docs-controls-20261226.md#literal-nan-bounds-on-managed-spanner) returned `NULL` for the literal upper-bound example. The [December 27 managed replay](managed-nan-bounds-20261227.md) covered both bounds, all three PROFILE hint settings and both outputs. Keep this question separate from [signed zero](optimizer-open-questions.md#q21).

### Local reference control

On December 27, 2026 UTC we ran [GoogleSQL `execute_query`](evidence/omni-counterprobes-20261226/reference.json) 2026.12.1 and 2026.12.3 on macOS arm64. Each build ran the 12 unhinted pairs in a fresh temporary table per pair. Both projected `NULL, FALSE, FALSE` and retained only IDs 2 and 3 in every pair. Compared with unhinted Omni v9, only the two literal `BETWEEN` pairs differed. This control uses the reference evaluator without a Spanner optimizer version or statistics package. It adds no cases to the Omni totals.

Prepend the recorded `CREATE TEMP TABLE` statement to the two queries above. Use `--product_mode=external --mode=execute --sql_mode=query --output_mode=box` and add `--parameters="n=CAST('nan' AS FLOAT64)"` for the bound input. The reference fixture stores the printed cells once because every recorded pair on both builds had identical output.

## Q6

Use `Ranked(K, Id, V)` with primary key `(K, Id)`. For `i` from 0 through 9,999 insert `(MOD(i,1000), i, MOD(7*i,10000))`. Add split points at `(0,1000)` through `(0,7000)` in steps of 1,000 and at `(500,500)`. Before and after each experiment require two consecutive `SELECT COUNT(*) FROM Ranked` profiles with 10,000 scanned rows and nine Scan executions.

```sql
@{USE_ADDITIONAL_PARALLELISM=TRUE}
SELECT Id, REPEAT(CAST(MOD(Id,10) AS STRING), @size) AS Payload
FROM Ranked ORDER BY V, Id LIMIT 1 OFFSET 68;
```

A local candidate is a row emitted by the `Sort Limit` node executing nine times, counted by `executionStats.rows.total`. Seven ranges contain one row each. The other two have at least 69 rows each. Taking up to `1 + 68` per range gives **145** candidates. All 282 [measurements](evidence/omni-counterprobes-20261226/sort.csv) scanned 10,000 rows with nine Scan and nine local sort executions, one client frame and one result, ID 5724.

Set `@size` to each of the 11 `INT64` widths in the fixture. Compare the digit expression with a leading digit followed by `SUBSTR(@pad,1,@size-1)`. The `STRING` pad contains 32,768 copies of `x` or the joined output of Python `random.Random(2606).choices(string.ascii_letters + string.digits, k=32768)`. Run three passes, reversing the order in the second. Both settings request additional parallelism. The second adds `ALLOW_DISTRIBUTED_MERGE=FALSE`. In the CSV, `more` and `offMore` denote these two settings.

| Payload | Below 145, merge unspecified | Below 145, merge disabled |
| --- | ---: | ---: |
| Repeated digit | 15/33 | 0/33 |
| Digit and constant padding | 4/33 | 0/33 |
| Digit and pseudorandom padding | 4/33 | 0/33 |

For repeated digits the first tested width below 145 was 8,192 bytes on every pass. At 32,768 bytes the three counts were 97, 93 and 99. The other patterns varied between passes. Only two of the 12 extra width probes fell below 145. The client-side `zlib` lengths cannot establish the internal exchange size.

On a fresh instance, compare `digit` with `digitConcat` and `repeat` with `repeatConcat` at 4,096, 8,192 and 32,768 bytes. The 36 pairs returned identical payloads within each pair. With merge unspecified, local output differed in **7/18** pairs. Repeating identical SQL with the same binds also gave different totals in **16/36** pairwise comparisons across passes. With merge disabled those counts were 0/18 and 0/36. The comparisons reuse observations. Randomize the order and repeat independently before attributing a change to the expression. Neither the counts nor the plan establish where ranges merge.

## Q13

Seed three databases with `BigT(Id, K, V)` and `BigByK(K)`. For `i` from 1 through 12,000 insert `(i, 1 + MOD(i-1,1000), 0)`. Pin one package in each database. Leave one database idle between probes. In each of the others, change and restore the same 12 rows with initial `K=1` in separate committed transactions. Change only `K` to 2001 or only `V` to 1. Address rows by `Id` on both writes. After 0, 4, 32 and 128 cumulative pairs per active database compare the ordered full-table digest with the seed, then run each probe twice. The DML probe consumes its result and rolls back.

```sql
SELECT Id,V FROM BigT WHERE K=1 ORDER BY Id;
SELECT Id,V FROM BigT@{FORCE_INDEX=BigByK} WHERE K=1 ORDER BY Id;
@{OPTIMIZER_VERSION=5} UPDATE BigT SET V=V+1 WHERE K=1 THEN RETURN Id;
```

| Probe | Rows scanned | Advice to store V |
| --- | --- | ---: |
| Unforced SELECT | 12,000 in BigT | 24/24 |
| Forced SELECT | 12 in BigByK and 12 in BigT | 0/24 |
| Rolled-back UPDATE | 12,000 in BigT | 24/24 |
| Additional SELECT and UPDATE after adding BigByKV | 12 in BigByKV | 0/4 |

All 48 suggestions contained `ALTER INDEX BigByK ADD STORED COLUMN V;`. The layout control instead added `BigByKV(K) STORING (V)` alongside `BigByK` in the idle database and refreshed statistics. The [advice capture](evidence/omni-counterprobes-20261226/advice.csv) preserves the raw subtree and extracted DDL. A missing scan counter for the intermediate `$v2` stays unset.

The first and last history checkpoints were about 29 seconds apart. The [512 committed updates](evidence/omni-counterprobes-20261226/commits.csv) each affected 12 rows. Each of 256 updates to K cost 48 mutations. Each of 256 updates to V cost 24. The full seed digest matched at every checkpoint.

The [estimated latency improvement factor](https://docs.cloud.google.com/spanner/docs/reference/rest/v1/ResultSetStats) stayed constant **within each database and probe type**. Before any history writes, K already differed from idle and V. For SELECT the factors were 1.516110 versus 1.516170, and for UPDATE 1.516073 versus 1.516161, rounded to six decimals. Separate packages and databases confound comparisons across histories. This short experiment cannot establish that the advisor ignores writes. Try longer histories with independent replicas near a recommendation threshold.

## Evidence checks

On December 27, 2026 UTC, five saved output files matched their original SHA-256 digests and byte counts. [Source digests](evidence/omni-counterprobes-20261226/fixtures.json) identify those private originals. All checks in this section ran offline against the saved observations with no fresh engine run.

- The original Q6 report encoded IDs as decimal strings. Only the ID representation changed in the 210 copied observations. The additional 72 measurements use a different package. Their returned payloads were compared byte for byte before retaining their digests.
- The initial Q13 extractor looked for `queryAdvice` at the root of `ResultSetStats`. It missed the recommendations in all three saved main probes despite passing a case-count check. The repeat read `queryPlan.queryAdvice.indexAdvice[*].ddl` and retained all 76 advice records, including absence. Only the repeat counts toward the results. An offline round trip through Python `ResultSetStats` preserved the recommendations in three sampled main probes and the absence of advice in four layout controls in each run, including the DDL and factors for every recommendation.
- The [28 PROFILE excerpts](evidence/omni-counterprobes-20261226/profiles.jsonl) retain selected fields in node order. They include three rejected Q13 examples, three corrected samples, four layout controls, eight Q6 profiles and five projection/filter pairs. They are samples of the runs. The CSV files cover all reported cases.

Run the [offline checks](evidence/omni-counterprobes-20261226/verify.py) from the repository root.

```sh
python3 -B knowledge/research/runtime-verification/evidence/omni-counterprobes-20261226/verify.py
```
