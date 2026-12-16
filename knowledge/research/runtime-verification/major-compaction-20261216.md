---
type: Research Note
title: What changes after major compaction?
description: Pinned GoogleSQL profiles distinguish deleted index entries from readable snapshots and locate a timestamp pruning boundary at a payload write time with microsecond and nanosecond probes.
tags: [managed-spanner, spanner-omni, googlesql, profile, compaction, timestamp]
status: draft
sources:
  - id: current
    resource: evidence/major-compaction-20261216/history.csv
    title: Current reads with and without index history
  - id: boundary
    resource: evidence/major-compaction-20261216/threshold.csv
    title: Timestamp predicates, commits and scan totals
  - id: operations
    resource: evidence/major-compaction-20261216/operations.csv
    title: Completed compaction operations
  - id: retention
    resource: evidence/major-compaction-20261216/retention.csv
    title: Version retention and sampled earliest times
  - id: samples
    resource: evidence/major-compaction-20261216/plan-excerpts.json
    title: Selected managed Scan counters and conditions
  - id: precise
    resource: evidence/major-compaction-20261216/precision.csv
    title: Submicrosecond parameter and scan checks
  - id: guard
    resource: https://docs.cloud.google.com/spanner/docs/reference/standard-sql/query-syntax
    title: Statement hint for timestamp predicate pushdown
  - id: locality
    resource: https://docs.cloud.google.com/spanner/docs/sql-best-practices
    title: Keeping data on SSD for timestamp queries
  - id: managed
    resource: https://docs.cloud.google.com/spanner/docs/manual-data-compaction
    title: Manually trigger major compaction in a Spanner database
  - id: omni
    resource: https://docs.cloud.google.com/spanner-omni/major-compaction
    title: Manually trigger major compaction in a Spanner Omni database
  - id: versions
    resource: https://docs.cloud.google.com/spanner/docs/pitr
    title: Point-in-time recovery
---

# What changes after major compaction?

A managed Spanner index query matched 20 rows before and after major compaction. Its `PROFILE` stopped counting 4,980 deleted rows, yet the old snapshot still returned 5,000 matches. In the timestamp test, scan work went up. A query that matched nothing read 4,224 rows it used to skip.

These observations address [Q16](optimizer-open-questions.md#q16) and [Q9](optimizer-open-questions.md#q9). We tested managed Spanner Enterprise and single-server Omni 2026.r4-lts.3 and 2026.r6.1 on December 16 JST. For the workload profiles we specified optimizer version 9 and an `analyze_*` statistics package through GoogleSQL query options. We checked both values in the `PROFILE` response. Separate range checks only measured Scan executions. We waited for the operation returned by `CALL compact_all()` to finish successfully before each post-compaction measurement. [Managed Spanner](https://docs.cloud.google.com/spanner/docs/manual-data-compaction) also runs background compactions. The control database received no manual call during the paired comparison.

## Deleted entries and historical reads

The first managed measurement of `HistoryT` in database B already showed zero deleted rows before any manual call. Database A showed 4,980 for the same equality. A zero count alone cannot identify when or why scan work changed.

To get a measurable baseline we repeated the writes in fresh `ReplayT` tables, with both indexes present during the updates. Each database kept its original analysis package, which predated `ReplayT`. We measured immediately after writing, again just before the call and after B finished. The table shows query-level `deleted_rows_scanned`. Live rows are `rows_scanned`. The aggregate itself returns one result row.

| Forced index and predicate | Live rows throughout | A before → after B's call | B before → after | Omni treated table, both builds |
| --- | ---: | ---: | ---: | ---: |
| ByA, `A=0` | 20 | 4,980 → 4,980 | 4,980 → 0 | 4,980 → 0 |
| ByB, `B=2` | 20 | 5,000 → 5,000 | 5,000 → 0 | 5,000 → 0 |
| ByA, `A>=0` | 20,000 | 19,920 → 19,920 | 19,920 → 0 | 19,920 → 0 |

The starting counts have a simple check. Each equality originally matched 5,000 keys. All 20 final `A=0` keys belonged to the original set. None of the 20 final `B=2` keys did. Across the table, 80 rows kept their original A value. These set differences explain 4,980, 5,000 and 19,920 displaced entries in this seed. They cannot predict how many a later scan will count.

Each literal and bound query kept its plan and result fingerprints across the intervention. Both managed paths, `_BASE_TABLE` and `ReplayTByA`, returned 5,000 at the requested pre-update timestamp. Omni used the original `HistoryT` tables. The indexes built after the update and the directly seeded controls started at zero. See [profiles](evidence/major-compaction-20261216/history.csv) and [exact reads](evidence/major-compaction-20261216/snapshots.csv).

### What the retention boundary did and did not predict

The current read was sometimes variable even before the call. At about 58 minutes in database A, the `A=0` probe with `Id>=@lo` reported 0 then 4,980 deleted rows less than seven seconds apart. It returned 20 each time, with identical parameters, plan and statistics package. The literal probe followed the same pattern. In the [profile groups](evidence/major-compaction-20261216/history.csv), slash-separated counters preserve the sample order. The [individual samples](evidence/major-compaction-20261216/variation.csv) include the check times. The observations leave the reason for the variation open.

For the retention check, `before` and `after` refer to two commits on **the same table**, immediately before and after the key updates. At those exact timestamps, `A=0` matched **5,000 and 20** rows respectively. Each successful read echoed the requested timestamp. Both access paths agreed.

| Database and retention | Timing relative to the window | Just before | After completion |
| --- | --- | --- | --- |
| Managed A, 1 h | First handle 19 s after the later snapshot left the window | 5,000 and 20 | 5,000 and 20 |
| Managed A, 1 h, second call | Handle 16 min 29 s after that boundary | 5,000 and 20 | Both failed |
| Managed B, 2 h, early call | Both snapshots still within the window | 5,000 and 20 | 5,000 and 20 |
| Omni r6.1, 1 h, timing replay | First handle 18 s after the later snapshot left the window | 5,000 and 20 | 5,000 and 20 |
| Omni r6.1, 1 h, timing replay, second call | Handle 16 min 28 s after that boundary | Both already failed | Both failed |
| Omni r6.1, 1 h, two databases on one server | First calls roughly 2 and 4 min past the boundary | 5,000 and 20 | Both failed in each database |
| Omni r6.1, 2 h | Both snapshots still within the window | 5,000 and 20 | 5,000 and 20 |

Failure here means `FAILED_PRECONDITION` for the historical read. The compaction operations succeeded. The two historical timestamps were earlier than the reported `earliest_version_time` in A even before the first call. [PITR](https://docs.cloud.google.com/spanner/docs/pitr) describes the supported recovery window. An older read that happens to succeed does not extend that window. A later rejection says nothing about physical erasure.

After the first call near the one-hour boundary, the three current index queries reported zero deleted rows on both managed A and the Omni timing replay. Both snapshots were still readable. On the same Omni database the reads still succeeded 4 min 20 s past the boundary and already failed at 16 min 20 s, before the second call. Managed A still allowed both reads at 16 min 29 s, just before its own second call. Neither timing is a reliable grace period.

In a separate r6.1 trial we checked three databases on the same server after each call. Both old snapshots in `agingtwo` remained readable after compaction of `agingone` (stage `compactOne`) and `longer` (`compactLong`). Both reads failed after the call on `agingtwo` itself (`compactTwo`). The approximate start times in this trial use the completion time minus the recorded elapsed time.

Database B provided a within-database control. At the start of one call, the two `HistoryT` snapshots had been outside the 2 h window for more than two minutes. Both `ReplayT` snapshots were still inside the window when that call completed. Immediately before the call, both tables returned 5,000 and 20. Afterward both paths failed for `HistoryT` and still returned 5,000 and 20 for `ReplayT`.

About 35 s after the later `ReplayT` timestamp left the 2 h window, both `ReplayT` snapshots were still readable. At about 12 min 54 s past that boundary, both reads failed **before** the next manual call. Throughout these checks the current `A=0` query kept returning 20 matches and reporting zero deleted rows on both tables. This brackets a change in snapshot availability without identifying a trigger.

The [retention settings](evidence/major-compaction-20261216/retention.csv), [per-path outcomes](evidence/major-compaction-20261216/snapshots.csv) and [completed operations](evidence/major-compaction-20261216/operations.csv) use UTC. Elapsed time above uses the later commit plus the configured retention interval. The managed handle time is when the client received the operation name. The time at which the storage engine selected its input is unknown.

## Where the timestamp boundary moved

Let `T` be the **commit timestamp returned by the write**. Updating only `Payload` left `CommitTs` unchanged. Every cell below gives rows scanned at three lower bounds in order, **T − 1 µs, T, T + 1 µs**. Each probe covers 4,224 keys. Pushdown was enabled.

The [statement hint reference](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/query-syntax) describes its use with age-based storage policies. The [SQL best practices](https://docs.cloud.google.com/spanner/docs/sql-best-practices) give conditions for limiting reads to SSD, including writing the projected columns together with the timestamp. Our tables had no tiered storage policy. We deliberately updated the payload separately. We measured the presence of the condition and the work reported by Scan. We did not measure SSD or HDD I/O.

| Intervention | Before, `>` | Before, `>=` | After, `>` | After, `>=` |
| --- | --- | --- | --- | --- |
| Change payload, rewrite identical bytes or `SET Payload=Payload` | 0 / 0 / 0 | 0 / 0 / 0 | 4,224 / 0 / 0 | 4,224 / 4,224 / 0 |
| Set `CommitTs` to the commit timestamp | 1 / 0 / 0 | 1 / 1 / 0 | 4,224 / 0 / 0 | 4,224 / 4,224 / 0 |
| Set, reinsert or overwrite with a timestamp in 2001 | 1 / 0 / 0 | 1 / 1 / 0 | 4,224 / 0 / 0 | 4,224 / 4,224 / 0 |
| Delete, write then delete, or leave untouched | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

Only the commit timestamp update matched. It contributed one row when the bound was earlier than T or when the bound was T and the operator was `>=`. Pushdown off read all 4,224 live rows or 4,223 after deletion. The two projections agreed on live rows scanned. Repeating compaction preserved the boundary.

A rule based solely on the maximum visible `CommitTs` cannot explain the payload and backdating controls. A conservative upper bound incorporating write times is consistent with the scans. The experiment does not reveal a physical block size, the stored metadata or when older bytes are reclaimed.

### A deleted-row counter without a DELETE

Four fresh tables had 4,224 rows each. We never deleted from them. For the three payload interventions, both projections scanned zero live rows just before compaction with `CommitTs > T − 1 µs`. The projection that also read `Payload` counted **one deleted row**. The count alone reported zero. The untouched table reported zero with either projection. After compaction the three modified tables read 4,224 live rows and counted zero deleted rows. All four tables still had zero matches.

The [fresh-table control](evidence/major-compaction-20261216/no-delete.csv) repeated the measurements with table and projection order reversed. Query-level `deleted_rows_scanned` agreed with `Scan.executionStats.deleted_rows.total`. A value of one does not establish that there was a SQL `DELETE` or a delete mutation. Conversely, before compaction a delete alone reported zero with pushdown enabled and one with pushdown off. Writing and then deleting the same key reported one in both modes.

### What the plan showed

For the managed payload write, the [plan excerpts and Scan totals](evidence/major-compaction-20261216/plan-excerpts.json) show how the enabled query accounted for the extra work. This excerpt abbreviates the timestamp guard for the ordinary values we tested. Both profiles used the same plan and binding.

```text
CommitTs > @x, @x = T - 1 us             Before   After
Distributed Union    Split Range           Id in [0, 4223]
  ...
  Filter Scan        Residual Condition    $CommitTs > @x
    Scan U           Seek Condition        Id in [0, 4223]
                     Timestamp Condition   $CommitTs >= TIMESTAMP_ADD(@x, 1, NANOSECOND)
                     Seek Count                 1       1
                     scanned_rows               0   4,224
                     deleted_rows               1       0
                     filtered_rows              0   4,224
                     rows                       0       0
```

For `>=` the timestamp test used the parameter directly. With the hint disabled the plan retained the residual predicate and omitted the Timestamp Condition.

On managed and both Omni builds the [nanosecond follow-up](evidence/major-compaction-20261216/precision.csv) used 13 offsets from −1,000 through +1,000 ns after compaction. We checked each TIMESTAMP parameter by reading it back with `SELECT @x`. At **T − 1 ns, T, T + 1 ns**, strict comparison read **4,224 / 0 / 0**, inclusive comparison **4,224 / 4,224 / 0**. The payload-only table always had zero matches. For the untouched table we set T to its maximum visible timestamp. With either hint setting, 128 rows matched when the bound was earlier than T or when it equaled T with `>=`. All other bounds matched zero rows. Disabling pushdown read 4,224 in every case. This tests the precision of a [TIMESTAMP bound](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types#timestamp_type). It does not establish nanosecond spacing between commits.

### Did the scan boundary survive the loss of an old snapshot?

On managed B and both Omni builds, we paired current `PROFILE` scans with two [historical payload reads](evidence/major-compaction-20261216/age-snapshots.csv) on `ChangeP` ID 14. One requested the last seed commit, when that row held its original bytes, and the other requested the payload update commit `T`. We compared the returned bytes against the deterministic payloads for seeds `14` and `33806`. The current row kept its original `CommitTs` and its new payload throughout.

| Time of the check | Managed B | Omni LTS.3 | Omni r6.1 |
| --- | --- | --- | --- |
| T + 1 h 37 min 34 s | Both readable | Both readable | Both readable |
| T + 2 h 16 min 30 s, before the next call | Both readable | Both readable | Both failed |
| After the call | Both failed | Both failed | Both failed |

The [current scan results](evidence/major-compaction-20261216/age-threshold.csv) stayed the same across all three checks, including after timestamped reads could no longer access the old versions. For `CommitTs > T − 1 µs`, every modified table scanned 4,224 rows and matched none, whereas `CommitTs > T` scanned zero rows. With pushdown enabled, the untouched control reported zero rows scanned at every stage. These measurements cannot tell us where the old bytes were stored or predict when a snapshot will become unreadable.

### Six and eight ranges

[Pairwise checks](evidence/major-compaction-20261216/matched.csv) matched the scan counts, deleted counts, results, Timestamp Condition presence and plan fingerprints for all 864 cases on managed Spanner and Omni r6.1 with eight ranges. The r4 LTS.3 build also matched all 864. The same comparisons passed for the six-range layout, giving 1,728 profiles per engine. We also compared both managed layouts directly. [Threshold measurements](evidence/major-compaction-20261216/threshold.csv) group 12 profiles per row, covering both projections and hint settings at all three offsets. The two enabled projections and then the two disabled projections appear in that order in `plans12`, count first in each pair.

On this run the managed trial allowed one new point per minute and five active user split points. We first placed points at multiples 1 through 5 of 4,224. The last range spanned the remaining 12,672 keys. After expiring the first two marks we added multiples 6 and 7. At adjacent IDs just left of, across and just right of each boundary, Scan execution counts were 1, 2 and 1. The preceding full scan reported eight executions. All seven boundaries still gave 1, 2 and 1 at the end of the backdating run and at both ends of the later four-update test, even though the catalog listed no active point at those checks. The [boundary records](evidence/major-compaction-20261216/boundaries.csv) give separate times for the full scan and the adjacent-key checks. These observations support comparing the eight scan ranges while leaving physical placement open.

### The same six ranges, created at different times

On both Omni builds, we loaded two tables with 6,000 rows apiece. The first table had all five split points placed before the load, while the second started with two. We updated the payload at ID `2011`, placed the remaining three split points on the second table, and then updated IDs `3011` and `11`. Each write shared a commit timestamp across the two tables, and both reported six `Scan` executions when profiled.

Using `CommitTs > @x` with the last seed timestamp matched zero visible rows. Before compaction, `Scan` reported **3,000 live rows and no deleted rows** on the first table and **2,000 live rows and one deleted row** on the second. The 1,000-row difference was confined to IDs `3000` through `3999`. After compaction, both reported 3,000 live and zero deleted rows scanned. With pushdown disabled, both read 6,000 rows throughout. This [timing comparison](evidence/major-compaction-20261216/timing.csv) holds the final range boundaries fixed and does not isolate internal storage changes that accompanied the split.

For a separate Omni study we changed the number of ranges, the time at which we placed split points and the order of the writes. See [split points and major compaction](omni-split-compaction-20261216.md) for the comparisons and their limits.

## Other effects of compaction

The [page query](evidence/major-compaction-20261216/page.csv) returned the same ten IDs across engines. Managed scanned 40 live rows on `HistoryT` for both forms. The Omni control scanned 40 for the literal and 4,858 for the parameter, while the treated Omni database scanned 4,858 for both. These plan differences already existed before compaction. Across all three tables, only 12 of 48 [page comparisons](evidence/major-compaction-20261216/comparisons.csv) per build matched on scan count. A shared result or optimizer version does not establish the same plan.

For the [distribution test](evidence/major-compaction-20261216/layout.csv), the final 1,024 IDs or every 33rd ID starting at zero received the newest timestamp. We inserted the other IDs in ascending groups of 1,024, then the newest group together. Reading the newest 1,024 rows scanned 4,224 when clustered and 33,792 when striped. A strict bound at the maximum matched no rows. We then rewrote only the payload of IDs `1,4224,18000`, then `2,8400,33000`, then `3,8460`, compacting after each set. The zero-match query read 12,672, 16,896 and 21,120 rows after the three calls on both layouts. Two empty-result controls scanned all 33,792 rows. A predicate below the minimum lacked a Timestamp Condition. An interval ending just before the minimum had one.

In `layout.csv`, `base` precedes all three updates. Each pair of stages records the scan after an update, first before compaction and then after it. The pairs in order are `dirty` → `packed`, `again` → `packed2` and `write` → `packed3`. Omni also sampled `restart` after the second compaction and before the third update.

Only the first set of writes sometimes increased the scan **before** compaction. With pushdown enabled or left at its default, the zero-match query read zero rows on managed and 12,672 on both Omni builds immediately after the first striped update. On clustered data it already read 12,672 on all three. On [three fresh reloads in managed B](evidence/major-compaction-20261216/retest.csv) in striped, clustered, striped order, the same query read 12,672 immediately after the first update, after 12 seconds and after compaction. Why the first striped run differed remains open.

After the second and third updates, the pre-compaction scans still read 12,672 and 16,896 rows respectively on every tested layout and engine. Managed reused `U` sequentially. Omni used separate tables written together, so the table names alone change the plan hash. Excluding the Omni-only restart stage, 208 of 210 scan counts matched per build.

In a [separate sequence](evidence/major-compaction-20261216/crossover.csv), we updated one payload at a time in windows 1, 5, 2 and 4. We then probed all eight windows using the original maximum timestamp. The scan total stayed unchanged for the first 12 seconds after each write, then rose by exactly 4,224 after each compaction. Each increment came from the newly touched window. It persisted after another 12 seconds. The 168 comparable profiles on each Omni build matched the managed counts. The stage `both` names the corresponding Omni step. Only B received this treatment on managed.

### Other controls and limits

The [operator controls](evidence/major-compaction-20261216/controls.csv) compare the managed run with the treated Omni database. The table key was `(A, Pos, M)`. The query fixed `A=2` and requested nine positions, including `Pos=35`, which had no rows. With `SEEKABLE_KEY_SIZE=2`, adding split points at `(2,35,3)`, `(2,35,5)` and `(2,35,7)` changed the count from 9 to 12 seeks. With `M=5` it stayed at 9. Compaction did not change either count. `SEEKABLE_KEY_SIZE=3` without a predicate on `M` returned `INVALID_ARGUMENT`. The separate disjoint-range predicate read 424 rows at size 0 and 12 at size 2. With batching on, the child scan read 13,600 rows at limits 16 and 19, compared with 427 at limit 19 with batching off. The other Omni database showed 726 and 749 with batching on, so this is a comparison of specific runs.

The [uneven-range test](evidence/major-compaction-20261216/histogram.csv) used all seven internal boundaries on Omni. For the full interval, eight Scan executions had nine `scanned_rows` histogram samples. A single range with 257 rows produced one execution and omitted the histogram. Those results held before and after compaction with the hint omitted and with explicit `ROW` and `BATCH`. Even the full interval specified `Id>=0 AND Id<2532`. Without a hint, the plan reported `scan_method=Row` on both Omni builds and managed Spanner. The [unbounded scans on Omni](omni-split-compaction-20261216.md#does-compaction-alone-explain-the-histogram) used `Automatic` for a different query. The three plan fingerprints are in batch, row, omitted order.

The managed trial reported a limit of 20 split point operations in the preceding day. Its uneven-range test used three internal boundaries, with four executions and five samples on the full interval. We restricted the additional split experiments to Omni. Managed server restarts and simultaneous two-database crossover measurements with matched layouts remain untested.

## Reproduction

Use only dedicated disposable databases. Compaction affects the entire database. The [SQL templates](evidence/major-compaction-20261216/recipes.sql) and [offline checks](evidence/major-compaction-20261216/verify.py) separate database work from evidence validation.

1. Create `HistoryT`, `DirectT` and `RebuiltT`. For IDs 0 through 19,999, set `V=3*Id` and `Pad` to 512 copies of `x`. Write in ascending groups of 2,000. Initially set both keys to `Id % 4`, then assign `A=Id % 1000` and `B=(7*Id+3) % 1000` in the same batch sizes. Record the commit times of the last insert and last update. Seed `DirectT` with final values only. Build both `RebuiltT` indexes after the updates. Run `ANALYZE` and pin its package. Repeat counts with literal zero and INT64 parameter `lo=0`. Use exact read timestamps for snapshots and verify the returned timestamp. For the immediate replay repeat the indexed writes on a new table in each database.
2. Load `U` in 33 ascending batches of 1,024 IDs from zero. Use the commit timestamp sentinel and 512 bytes from Python `random.Random(id).randbytes(512)`. Check the range layout, analyze, pin and compact once before the interventions. In each series use row `4224*j+14` in ranges `j=0..4`. Range 5 is untouched and uses range 0's T.
3. In the first series change the payload using seed `id+33792`, rewrite the original payload, run the DML self-assignment, delete the row and update only `CommitTs` to the commit timestamp, respectively. Use a separate commit for each action.
4. On fresh data set the timestamp to `2001-01-01T00:00:00Z`, delete then reinsert with that value, change payload then delete, write a current timestamp then overwrite with the old value, and write a current timestamp then delete. Use the last surviving write time or the write immediately before deletion. Managed runs cleared and reseeded the table between series. Omni used separate databases.
5. Run the two projections before the next call, after it and after one further call. Each series has 6 actions × 2 operators × 3 offsets × 2 projections × 2 hint values × 3 stages = 432 profiles. Record query counters and check the `Timestamp Condition` child link independently. Hash the deterministic protobuf QueryPlan after removing execution stats and nonempty query advice. Serialize each result row deterministically, sort the byte strings and hash their concatenation with a four-byte big-endian length before each row. Check page order separately. CSV fingerprints are abbreviated SHA-256 values.
6. For the four fresh tables, insert 4,224 rows into each, sharing each commit across the four tables. The first four commits have 1,024 rows per table and the last has 128. Analyze and compact. In separate commits change `ChangeP` ID 14 to payload seed 33,806, rewrite the identical bytes in `SameP` and self-assign `SelfP`. Use the `ChangeP` write time for the untouched `PlainP` control. Repeat each projection in reverse order before and after the next compaction. The nanosecond check uses the actual maximum for `PlainP` instead. Bind the 13 offsets in the templates and repeat in reverse order.
7. For retention, record `GetDatabase.earliest_version_time` before the reads, the old and new commit timestamps, operation receipt and completion. Test both access paths immediately before and after each manual call. The trial started at 1 h for both databases. We raised B to 2 h after the first sample. Omni's longer-retention fixture started at 2 h. Check the operation status with `GetOperation`. Require `done`, `CompactDatabaseMetadata` and no error. For the three-database Omni control, sample all three before the calls and after each one in order, first `agingone`, then `longer`, then `agingtwo`. Do not infer a retention cutoff from elapsed time alone.
8. To correlate scans and old values, use 2 h retention on the same four fresh tables. The four manual calls on managed B returned operation handles approximately 42, 1,740, 4,658 and 5,515 seconds after the `ChangeP` payload update. Repeat those offsets on Omni. Begin measurements 5,854 and 8,190 seconds after the update, then repeat after one more call. Check the old bytes and the current row immediately before and after each measurement series. Use each write's own timestamp and the `ChangeP` write time for `PlainP`. The five offsets are −1,000, −1, 0, +1 and +1,000 ns. Each group of 40 profiles covers two operators, two projections and both hint settings. The `plans12` field lists the `>` plans followed by `>=`, enabled before disabled and count before sum.

The [runtime identities](evidence/major-compaction-20261216/runtimes.json) map `lts` and `r61` to the local image IDs. The same file counts successful workload responses with both the requested version and statistics package. The comparison and the additional Omni split trials are separate. Counts include repetitions and exclude setup and the separate `U` boundary checks. In the threshold evidence, `managed` is the six-range run and `eight-managed` the eight-range run. The Omni six-range runs use the prefix `six-`. All offset triples run from earlier to later. `deleted_on_sum`, for example, records deleted rows with pushdown enabled for the projection including the payload length.

Run `python3 evidence/major-compaction-20261216/verify.py` from this note's directory. All evidence times are UTC.
