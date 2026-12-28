---
type: Research Note
title: Open questions about Spanner query plans and execution
description: What the current evidence leaves unresolved about Spanner optimizer choices, distributed execution, counters and write costs, and how to test each question.
tags: [spanner-omni, managed-spanner, query-plan, profile, optimizer, research-questions]
status: draft
sources:
  - id: managed-nan-bounds
    resource: managed-nan-bounds-20261227.md
    title: NaN range bounds and stored NULLs on managed Spanner and Spanner Omni
  - id: omni-sort-advice-nan
    resource: omni-counterprobes-20261226.md
    title: Local sort output, index advice and NaN bounds on Spanner Omni
  - id: sql-docs-controls
    resource: sql-docs-controls-20261226.md
    title: GoogleSQL reference examples and query limits checked against managed Spanner and Spanner Omni
  - id: sql-paper-controls
    resource: sql-paper-controls-20261226.md
    title: Predictions from the 2017 Spanner SQL paper tested on Spanner Omni
  - id: managed-signed-right
    resource: managed-signed-right-20261226.md
    title: Signed zero in right-side join predicates on managed Spanner and Spanner Omni
  - id: managed-signed-join
    resource: managed-signed-join-20261225.md
    title: Signed zero in join predicates and anti-join deletes on managed Spanner and Spanner Omni
  - id: managed-fk-writes
    resource: managed-fk-writes-20261225.md
    title: Writes and join counts after adding a composite foreign key on managed Spanner
  - id: boundary-controls
    resource: omni-boundary-controls-20261225.md
    title: Split boundaries inside key ranges, timestamp accounting, version fallback and writes after a composite foreign key on Spanner Omni
  - id: load-state
    resource: load-state-20261224.md
    title: Join predicates and statistics before and after deleting active rows
  - id: update-costs
    resource: update-costs-20261224.md
    title: Single-row updates, index maintenance and commit waits on managed Spanner and Spanner Omni
  - id: group-access
    resource: group-access-20261224.md
    title: Grouped access paths after UNNEST and distinct active keys on managed Spanner and Spanner Omni
  - id: managed-first-use
    resource: managed-first-use-20261224.md
    title: Managed replay of foreign key validation, signed-zero projections and statistics first use
  - id: omni-first-use-integrity
    resource: omni-first-use-integrity-20261224.md
    title: Foreign key validation, signed zero, package first use, and optimizer controls on Spanner Omni
  - id: omni-rechecks
    resource: omni-scan-rechecks-20261222.md
    title: What a zero-match scan counts on Spanner Omni
  - id: managed-observe
    resource: managed-observe-20261222.md
    title: Index choice, grouping and read-only observation on managed Spanner
  - id: multi-timestamp
    resource: timestamp-columns-20261222.md
    title: Choosing a Timestamp Condition across multiple columns
  - id: storage-probes
    resource: storage-probes-20261222.md
    title: Index access, scan boundaries and writes on two Omni builds
  - id: managed-integrity
    resource: managed-integrity-20261222.md
    title: Validation of existing rows during foreign key creation and signed-zero lookups on managed Spanner and Omni
  - id: result-controls
    resource: omni-plan-questions-20261222.md
    title: Foreign key checks, signed zero, first use of statistics and repeated struct names
  - id: saved-controls
    resource: omni-open-review-20261222.md
    title: Review of 786 saved Omni cases
  - id: key-order
    resource: fk-key-permutations-20261221.md
    title: Child key order and insert outcomes
  - id: operator-controls
    resource: omni-operator-controls-20261221.md
    title: Projection width, package use, optimizer v5 and signed zero
  - id: omni-controls
    resource: omni-open-controls-20261220.md
    title: Effective version, timestamp pruning, array bindings and histogram buckets
  - id: stored-updates
    resource: update-index-mutation-counts-20261220.md
    title: Update boundaries and index maintenance on managed Spanner and Omni
  - id: catalog-views
    resource: catalog-projections-20261219.md
    title: Effective versions, automatic parameters and visible nodes on managed and Omni system views
  - id: profile-fields
    resource: profile-statistics.md
    title: How to read Spanner PROFILE statistics
  - id: node-clocks
    resource: omni-node-clocks-20261217.md
    title: Early stops, node timestamps and cumulative latency
  - id: counterprobes-1217
    resource: omni-optimizer-counterprobes-20261217.md
    title: Omni follow-up on statistics, partial scans, index history and histograms
  - id: deleted-history
    resource: omni-deleted-rows-20261220.md
    title: Historical scan counters across two compactions on Omni
  - id: compaction
    resource: major-compaction-20261216.md
    title: Managed and Omni compaction controls
  - id: split-compaction
    resource: omni-split-compaction-20261216.md
    title: Omni split timing and index boundaries
  - id: baseline
    resource: optimizer-open-questions-20261215.md
    title: Original split and batching experiments
  - id: controls
    resource: evidence/optimizer-counterprobes-20261215/observations.json
    title: Follow-up observations by question and runtime
---

# Open questions about Spanner query plans and execution

Use this page to choose the next experiment. The [original study](optimizer-open-questions-20261215.md) records the first tests. The [follow-up observations](evidence/optimizer-counterprobes-20261215/observations.json) summarize 42 local runs on single-server Spanner Omni 2026.r4-lts.3 or 2026.r6.1 by question ID. The offline verifier covers the original study. The follow-up probes and their local source manifest are outside the repository. [Q16](#q16) also includes fresh managed measurements. A missing counter is distinct from a reported zero.

Keep question IDs and links stable. When evidence changes, link the dated run, revise the question, and update the status and next action. When a question closes, keep its ID with a link to the answer. Give new questions unused IDs.

- [Work across splits](#work-across-splits) — [Q4 dispatch](#q4), [Q5 union rows](#q5), [Q6 local sorts](#q6), [Q17 histogram samples](#q17), [Q18 child end times](#q18), [Q19 latency](#q19)
- [Plans and runtime state](#plans-and-runtime-state) — [Q7 batching](#q7), [Q8 effective version](#q8), [Q11 bindings](#q11), [Q12 automatic parameters](#q12), [Q16 managed comparisons](#q16)
- [Seek and scan boundaries](#seek-and-scan-boundaries) — [Q1 missing keys](#q1), [Q2 hint limits](#q2), [Q3 clipping](#q3), [Q9 timestamps](#q9), [Q10 hash joins](#q10)
- [Indexes and write costs](#indexes-and-write-costs) — [Q13 advice](#q13), [Q14 mutation counts](#q14), [Q15 foreign keys](#q15), [Q20 paired reordering](#q20), [Q21 signed zero](#q21)
- [Predicate results](#predicate-results) — [Q22 NaN bounds and NULL](#q22)

## Current status

Each question appears in one row. Follow its link for the supporting results and the next comparison. Keep the ID when the status changes. An operational answer applies only to its stated scope.

| Status | What to do | Questions |
| --- | --- | --- |
| Open | Run a comparison that can distinguish two explanations. | [Q6 local sorts](#q6), [Q13 index advice](#q13) |
| Partially explained | Find the limits of a model that fits the measurements so far. | [Q5 union rows](#q5), [Q7 batching](#q7), [Q8 effective version](#q8), [Q9 timestamps](#q9), [Q12 automatic parameters](#q12), [Q14 mutations](#q14), [Q16 engine comparisons](#q16), [Q17 histogram samples](#q17), [Q18 child end times](#q18), [Q20 foreign key enforcement](#q20), [Q22 NaN bounds and NULL](#q22) |
| Parked | Wait for material impact or new evidence. | [Q21 signed zero](#q21) |
| Operationally resolved | Use the scoped rule. Reopen on a counterexample or a change of scope. | [Q1 missing keys](#q1), [Q2 hint limits](#q2), [Q3 clipping](#q3), [Q11 bindings](#q11), [Q15 foreign key indexes](#q15) |
| Requires upstream evidence | Obtain placement data, traces or an implementation contract. | [Q10 hash join memory](#q10), [Q19 cumulative latency](#q19) |
| Regression watch | Recheck the accounting on a new build or plan shape. | [Q4 dispatch](#q4) |

For [Q22](#q22), check the projected Boolean and IDs kept by `NOT` even when scan counts agree. The [earlier managed controls](managed-first-use-20261224.md) cover Q7, Q20 and Q21. [Q20](#q20) and [Q21](#q21) affect result sets on both engines. Check stored keys and sign-sensitive expressions independently of the plan under test. [Q7](#q7) instead changes the work needed for identical rows. The first-use distinction transferred to the audit access path, but a fixed time cutoff did not predict the managed join scan.

## Work across splits

### Q4

**Which operations account for the gap between the two parts of `remote_server_calls`?**

For an ordered `LIMIT 1` over 32 ranges, the second value was 5 with `USE_ADDITIONAL_PARALLELISM` omitted and 32 with either explicit setting.

The [field audit](profile-statistics.md#dispatch) reconciled both parts with the plan. Sum the positive callers' `remote_calls.total` for the denominator and the execution counts of their `subquery_cluster_node` targets for the numerator. One query yielded `6/8` with just one caller execution. The counters leave the physical meaning of the two unpaired calls open.

In [270 more profiles](omni-open-review-20261222.md#q4-to-q6) with one caller, the numerator still matched the target execution count.

In [two single-zone Spanner Omni `2026.r5.2` `arm64` deployments](update-costs-20261224.md#single-zone-participant-controls), the same aggregate changed from `0/0` to `8/8` with seven manual split points while only the root server was running. After a second server joined, both endpoints still reported `8/8`. A separate full-payload read added roughly 4.8 MB at the second server's network interface and at most 149 bytes at the root's interface. The counter alone cannot establish a physical RPC count or a cross-server route.

In a [separate CPU and topology trial](omni-cpu-zone-20261224.md#single-zone-controls), the same `8/8` appeared in the single-server command, a fixed zone and a joinable root. In six windows per endpoint, each with four `PROFILE` calls on one lane, the batch mean was near 4.8 MB received per read at the non-root and below 6 KB at the root. Those bytes can include execution statistics and background traffic. The traffic direction was repeatable under the tested quotas. Which physical requests ran or were cancelled remains open.

**Regression trigger** — Recheck both sums for a new caller shape or a changed counter format. Distinguishing started and cancelled ranges requires a trace.

### Q5

**Whose rows does Distributed Union count?**

With `LIMIT 10 OFFSET 5`, distributed merge disabled and extra parallelism enabled, 52 local candidates produced 104 reported union rows across 12 executions and ten final rows.

In [270 profiles](omni-open-review-20261222.md#q4-to-q6), subtracting target rows only when the union reported multiple executions left a count that depended on the union's parent. For a minor sort and a page of three, that count rose from 11 to 19 between offsets 7 and 8.

**Next test** — Vary the rows per leading key as well as the page size around the transition. Check whether the jump follows a key group or a fixed row count.

### Q6

**Where do local candidates first meet, and when can a range stop early?**

All 2,016 ordinary `Local Sort Limit` profiles matched the sum of `min(eligible rows, LIMIT + OFFSET)` across ranges. In 260 of 1,008 `Minor Sort Limit` profiles the local output fell short of that sum. For one page, local output varied from 35 to 52 rows across 72 profiles. The [union count](#q5) adjusted for local output stayed at 21. This estimate does not locate the physical merge.

In [ordered reads](storage-probes-20261222.md#ordered-reads), `Minor Sort Limit` read 501 or 1,001 rows on two Omni builds. With `Flag` it read 513 or 1,013. Moving the next visited group across gaps left the first page at 513. This fits looking for one eligible row in the following group. The [access path](#q2) can also skip ineligible keys. Neither observation locates a physical merge.

Across 96 matched `LIMIT 1` ordered-read pairs per build (v4 through v9) on `AscSeries` and `DescSeries`, aligned scans read 1, 7, or 13 rows without a sort. Whole-table `GroupId ASC` with opposite `Seq` order read 501 rows with two `Minor Sort Limit` nodes. Descending `GroupId` or opposite fixed-group `Seq` order read 10,000 or 500 rows with `Sort Limit` (two nodes on v5 with a fixed `GroupId`, `Flag = TRUE`, and opposite `Seq` order). The [managed replay](managed-observe-20261222.md#replaying-the-storage-suite) matched all 96. These counters do not establish physical scan direction.

With [nine scan executions](omni-operator-controls-20261221.md#q6) and the same single client frame, a wider projected value reduced local output from 145 to 96–104 candidates. Dropping that value from the projection or disabling distributed merge restored 145. Final result size in rows and client frame count alone cannot explain the difference.

In the [width sweep](omni-counterprobes-20261226.md#q6), the `Sort Limit` node executing nine times emitted fewer than 145 candidates in 23/99 profiles with distributed merge unspecified and 0/99 with it disabled. With merge unspecified, local totals differed in 7/18 pairs of expressions producing identical bytes and in 16/36 comparisons of repeated identical SQL. These comparisons reuse observations. The same ID and client frame count do not imply the same local work.

**Next test** — Interleave randomized expression pairs and repeated identical statements on independently seeded instances. Match width, split calibration and output bytes. Compare per-range demand and early stops if exposed before inferring a merge location.

### Q17

**What contributes one observation to a Scan histogram?**

With `USE_ADDITIONAL_PARALLELISM=TRUE` over 65,536 rows in 32 ranges, individual runs on both builds reproduced 33 Scan executions and 35 `scanned_rows` samples at `remote_server_calls=32/32`, while other r6.1 runs gave 32 executions and 33 samples. In one LTS run, 257 rows within one manual range gave `0/0`, two executions, and three samples. Omitting the hint gave one execution and no histogram for that interval.

[Changing only the split points](omni-split-compaction-20261216.md) raised the execution count to 32. The default scan method gave 66 histogram samples and forced `ROW` or `BATCH` gave 33. At the same 32 executions, compaction changed the count of live rows scanned from 33,792 to 1,056 for the last 128 matches. The sum of bucket counts stayed the same for each scan method.

With eight intervals alternating between 999 and 1,001 rows, the automatic full scan reported 18 samples. Four fell in the 1–4 bucket. Widening an unprojected payload from 64 to 512 bytes left the four samples in place until compaction. Restoring the payload brought them back only after another compaction. Eight equal intervals of 1,000 rows never contributed to that bucket. A separate query bounded to an individual interval selected the Row scan method and had no histogram.

On both single-server Omni builds, the same histogram transitions occurred when the query read the payload length or tested the stored bytes. The results reflected each update before the `PROFILE` histogram changed. Each query kept its own plan fingerprint through the writes and compactions.

In the [historical reads](omni-optimizer-counterprobes-20261217.md#q17), widening 64-byte values to 512 bytes and compacting changed the old snapshot's small-bucket count from four to zero. Narrowing wide values gave four on the new snapshot even with the old wide version readable. With a 512 → 64 → 64 sequence the same middle snapshot changed twice, from zero to four and back to zero.

Changing an unrelated column in one row per selected 1,001-row interval took the small-bucket count from four down to zero, one step per interval. At the latest timestamp it stayed at four.

The [field audit](profile-statistics.md#distributions) also found that nonempty buckets can display 0%. Use the counts to follow small samples across these boundaries.

With [1,003, 1,004 and 1,005 rows per long interval](omni-open-controls-20261220.md#q17), the small samples moved to the next bucket at 1,004. At the saved timestamp the count fell from four to three to none as one and then four intervals changed. All 18 samples remained accounted for.

With four edits each, [one touched long interval, four long intervals and four short intervals](omni-open-review-20261222.md#q17) left three, zero and four small samples respectively at the same historical timestamp after compaction. All current reads kept four.

**Next test** — Hold the touched long intervals fixed and change only which keys they contain at the two read timestamps. Check the small buckets and standard deviation together.

### Q18

**When does a child record its end after its parent?**

In the [timing experiment](omni-node-clocks-20261217.md#when-the-child-ends-later), a 64-row input produced a late child for `LIMIT 64` and none for `LIMIT 65` on one range. Work after the last consumed row widened the gap, which fits deferred finalization. In the split tests some children ended later even with positive call counts, including one `32/32` case.

**Next test** — Delay a consumer while keeping its input and placement fixed. Compare the last output, the last request for more input and cleanup if an execution trace distinguishes them.

### Q19

**Which intervals contribute to a node's cumulative latency?**

The [fixed-plan comparison](omni-node-clocks-20261217.md#latency-and-the-node-window) changed only the hash input length. At eight executions, Scan latency shifted from above the observed time window to below it. A sum over active intervals could include overlap while excluding consumer work, and the endpoints do not reveal either quantity.

**Needed evidence** — Vary concurrency independently of the execution count. Check the summed durations from a worker trace against `latency.total` and the first-to-last window.

## Plans and runtime state

### Q7

**Which state changes batched reads under the same public plan?**

The first study associated package selection with different scan totals under the same plan, without identifying internal batch sizes. Package creation order and server state could also matter. In the follow-up, reads or batch counts changed after the first restart in three of four runs with the same package pinned for each comparison. One `LIMIT 16` query read 13,600 child rows before restart and 726 after. Changing sessions alone left reads and batch counts unchanged in all 2,520 pairs.

The [compaction controls](major-compaction-20261216.md#other-controls-and-limits) kept the batched child scan at 13,600 rows with limit 16 on managed and one Omni database. The other Omni database stayed at 726.

In the [first-use tests](omni-optimizer-counterprobes-20261217.md#q7), starting with the payload, IDs alone or the target query itself gave 726 child reads after restart with the first package. The third package still gave 13,600 on both builds at the first restart and 726 at the second. In another run, a package unused for 121 seconds gave 726 without a restart. Both packages used earlier still gave 13,600. We reversed which of two adjacent packages was held back on the second build.

On both builds, an early count with a filter on G led to 13,600 child reads even when that filter matched no parent rows. An equivalent filter on `MOD(Id,25)` led to 726. Both filters at zero select the same 32 parents in this fixture. Computing the equality inside an aggregate without filtering also led to 726. The later joins all returned the same 16 rows in one reported batch.

When [G and H had identical values](omni-operator-controls-20261221.md#q7), an early direct predicate on G preceded 13,600 child reads for G but only 726 for H. A computed predicate on G and no early predicate both preceded 726 for either column. Each later join returned the same 16 rows in one reported batch.

[Two further sweeps](omni-plan-questions-20261222.md#q7) swapped the early filters and reversed column declarations. All 16 profiles following an early direct filter on the same package and column read 13,600 child rows. All 32 with later or no prior contact read 726. Each column retained its visible plan, and every profile reported the requested package.

In a [third database](omni-plan-questions-20261222.md#first-filter-in-plan-or-profile), later joins read 13,600 child rows after a first filtered count at 10, 35, 45 or 55 seconds from first catalog visibility. At 65 seconds and with no prior count, they read 726. Using either PLAN or PROFILE for the initial request showed the same pattern.

In [December 24 Omni controls](omni-first-use-integrity-20261224.md#q7), three staggered packages spaced 24.6 and 24.9 seconds apart placed the transition between 56 and 58 seconds from first observed visibility, and two databases varying the freeze time sharpened it to 57 versus 58 seconds while holding past 630 seconds. Delaying first use on 1,000-row audit tables kept all 96 unhinted `v4`, `v5`, and `v9` reads on the foreign key index, and a two-database crossover showed early-probed packages chose the base table (100 rows scanned) while delayed peers chose the index (10 rows scanned) for opposing scan orders at `v5` and `v9` regardless of package ordinal.

[On managed Spanner](managed-first-use-20261224.md#q7), only 22 of 42 joins after an accepted first contact by 57 seconds read 13,600 child rows. Omni had 42/42. The other 20 and every later or untouched control read 726. At one read timestamp, three of eleven columns switched between both counts even within one read-only transaction. The package, ordered plan nodes without execution statistics, 16 output rows and single reported batch stayed fixed for each column. Two consecutive passes even reported `query_plan_cached=true` for both counts. The [audit crossover](managed-first-use-20261224.md#timing-and-access-paths-on-audit-tables) did transfer. At v5 and v9 the early package retained the base path and its delayed peer selected the foreign key index, in either package order.

**Next test** — Alternate two sessions at the same read timestamp and interleave identical requests across columns first touched early, late and never. Randomize the schedule and repeat with a fresh package. Obtain per-access statistics and placement diagnostics before attributing switches to a cache, worker or batch-size decision.

### Q8

**What triggers a [v5 request to run as v4](omni-optimizer-controls-20261212.md)?**

Even without a CTE, adding a fifth `MIN(K)` arm under an outer `MIN` switched an API v5 request to v4. A v5 statement hint kept both `UNION ALL` queries at v5.

[Managed Spanner and three Omni builds](catalog-projections-20261219.md#requested-and-reported-v5) reproduced the split without an explicit CTE on the same 51 views. The default and API v5 reported v4. A v5 statement hint reported v5, including when the API also requested v5. With a bound zero, each view had identical visible nodes after removing execution statistics across all six requests, even API v9. On managed Spanner, `LIMIT 1` and all four automatic parameter settings preserved the split in their respective controls. Internal view definitions and the decision point remain unknown.

A [fifth arm with an empty input](omni-open-controls-20261220.md#q8) still changed API v5 to v4 while leaving four scans and 20 rows scanned. A Unit Relation survived in the plan.

With [four arms](omni-operator-controls-20261221.md#q8), an unused CTE referencing another table changed the reported version to v4 while leaving 20 rows scanned. Four arms reading a two-table view kept v5 at 40 rows scanned. The input syntax may matter before view expansion. A statement hint kept all 48 hinted cases at v5.

In [seven query forms](omni-open-review-20261222.md#q8), repeated and distinct base tables both switched at five inputs. One unused table-reading CTE moved the transition to four. Reading a CTE gave v4 even with a single input. All 42 hinted requests reported v5.

In [December 24 Omni controls](omni-first-use-integrity-20261224.md#q8), a referenced constant-only CTE with no table scan still reported `v4` on an API `v5` request, two unused table references shifted the `UNION ALL` threshold from five arms down to three, unused constant CTEs left the threshold unchanged, and all 26 statement-hinted `v5` controls stayed at `v5`. A join without `UNION ALL` or `WITH` changed from `v5` to `v4` at five inputs.

In the December 24, 2026 [effective version check](group-access-20261224.md#effective-version), the fixed-output `Entries` queries on managed Spanner and `amd64` Omni illustrate why the distinction matters. Requesting optimizer version 5 through API query options reported effective version 4, whereas combining API version 5 with an explicit statement hint `@{OPTIMIZER_VERSION=5}` reported effective version 5 and changed the plan from two `Hash Aggregate` operators to one `Stream Aggregate` operator with identical scan work.

In the [900-row join comparison](load-state-20261224.md#final-join-after-unnest) the API request for v5 also reported v4 on managed Spanner and `arm64` Spanner Omni. A different boundary appeared at v6. With either named statistics package, `item.UpdatedAt < d.max_upd` kept Apply Join at 186 scanned rows, while `<>` selected Hash Join at 1,024 for v6 through v9. Both predicates returned the same 62 rows.

In [December 25 Omni controls](omni-boundary-controls-20261225.md#q8), joins, unions, scalar, `ARRAY` and `EXISTS` subqueries, nested `IN` and a mixed form all changed at five table references. Seven nested derived tables over one table and seven standalone `UNNEST` inputs stayed at v5. This series did not mix tables with `UNNEST`.

**Next test** — Combine a table-reading CTE with joins and scalar subqueries to find why it lowers the threshold. Replay the four-way and five-way joins and the referenced constant-only CTE on managed Spanner.

### Q11

**Where are plan variables bound when a name has no matching child link?**

In 1,558 distinct node arrays, no child-link name had two definitions in one plan, yet 379 `$` reference occurrences lacked an exact match.

The [paired stored-digest plans](omni-predicate-options-20261219.md#two-ways-to-carry-the-digest) give two paths for the same six pairs. H13 exposes `v5.Batch.PartDigest` on Create Batch. H14 exposes `v2.Batch` pointing to `$v1` and `v1.PartDigest` on Compute Struct. The second pattern alone cannot cover both. Both plans use Create Batch, but their BatchScan nodes report different scan methods (`Batch` for H13 and `Row` for H14).

In [two correlated arrays](omni-open-controls-20261220.md#q11), swapping projection order switched the tables under `struct.PartC` and `struct_1.PartC`. The predicate on the left table followed its scan across both positions.

The earlier absence of duplicate names was specific to that sample. [Twelve new comparisons](omni-plan-questions-20261222.md#q11) include a repeated field name whose two SQL offsets returned different values with the same public plan. The two `v1.Pid1` outputs pointed to scalar nodes 15 and 16. Replacing either correlated array with a scalar aggregate left the remaining array under `struct.PartC` in both projection orders.

**Use now** — Follow the consumer, scalar link, materialized slot and constructor. Keep all candidates when the field name repeats. Use an explicit ordinal only where the field metadata carries one. Reopen on a new plan shape or new ordinal information.

### Q12

**How does `AUTO_PARAMETER=AUTO` choose which literals to replace?**

Switching statistics packages preserved recorded SQL and rows scanned across 64 comparisons. PLAN hashes differed in 48 pairs, with the observed changes confined to variable names and their descriptions. The [prefix match](seek-type-function-atlas-20261202.md) `S LIKE 'p000%'` scanned 100 rows under `AUTO` and 10,000 under `ON`.

In [the catalog controls](catalog-projections-20261219.md#automatic-parameters-on-managed-spanner), `AUTO` preserved the 19 literal-zero failures on managed Spanner. Under `ON` those wildcard queries passed, but a typed empty array failed even with `LIMIT 1`. Acceptance alone does not identify which literal was parameterized.

In [eleven pattern comparisons](omni-open-review-20261222.md#q12), recorded SQL kept each `LIKE` literal under `AUTO` and used a parameter under `ON`. The rejected catalog and empty-array controls had no retained recorded SQL.

In [December 24 `r5.2` controls](omni-first-use-integrity-20261224.md#q12) at `v9`, `AUTO_PARAMETER=AUTO` emitted visible automatic parameters in 5 of 16 shapes (all four unordered unlimited forms plus only the flat `SELECT` with `LIMIT` and no `ORDER BY`), while `ON` parameterized all 16 and `OFF` parameterized none.

**Next test** — Keep one literal fixed across equality, `STARTS_WITH`, and `LIKE`, and replay the 16-shape pipe and `LIMIT` matrix on managed Spanner to separate operator rules from cross-engine `AUTO` differences.

### Q16

**When can Omni predict managed scan work?**

Single-server Omni r6.1 matched all 60 archived managed result digests and effective versions. Scan totals matched in 53 of 60 cases, down from 54 in the [original comparison](managed-optimizer-replay-20261213.md#does-the-choice-survive-another-analyze). The six earlier differences persisted, and only setting 2 (`page_literal`, v9) changed. Omni package A matched the 40 live rows scanned on managed. A fresh package built at the same point yielded 4,858 live rows scanned, as earlier packages B, C, and D had. These totals exclude deleted rows. The same seven differences persisted in both execution orders after restart and after adding splits to `BigT`.

The [compaction replay](major-compaction-20261216.md#deleted-entries-and-historical-reads) separated current scan work from snapshot availability. A managed index read stopped counting 4,980 deleted rows while its old snapshot still returned 5,000 matches. The page query still had plan-dependent differences across the engines.

On both Omni builds a [separate index test](omni-split-compaction-20261216.md) took the equality from one to four Scan executions and preserved the total number of deleted entries. Only the Omni tests varied these index points.

The [independent loads](omni-optimizer-counterprobes-20261217.md#q16) matched the archived managed starting counters, plan prefixes and result prefixes for the single move. Across 13 Omni loads, counting distinct obsolete index entries since the last compaction or insert reproduced all four deleted counters. Repeating the same moves added no further entries. This prediction concerns the initial work and leaves the timing of its disappearance open.

[Two Omni builds](omni-deleted-rows-20261220.md) reported 40,000, 0, 0, then 40,000 in `deleted_rows_scanned` at one fixed read timestamp while returning the same 100 visible rows and plan per path. The relevant writes varied by indexed columns and by ranges at compaction, and we have not repeated this sequence on managed Spanner.

In the [logical delete controls](storage-probes-20261222.md#logical-deletes), both Omni builds counted 9,000 deleted rows on the null equality and `NULL_FILTERED` token paths before compaction and zero afterward. Restricting the time range to survivors avoided all deleted rows on the first path only. The [managed replay](managed-observe-20261222.md#replaying-the-storage-suite) matched these controls. The leading predicates still differ, and the fixed-time, two-compaction comparison above remains open.

On [the 9,000-row `Entries` loads](group-access-20261224.md#joining-after-unnest), automatic final joins at versions 6 through 9 used point lookups on managed Spanner and a full scan on both tested Omni architectures. Forced paths matched across the three targets.

In the December 24, 2026 [distinct active keys comparison](group-access-20261224.md#distinct-active-keys), managed Spanner and both Spanner Omni `2026.r5.2` architectures agreed across 128 read-only cases per target on `Items`. Ordinary `ItemsByDeletedRef(DeletedAt, RefKey)` used distinct-key seeks (`distinct + 1`) on several active-key distributions where `NULL_FILTERED` `ItemsByActiveRef(IsActive, RefKey)` scanned all active rows with `Seek Count` absent, and hard-deleting 800 additional rows (new primary keys, same 40 active `RefKey` values) before `ANALYZE` added 800 deleted rows scanned only on the filtered path while soft delete-and-restore cycles matched the base counts. On managed Spanner and `amd64` Omni controls, `GROUPBY_SCAN_OPTIMIZATION=TRUE` forced 40 scanned rows and 41 seeks on both indexes regardless of inactive key count or namespace overlap, whereas `FALSE` scanned all 200 active rows on both.

In [192 further comparisons](load-state-20261224.md#distinct-active-keys-after-an-update-or-delete), all 1,000 rows started active. After marking or deleting 800 of them, both indexes reported 200 rows scanned and 800 deleted rows scanned under the earlier package, the new one and the default. The forced base table distinguished soft updates (1,000 and 0) from physical deletes (200 and 800). For 40 distinct surviving keys, the ordinary index used one seek here and 41 in the earlier purge control. Keep the initial key distribution and write history fixed when testing the effect of statistics.

In two [Omni CLI controls](load-state-20261224.md#deleted-entries-and-the-first-surviving-row) (64 and 60 phase comparisons on `arm64`), `GROUPBY_SCAN_OPTIMIZATION=TRUE` on either forced index scanned 40 live rows across 41 seeks. Counting deleted entries up to the first surviving row per `RefKey` in `(RefKey, Id)` order, or all entries for a key with no survivor, predicted 0, 400 or 800 deleted rows scanned in the six-table control. The rule has yet to be tested on managed Spanner.

**Next test** — Compare fixed historical reads on managed Spanner across two compactions. On Omni, repeat the moves on disjoint ranges of the same table. Use a longer idle control and compare sampled and idle ranges. If deleted counts fall, check the old snapshots again.

## Seek and scan boundaries

### Q1

**Why can a missing key at a split add a seek?**

Requesting eight existing keys and one missing key (35) gave 9, 10 and 9 seeks with the cut at 34, 35 and 36 respectively.

In [90 position lists](omni-open-review-20261222.md#q1), seeks equaled the number of requested positions times the number of prefixes, plus one when a missing position matched the cut. Three empty prefixes did not multiply that extra seek.

**Answer on Omni** — The key does not have to be missing. In [December 25 controls](omni-boundary-controls-20261225.md#q1), each cut strictly inside the range of a requested [prefix](seek-count-prefix-units-20261129.md) added one seek, for existing and missing positions alike. A cut on the lower edge added none. This fit all 132 prefix requests, including cuts within one position, across positions and across prefixes. None of the 132 full-key controls had an extra seek. The experiment checked the range count, not the precise cut locations.

**Reopen if** — A request with confirmed split placement breaks that count, or managed Spanner gives a different one.

### Q2

**What sets the hint ceiling, and what work remains at width zero?**

On a three-column key, the highest accepted `SEEKABLE_KEY_SIZE` was 1, 1 and 3 for one, two and three scalar equalities. Correlated inputs allowed 3 throughout, even when the displayed width was zero.

On [managed Spanner](managed-observe-20261222.md#replaying-the-storage-suite) and both Omni builds the [ordered disjunction](storage-probes-20261222.md#ordered-reads) read 1,103 rows at width 0 and 899 at width 2 for `@first=103` and `OFFSET 500`. Width 1 read 1,103 rows on both sides of v7 even though the condition moved from `Scan` to `Filter Scan`. At width 0 the plan retained a `Split Range` and omitted `Seek Count`.

In the [width sweep](omni-open-review-20261222.md#q2), moving `ABS` from the join expression to a precomputed input changed the displayed width from 2 to 0. Both forms accepted hints through 3.

**Use now** — Check hint acceptance separately from displayed width, predicates and reads. Width zero alone does not establish physical positioning. Reopen the physical question if a storage trace becomes available.

### Q3

**Which layer clips a disjoint range?**

At width 0 or 1, a cut inside the gap reduced reads from 230 to 8 for `OR` and `IN UNNEST`. An equivalent `IF` still read 230.

[Moving the gap](omni-open-review-20261222.md#q3) exposed an endpoint exception. A cut at the start of the second interval gave eight reads on a two-column key and 104 with a third key, including when the third key column's value equaled the cut's last component.

**Answer on Omni** — Clipping follows the specified bound. In [December 25 controls](omni-boundary-controls-20261225.md#q3), a cut after the last matching row of the first interval still read 104 rows with a free trailing column and eight with that column fixed. All 16 cases fit one contiguous span per split between the first and last bounds that intersect it, assuming the requested cut locations.

**Reopen if** — A test with independently confirmed split placement, a managed Spanner run or another predicate shape or `SEEKABLE_KEY_SIZE` contradicts the rule.

### Q9

**What unit can a [Timestamp Condition](timestamp-condition-20261207.md) skip?**

The same 1,024 matches cost 4,224 reads when clustered and 33,792 when striped. Even with zero matches, changing when the split points were created changed the scan totals after three payload-only writes.

In the [one-microsecond test](major-compaction-20261216.md#where-the-timestamp-boundary-moved), a payload-only update changed the post-compaction scan boundary even though all visible timestamps stayed earlier. Counts alone do not establish the physical pruning unit.

In the [distribution test](major-compaction-20261216.md#other-effects-of-compaction), the first set of payload writes sometimes increased reads before compaction. The next two sets changed the observed scan total only after each call. What accounts for the difference on the first set?

In the [Omni split timing test](omni-split-compaction-20261216.md), two payload writes left all visible timestamps unchanged. A strict bound at the first write scanned 33,792, 4,224 or 1,056 rows in one, eight or 32 equal ranges after compaction. Isolating each write in a one-key range reduced that figure to one. Adding the same points after compaction changed the number of Scan executions immediately, but the scan total fell only after another compaction.

The [single-execution tests](omni-optimizer-counterprobes-20261217.md#q9) produced a partial scan without a key predicate or manual split points. After filling gaps in 7,168 compacted rows, the same bound read 1,024 rows with zero or 1,024 matches. It read all 8,192 after compaction. Payload-only updates could raise the deleted counter even when there were no SQL deletes.

In [two interleaved writes](omni-open-controls-20261220.md#q9), 1,024 matches cost 1,024 reads only after compaction between commits and before final compaction, with pushdown on. Reading the payload left those counts unchanged. With a strict lower bound at the second commit, pushdown reduced the scan to zero in all four stages.

A [middle gap, a tail and evenly spaced gaps](omni-open-review-20261222.md#q9) all cost 1,024 reads before the last compaction and 8,192 afterwards for the same 1,024 matches with pushdown enabled.

On managed Spanner and both Omni builds, [three commit-timestamp columns](timestamp-columns-20261222.md) exposed another variable. Swapping two eligible lower bounds switched the selected column, even with column declarations reversed. Before the payload write, one zero-match conjunction scanned 4,096 rows or none depending on predicate order. After the write and recompaction the latter read 2,048 plus 2,048 reported deleted. [Insert-only Omni controls](timestamp-columns-20261222.md#does-a-deleted-count-require-a-delete) gave the same split at 50% NULL without a delete or update.

[Contiguous and striped gaps](omni-scan-rechecks-20261222.md#contiguous-and-striped-gaps) gave the same scan counts in all 128 cases on each Omni build. With timestamp pushdown enabled, both layouts scanned 1,024 rows when measured after compaction between inserts and before the final compaction.

[Updating two other columns](omni-scan-rechecks-20261222.md#which-writes-count) narrowed the question. For a strict cutoff at the first update, the deleted counter matched the union of keys touched by either update (96 or 128), even when reading only the first column. Compacting between updates reduced this to zero for that column and 64 for the second. No timestamp value changed.

A [split between the two sets](omni-boundary-controls-20261225.md#q9) preceded both seed compaction and the updates. Reading either column then counted 64 keys instead of 128. A cut through the second set gave 96 for the first column. Adding the cut after both updates raised Scan executions but left the count at 128. This order does not separate the effect of the split at compaction from its effect at the writes.

**Next test** — Compact the seed, then split at 1024 before the updates and check for 64 versus 128. Separately, isolate commit boundaries. Divide the late rows into two commits, compact between them in only one copy, and move the bound between their timestamps. Compare both copies with a single late commit at the same positions.

### Q10

**Where is [hash join memory](managed-hash-join-20261213.md) budgeted?**

Two extra build passes meant three executions of the direct Probe input, and its underlying Scan ran three times with one range and twelve with four.

[On one Omni runtime](omni-profile-resources-20261219.md#when-fewer-reads-took-longer), varying CPU and memory limits with up to four concurrent joins preserved pass and disk-use counters at each width, with no memory limit hits or OOM kills recorded. The test did not vary worker placement independently.

**Needed evidence** — Vary worker placement independently, holding build bytes and concurrent requests fixed. Check memory pressure and overlapping build intervals on the workers.

## Indexes and write costs

### Q13

**Which costs enter [index advice](query-advice-index-replacement-20261214.md)?**

On r6.1 we forced the same index before and after adding a stored column. A 12-row update scanned 24 rows before and 12 after. Its mutation count rose from 24 to 48.

In [five write mixes](omni-open-review-20261222.md#q13), the suggestion to add V appeared only with the original index. Replacing the index saved 0 to 192 mutations over coexistence depending on the mix. The advice did not reveal which write costs entered the decision.

In the [three-database comparison](omni-counterprobes-20261226.md#q13), the two active databases recorded 512 committed updates in total. Both matched the original seed at each checkpoint. The 24 unforced reads and 24 rolled-back updates all suggested storing V. The 24 forced reads gave no advice. Each improvement factor stayed constant within a database and probe type. The K database differed before the first history write. The checkpoints spanned about 29 seconds.

**Next test** — Choose a selectivity near the recommendation threshold. Rotate idle, K and V histories across independent databases over longer intervals. Compare each with its own baseline, check the raw advice subtree and measure backfill separately.

### Q14

**Which intermediate writes affect [mutation counts](mutation-count-managed-20261110.md)?**

Changing an indexed key from `a` to `b` and back cost 6 mutations through the Mutation API and 10 through DML. Two separate commits cost 10 either way. [The mixed case](update-index-mutation-counts-20261220.md) also cost 10. Both Omni builds matched managed Spanner on 1,024 commits. In 112 further triples on Omni LTS, a primary key read, an index read, or no read before commit gave the same total. A separate [Omni compaction control](update-index-mutation-counts-20261220.md#compaction-control) retained all 12 differences between the table and index signs after compaction.

Across 24 [nullable primary key writes](storage-probes-20261222.md#nullable-primary-keys) per Omni build and in the [managed replay](managed-observe-20261222.md#replaying-the-storage-suite), omitting `Bucket` cost 2 mutations and supplying explicit `NULL` cost 3 for the paired inserts and buffered writes. DML `INSERT` with `DEFAULT` and DML `UPDATE` with `Bucket IS NULL` also cost 3. Both ordinary and `HIDDEN` layouts agreed.

In [48 additional Omni sequences](omni-operator-controls-20261221.md#q14), supplying an unchanged key with the opposite zero sign and a changed integer cost six mutations on the unique index and nine on the plain index. The signed-zero difference persisted in 16 of 24 unique cases after a second update. Moving the key or writing only the floating-point column restored agreement.

[Managed Spanner and Omni](managed-integrity-20261222.md#q21) agreed on the costs of the sign change and key move through both write APIs. In a separate managed control the unique index cost six mutations whether the update supplied unchanged `K` or omitted it, yet the [sets of IDs at one timestamp](#q21) differed only when the update supplied `K`.

The [four update layouts](update-costs-20261224.md) matched across 480 standalone commits per target. A flag flip cost one additional mutation via the Mutation API compared with DML. The 114 reader and writer trials per target also matched on managed Spanner and arm64 Omni. Changes and reversals used separate commits, leaving the intermediate-write question open.

**Next test** — Keep the earlier Omni sequence of second updates separate. Compare those intermediate writes on managed Spanner before extending the count model to them.

### Q15

**Which [foreign key index names](fk-backing-index-resolution-20261118.md) can a tool rely on?**

Reversing constraint creation order preserved the shared index name in GoogleSQL and PostgreSQL. Hint resolution followed the live constraints.

On [managed Spanner](managed-observe-20261222.md#audit-reads-under-two-statistics-packages) and both Omni builds [forced reads of the backing index](storage-probes-20261222.md#descending-keys) read one row when the requested order matched the base primary key and ten in the opposite direction. The catalog listed only `TypeCode ASC`. This fits inherited suffix direction without proving the physical layout. For unhinted queries the original Omni builds used independently generated statistics. Switching packages on the same managed database changed v5 through v9 from backing index to base table. Both packages selected the index at v4. This test does not isolate which statistics caused the switch.

[Six manual packages per run](omni-scan-rechecks-20261222.md#repeated-statistics-packages) reproduced the unhinted switch even on unchanged data with no manual compaction. Switching back to the first package restored the FK index. The second package produced zero, one or two opposing-order base scans at v5 across six LTS runs. These path choices leave the name portability question open.

The [216 four-column cases](fk-key-permutations-20261221.md) matched across fresh managed and Omni schemas, including observed index names. The primary key prefix used to omit a child index can differ from the key order of a created index. A matching name in fresh schemas does not establish name stability across restores.

**Use now** — Predict key order separately from index naming. Resolve the physical name and sharing from the live catalog. Recheck prediction and hint resolution across fresh and restored schemas before treating names as portable.

### Q20

**Does reordering both lists of a composite foreign key preserve enforcement on populated tables?**

On [fresh Omni tables](fk-key-permutations-20261221.md#reordering-column-pairs), two matching inserts that failed with `INTERNAL` succeeded after reordering the FK lists together. An ordinary index on the same columns did not help. The column pairs and primary key stayed fixed.

[On populated Omni tables](omni-plan-questions-20261222.md#q20) and [on managed Spanner](managed-integrity-20261222.md#q20), both list orders specified the same column pairs. Across 24 attempts per engine, the original order admitted two unmatched rows and rejected two matching rows. The paired order agreed with the independent comparison in all twelve cases.

[With base rows fixed](managed-integrity-20261222.md#the-count-changed-with-the-constraint), the direct join count for an unmatched child went from 0 to 1 and back to 0 across `ADD` and `DROP`. Only the middle plan omitted the parent Scan. Check base values independently. On managed Spanner, deleting either incorrectly accepted child's parent candidate [returned `INTERNAL`](managed-integrity-20261222.md#a-separate-delete-after-validation).

**Hypothesis** — A positional comparison with the physical child key prefix fits the two validation errors in each parent layout. The observations do not identify the internal comparison.

In [December 24 Omni controls](omni-first-use-integrity-20261224.md#q20), the 32-case sweep on populated tables found that the original four-column FK declaration rejected logical match `(2, 3, 4, 1)` and accepted unmatched `(4, 1, 2, 3)` under child primary key `(CB, CC, CD, CA)` in both `ASC` and `DESC` leading order while rejecting `(3, 4, 1, 2)`. Reordering both lists together, using `PRIMARY KEY (Id)` with a separate managed child index, self-inverse swaps, and `NULL` controls all agreed, and on a three-key orphan `USE_UNENFORCED_FOREIGN_KEY=FALSE` prevented the `0/1/0` count jump only for the informational constraint while `NOT EXISTS` and both `LEFT` anti-joins detected the orphan in all 24 checks.

The [managed four-column comparison](managed-first-use-20261224.md#q20) reproduced all 32 validation outcomes. In both cases where validation admitted an unmatched child, the join count was one and a projection of both payload IDs returned no rows in the same snapshot. The 64 three-column controls also agreed across services. The informational-constraint hint left the enforced case unchanged. Check key pairs directly before relying on an eliminated join.

In [December 25 Omni controls](omni-boundary-controls-20261225.md#q20), adding the original declaration made the tested child inserts and replacements and parent inserts and deletes fail with `INTERNAL`, including a matching insert and the deletion of an unreferenced parent. Non-key parent updates and DML child deletes succeeded. The paired declaration and the `PRIMARY KEY (Id)` child enforced the declared pairs. After dropping the constraint, the four tested writes succeeded. With the unmatched child stored, the join count again rose from 0 to 1 after `ADD` while a projection of both IDs returned no rows.

The [managed write replay](managed-fk-writes-20261225.md) matched Omni on 256 of 258 write transaction outcomes and on all seven recorded fields of 74 pilot trials. The same standalone DML delete of the stored unmatched child returned `INTERNAL` from `ExecuteSql` on managed Spanner in both repeats and succeeded on Omni. The retained child explains all 18 post-write row differences. Reordering both column lists together without changing the declared pairs, or using `PRIMARY KEY (Id)` on the child, enforced the constraint in every tested write.

On managed Spanner the original layout had identical rows at all three checkpoints before `ADD`, after `ADD` and after `DROP`. The join count went from 0 to 1 and back to 0 while projecting both IDs always returned no rows. These were separate strong reads. On Omni the child had already been deleted by the third checkpoint. Both engines also returned a count of 1 with no projected rows in two pilot trials.

**Next test** — On both engines, use a fresh pair of tables for each delete under the original constraint, with no earlier write after `ADD`, and compare DML and mutation deletes of both the stored unmatched child and an absent child. A discrepancy on the first delete would rule out prior failed writes as a requirement. Then vary the child primary key order across the remaining four-column permutations to identify which declarations fail.

### Q21

**When do updates, projections and joins change results for signed zero?**

[Managed Spanner and Omni](managed-integrity-20261222.md#q21) returned different IDs through the table and covering index after 24 of 48 sign changes. Each comparison ran in a single read-only transaction. The index missed 12 IDs after flips to negative zero and returned 12 extra after flips to positive zero. The back join filtered on the index and returned the same IDs as the covering query.

Supplying unchanged `K` while flipping `V` left the old sign visible through both index types. When `W` also changed, this occurred only on the `UNIQUE` index. In [separate managed controls](managed-integrity-20261222.md#managed-controls), the optimizer chose an index without a hint and the same 24 differences appeared. Omitting `K` from 16 further `V,W` updates avoided the discrepancy on this fixture. For the unique index, both variants cost six mutations.

**Hypothesis** — Supplying an unchanged index key may enable a comparison that treats the two zero signs as equal. The plan and mutation count do not reveal which stored values were rewritten.

In [December 24 Omni controls](omni-first-use-integrity-20261224.md#q21), 22 of 32 after-write ID sets differed for `(K, J) STORING (V, W)`. Differences included updates supplying unchanged `K`, `J`, or both. Updating `V` alone and `REPLACE` agreed. Putting `V` in the index key produced 32 of 64 mismatches on the initial read before any update, and without indexes `V = @z AND IEEE_DIVIDE(1.0, V) < 0` returned no rows for `@z = +0.0` and rows `1, 2, 5` for `@z = -0.0` across `v1`, `v4`, `v5`, and `v9` while `ABS(V) = @z` and an `IF` guard returned `1, 5` for both signs.

In unindexed projection controls on `2026.r4-lts.3`, `SELECT Id, V, IEEE_DIVIDE(1.0, V) FROM Z WHERE V = @z` returned IDs `1, 2, 5` with the bind sign across all four tested versions. An unfiltered base scan at the same snapshot returned `-`, `+`, `-`. For `K = 77` without an equality on `V`, base and `STORING` paths preserved the signs while both key indexes returned `+0.0` for IDs `1` and `5`. Use an unfiltered base-table read as the sign control.

The [managed projection controls](managed-first-use-20261224.md#q21) reproduced the unindexed case for both bind signs and both predicate orders at v1, v4, v5 and v9. Testing the predicates separately and intersecting the IDs gave `1, 5`. Their conjunction gave none for positive zero and `1, 2, 5` for negative zero. This happens without writes after seeding. Keep equality-based substitution, sign changes visible on index-key reads and post-update stored-column discrepancies separate. The unchanged-key hypothesis above addresses only the last case.

[Joins on a floating-point column](managed-signed-join-20261225.md) exposed a separate problem on freshly inserted rows without secondary indexes. On each target, 33 pairs of queries tested opposite sides of an equality. Both queries in each pair had identical plan nodes apart from execution statistics and returned the same rows, although the expected ID pairs differed. At v4 the unhinted inner join tested only the left sign. At v5 it tested both. A forced apply join still changed at this boundary. Trace the sign expression to the input variable, even when it appears in a seek on the other table.

In 16 of 30 `PROFILE` deletes, the sign test on the right column removed the positive-zero match before the anti-join. ID 2 was then deleted along with ID 4, leaving `1, 3, 5` instead of `1, 2, 3, 5`. Managed Spanner and both Omni builds agreed. This fits substitution across equal join columns but does not explain the post-update differences above.

An outer sign filter also changes [set operations](sql-paper-controls-20261226.md#set-operations-over-signed-zeros) on managed Spanner and Omni. `{-0.0} EXCEPT DISTINCT {0.0}` is empty, but the same query under `WHERE IEEE_DIVIDE(1.0, F) < 0` returned `-0`. This fits a filter that runs on the input before equal zeros are matched. The plans were not compared.

[The right-side replay](managed-signed-right-20261226.md) matched on managed Spanner and both Omni builds across 2,896 `SELECT` cases. In the original equality join, 52 of 108 cases without negative zero in `R` appeared correct even though the plans tested both columns. With both zero signs in `R`, all 108 differed from the expected pairs. A seek on `R` can use `L.F` through a batch variable.

Adding `+ 0.0` to either join operand while testing the original column, using paired inequalities or filtering `R` before a `LIMIT` returned the expected pairs whenever accepted. The `IF` guard still failed in 112 of 216 right-side main cases. The [earlier `DELETE` findings](managed-signed-join-20261225.md) remain separate.

**Parked (low priority)** — The difference depends on distinguishing `-0.0` from `0.0`. Resume if a workload is affected or new evidence appears. The observations do not establish an internal optimizer rule or a general workaround.

**Next test when resumed** — Repeat at one read timestamp with typed `FLOAT32` parameters, comparisons wrapped in casts, and a `UNIQUE` index where the signs collide on the entire key. Check both the raw cells and their reciprocals. Compare DML and Mutation API updates separately. For joins, repeat the sign test on each side with larger tables, a secondary index on the join column and composite join keys.

## Predicate results

### Q22

**When can a NaN bound change which rows survive a negated range test?**

[Managed Spanner](managed-nan-bounds-20261227.md) preserved `NULL` for ID 1 and returned only IDs 2 and 3 under `NOT` across 144 PROFILE and 32 NORMAL pairs. Both [GoogleSQL reference builds](omni-counterprobes-20261226.md#local-reference-control) agreed on all 12 unhinted forms. On [Omni 2026.r6.3](omni-counterprobes-20261226.md#q22), ID 1 projected `FALSE` and survived `NOT` in 16 PROFILE pairs and 8 NORMAL pairs.

The difference required `BETWEEN` with a literal NaN at either end and `AUTO_PARAMETER` omitted or OFF in this grid. All four tested versions (v1, v5, v8, v9) showed it. With ON, a typed or computed NaN, or two comparisons, the engines agreed. NORMAL repeated the unhinted literal and parameter cases only. All PROFILE statements scanned three rows. [Both scalar lists](managed-nan-bounds-20261227.md#why-scan-totals-miss-the-difference) lost `$F` on Omni precisely in the 16 differing pairs. Managed retained it throughout.

**Hypothesis** — A simplification on Omni can discard the nullability of `F`. The [generated parameter maps](managed-nan-bounds-20261227.md#automatic-parameterization) matched across engines with ON. They do not identify which optimization produced the constant `false`.

The [earlier `NORMAL` control](sql-docs-controls-20261226.md#literal-nan-bounds-on-managed-spanner) shows that one literal NaN upper bound sufficed with a column on the other side. `F BETWEEN H AND CAST('nan' AS FLOAT64)` projected `FALSE` and kept ID 1 on arm64 Omni with the hint omitted at requested v1, v5, v8 and v9. Managed Spanner kept only IDs 2 and 3. That fixture seeded ID 1 with both `F` and `H` set to `NULL` and recorded no `PROFILE` plans.

**Next test** — Run `PROFILE` on the original `linux/amd64` Omni image with `AUTO_PARAMETER='OFF'` and a literal `NaN` bound. Bind just zero (`@zero = 0.0` as `FLOAT64`), then use a non-`NULL` column `H` beside a `NULL` input. Test NaN at both ends separately. Compare the projected values, IDs under `NOT` and scalar references with binding NaN alone and with two literals. Keep [signed zero](#q21) separate.
