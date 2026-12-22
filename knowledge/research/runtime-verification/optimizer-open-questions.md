---
type: Research Note
title: Open questions about Spanner query plans and execution
description: What the current evidence leaves unresolved about Spanner optimizer choices, distributed execution, counters and write costs, and how to test each question.
tags: [spanner-omni, managed-spanner, query-plan, profile, optimizer, research-questions]
status: draft
sources:
  - id: storage-probes
    resource: storage-probes-20261222.md
    title: Index access, scan boundaries and writes on two Omni builds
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

Keep question IDs and links stable. When evidence changes, link the dated run, revise the question, and replace the next test. When a question closes, keep its ID with a link to the answer. Give new questions unused IDs.

- [Work across splits](#work-across-splits) — [Q4 dispatch](#q4), [Q5 union rows](#q5), [Q6 local sorts](#q6), [Q17 histogram samples](#q17), [Q18 child end times](#q18), [Q19 latency](#q19)
- [Plans and runtime state](#plans-and-runtime-state) — [Q7 batching](#q7), [Q8 effective version](#q8), [Q11 bindings](#q11), [Q12 automatic parameters](#q12), [Q16 managed comparisons](#q16)
- [Seek and scan boundaries](#seek-and-scan-boundaries) — [Q1 missing keys](#q1), [Q2 hint limits](#q2), [Q3 clipping](#q3), [Q9 timestamps](#q9), [Q10 hash joins](#q10)
- [Indexes and write costs](#indexes-and-write-costs) — [Q13 advice](#q13), [Q14 mutation counts](#q14), [Q15 foreign keys](#q15)

## Work across splits

### Q4

**Which operations account for the gap between the two parts of `remote_server_calls`?**

For an ordered `LIMIT 1` over 32 ranges, the second value was 5 with `USE_ADDITIONAL_PARALLELISM` omitted and 32 with either explicit setting.

The [field audit](profile-statistics.md#dispatch) reconciled both parts with the plan. Sum the positive callers' `remote_calls.total` for the denominator and the execution counts of their `subquery_cluster_node` targets for the numerator. One query yielded `6/8` with just one caller execution. The counters leave the physical meaning of the two unpaired calls open.

**Next test** — Move the last required row across a split boundary, and compare the reported number with ranges scheduled, started, and cancelled if a trace exposes them.

### Q5

**Whose rows does Distributed Union count?**

With `LIMIT 10 OFFSET 5`, distributed merge disabled and extra parallelism enabled, 52 local candidates produced 104 reported union rows across 12 executions and ten final rows.

**Next test** — Capture sender and receiver counts separately as the page size changes. Check whether their sum explains the union counter across both merge settings.

### Q6

**Where do local candidates first meet, and when can a range stop early?**

All 2,016 ordinary `Local Sort Limit` profiles matched the sum of `min(eligible rows, LIMIT + OFFSET)` across ranges. In 260 of 1,008 `Minor Sort Limit` profiles the local output fell short of that sum. For one page, local output varied from 35 to 52 rows across 72 profiles. The [union count](#q5) adjusted for local output stayed at 21. This estimate does not locate the physical merge.

In [ordered reads](storage-probes-20261222.md#ordered-reads), `Minor Sort Limit` read 501 or 1,001 rows on two Omni builds. With `Flag` it read 513 or 1,013. Moving the next visited group across gaps left the first page at 513. This fits looking for one eligible row in the following group. The [access path](#q2) can also skip ineligible keys. Neither observation locates a physical merge.

Across 96 matched `LIMIT 1` ordered-read pairs per build (v4 through v9) on `AscSeries` and `DescSeries`, aligned scans read 1, 7, or 13 rows without a sort. Whole-table `GroupId ASC` with opposite `Seq` order read 501 rows with two `Minor Sort Limit` nodes. Descending `GroupId` or opposite fixed-group `Seq` order read 10,000 or 500 rows with `Sort Limit` (two nodes on v5 with a fixed `GroupId`, `Flag = TRUE`, and opposite `Seq` order). These local Omni measurements do not establish physical scan direction.

**Next test** — Move the last required group across a split, then vary server placement independently. Check whether local output changes for the same demand at the receiver.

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

**Next test** — Edit four keys in one long interval, then one key in each of four intervals on a fresh copy. Compare the same snapshot and bucket counts to distinguish edited intervals from edit count.

### Q18

**When does a child record its end after its parent?**

In the [timing experiment](omni-node-clocks-20261217.md#when-the-child-ends-later), a 64-row input produced a late child for `LIMIT 64` and none for `LIMIT 65` on one range. Work after the last consumed row widened the gap, which fits deferred finalization. In the split tests some children ended later even with positive call counts, including one `32/32` case.

**Next test** — Delay a consumer while keeping its input and placement fixed. Compare the last output, the last request for more input and cleanup if an execution trace distinguishes them.

### Q19

**Which intervals contribute to a node's cumulative latency?**

The [fixed-plan comparison](omni-node-clocks-20261217.md#latency-and-the-node-window) changed only the hash input length. At eight executions, Scan latency shifted from above the observed time window to below it. A sum over active intervals could include overlap while excluding consumer work, and the endpoints do not reveal either quantity.

**Next test** — Vary the number of simultaneously active ranges independently of the number of executions. Compare the summed durations from a worker trace against `latency.total` and the first-to-last window.

## Plans and runtime state

### Q7

**Which state changes batched reads under the same public plan?**

The first study associated package selection with different scan totals under the same plan, without identifying internal batch sizes. Package creation order and server state could also matter. In the follow-up, reads or batch counts changed after the first restart in three of four runs with the same package pinned for each comparison. One `LIMIT 16` query read 13,600 child rows before restart and 726 after. Changing sessions alone left reads and batch counts unchanged in all 2,520 pairs.

The [compaction controls](major-compaction-20261216.md#other-controls-and-limits) kept the batched child scan at 13,600 rows with limit 16 on managed and one Omni database. The other Omni database stayed at 726.

In the [first-use tests](omni-optimizer-counterprobes-20261217.md#q7), starting with the payload, IDs alone or the target query itself gave 726 child reads after restart with the first package. The third package still gave 13,600 on both builds at the first restart and 726 at the second. In another run, a package unused for 121 seconds gave 726 without a restart. Both packages used earlier still gave 13,600. We reversed which of two adjacent packages was held back on the second build.

On both builds, an early count with a filter on G led to 13,600 child reads even when that filter matched no parent rows. An equivalent filter on `MOD(Id,25)` led to 726. Both filters at zero select the same 32 parents in this fixture. Computing the equality inside an aggregate without filtering also led to 726. The later joins all returned the same 16 rows in one reported batch.

**Next test** — Add a column H with the same values as G. Cross early filters on G and H with later joins filtering on G and H. If the effect follows the column rather than the table, only matching columns should give the larger scan.

### Q8

**What triggers a [v5 request to run as v4](omni-optimizer-controls-20261212.md)?**

Even without a CTE, adding a fifth `MIN(K)` arm under an outer `MIN` switched an API v5 request to v4. A v5 statement hint kept both `UNION ALL` queries at v5.

[Managed Spanner and three Omni builds](catalog-projections-20261219.md#requested-and-reported-v5) reproduced the split without an explicit CTE on the same 51 views. The default and API v5 reported v4. A v5 statement hint reported v5, including when the API also requested v5. With a bound zero, each view had identical visible nodes after removing execution statistics across all six requests, even API v9. On managed Spanner, `LIMIT 1` and all four automatic parameter settings preserved the split in their respective controls. Internal view definitions and the decision point remain unknown.

A [fifth arm with an empty input](omni-open-controls-20261220.md#q8) still changed API v5 to v4 while leaving four scans and 20 rows scanned. A Unit Relation survived in the plan.

**Next test** — Replace the fifth aggregate with a typed NULL, then remove its arm entirely. Compare the reported version and surviving operators at equal scan counts.

### Q11

**Where are plan variables bound when a name has no matching child link?**

In 1,558 distinct node arrays, no child-link name had two definitions in one plan, yet 379 `$` reference occurrences lacked an exact match.

The [paired stored-digest plans](omni-predicate-options-20261219.md#two-ways-to-carry-the-digest) give two paths for the same six pairs. H13 exposes `v5.Batch.PartDigest` on Create Batch. H14 exposes `v2.Batch` pointing to `$v1` and `v1.PartDigest` on Compute Struct. The second pattern alone cannot cover both. Both plans use Create Batch, but their BatchScan nodes report different scan methods (`Batch` for H13 and `Row` for H14).

In [two correlated arrays](omni-open-controls-20261220.md#q11), swapping projection order switched the tables under `struct.PartC` and `struct_1.PartC`. The predicate on the left table followed its scan across both positions.

**Next test** — Replace one array with a scalar aggregate. Check which links still identify the outer bindings and whether the other array keeps its field names.

### Q12

**How does `AUTO_PARAMETER=AUTO` choose which literals to replace?**

Switching statistics packages preserved recorded SQL and rows scanned across 64 comparisons. PLAN hashes differed in 48 pairs, with the observed changes confined to variable names and their descriptions. The [prefix match](seek-type-function-atlas-20261202.md) `S LIKE 'p000%'` scanned 100 rows under `AUTO` and 10,000 under `ON`.

In [the catalog controls](catalog-projections-20261219.md#automatic-parameters-on-managed-spanner), `AUTO` preserved the 19 literal-zero failures on managed Spanner. Under `ON` those wildcard queries passed, but a typed empty array failed even with `LIMIT 1`. Acceptance alone does not identify which literal was parameterized.

**Next test** — Check whether the two queries appear in query statistics under `AUTO` and `ON` and compare the recorded SQL where available. For the prefix test, vary length and escaping one at a time and compare recorded SQL, split bounds, and reads separately.

### Q16

**When can Omni predict managed scan work?**

Single-server Omni r6.1 matched all 60 archived managed result digests and effective versions. Scan totals matched in 53 of 60 cases, down from 54 in the [original comparison](managed-optimizer-replay-20261213.md#does-the-choice-survive-another-analyze). The six earlier differences persisted, and only setting 2 (`page_literal`, v9) changed. Omni package A matched the 40 live rows scanned on managed. A fresh package built at the same point yielded 4,858 live rows scanned, as earlier packages B, C, and D had. These totals exclude deleted rows. The same seven differences persisted in both execution orders after restart and after adding splits to `BigT`.

The [compaction replay](major-compaction-20261216.md#deleted-entries-and-historical-reads) separated current scan work from snapshot availability. A managed index read stopped counting 4,980 deleted rows while its old snapshot still returned 5,000 matches. The page query still had plan-dependent differences across the engines.

On both Omni builds a [separate index test](omni-split-compaction-20261216.md) took the equality from one to four Scan executions and preserved the total number of deleted entries. Only the Omni tests varied these index points.

The [independent loads](omni-optimizer-counterprobes-20261217.md#q16) matched the archived managed starting counters, plan prefixes and result prefixes for the single move. Across 13 Omni loads, counting distinct obsolete index entries since the last compaction or insert reproduced all four deleted counters. Repeating the same moves added no further entries. This prediction concerns the initial work and leaves the timing of its disappearance open.

[Two Omni builds](omni-deleted-rows-20261220.md) reported 40,000, 0, 0, then 40,000 in `deleted_rows_scanned` at one fixed read timestamp while returning the same 100 visible rows and plan per path. The relevant writes varied by indexed columns and by ranges at compaction, and we have not repeated this sequence on managed Spanner.

In the [logical delete controls](storage-probes-20261222.md#logical-deletes), both Omni builds counted 9,000 deleted rows on the null equality and `NULL_FILTERED` token paths before compaction and zero afterward. Restricting the time range to survivors avoided all deleted rows on the first path only. The two leading predicates differ, and the managed comparison remains open.

**Next test** — Repeat the moves on the same table object in disjoint key ranges. Leave one copy idle and sample another at fixed intervals without manual compaction. If the counts fall, check that the old snapshots still return their original rows. On managed Spanner, replay the fixed-time test across two compactions on both access paths.

## Seek and scan boundaries

### Q1

**Why can a missing key at a split add a seek?**

Requesting eight existing keys and one missing key (35) gave 9, 10 and 9 seeks with the cut at 34, 35 and 36 respectively.

**Next test** — Keep the cut at 35 and add one empty [leading prefix](seek-count-prefix-units-20261129.md) at a time. Repeat with the cut at 34 to isolate the cost of exhausting a prefix.

### Q2

**What sets the hint ceiling, and what work remains at width zero?**

On a three-column key, the highest accepted `SEEKABLE_KEY_SIZE` was 1, 1 and 3 for one, two and three scalar equalities. Correlated inputs allowed 3 throughout, even when the displayed width was zero.

On both Omni builds the [ordered disjunction](storage-probes-20261222.md#ordered-reads) read 1,103 rows at width 0 and 899 at width 2 for `@first=103` and `OFFSET 500`. Width 1 read 1,103 rows on both sides of v7 even though the condition moved from `Scan` to `Filter Scan`. At width 0 the plan retained a `Split Range` and omitted `Seek Count`.

**Next test** — Move the same calculation across the join boundary and compare the accepted hint with the displayed width. Establishing physical positioning would require storage-level evidence.

### Q3

**Which layer clips a disjoint range?**

At width 0 or 1, a cut inside the gap reduced reads from 230 to 8 for `OR` and `IN UNNEST`. An equivalent `IF` still read 230.

**Next test** — Move the gap across fixed split points. Determine whether each range receives clipped bounds or applies them locally.

### Q9

**What unit can a [Timestamp Condition](timestamp-condition-20261207.md) skip?**

The same 1,024 matches cost 4,224 reads when clustered and 33,792 when striped. Even with zero matches, changing when the split points were created changed the scan totals after three payload-only writes.

In the [one-microsecond test](major-compaction-20261216.md#where-the-timestamp-boundary-moved), a payload-only update changed the post-compaction scan boundary even though all visible timestamps stayed earlier. Counts alone do not establish the physical pruning unit.

In the [distribution test](major-compaction-20261216.md#other-effects-of-compaction), the first set of payload writes sometimes increased reads before compaction. The next two sets changed the observed scan total only after each call. What accounts for the difference on the first set?

In the [Omni split timing test](omni-split-compaction-20261216.md), two payload writes left all visible timestamps unchanged. A strict bound at the first write scanned 33,792, 4,224 or 1,056 rows in one, eight or 32 equal ranges after compaction. Isolating each write in a one-key range reduced that figure to one. Adding the same points after compaction changed the number of Scan executions immediately, but the scan total fell only after another compaction.

The [single-execution tests](omni-optimizer-counterprobes-20261217.md#q9) produced a partial scan without a key predicate or manual split points. After filling gaps in 7,168 compacted rows, the same bound read 1,024 rows with zero or 1,024 matches. It read all 8,192 after compaction. Payload-only updates could raise the deleted counter even when there were no SQL deletes.

In [two interleaved writes](omni-open-controls-20261220.md#q9), 1,024 matches cost 1,024 reads only after compaction between commits and before final compaction, with pushdown on. Reading the payload left those counts unchanged. With a strict lower bound at the second commit, pushdown reduced the scan to zero in all four stages.

**Next test** — Keep the two commit sizes and cutoffs fixed. Fill one contiguous gap, then compare it with evenly spaced gaps before and after the final compaction.

### Q10

**Where is [hash join memory](managed-hash-join-20261213.md) budgeted?**

Two extra build passes meant three executions of the direct Probe input, and its underlying Scan ran three times with one range and twelve with four.

[On one Omni runtime](omni-profile-resources-20261219.md#when-fewer-reads-took-longer), varying CPU and memory limits with up to four concurrent joins preserved pass and disk-use counters at each width, with no memory limit hits or OOM kills recorded. The test did not vary worker placement independently.

**Next test** — Vary worker placement independently, holding build bytes and concurrent requests fixed. Check actual memory pressure and overlapping build intervals.

## Indexes and write costs

### Q13

**Which costs enter [index advice](query-advice-index-replacement-20261214.md)?**

On r6.1 we forced the same index before and after adding a stored column. A 12-row update scanned 24 rows before and 12 after. Its mutation count rose from 24 to 48.

**Next test** — Vary the write mix at a fixed read workload and measure backfill, coexistence, and steady state separately.

### Q14

**Which intermediate writes affect [mutation counts](mutation-count-managed-20261110.md)?**

Changing an indexed key from `a` to `b` and back cost 6 mutations through the Mutation API and 10 through DML. Two separate commits cost 10 either way. [The mixed case](update-index-mutation-counts-20261220.md) also cost 10. Both Omni builds matched managed Spanner on 1,024 commits. In 112 further triples on Omni LTS, a primary key read, an index read, or no read before commit gave the same total. A separate [Omni compaction control](update-index-mutation-counts-20261220.md#compaction-control) retained all 12 differences between the table and index signs after compaction.

Across 24 [nullable primary key writes](storage-probes-20261222.md#nullable-primary-keys) per Omni build, omitting `Bucket` cost 2 mutations and supplying explicit `NULL` cost 3 for the paired inserts and buffered writes. DML `INSERT` with `DEFAULT` and DML `UPDATE` with `Bucket IS NULL` also cost 3. Both ordinary and `HIDDEN` layouts agreed.

**Next test** — On managed Spanner, compare `UNIQUE` and ordinary indexes with the key supplied unchanged and only one of three stored values changed. Flip the sign of zero in a stored column, then compare table and covering index reciprocals at the same read timestamp.

### Q15

**Which [foreign key index names](fk-backing-index-resolution-20261118.md) can a tool rely on?**

Reversing constraint creation order preserved the shared index name in GoogleSQL and PostgreSQL. Hint resolution followed the live constraints.

On both Omni builds [forced reads of the backing index](storage-probes-20261222.md#descending-keys) read one row when the requested order matched the base primary key and ten in the opposite direction. The catalog listed only `TypeCode ASC`. This fits inherited suffix direction without proving the physical layout. Unhinted v5 and v9 plans differed by build and independently generated statistics.

**Next test** — Compare a restored schema with a fresh one and check the catalog before assuming the name is portable.
