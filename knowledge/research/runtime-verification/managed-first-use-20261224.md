---
type: Research Note
title: Managed replay of foreign key validation, signed-zero projections and statistics first use
description: GoogleSQL controls on managed Spanner and Spanner Omni for composite foreign keys, signed-zero comparisons and statistics package timing, with same-timestamp scan replays.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, foreign-keys, optimizer, profile, runtime-verification]
sources:
  - id: managed-first-use-measurements
    resource: evidence/managed-first-use-20261224/measurements.json
    title: Managed observations, first-use clocks, result sets and paired capture checks
  - id: managed-first-use-verification
    resource: evidence/managed-first-use-20261224/verify.py
    title: Offline comparison with the December 24 Omni measurements
  - id: omni-controls
    resource: omni-first-use-integrity-20261224.md
    title: Foreign key validation, signed zero, package first use, and optimizer controls on Spanner Omni
  - id: omni-inputs
    resource: evidence/omni-first-use-integrity-20261224/inputs.json
    title: DDL, SQL, bindings and seed recipes
  - id: omni-records
    resource: evidence/omni-first-use-integrity-20261224/records.json
    title: Reference results and scan counters
---

# Managed replay of foreign key validation, signed-zero projections and statistics first use

Both result discrepancies observed on Spanner Omni also reproduced on managed Spanner. An enforced composite foreign key admitted an unmatched child row on populated tables, and an equality predicate caused projected floating-point zero signs to follow the bound parameter even without a secondary index. For statistics timing, the audit-table index choice carried over across engines, whereas a first filter before 58 seconds did not uniquely predict how much of the child table a limited join would scan on managed Spanner.

[Q20, existing data](#q20) · [Q21, signed zero](#q21) · [Q7, statistics timing](#q7) · [Reproduction and scope](#reproduction-and-scope)

## Q20

### Validation on populated tables

We committed one parent row `(A,B,C,D) = (1,2,3,4)` and one child row in each of 32 fresh table pairs before adding an enforced foreign key. With the following declaration and child primary key `(CB, CC, CD, CA)`, reversing the leading key direction produced the same outcomes.

```sql
FOREIGN KEY (CA, CB, CC, CD) REFERENCES P (B, C, D, A)
```

| Child in declaration order | Expected by column pairs | Original declaration | Both lists reordered |
| --- | --- | --- | --- |
| (2, 3, 4, 1) | Match | Rejected | Accepted |
| (4, 1, 2, 3) | No match | Accepted | Rejected |
| (3, 4, 1, 2) | No match | Rejected | Rejected |
| (1, 2, 3, 4) | No match | Rejected | Rejected |

The paired declaration `FOREIGN KEY (CD, CA, CB, CC) REFERENCES P (A, B, C, D)` preserves each [column pair](https://docs.cloud.google.com/spanner/docs/foreign-keys/overview). We verified the stored pairs through forced base reads independently of the join. Across the two leading key directions, the original declaration reversed four validation decisions. In both accepted mismatches, `COUNT(*)` over the inner join returned **1** while projecting both payload IDs returned **no pairs** at the same read timestamp. The `COUNT(*)` PROFILE omitted the parent scan, whereas the payload PROFILE scanned both tables.

Controls using a separate backing index, a self-inverse swap, or a nullable component agreed with the declared relationship. All 32 validation outcomes (12 successes and 20 `FAILED_PRECONDITION` errors naming the foreign key) matched [Omni](omni-first-use-integrity-20261224.md#q20). All eight separate managed indexes had keys `(CD, CA, CB, CC)`. In `desc-p-l`, `CB DESC` moved to the third position and kept its direction on both engines, while the other seven indexes were ascending throughout, and the four nullable controls used null-filtered indexes.

Because reordering both column lists also changed the access structure, this comparison does not isolate a parser or optimizer effect. A positional comparison against the child key fits the observed reversals, but these measurements do not establish how validation is implemented.

### Holding the orphan fixed

On a separate three-column fixture, the same unmatched child row remained visible through a forced base read across every stage. Each stage ran the base reads and eight queries in one read-only transaction. We checked the snapshot after each request during capture and retain the timestamp once per stage. At optimizer v9, direct inner-join `COUNT(*)` behaved as follows.

| Constraint | Before ADD | After ADD | With `USE_UNENFORCED_FOREIGN_KEY=FALSE` | After DROP |
| --- | ---: | ---: | ---: | ---: |
| Enforced | 0 | 1 | 1 | 0 |
| Informational | 0 | 1 | 0 | 0 |

In both PLAN and PROFILE, the parent scan disappeared exactly when the direct join count returned 1. `EXISTS` and cast-equality counts stayed at 0, and the payload join returned no rows. `USE_UNENFORCED_FOREIGN_KEY=FALSE` changed the count only for the informational constraint, which leaves validity to the caller and serves here as an optimization control.

All 64 query results matched Omni, and `NOT EXISTS` together with both left anti-joins detected the orphan in 24/24 checks. For an independent audit, read the key columns from both base tables and compare the declared column pairs outside the optimizer. This trial tested existing rows at DDL time only and does not establish write enforcement after `ADD`.

## Q21

### Equality changes a projection without an index

We inserted five `FLOAT64` rows through the Mutation API and made no further writes. IDs 1 through 5 held `-0.0, +0.0, -2.0, +2.0, -0.0`, respectively. The table had only its primary key on `Id`. At one read timestamp, we bound `@z` to each sign of zero. A direct server check with [IEEE_DIVIDE](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/mathematical_functions#ieee_divide) returned the matching signed infinity for each bind. [GoogleSQL equality](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types) treats `+0.0` and `-0.0` as equal.

```sql
SELECT Id, V, IEEE_DIVIDE(1.0, V) FROM Z WHERE V=@z;
SELECT Id FROM Z WHERE V=@z AND IEEE_DIVIDE(1.0, V)<0;
```

| Observation | Positive zero bind | Negative zero bind |
| --- | --- | --- |
| Signs of the three zeros in an unfiltered projection (IDs 1, 2, 5) | −, +, − | −, +, − |
| Projected signs with `WHERE V=@z` | +, +, + | −, −, − |
| IDs with `V=@z` | 1, 2, 5 | 1, 2, 5 |
| IDs with `IEEE_DIVIDE(1.0,V)<0` alone | 1, 3, 5 | 1, 3, 5 |
| Intersection in the client | 1, 5 | 1, 5 |
| Both predicates in SQL, either order | Empty, 0 scanned | 1, 2, 5 with 5 scanned |
| `ABS(V)=@z` in the conjunction, or an `IF` guard | 1, 5 | 1, 5 |

All 64 reads matched [Omni](omni-first-use-integrity-20261224.md#q21) across v1, v4, v5, and v9. For the conjunction, PROFILE reported `IEEE_DIVIDE(1, @z)` in `Seek Condition` and the column equality in `Residual Condition`. Substituting the equal parameter `@z` for `V` would explain the membership change, though that remains an inference from the visible expression and returned rows rather than a proven general rewrite rule. Because the table had no secondary indexes and no subsequent writes, stale secondary-index updates are not required to produce this mismatch.

### Access paths before any updates

Adding `K=77` to the same five rows allowed comparing four access paths without an equality predicate on `V`. Under a `K=@k` projection, the base table and `(K) STORING (V)` preserved the stored signs `−, +, −` for the three zero rows, whereas `(K,V)` and `(K,V DESC)` projected three positive zeros. Under `IEEE_DIVIDE(1.0, V) < 0`, the base and storing paths returned IDs 1, 3, 5 while both key-index paths returned only ID 3. These differences occurred both when the secondary indexes existed before seeding and when they were backfilled afterward.

All 80 reads matched Omni on returned rows, chosen targets, and rows scanned. Even without an index hint, the negative-reciprocal query returned IDs 1, 3, 5 at v4 through the storing index and only ID 3 at v9 through the ascending key index in both index-creation orders. A separate managed primary key on `(K,V,Id)` with `K=88` likewise projected three positive zeros.

A fresh five-row fixture with a new statistics package produced a different unforced choice. Across all nine requested versions, the negative-reciprocal query chose the ascending key index and returned only ID 3. All 135 version controls matched Omni on access path, rows scanned, and result. The v4-versus-v9 difference in the earlier fixtures is therefore specific to those plans and does not establish a general version boundary.

### Updates on the same key

Across 96 update sequences, we varied independent IDs, ordinary and unique indexes, both sign-flip directions, and eight write forms. Initial values, final values, reciprocal signs, and read paths were verified separately, and each post-write ID comparison ran at one read timestamp after commit using `K=@k AND IEEE_DIVIDE(1.0, V)<0`.

| Physical layout | Initial sign disagreements | After-write ID disagreements |
| --- | ---: | ---: |
| `(K,J) STORING (V,W)` | 0/32 | 22/32 |
| `(K,J,V)` or `(K,J,V DESC)` storing `W` | 32/64 | 32/64 |

On `(K,J) STORING (V,W)`, supplying unchanged `K`, unchanged `J`, or both alongside `V` reproduced the post-write mismatch, as did upserts and the tested DML update. When `K` was supplied alongside a changed `W`, only the unique index disagreed. Updating `V` alone and `REPLACE` agreed on the stored-column fixture. By contrast, index-key layouts already showed 32/64 sign disagreements before any update, giving them a different baseline.

All 96 seed counts and 96 update counts from CommitStats matched the original Omni receipts, and mutation counts alone did not diagnose the mismatch. For example, on the ordinary stored-column index, flipping positive zero to negative zero cost four mutations in both `st-p-pn-v` and `st-p-pn-kj`. The first supplied only the new value besides the ID and both read paths found ID 1, whereas the second also supplied unchanged `K,J` and only the base read found ID 4. In the reverse sign direction, the same write returned an extra ID through the index.

## Q7

### First use and later scan work

Within the tested window, a first direct filter at 58 seconds or later preceded a 726-row child scan on both services, while earlier contact did not uniquely determine the managed scan count. Because the [Omni comparison](omni-first-use-integrity-20261224.md#q7) ran two join passes per package and column, the table below counts **later join executions**. Each successful first contact contributes two observations.

| First filter on this package and column | Later joins | Omni child scans of 13,600 / 726 | Managed child scans of 13,600 / 726 |
| --- | ---: | ---: | ---: |
| Accepted at a scheduled age of 10–57 s | 42 | 42 / 0 | 22 / 20 |
| Accepted at a scheduled age of 58–95 s | 56 | 0 / 56 | 0 / 56 |
| No first filter | 10 | 0 / 10 | 0 / 10 |
| Request rejected before pinning | 2 | 0 / 2 | 0 / 2 |

The fixture contained 800 `SouthMap` rows with eleven equal-valued filter columns and 13,600 `SouthRows` rows. Each first contact executed a direct `COUNT(*)` filter in PLAN or PROFILE on a distinct column within a package. All 50 first attempts started within 0.02 seconds of their scheduled age on the client clock. Each later join ran at optimizer v9 with automatic parameterization off, batched Apply, `@val=0`, and `LIMIT @k` with `@k=16`. All 110 managed joins returned the same 16 ordered pairs as Omni, read 17 parent rows, and reported one batch, for a total of 13,617 or 743 rows scanned. Keep the batch count distinct from the rows consumed inside that batch.

- **Three staggered packages.** First observed visibility was separated by 28.0 and 28.3 seconds on managed Spanner. Once the youngest package reached at least 180 seconds, the forward and reverse passes disagreed on four of 33 package/column combinations. Long scans dropped from eight to six, with changes occurring in both directions.
- **Two pin schedules.** We requested `allow_gc=false` immediately after the first ANALYZE operation completed on one fixture and at age 30 seconds on a second fresh fixture. On the second fixture, the 10-second request before pinning returned `INVALID_ARGUMENT` on both engines, and its later joins are tracked as a separate control. Four of 22 combinations changed between the 180- and 630-second passes. For example, the column touched at 53 seconds on the first schedule shifted from 726 to 13,600, while columns touched at 55 and 56 seconds shifted in the opposite direction.

Across the 21 accepted early contacts on managed Spanner, seven were followed by two long scans, six by two short scans, and eight by a switch between passes. Both package/column combinations first filtered at 57 seconds produced two short scans on managed Spanner and two long scans on Omni. An early PLAN preceded 14 long scans across 30 joins, and an early PROFILE preceded eight across twelve. Because the schedules differed, those proportions do not isolate a request-mode effect.

Package age is measured from the client's first observation in `INFORMATION_SCHEMA.SPANNER_STATISTICS`. Managed receipts separate the timestamp encoded in the package name, the [ANALYZE DDL commit](https://docs.cloud.google.com/spanner/docs/reference/rest/v1/UpdateDatabaseDdlMetadata), polling interval, first visibility, pin operation, and query issue time. For instance, `analyze_20261224_07_45_06UTC` committed at 07:46:13.783 UTC and was first observed at 07:46:13.890 UTC. None of these clocks establishes per-column readiness. The [optimizer overview](https://docs.cloud.google.com/spanner/docs/query-optimizer/overview) documents a planning delay of up to ten minutes, without specifying this first-contact behavior or a fixed 58-second boundary.

### Repeating one read timestamp

After the 630-second pass on the second pin schedule, we replayed the eleven joins six times in alternating order with the same bindings and pinned package. The first set shared one read-only transaction. Each pair in the second set opened a new read-only transaction pinned to the **same exact timestamp** (`2026-12-24T08:12:37.678351Z`). Every pair ran PLAN followed by PROFILE. During collection we checked the client snapshot after each pair in the shared transaction and on opening every fresh transaction. The archive records one common read timestamp and issue times. It cannot independently certify the transaction timestamp of each RPC.

| Scheduled age of the first filter | Long scans in one transaction | Long scans with new transactions |
| --- | ---: | ---: |
| 53 s | 3/6 | 4/6 |
| 55 s | 5/6 | 4/6 |
| 56 s | 2/6 | 3/6 |
| Other eight columns together | 0/48 | 0/48 |

All 132 replay pairs returned identical rows. For each column, the full ordered node list (with execution statistics stripped) matched both the earlier PROFILE and the new PLAN. Neither data mutations, advancing timestamps, nor opening another transaction was required to trigger the scan-count variation. A single read-only transaction does not guarantee execution on one backend worker, and these observations do not identify an internal cache or routing policy.

Two consecutive passes over the 53-second column inside the shared transaction illustrate the swing (omitting the other child of node 3 and scalar nodes). Both passes reported `query_plan_cached=true`, a flag present on 112 of the 132 repeats (17 long and 95 short scans) and absent on the remaining 20, though absence does not establish a cache miss. Every repeat also reported `statistics_load_time=0` and `remote_server_calls=0/0`, so none of those fields predicted which child scan count would occur.

```text
                                             pass 1   pass 2
 3 Distributed Cross Apply    batches             1        1
 |                            rows out           16       16
 +-- 4 Create Batch
     +-- 5 Distributed Union  rows out       13,600      726
         +-- 6 Compute Struct rows out       13,600      726
             +-- 7 SouthRows  rows scanned   13,600      726
```

### Timing and access paths on audit tables

For each arm, we rebuilt the [storage fixture](evidence/storage-probes-20261222/schema.sql) with [the original seed generator](evidence/storage-probes-20261222/fixture.py) (47,203 rows total, including 1,000 rows each in `AscAuditLogs` and `DescAuditLogs`). We resolved the managed `TypeCode` backing index name from the catalog for forced reads. Both tables matched their data digests across arms, returning event `e00100` in ascending order and `e01000` in descending order.

- **Delayed six-package sweep.** With six packages first used only after the youngest reached at least 180 seconds, we queried in order `3, 1, 5, 2, 6, 4, 1, 6`. All 96 unhinted reads chose the foreign key index, with 192 forced reads providing path baselines.
- **Two-arm crossover.** On two fresh fixtures, we first probed the older package in arm A and the newer package in arm B. Each phase ran twelve unhinted PLAN/PROFILE pairs before forcing either path. The first early PLAN started at 29.14 seconds from visibility in arm A (already 29 seconds old once the second package was pinned) and 10.51 seconds in arm B, compared with roughly 10–15 seconds on Omni. Once the newer package reached 180 seconds, we replayed the early package and first queried the untouched peer. Arm B reversed the order of those two later phases.

| Unhinted phase across both arms | v4 | v5 | v9 |
| --- | --- | --- | --- |
| Package used early, first pass | FK index 8/8 | Base 8/8 | Base 8/8 |
| Early package after waiting | FK index 8/8 | Base 8/8 | Base 8/8 |
| Peer first touched after waiting | FK index 8/8 | FK index 8/8 | FK index 8/8 |

When query order opposed table order, the base table scanned 100 rows versus 10 rows for the index. When order matched, the index scanned one row versus ten ascending or one descending on the base table. Selected events, access paths, and scanned rows matched Omni across all 288 delayed and 216 crossover cases, and the pattern persisted after swapping package order. Even so, this crossover does not establish that the same underlying mechanism drives the varying batch input counts in the limited join above.

### Additional first-use controls on three data distributions

The [adjacent access-path experiment](omni-first-use-integrity-20261224.md#access-paths) used a different query set from the limited join above. We replayed its 72 cases separately using [the same tables, generator and typed bindings](evidence/optimizer-paths-20261224/cases.py) across `s32` (16,648 rows), `s16` (8,456 rows), and `many` (20,736 rows). For each load, the first fixture ran `apply`, `subset`, `left_apply`, and `any` at v6 and v9 (starting with `apply` at v6, PLAN before PROFILE), repeated the pass after 180 seconds, and then recreated the tables and package from scratch with at least a 180-second wait before the first workload query. Whereas the Omni comparison used two databases per load, the managed run serialized these fixtures in one database.

All 72 managed reads agreed with the Omni reference on returned row counts, multiset digests, total rows scanned, retained relational-node prefixes, and recorded detail scan counters. For a fixed query, load and version, the result digests, returned counts, total scans, deleted-row counts and detail counters stayed constant across all three phases.

The node order did change in two of 24 comparisons. For `many` with `apply` at v6 and v9, the first two passes started with `Distributed Union` followed by `Serialize Result`. The late-first pass started with `Serialize Result`, with `Distributed Union` fifth in the retained list. PLAN and PROFILE showed the same change as Omni. This pass also used rebuilt tables and a new statistics package, so the comparison cannot isolate the effect of package age.

| Load | `apply` v6 / v9 | `subset` both | `left_apply` both | `any` both |
| --- | ---: | ---: | ---: | ---: |
| `s32` | 10,250 / 650 | 160 | 10 | 488 |
| `s16` | 5,130 / 5,130 | 160 | 10 | 488 |
| `many` | 10,560 / 10,560 | 2,560 | 10 | 7,424 |

The table reports total rows scanned. On `s32`, the v9 detail scan contributed 640 rows and reported 965 seeks, while the v6 counterpart contributed 10,240 rows and omitted a seek count. Neither `s16` nor `many` showed that reduction.

Even on this insert-only fixture, managed `deleted_rows_scanned` was positive on 36 queries. The `Versions` scan reported 5, 5, and 160 deleted rows for `subset` and 8, 8, and 256 for `any` across the three loads, respectively, while remaining zero on `apply` and `left_apply`. Because the corresponding Omni summary omits that counter, this remains a managed-only observation. The `versions_deleted` field retains the scan-level total and is null where there was no `Versions` scan. A positive counter alone does not prove a user deletion.

Results are compared as multisets. For `apply`, identical `(OrderId, ItemCode)` pairs are reduced to triples with multiplicity, then sorted by compact JSON encoding and hashed as a compact array. All other queries apply the same sort and digest without grouping. The [verification script](evidence/managed-first-use-20261224/verify.py) independently derives these digests from the seed recipes.

## Reproduction and scope

The [inputs](evidence/omni-first-use-integrity-20261224/inputs.json) and [Omni observations](evidence/omni-first-use-integrity-20261224/records.json) are shared with [the original investigation](omni-first-use-integrity-20261224.md). Where numeric references appear, input tables use zero-based indices into each series' SQL and package lists, and managed rows join to Omni rows on series and case ID. Each file maintains its own `results` pool. Managed captures sort output rows by integer ID where SQL leaves order unspecified while preserving server order on limited joins. An empty array represents a measured empty result.

| Topic | Series | Matched cases | Unit |
| --- | --- | ---: | --- |
| Q20 | `add`, `orphan` | 32 + 64 | One DDL validation attempt or one read form at one stage |
| Q21 | `writes`, `indexed`, `unindexed`, `indexVersions` | 96 + 80 + 64 + 135 | One sign-flip sequence or one read condition |
| Q7 | `stagger`, `freeze`, `delayed`, `cross` | 66 + 44 + 288 + 216 | One join or one audit access condition |

Those 1,085 cases cover the three main sections, and the 72 access-path controls bring the matched total to 1,157. The 50 first-filter attempts, 132 same-timestamp replay pairs, and auxiliary checks are tracked separately, and a single case can span multiple RPCs. Omni ran GoogleSQL on `linux/amd64` at `2026.r4-lts.3`, except `indexVersions` and `age` at `2026.r5.2`. Managed Spanner ran on one disposable GoogleSQL database on 2026-12-24 UTC using `google-cloud-spanner 3.72.3`. The server build and per-request worker placement were unavailable. Between independent Q7 schedules, we recreated the relevant tables in that shared database. That preserved data, column names, and SQL while sharing a database across schedules that originally used separate Omni databases, so do not assume equivalent cache or process isolation.

[Measurements](evidence/managed-first-use-20261224/measurements.json) store the two reference hashes, managed package receipts, result pools, node digests, compact read and write tables, and intake totals. Each managed node digest is the SHA-256 of the ordered ProtoJSON `planNodes` array after removing node-level `executionStats` and encoding as compact Python JSON with sorted keys. Compare these digests only within this run. Other producers may encode the same plan differently.

### Intake versus result correctness

We ran the experimental `spanalyzer-evidence` checker against independent manifests generated from the expected cases and package receipts. Its 29 groups cover 987 PLAN/PROFILE pairs, comprising 504 audit pairs, 279 signed-zero read pairs, 72 access-path controls, and 132 additional join pairs (first-contact timings, DDL decisions, and write sequences use separate checks). For `indexed`, we preserved PROFILE execution order and captured companion PLANs after each 40-profile block at the same timestamp. The intake checker compares operator kinds, display names, edges, and scan metadata. Full node comparisons and returned row values require separate checks.

All 987 PLAN/PROFILE pairs matched on the checked graph and reported the requested effective optimizer version. Across those captures, 1,135 scan nodes omitted `Seek Count`, and omission is preserved separately from a measured zero.

An isolated copy of `n-project-4` tested this boundary. Changing only the bound negative zero to positive zero failed intake with `input-digest`. In a second copy that left inputs, row count, and plan graph intact while altering one projected sign and reciprocal, intake passed and the separate row-value comparison caught and rejected the discrepancy. Neither modified copy is included in the retained measurements.

Two supplementary Omni fields were recovered from the original captures. Validation receipts were matched by DDL, outcome, count, and payloads to recover each managed key column's direction, and write records were matched by case, ID, supplied columns, original signs, commit and snapshot timestamps, projected SQL, and post-update IDs to recover mutation counts. Because the compact Omni tables omit these fields, the managed archive carries their projections for comparison, and the offline checks cannot independently authenticate the source of those projections.

Run the [offline checks](evidence/managed-first-use-20261224/verify.py) from the repository root. They validate the retained observations without a database connection.

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-first-use-20261224/verify.py
```
