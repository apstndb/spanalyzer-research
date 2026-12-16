---
type: Research Note
title: When the same query reads differently on Spanner Omni
description: Tests of first use, timestamp pushdown, index moves and histogram changes at a fixed read timestamp on two single-server builds.
tags: [spanner-omni, profile, optimizer, compaction, split-points, timestamp]
status: draft
sources:
  - id: questions
    resource: optimizer-open-questions.md
    title: Current hypotheses and next tests
  - id: previous
    resource: omni-split-compaction-20261216.md
    title: Earlier tests of split timing and row width
  - id: images
    resource: evidence/major-compaction-20261216/runtimes.json
    title: Local image identities for LTS and r6.1
  - id: control
    resource: major-compaction-20261216.md
    title: Archived managed starting counters
  - id: inputs
    resource: evidence/omni-optimizer-counterprobes-20261217/templates.sql
    title: Schema, seed order and measured queries
  - id: checkpoints
    resource: evidence/omni-optimizer-counterprobes-20261217/runs.csv
    title: Per-run observation window, profile counts and statistics packages
  - id: samples
    resource: evidence/omni-optimizer-counterprobes-20261217/profile-excerpts.json
    title: Selected PROFILE fields and plan fingerprints
---

# When the same query reads differently on Spanner Omni

On December 17, 2026 (JST), we tested [four open questions](optimizer-open-questions.md) on single-server Spanner Omni `2026.r4-lts.3` and `2026.r6.1`. We explicitly selected optimizer version 9 and an `ANALYZE` package and checked both in every measured `PROFILE`. Each SQL text kept its public plan fingerprint within its run. We used the plans returned by `PROFILE` without separate `PLAN` calls. The counters alone cannot identify physical storage boundaries.

## Q7

**Does the first projection after restart determine later batched child reads?** With the first package (`P1`), both builds read 13,600 child rows for 16 results before restart and 726 after each of five restarts. Starting with IDs, starting with IDs and a 1,024-character column, or going straight to the reference query all gave 726. Disabling batching gave 16.

In `prime7`, the first queries on the four restarts used IDs, payload, payload and IDs on LTS and the opposite sequence on r6.1. On the fifth restart the reference query ran first. We measured the child Scan total and the `Number of Batches` on Distributed Cross Apply. With no matches the child read all 13,600 rows. For that miss with the ID projection and limit 16, the reported batch count rose from one to five on `P1`. The matching query needed just one reported batch both times. Neither counter tells us the internal batch size.

A restart did not reset every package. At the first restart, the matching ID query with limit 16 still read 13,600 on `P3` on both builds and on `P2` on r6.1. All three packages gave 726 from the second restart onward.

In `refresh7`, a new `ANALYZE` on unchanged data restored the higher count for the new package. In the same process, `P1` gave 726 and `P4` gave 13,600. Both kept their counts through a 48-second pause. Another restart reduced `P4` to 726, while the newest package `P6` still gave 13,600 after the next restart.

In `age7`, we left one package unused for 121 seconds after testing two others. On LTS we held back `P3` and on r6.1 we held back `P2`. Without a restart, the unused package gave 726 on its first measured access and both previously tested packages still gave 13,600. Creating an unrelated table preserved the difference. A fourth package still gave 13,600 after one restart and fell to 726 after the second. This reversal makes a fixed rule based on creation order alone less plausible. [Package order and sessions](evidence/omni-optimizer-counterprobes-20261217/batch-order.csv) give the actual measurement windows. [Batch counters](evidence/omni-optimizer-counterprobes-20261217/batches.csv) list the three limits 1, 4 and 16 in that order for `prime7`, and limit 16 elsewhere.

In [`text7`](evidence/omni-optimizer-counterprobes-20261217/first-use.csv) only `P1` ran the target early. `P2` ran the wide join, `P3` counted rows in the parent table and `P4` had no early query. After 121 seconds, the target and its whitespace and comment variants all read 13,600 on `P1` and `P2`, but 726 on `P3` and `P4`. Each variant had the same plan and ordered result prefixes. The difference persisted after unrelated DDL. The absence of a cache flag in the returned statistics does not establish a cache miss.

### Which earlier queries matter?

We assigned one early query to each package in [two further runs](evidence/omni-optimizer-counterprobes-20261217/exposure.csv). We created the packages in reverse order on r6.1. After a 121-second pause, two new sessions ran the same ordered join with `val=0` and `k=16` in opposite package orders. Each execution returned the same 16 rows in one reported batch.

In `arm7`, the target join, its unbatched version, the wide join, and even a count of parent rows with `G=@val` led to 13,600 child reads on the later join. Counting all parents, summing G, summing child costs for one parent, or skipping the early query led to 726. In particular, the two parent counts each scanned 800 rows. The later difference did not require an earlier join or the same SQL text.

In `pred7`, we compared filters that select exactly the same 32 parent rows because the seed sets `G=MOD(Id,25)`.

| Earlier operation on the parent | Computed count | Child rows read by the later join |
| --- | ---: | ---: |
| Filter on G with parameter 0, literal 0 or `G<1` | 32 | 13,600 |
| Filter on G with parameter 1 | 32 | 13,600 |
| Filter on G with parameter 25 | 0 | 13,600 |
| Filter on `MOD(Id,25)=0` | 32 | 726 |
| Filter on `Id<32` or `Id=0` | 32 or 1 | 726 |
| Compute `SUM(IF(G=0,1,0))` without a filter | 32 | 726 |
| No early query | — | 726 |

Both builds gave the same division. An early filter on G predicted the larger later scan in this set, even when the filter matched nothing. Computing the equality inside an aggregate did not. The table shows bound values for readability. The [templates](evidence/omni-optimizer-counterprobes-20261217/templates.sql) distinguish literals from parameters. These comparisons do not identify which internal state persisted.

## Q9

**Can one Scan execution skip part of a table without a key predicate?** Yes. In `one9`, we compacted 7,168 rows, filled 1,024 gaps and searched for timestamps later than the last initial wave. Setting the added rows to an old timestamp produced zero matches. Using their actual commit time produced 1,024. Both scans read 1,024 rows with timestamp pushdown enabled and 8,192 after compaction. Disabling pushdown gave 8,192 throughout this comparison. We added no split points. We counted one Scan execution in each of these profiles, which does not establish the number of physical blocks.

In `band9`, with four successive fills of 1, 16, 240 and 767 keys, a bound at the third commit selected 767 new rows and read all 1,024. On a separate table we changed the payload alone in the same four waves. At that bound, counting rows gave zero live and zero deleted reads. Requesting the payload length as well gave zero live and 1,024 deleted reads. We issued no `DELETE`.

The [timestamp sweep](evidence/omni-optimizer-counterprobes-20261217/timestamps.csv) also brackets the last payload-only write in `one9`. After compaction, strict `>` at its commit timestamp read zero. Moving the bound back one nanosecond or using `>=` read 8,192 on all eleven tables. All three predicates matched zero rows. The [anchors](evidence/omni-optimizer-counterprobes-20261217/anchors.csv) give the actual times. The labels `below`, `edge` and `incl` refer to that write. Before profiling, the driver checked that `SELECT @x` returned the supplied timestamp to the nanosecond. The archive retains the three bindings for `LagMiddle` after compaction.

### Which columns contribute to deleted reads?

In `touch9` we updated X for IDs 0–99, Y for 50–149 and then X again for 0–99. With the pre-update read timestamp as the strict lower bound, the query matched no rows. Reading X alone, Y alone or both counted 150 deleted reads. Rewriting the timestamp column to its original value on every update instead gave 150 live reads and zero deleted reads.

In `differ9`, we seeded two halves of the 4,096 rows in separate commits with one common timestamp value and varied the overlap between two 100-key writes. These [projection controls](evidence/omni-optimizer-counterprobes-20261217/projections.csv) use the same pre-update bound (`y1`, `current`, `base`). Each cell is **live / deleted**.

| Keys touched by X and Y | Timestamp column rewritten | Count alone or untouched Z | X, Y or both |
| --- | --- | ---: | ---: |
| Identical | Neither | 0 / 0 | 0 / 100 |
| 50 in common | Neither | 0 / 0 | 0 / 150 |
| Disjoint ranges, adjacent or separated | Neither | 0 / 0 | 0 / 200 |
| Disjoint | Only with X or only with Y | 100 / 100 | 100 / 100 |
| Disjoint | Both | 200 / 0 | 200 / 0 |

The Y ranges begin at 0, 50, 100 or 3,900. The final two rows use 100. When only X or only Y was restamped (`MixedT` or `ReverseT`), even the count alone included deleted reads. The set of keys changed in the projected column cannot explain these results.

## Q16

**Do identical final rows and a matching plan predict the work of an index scan?** The answer depended on which counter we compared. The equality on `A` always read 20 live entries. It counted between zero and 9,980 deleted entries.

| History before the read | A = 0 | B = 2 | A >= 0 | Ordered page |
| --- | ---: | ---: | ---: | ---: |
| Direct final load | 0 | 0 | 0 | 0 |
| Original to final | 4,980 | 5,000 | 19,920 | 9,980 |
| Original through intermediate to final | 9,980 | 9,980 | 39,920 | 19,960 |
| Compact at intermediate, then move to final | 5,000 | 4,980 | 20,000 | 9,980 |

A simple calculation reproduced the [deleted counts](evidence/omni-optimizer-counterprobes-20261217/indexes.csv) across 13 loads. Start with the assignment visible at the last compaction or at insertion. For each primary key, take distinct index values seen since then, remove the current value and count the rest that meet the predicate. The page count here equaled the sum of the two equality counts. Returning to an earlier assignment and repeating the same move did not increase the counts. Compaction after the final move brought all four deleted counts to zero while the old snapshot still returned 5,000 matches on the original assignment.

The [SQL templates](evidence/omni-optimizer-counterprobes-20261217/templates.sql) define the original, intermediate and final assignments as O, D and F. In `ind16` we repeated OF three times, reversed the write order, compacted before updating, and added the F and ODF controls. In `cycle16`, `simple`, `via`, `same`, `finaltwice`, `prior` and `cycle` follow OF, ODF, ODODF, OFOF, OD|F and OD|ODF. A bar marks an intermediate compaction. Before any compaction, `same` repeats the O and D assignments and `finaltwice` repeats O and F.

We recreated the table and indexes under the same names and pinned one package per database. [Observation times](evidence/omni-optimizer-counterprobes-20261217/load-windows.csv) include server timestamps for the original snapshot and final commit. Compare `commit_logged` with the three PROFILE times on the client clock. The two clocks can disagree by milliseconds.

With a single move, the [plan and result prefixes](evidence/omni-optimizer-counterprobes-20261217/index-digests.csv) and starting counters matched the earlier managed [index](evidence/major-compaction-20261216/history.csv) and [page](evidence/major-compaction-20261216/page.csv) observations for database A. This comparison cannot predict when managed Spanner stops counting deleted entries.

## Q17

**Can the histogram change for the same read timestamp?** Yes. We widened a payload from 64 to 512 bytes and read the old snapshot before and after compaction. Both reads returned 64 bytes per row. The count in the `1–4` bucket of the automatic scan fell from four to zero. The reverse experiment left the old wide snapshot at zero and gave four on the new narrow snapshot. Neither the requested width alone nor the widest readable version explains both results.

In this test eight ranges alternated between 999 and 1,001 rows. Each automatic scan had eight executions, 8,000 live reads and 18 histogram samples. Forcing `ROW` or `BATCH` gave nine samples. The [histograms](evidence/omni-optimizer-counterprobes-20261217/histograms.csv) encode each bucket as `lower_bound=count`. The `forced` column combines the two forced methods only after checking that they agreed. The excerpts show both methods separately for `WidePastThin` at the old timestamp after compaction. A missing bucket contributes no samples to this sum. An absent histogram gives no count.

In `triple17` we tried all eight sequences of three widths, using `N` for 64 and `W` for 512 bytes. In `WNN`, we held the middle read timestamp fixed. The small bucket contained zero observations after the first narrowing, four after compaction, four after rewriting the same narrow bytes and zero after the next compaction.

In `hold17`, we varied only the last step after narrowing. Rewriting the same bytes, changing them at the same length, or changing only the unrelated integer C each brought the **middle** snapshot's count back to zero after compaction. Without another write the count stayed at four. The latest snapshot still gave four in all four cases. Compaction alone was insufficient. A new value of the payload was unnecessary.

In `spot17`, after the same narrowing we changed C in **one row per selected 1,001-row range**. Before compaction the middle snapshot still had four small samples. After compaction we saw the following pattern.

| Long ranges touched | 0 | 1 | 2 | 3 | 4 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Samples in 1–4 at the middle timestamp | 4 | 3 | 2 | 1 | 0 |
| Samples in 0–1 at the middle timestamp | 6 | 7 | 8 | 9 | 10 |
| Samples in 1–4 at the latest timestamp | 4 | 4 | 4 | 4 | 4 |

Updating the first, middle or last row of one long range, or all 1,001 rows, gave the same three small samples. Touching only the four short ranges left four. The means, standard deviations and buckets fit a model where a touched long range contributes 1,001 and zero instead of 1,000 and one at the middle timestamp. The totals cannot identify individual storage calls. In a 999-row range the two candidate distributions coincide, so a change there could be invisible.

## Reproduce and check

Use the [SQL and load sequences](evidence/omni-optimizer-counterprobes-20261217/templates.sql) with the two [image IDs](evidence/major-compaction-20261216/runtimes.json). Each [run](evidence/omni-optimizer-counterprobes-20261217/runs.csv) used a new local container and multiplexed sessions. We waited for each compaction operation to succeed. Historical reads returned the requested timestamps.

We collected 25,856 profiles, including 7,590 at exact read timestamps. The [paired comparisons](evidence/omni-optimizer-counterprobes-20261217/paired.csv) match by experiment, stage, and case, using package creation position in the first four Q7 tests and the early query in the last two. We left 16 profiles per build unpaired because the initial projection or package order was intentionally different. All 12,912 pairs shared plan, result and result-type digests. The compared counters differed in 96 pairs, all in Q7. In `prime7` all 48 differences were on `P2` at the first restart only. For the matching ID query at limit 16, LTS read 726 child rows and r6.1 read 13,600 on that package. In `age7`, `P2` and `P3` each accounted for 24 differences when we reversed which one was held back. The tests varied order between builds, so these differences do not establish a build effect.

For Q7 we compared child reads and reported batch counts where available, and scan counts for the early controls. For Q9 and Q16 we compared live and deleted reads. For Q17 we compared executions, counts by bucket, mean and standard deviation at 8,000 live reads. The comparison excludes elapsed time.

Plan fingerprints use SHA-256 of the deterministic protobuf after removing node execution statistics and any nonempty query advice. `ordered16` uses compact JSON rows in order. `result16` and `row_digest` use sorted deterministic protobuf rows with each byte length prefixed as four big-endian bytes. The suffixes 12 and 16 denote hexadecimal prefix lengths.

Run the [offline verifier](evidence/omni-optimizer-counterprobes-20261217/verify.py) with `python3 evidence/omni-optimizer-counterprobes-20261217/verify.py` from this note's directory. The check recomputes the index predictions and [per-build hashes](evidence/omni-optimizer-counterprobes-20261217/summary-hashes.csv) and compares selected [PROFILE fields](evidence/omni-optimizer-counterprobes-20261217/profile-excerpts.json) with the recorded observations. It uses no live service. The compact files cannot reconstruct every RPC.
