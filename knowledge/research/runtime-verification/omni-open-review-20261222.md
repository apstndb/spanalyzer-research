---
type: Research Note
title: Which Omni tests can we retire from the next round?
description: An offline review of 786 saved Omni cases narrows the next tests for seek counts, split boundaries, statistics, index advice and scan histograms.
tags: [spanner-omni, googlesql, query-plan, profile, optimizer, scan, verification]
status: draft
sources:
  - id: seek
    resource: evidence/omni-open-review-20261222/seek.json
    title: Missing keys, hint ceilings and split boundaries
  - id: union
    resource: evidence/omni-open-review-20261222/union.json
    title: Distributed Union rows, target executions, calls and returned IDs
  - id: version
    resource: evidence/omni-open-review-20261222/version.json
    title: Effective optimizer version across seven query forms
  - id: timestamp
    resource: evidence/omni-open-review-20261222/timestamp.json
    title: Timestamp cutoffs and row counts across three key distributions
  - id: auto
    resource: evidence/omni-open-review-20261222/auto.json
    title: Submitted SQL, retained text and automatic parameter controls
  - id: advice
    resource: evidence/omni-open-review-20261222/advice.json
    title: Index advice, read counts and committed writes for five mixes
  - id: buckets
    resource: evidence/omni-open-review-20261222/buckets.json
    title: Scan histograms for current and historical reads
  - id: verify
    resource: evidence/omni-open-review-20261222/verify.py
    title: Offline replay of the nine saved case sets
---

# Which Omni tests can we retire from the next round?

We rechecked 786 saved cases for the [open questions](optimizer-open-questions.md) on 2026-12-22 JST. All nine sets used Spanner Omni `2026.r4-lts.3`, GoogleSQL, `linux/amd64`, image digest `sha256:d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab`. Cases include repeats, rejected requests, and statement batches. This review adds no new service runs, and findings apply only to the listed inputs and build.

Run `python3 -B verify.py` in the [evidence directory](evidence/omni-open-review-20261222/verify.py) with Python 3.10 or later to verify the matrices offline. Each JSON table lists its columns before its rows, and the input templates reconstruct the variants below.

## Q1

In [90 runs](evidence/omni-open-review-20261222/seek.json) at optimizer v9 with `SEEKABLE_KEY_SIZE=2`, we requested eight existing positions at `A=2`, optionally adding missing position 35 or 36 and up to three empty prefixes (4, 6, 8). The first cut was `(2, cut, 0)` with `cut` set to 34, 35, or 36. The remaining cuts were at 100 and 200.

Every run read the same eight rows. Total seeks equaled prefixes times positions, plus one when the list included the cut position. With four prefixes and nine positions including 35, totals were 36, 37, and 36. Moving the missing position to 36 moved the extra seek to cut 36. A missing position at the cut added one seek even with three empty prefixes.

## Q2

We [compared ten expressions](evidence/omni-open-review-20261222/seek.json) on a three-column primary key at v9, with `SEEKABLE_KEY_SIZE` omitted and with values from 0 to 4. The parameter, unit-input, and one-element `UNNEST` forms accepted widths through 1. The other seven accepted widths through 3. Rejected settings returned `InvalidArgument`.

Inside the batched join, precomputed `s.Pre` and `ABS(s.Val)` accepted the same widths, displayed widths of 0 and 2 respectively when the size hint was omitted, and both read ten rows. A displayed width of zero cannot predict the highest accepted hint or locate a physical seek.

## Q3

The [144 profiles](evidence/omni-open-review-20261222/seek.json) at v9 used `SEEKABLE_KEY_SIZE=0` on rows `(2,i,0)` for `i=0..400`. Each query requested four positions starting at `s` and four starting at `s+100` via `OR` or `IN UNNEST`, moving both intervals past a cut at position 200 (plus an unsplit run per layout).

All queries returned eight rows. The 34 profiles reading eight rows included every cut strictly inside the gap. When the second interval started at 200, cut `(2,200)` on a two-column key gave eight reads, whereas a three-column key gave 104 reads for each of `(2,200,-1)`, `(2,200,0)`, and `(2,200,1)`. The remaining 110 profiles, including those three-column boundary cases, read 104 rows. These counts cannot distinguish routing from clipping within a split.

## Q4 to Q6

The [270 profiles](evidence/omni-open-review-20261222/union.json) used v9, an explicit statistics package, 10,000 rows, eight cuts, three orders, five hint settings, and nine offsets, returning three rows per page. Within each order and offset, the same IDs returned across hints and repeats.

The numerator of `remote_server_calls` matched the execution count of the Distributed Union target. The denominator stayed at nine. In 54 profiles the union executed once more than its target, requiring target rows to be subtracted. In the other 216 profiles the union ran once. The remaining count depended on the parent operator.

| Parent | Remaining count |
| --- | --- |
| `Limit` | `3 + OFFSET` |
| `Sort Limit` | All target rows |
| `Minor Sort Limit` | 11 through offset 7, then 19 and 20 at offsets 8 and 9 |

At offset 5 with distributed merge off and extra parallelism on, 23 target rows yielded 46 union rows for a full sort and 34 for a minor sort. This reconciles the displayed counters. The physical merge and the step at offset 8 remain open.

## Q8

The [84 requests](evidence/omni-open-review-20261222/version.json) used tables P1 through P6 with `(Id INT64 NOT NULL, K INT64 NOT NULL) PRIMARY KEY (Id)` and `Id=K` from 1 to 5. Seven query forms each used one to six inputs with API-requested v5, repeated with a v5 statement hint.

Five forms, including repeated scans of one table and scans of distinct tables, first reported v4 at five inputs. Adding an unused CTE reading P6 shifted that threshold to four inputs, while reading from a CTE reported v4 even with one input. All 42 hinted cases reported v5. This pattern applies only to the tested SQL and does not establish a universal table limit or explain catalog views.

## Q9

In [48 profiles](evidence/omni-open-review-20261222/timestamp.json), we loaded 7,168 rows at commit `t1`, compacted, then inserted 1,024 rows at `t2` in a middle gap, tail, or every eighth key. Each table used `Id INT64` as its primary key, `Stamp TIMESTAMP` with commit timestamps enabled, and `V BYTES(1024)` storing 128 bytes per row. We ran v9 with an explicit package before and after final compaction.

All three layouts produced identical totals with a single Scan execution. For `Stamp > t1` and `Stamp > t2 - 1 microsecond`, 1,024 matches cost 1,024 reads with pushdown enabled before final compaction and 8,192 afterward. For `Stamp > t2`, zero matches cost zero reads with pushdown both times. Disabling pushdown gave 8,192 reads throughout. Late-row placement alone cannot explain partial reads here.

## Q12

The [42 attempts](evidence/omni-open-review-20261222/auto.json) at v9 used distinct SQL aliases to look up recorded text in `SPANNER_SYS.QUERY_STATS_TOP_MINUTE`. All eleven `LIKE` patterns retained their literals under `AUTO` and `OFF`, whereas `ON` showed an automatic string parameter and scanned all 10,002 keys. For `'p000%'`, both literal forms read only the 102 matches on the `STRING(40)` primary key `S`. Two keys ended in literal wildcard characters.

For a wildcard projection of `SPANNER_SYS.TXN_STATS_TOP_MINUTE`, only `ON` accepted literal `LIMIT 0` (recording a parameter), while all three modes accepted explicit `LIMIT @n` bound to zero. On a one-row table P with `Id=1`, only `ON` rejected the typed empty-array query. The three rejected attempts left no retained SQL statistics entry, so no replacement text can be inferred for them.

## Q13

With v5 and an explicit `ANALYZE` package per layout, [30 sequences](evidence/omni-open-review-20261222/advice.json) used 12,000 rows and four pairs of committed updates to twelve rows each. Let `x` be the number of pairs moving K away and back. The rest change and restore V. Each mix ran twice. Six profiles per sequence ran automatic read, forced read, and rolled-back DML before and after the writes in that order.

| Layout | Committed mutations | Automatic reads | Forced reads |
| --- | --- | --- | --- |
| Original `BigByK` | `192 + 48x` | 12,000 | 24 |
| Both indexes | `384 + 72x` | 12 | 24 |
| Replacement `BigByKV` storing V | `384 + 24x` | 12 | 12 |

The forced read used `BigByK` while it existed. In every mix, only the original layout drew suggestions to add V to `BigByK` on the automatic read and DML, while the forced read returned no suggestion. Replacement saved 192 mutation units over coexistence at `x=4` and none at `x=0`. These mutation counts come from `CommitStats`. We did not measure bytes or backfill cost. The advisor's cost model remains open.

## Q17

In [18 profiles](evidence/omni-open-review-20261222/buckets.json), we split 8,000 rows into four pairs of 999 and 1,001, compacted, narrowed V from 512 to 64 bytes, compacted again, and saved a timestamp. We paired reads at the saved timestamp with fresh strong reads at v9. We compared them before editing C on four keys per table, after the edits and after final compaction.

Every scan had eight executions and 18 samples. The sample count in `[1,4)` changed only for historical reads after final compaction. Four edits in one long interval lowered it from four to three, one edit per long interval lowered it to zero, and editing only short intervals left four. The number of touched long intervals predicted the change.

One model splits each unaffected long interval into 1,000 and 1, counts each affected one as 1,001 and 0, and adds the four short intervals and six zeros. It matches the counts, means, and displayed standard deviations. Aggregate statistics alone cannot identify which operation produced any individual sample.
