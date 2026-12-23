---
type: Research Note
title: When the same keys, rows or plan hide different outcomes on Omni
description: Compare foreign key validation, signed-zero filters, statistics package timing and repeated struct field names on Spanner Omni.
tags: [spanner-omni, googlesql, query-plan, profile, optimizer, foreign-keys, secondary-indexes]
status: draft
sources:
  - id: q20
    resource: evidence/omni-plan-questions-20261222/q20.json
    title: Foreign key declarations, catalog keys, write outcomes and readback
  - id: q20-permutations
    resource: evidence/omni-plan-questions-20261222/q20-permutations.json
    title: All six child rows under both list orders and parent layouts
  - id: q20-joins
    resource: evidence/omni-plan-questions-20261222/q20-joins.json
    title: Join counts, projected IDs, cast controls and parent scans across schema changes
  - id: q21
    resource: evidence/omni-plan-questions-20261222/q21.json
    title: Three snapshots per update through the table and both index paths
  - id: q21-plans
    resource: evidence/omni-plan-questions-20261222/q21-plans.json
    title: Filter placement on six access paths
  - id: q7
    resource: evidence/omni-plan-questions-20261222/q7.json
    title: Statistics package timing, SQL, profiles and child scan counts
  - id: q7-plans
    resource: evidence/omni-plan-questions-20261222/q7-plans.json
    title: Six visible plans without execution statistics
  - id: q11
    resource: evidence/omni-plan-questions-20261222/q11.json
    title: Twelve queries with plan digests and results
  - id: q11-plans
    resource: evidence/omni-plan-questions-20261222/q11-plans.json
    title: Public plan nodes for the field and array comparisons
  - id: q11-origins
    resource: evidence/omni-plan-questions-20261222/q11-origins.json
    title: Selected local resolver diagnostics and source file hashes
  - id: verify
    resource: evidence/omni-plan-questions-20261222/verify.py
    title: Offline checks of the observations and plan relationships
---

# When the same keys, rows or plan hide different outcomes on Omni

These [open questions](optimizer-open-questions.md) examine data correctness (Q20 and Q21), runtime state (Q7), and the limits of plan analysis (Q11). The central finding is that checking a newly added foreign key with a join count can mask the exact mismatch under test.

The GoogleSQL runs used separate Spanner Omni `2026.r4-lts.3` containers on `linux/amd64` (image digest `sha256:d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab`) on 2026-12-21 UTC (December 22 JST). The [later managed comparison](managed-integrity-20261222.md) covers Q20 and Q21. The linked documentation, GoogleSQL frontend, and Emulator sources describe separate surfaces, and none discloses the Omni implementation.

Run `python3 -B verify.py` with Python 3.10 or later in the [evidence directory](evidence/omni-plan-questions-20261222/verify.py). This check reads only local files. The tests below used fresh synthetic schemas, so keep live writes and schema changes inside a disposable database.

## Q20

[Foreign key lists pair by position](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/reference/standard-sql/data-definition-language.md#L940-L958). Both declarations below require `CA=B`, `CB=C`, and `CC=A`. For parent `(A,B,C)=(1,2,3)`, only child `(CA,CB,CC)=(2,3,1)` matches logically. The physical child key is `(CB,CC,CA)` throughout. Submit each schema change separately, wait for completion and commit the inserts before the first read.

```sql
CREATE TABLE P (A INT64 NOT NULL, B INT64 NOT NULL, C INT64 NOT NULL, Id INT64 NOT NULL)
  PRIMARY KEY (A, B, C);
CREATE TABLE C (CA INT64 NOT NULL, CB INT64 NOT NULL, CC INT64 NOT NULL, Id INT64 NOT NULL)
  PRIMARY KEY (CB, CC, CA);
INSERT INTO P (A, B, C, Id) VALUES (1, 2, 3, 100);
INSERT INTO C (CA, CB, CC, Id) VALUES (3, 1, 2, 101);
-- Check the SELECT before ADD, after ADD and after DROP.
SELECT COUNT(*) FROM C t JOIN P p ON t.CA=p.B AND t.CB=p.C AND t.CC=p.A;
ALTER TABLE C ADD CONSTRAINT F FOREIGN KEY (CA, CB, CC) REFERENCES P (B, C, A);
-- Continue only after a successful ADD.
SELECT COUNT(*) FROM C t JOIN P p ON t.CA=p.B AND t.CB=p.C AND t.CC=p.A;
ALTER TABLE C DROP CONSTRAINT F;
SELECT COUNT(*) FROM C t JOIN P p ON t.CA=p.B AND t.CB=p.C AND t.CC=p.A;
-- On a new copy, replace the ADD above with the paired order.
-- ALTER TABLE C ADD CONSTRAINT F FOREIGN KEY (CC, CA, CB) REFERENCES P (A, B, C);
```

The [22 DDL and DML controls](evidence/omni-plan-questions-20261222/q20.json) tested each declaration on fresh table pairs with parent primary key `(A,B,C)` or `(Id)`. Using `(Id)` permitted updating `B` and required a managed parent index on `(A,B,C)`. We waited for each schema operation to finish and read both base tables directly. The table separates validation at `ADD`, independent insert attempts, and skipped write tests.

| Test | Original order | Paired order |
| --- | --- | --- |
| Add to an empty child table | Succeeded, no child index | Succeeded, child index on `(CC,CA,CB)` |
| Then insert matching child `(2,3,1)` | `INTERNAL` | Committed with 5 mutations |
| Insert missing child `(8,9,7)` into empty table | `INTERNAL` | `FAILED_PRECONDITION` |
| Add over existing `(2,3,1)` | `FAILED_PRECONDITION` | Succeeded |
| Add over existing `(8,9,7)` | `FAILED_PRECONDITION` | `FAILED_PRECONDITION` |
| Delete the referenced parent, or change B with `Id` as primary key | Skipped because `ADD` failed on the matching child | All three DML attempts failed with `FAILED_PRECONDITION` |

In [24 validation cases](evidence/omni-plan-questions-20261222/q20-permutations.json), we loaded one child row per table pair before `ADD` and compared the saved base rows independently. Across all six permutations for each parent key, the original order admitted only `(3,1,2)` (whose physical key is `(1,2,3)`), and the paired order admitted only the logical match `(2,3,1)`. Reordering both lists changed which existing row passed `ADD` validation.

### Why a join count can miss the violation

We recorded [60 v9 profiles](evidence/omni-plan-questions-20261222/q20-joins.json) on eight more copies covering the two child values, two parent keys, and two orders. Three queries ran before and after each `ADD` attempt and after dropping each successful constraint. Both base rows stayed unchanged. The table summarizes the `JOIN` results for unmatched `(3,1,2)` under the original order with either parent key.

| Query or counter | Before ADD | After ADD | After DROP |
| --- | --- | --- | --- |
| Direct `COUNT(*)` join | 0 | 1 | 0 |
| Direct count's `rows_scanned` | 1 | 1 | 1 |
| Parent Scan in the count plan | Present | Absent | Present |
| `SELECT t.Id, p.Id` with the same join | Empty | Empty | Empty |
| Count with both sides of each equality cast to `STRING` | 0 | 0 | 0 |

The direct count dropped its join and parent Scan. For the primary-key parent, the plan changed from a distributed apply with both table scans to a single child scan under aggregates. The payload and cast probes kept parent access. In the original count plan, the parent scan read zero matching rows, showing that unchanged scan totals can still hide a changed result.

[Spanner can optimize using enforced foreign keys](https://docs.cloud.google.com/spanner/docs/foreign-keys/overview#use-informational-foreign-keys-for-query-optimization). In these runs, the `ADD` validation check itself admitted the unmatched child. To test integrity, compare both base inputs independently and verify whether the plan still reads the parent. Treat the paired order as a control for these cases, and validate any generalization separately.

### Related implementations

The [GoogleSQL frontend](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/googlesql/analyzer/resolver_stmt.cc#L2673-L2751) resolves the two lists position by position. In the Emulator's [schema updater](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/blob/9996bf88d6988b740d6f68af2ba5173c6981d0ef/backend/schema/updater/schema_updater.cc#L3207-L3344), referenced order `B,C,A` produces vector `[2,0,1]`, and assigning those positions to `CA,CB,CC` lets `CB,CC,CA` pass the child prefix check. Its [validator for existing rows](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/blob/9996bf88d6988b740d6f68af2ba5173c6981d0ef/backend/schema/verifiers/foreign_key_verifiers.cc#L50-L80) uses that prefix for a point lookup, which predicts the observed reversal. [Emulator issue 426](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/issues/426) and the [retained Emulator checks](engine-controls-20261221.md#rechecking-the-saved-emulator-results) concern inserts. In these Omni tests, independent inserts under the original declaration failed with `INTERNAL`, and the reversal appeared during `ADD` validation over existing rows.

## Q21

The [48 write sequences](evidence/omni-plan-questions-20261222/q21.json) used a plain or unique index on `(K,J) STORING (V,W,X)`. For each fresh `Id`, we set `K=1000+Id`, `J=5`, `W=X=0`, and `Payload='abc'`, binding `V` as positive or negative `FLOAT64` zero. A second commit applied one of three updates below, changing the sign of `V`, leaving `K` unchanged when supplied, and changing `W` only in the third variant. A final commit set `J` to `6`. We repeated the sequences through DML and the Mutation API, reversing query order on the second pass.

At each stage, one read-only transaction executed five reads. The [plans](evidence/omni-plan-questions-20261222/q21-plans.json) covered the forced table, covering index, and back join with `WHERE Id=@id AND IEEE_DIVIDE(1.0,V)<0`. The two projections compared `V` and its reciprocal from the table and index. Table entries report ID-membership differences and the mutation count for the sign-change commit.

| Columns supplied | Plain index | Unique index |
| --- | --- | --- |
| V | 0/8, 4 mutations | 0/8, 4 mutations |
| V, with the same K supplied | 8/8, 3 mutations | 8/8, 3 mutations |
| V, with K unchanged and W changed to 1 | 0/8, 9 mutations | 8/8, 6 mutations |

Across 144 snapshots, all paths agreed after seeding and after moving `J` to `6`. At the intermediate step, the index kept the old sign in 24 cases, missing twelve IDs after a change to negative zero and returning twelve extra IDs after a change to positive zero. Projecting unstored `Payload` did not restore agreement. The residual filter ran on the index side of the back join, returning the covering index's IDs in every snapshot.

[Ordering treats the zeros alike](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types.md#L57-L89), and [IEEE_DIVIDE](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/reference/standard-sql/mathematical_functions.md#L954-L976) distinguishes their signs. The GoogleSQL frontend's [equality comparison](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/googlesql/public/value.cc#L1243-L1248) and [IEEE division](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/googlesql/public/functions/math.h#L281-L287) reflect both behaviors. The Emulator's [index update](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/blob/9996bf88d6988b740d6f68af2ba5173c6981d0ef/backend/actions/index.cc#L87-L133) builds a new entry from the patched row. These sources leave Omni's maintenance decision open. Compare the [earlier mutation totals](omni-operator-controls-20261221.md#q14) separately from membership.

## Q7

We first ran [two 24-profile sweeps](evidence/omni-plan-questions-20261222/q7.json) on separate databases. `SouthMap` held 800 keys with six identical columns `G` through `L` set to `MOD(Id,25)`, and `SouthRows` held 17 rows per key. After two `ANALYZE` operations, packages `A` and `B` became visible about 40 seconds apart. We disabled garbage collection for both and selected each package explicitly. Every profile reported the requested package name and optimizer v9.

For the first direct filter on a column, we sent a `PLAN` request for a filtered count with `AUTO_PARAMETER='OFF'` and a zero bind, timed from the first catalog observation of each package. At one wall-clock point, the same column received its first filter under `A` at about 70 seconds and under `B` at about 30 seconds. In the second database, we reversed declaration order, the first `G` and `H` filters, and paired request order. Column `L` received no prior filter in either database.

After `B` had been visible for about 120 seconds, we profiled the ordered batched join twice in opposite orders with `LIMIT 16` bound through a parameter. Each query returned the same 16 rows, scanned 17 parent rows, and reported one batch. For each column, the [visible nodes](evidence/omni-plan-questions-20261222/q7-plans.json) matched after removing execution statistics.

| First direct filter for that package and column | Profiles | Child rows scanned | Total scanned |
| --- | --- | --- | --- |
| About 10 or 30 seconds | 16 | 13,600 | 13,617 |
| 70 seconds or later, or no prior filter | 32 | 726 | 743 |

The forward run recorded the repository and branch alongside the revision, so the automated revision check rejected its format. We verified the revision and helper digest independently against the [probe source](https://github.com/apstndb/spanalyzer-research/blob/6da7ab2e39129d4339d2e87b8875ca1b53a877e7/tools/omni_probe.py). The reverse run passed the automated check. Each run independently yielded eight large scans and sixteen small scans.

The `analyze_s` field records the client time just before preparing the request, and `visible_s` records the first catalog observation. Neither field records when `ANALYZE` completed. Both use seconds relative to the first observation of `A` in each run.

The larger scan followed early use of a specific package and column. The first filter on `A` ran more than 106 seconds after the client started preparing `A`'s `ANALYZE` request and still led to the larger scan. Some first filters on `B` ran less than 80 seconds after the client started preparing `B`'s `ANALYZE` request and led to the smaller scan. No single cutoff measured from these client start times fits both observations. These controls also rule out declaration position and a single database-wide switch as sole explanations. They do not locate a timeout or identify cached state.

The [optimizer overview](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/query-optimizer/overview.md#L41-L61) allows up to ten minutes after `ANALYZE` for Spanner to account for new statistics, without specifying an Omni cutoff or per-column mechanism. The GoogleSQL frontend [resolves ANALYZE](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/googlesql/analyzer/resolver_stmt.cc#L8533-L8548), and [execute_query has no optimizer](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/execute_query.md#L21-L49). The Emulator [accepts ANALYZE as a no-op](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/blob/9996bf88d6988b740d6f68af2ba5173c6981d0ef/backend/schema/updater/schema_updater.cc#L1172-L1174) and returns [a placeholder plan](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/blob/9996bf88d6988b740d6f68af2ba5173c6981d0ef/frontend/handlers/queries.cc#L150-L163).

### First filter in PLAN or PROFILE

A third database used the reverse run's schema, seed and join. We generated B about 70 seconds after first observing A in the catalog. The [third run](evidence/omni-plan-questions-20261222/q7.json) records when the client first observed the completed long-running operation (`observed_done_s`) alongside the client request and catalog clocks. Measured from request preparation, client observations placed completion at 110.698 seconds and visibility at 110.710 seconds for A. For B, client observations placed visibility at 4.749 seconds and completion at 5.002 seconds. Polling order and intervals affect these observations, so they establish neither server timing guarantees nor the order of internal events.

For each package, we sent one filtered count per column at the stated age after the package's first catalog appearance. Both the request mode and the column varied across packages. The final column shows child reads per later join, across two passes per package, starting at B age 120 seconds.

| Age at first count | A | B | Child reads |
| --- | --- | --- | --- |
| 10 s | G, PLAN | K, PROFILE | 13,600 |
| 35 s | H, PROFILE | J, PLAN | 13,600 |
| 45 s | I, PLAN | I, PROFILE | 13,600 |
| 55 s | J, PROFILE | H, PLAN | 13,600 |
| 65 s | K, PLAN | G, PROFILE | 726 |
| No prior count | L | L | 726 |

The five counts sent in PROFILE mode each returned 32 after reading 800 rows. All 24 joins matched their requested packages, v9, the same 16 result rows, and the earlier plan for each column. In both request modes, the last large scan followed a first count at 55 seconds and the first small scan followed one at 65 seconds. These samples leave a fixed 60-second timeout unproven. `statistics_load_time` was the string `0` on all five initial PROFILE counts in this run and all 72 join profiles across the three runs, including both scan sizes.

## Q11

We ran [12 queries](evidence/omni-plan-questions-20261222/q11.json) requesting v9 with default statistics, collecting `PLAN` separately from ordinary result rows. They yielded [11 distinct plans](evidence/omni-plan-questions-20261222/q11-plans.json), keyed by SHA-256 of the deterministically serialized `QueryPlan` protobuf.

```sql
WITH R AS (
 SELECT STRUCT(Pid AS Pid1,Cost AS Pid1,N AS N) AS v1
 FROM Chips WHERE Pid=0)
SELECT a.v1[OFFSET(0)] AS Answer
FROM R AS a JOIN R AS b ON a.v1.N = b.v1.N
ORDER BY b.v1.N;
```

For a shared CTE containing `STRUCT(Pid AS Pid1, Cost AS Pid1, N AS N)`, changing only `OFFSET(0)` to `OFFSET(1)` changed the result from `[0,0,0]` to `[0,7,14]`. Both plans shared the same digest prefix `039403a5`. Field node 40 showed `Pid1` in both, and Compute Struct node 5 had two `v1.Pid1` outputs referencing scalars 15 and 16. Neither link order nor the displayed name identifies which field was requested, so report both candidates whenever the SQL or a proven ordinal is unavailable. Distinct names or anonymous fields let the plans distinguish the two accesses.

In the six correlated cases, reversing two correlated arrays exchanged the inputs behind `struct.PartC` and `struct_1.PartC`. Replacing either array with `SUM` left the remaining array using `struct.PartC` in both positions. The `PartC < 120` predicate stayed on `LeftEntries`. Trace links through the actual consumer and constructor.

These [archived local resolver diagnostics](evidence/omni-plan-questions-20261222/q11-origins.json) come from an offline run of the development build. They retain the relevant `reference_origins` entries for the twelve saved plans. Only the plan was passed to the resolver, while the SQL and row values served as independent controls. For the six correlated queries, each reported scan matched the input table of the corresponding array. The offline check compares the archived diagnostics with the saved plan links and expected query outcomes, requiring neither a running database nor a program checkout.

| Field names in the CTE | `OFFSET(0)` | `OFFSET(1)` |
| --- | --- | --- |
| Distinct | `source` points to 15 | `source` points to 16 |
| Repeated | `candidates` lists 15 and 16 | `candidates` lists 15 and 16 |
| Anonymous | `ordinal` is 0 | `ordinal` is 1 |

[Compute](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/query-operators-unary.md#L237-L239) adds scalar outputs to its input row. For an unchanged slot, look through `Compute` for the input definition, stopping at a new expression or a repeated name. [Compute Struct](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/query-operators-unary.md#L263-L265) creates a structured value. Field links in `Compute Struct` can identify several expressions even when the Field consumer displays only one name.

[GoogleSQL permits repeated struct field names](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types.md#L948-L992). The frontend [resolves positional access](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/googlesql/analyzer/resolver_expr.cc#L8382-L8398) to [a zero-based field index](https://github.com/google/googlesql/blob/0a80a3b976a6e2e3f892ed615e63ee9c72ea8a3e/docs/resolved_ast.md#L1318-L1330). The public [ChildLink variable](https://github.com/apstndb/spanner-docs-mirror/blob/2477c76f9f4dcff0a3d7ad79f55d220ab386f346/docs/docs.cloud.google.com/spanner/docs/reference/rest/v1/ResultSetStats.md#L112-L243) names a scalar output of its parent without promising a unique name or preserving the SQL ordinal. The [Emulator's placeholder plan](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/blob/9996bf88d6988b740d6f68af2ba5173c6981d0ef/frontend/handlers/queries.cc#L158-L163) cannot answer this question.
