---
type: Research Note
title: Open questions about Spanner query plans and execution
description: What the current evidence leaves unresolved about Spanner optimizer choices, distributed execution, counters and write costs, and how to test each question.
tags: [spanner-omni, managed-spanner, query-plan, profile, optimizer, research-questions]
status: draft
sources:
  - id: baseline
    resource: optimizer-open-questions-20261215.md
    title: Original split and batching experiments
  - id: controls
    resource: evidence/optimizer-counterprobes-20261215/observations.json
    title: Follow-up observations by question and runtime
---

# Open questions about Spanner query plans and execution

Use this page to choose the next experiment. The [original study](optimizer-open-questions-20261215.md) records the first tests. The [follow-up observations](evidence/optimizer-counterprobes-20261215/observations.json) summarize 42 local runs on single-server Spanner Omni 2026.r4-lts.3 or 2026.r6.1 by question ID. The offline verifier covers the original study. The follow-up probes and their local source manifest are outside the repository. [Q16](#q16) uses saved managed results. A missing counter is distinct from a reported zero.

Keep question IDs and links stable. When evidence changes, link the dated run, revise the question, and replace the next test. When a question closes, keep its ID with a link to the answer. Give new questions unused IDs.

- [Work across splits](#work-across-splits) — [Q4 dispatch](#q4), [Q5 union rows](#q5), [Q6 local sorts](#q6), [Q17 histogram samples](#q17)
- [Plans and runtime state](#plans-and-runtime-state) — [Q7 batching](#q7), [Q8 effective version](#q8), [Q11 bindings](#q11), [Q12 automatic parameters](#q12), [Q16 managed comparisons](#q16)
- [Seek and scan boundaries](#seek-and-scan-boundaries) — [Q1 missing keys](#q1), [Q2 hint limits](#q2), [Q3 clipping](#q3), [Q9 timestamps](#q9), [Q10 hash joins](#q10)
- [Indexes and write costs](#indexes-and-write-costs) — [Q13 advice](#q13), [Q14 mutation counts](#q14), [Q15 foreign keys](#q15)

## Work across splits

### Q4

**What does the second number in `remote_server_calls` count?**

For an ordered `LIMIT 1` over 32 ranges, the second value was 5 with `USE_ADDITIONAL_PARALLELISM` omitted and 32 with either explicit setting.

**Next test** — Move the last required row across a split boundary, and compare the reported number with ranges scheduled, started, and cancelled if a trace exposes them.

### Q5

**Whose rows does Distributed Union count?**

With `LIMIT 10 OFFSET 5`, distributed merge disabled and extra parallelism enabled, 52 local candidates produced 104 reported union rows across 12 executions and ten final rows.

**Next test** — Capture sender and receiver counts separately as the page size changes. Check whether their sum explains the union counter across both merge settings.

### Q6

**Where do local candidates first meet, and when can a range stop early?**

All 2,016 ordinary `Local Sort Limit` profiles matched the sum of `min(eligible rows, LIMIT + OFFSET)` across ranges. In 260 of 1,008 `Minor Sort Limit` profiles the local output fell short of that sum. For one page, local output varied from 35 to 52 rows across 72 profiles. The [union count](#q5) adjusted for local output stayed at 21. This estimate does not locate the physical merge.

**Next test** — Move the last required group across a split, then vary server placement independently. Check whether local output changes for the same demand at the receiver.

### Q17

**What contributes one observation to a Scan histogram?**

With `USE_ADDITIONAL_PARALLELISM=TRUE` over 65,536 rows in 32 ranges, individual runs on both builds reproduced 33 Scan executions and 35 `scanned_rows` samples at `remote_server_calls=32/32`, while other r6.1 runs gave 32 executions and 33 samples. In one LTS run, 257 rows within one manual range gave `0/0`, two executions, and three samples. Omitting the hint gave one execution and no histogram for that interval.

**Next test** — Reload the same keys in a different order and check whether the inferred boundary moves. Track empty ranges, samples with value zero and omitted histograms separately.

## Plans and runtime state

### Q7

**Which state changes batched reads under the same public plan?**

The first study associated package selection with different scan totals under the same plan, without identifying internal batch sizes. Package creation order and server state could also matter. In the follow-up, reads or batch counts changed after the first restart in three of four runs with the same package pinned for each comparison. One `LIMIT 16` query read 13,600 child rows before restart and 726 after. Changing sessions alone left reads and batch counts unchanged in all 2,520 pairs.

**Next test** — After separate restarts, run a narrow or a wide projection first. Then issue the same query with identical bindings and statistics to test whether the first execution influences later batches.

### Q8

**What triggers a [v5 request to run as v4](omni-optimizer-controls-20261212.md)?**

Even without a CTE, adding a fifth `MIN(K)` arm under an outer `MIN` switched an API v5 request to v4. A v5 statement hint kept both `UNION ALL` queries at v5.

**Next test** — Compare equivalent rewrites with the same reference counts to test whether the optimizer decides before or after simplification.

### Q11

**Where are plan variables bound when a name has no matching child link?**

In 1,558 distinct node arrays, no child-link name had two definitions in one plan, yet 379 `$` reference occurrences lacked an exact match.

**Next test** — Trace [outer references](seek-boundary-controls-20261211.md) through typed links across sibling branches and repeat after a join rewrite.

### Q12

**How does `AUTO_PARAMETER=AUTO` choose which literals to replace?**

Switching statistics packages preserved recorded SQL and rows scanned across 64 comparisons. PLAN hashes differed in 48 pairs, with the observed changes confined to variable names and their descriptions. The [prefix match](seek-type-function-atlas-20261202.md) `S LIKE 'p000%'` scanned 100 rows under `AUTO` and 10,000 under `ON`.

**Next test** — Vary prefix length and escaping one at a time, and compare recorded SQL, split bounds, and reads separately.

### Q16

**When can Omni predict managed scan work?**

Single-server Omni r6.1 matched all 60 archived managed result digests and effective versions. Scan totals matched in 53 of 60 cases, down from 54 in the [original comparison](managed-optimizer-replay-20261213.md#does-the-choice-survive-another-analyze). The six earlier differences persisted, and only setting 2 (`page_literal`, v9) changed. Omni package A matched the 40 live rows scanned on managed. A fresh package built at the same point yielded 4,858 live rows scanned, as earlier packages B, C, and D had. These totals exclude deleted rows. The same seven differences persisted in both execution orders after restart and after adding splits to `BigT`.

**Next test** — Repeat setting 2 across independently built packages on the same Omni data. Compare the other six cases scan by scan with matched statistics build points and split layouts.

## Seek and scan boundaries

### Q1

**Why can a missing key at a split add a seek?**

Requesting eight existing keys and one missing key (35) gave 9, 10 and 9 seeks with the cut at 34, 35 and 36 respectively.

**Next test** — Keep the cut at 35 and add one empty [leading prefix](seek-count-prefix-units-20261129.md) at a time. Repeat with the cut at 34 to isolate the cost of exhausting a prefix.

### Q2

**What sets the hint ceiling, and what work remains at width zero?**

On a three-column key, the highest accepted `SEEKABLE_KEY_SIZE` was 1, 1 and 3 for one, two and three scalar equalities. Correlated inputs allowed 3 throughout, even when the displayed width was zero.

**Next test** — Move the same calculation across the join boundary and compare the accepted hint with the displayed width. Establishing physical positioning would require storage-level evidence.

### Q3

**Which layer clips a disjoint range?**

At width 0 or 1, a cut inside the gap reduced reads from 230 to 8 for `OR` and `IN UNNEST`. An equivalent `IF` still read 230.

**Next test** — Move the gap across fixed split points. Determine whether each range receives clipped bounds or applies them locally.

### Q9

**What unit can a [Timestamp Condition](timestamp-condition-20261207.md) skip?**

The same 1,024 matches cost 4,224 reads when clustered and 33,792 when striped. Even with zero matches, changing when the split points were created changed the scan totals after three payload-only writes.

**Next test** — Hold split points fixed and repeat after a confirmed storage rewrite. Test pruning below the minimum only when the plan shows a Timestamp Condition.

### Q10

**Where is [hash join memory](managed-hash-join-20261213.md) budgeted?**

Two extra build passes meant three executions of the direct Probe input, and its underlying Scan ran three times with one range and twelve with four.

**Next test** — Hold build bytes fixed and vary concurrent joins and worker placement independently.

## Indexes and write costs

### Q13

**Which costs enter [index advice](query-advice-index-replacement-20261214.md)?**

On r6.1 we forced the same index before and after adding a stored column. A 12-row update scanned 24 rows before and 12 after. Its mutation count rose from 24 to 48.

**Next test** — Vary the write mix at a fixed read workload and measure backfill, coexistence, and steady state separately.

### Q14

**Which intermediate writes affect [mutation counts](mutation-count-managed-20261110.md)?**

Changing an indexed key from `a` to `b` and back in one transaction cost six mutations through the Mutation API and ten through DML. Two commits cost ten either way.

**Next test** — Compare a DML change followed by a buffered reversal with each API alone, and check whether reading the DML change before commit affects the total.

### Q15

**Which [foreign key index names](fk-backing-index-resolution-20261118.md) can a tool rely on?**

Reversing constraint creation order preserved the shared index name in GoogleSQL and PostgreSQL. Hint resolution followed the live constraints.

**Next test** — Compare a restored schema with a fresh one and check the catalog before assuming the name is portable.
