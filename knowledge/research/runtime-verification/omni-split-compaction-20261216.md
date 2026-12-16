---
type: Research Note
title: Split points and major compaction on Spanner Omni
description: Measurements with the same logical rows separate split registration, Scan executions, timestamp pruning and deleted index entries on two single-server Omni builds.
tags: [spanner-omni, googlesql, timestamp, split-points, compaction, profile]
status: draft
sources:
  - id: images
    resource: evidence/major-compaction-20261216/runtimes.json
    title: Pinned local image IDs
  - id: ranges
    resource: evidence/omni-split-compaction-20261216/range-scans.csv
    title: Whole-table profiles after two payload updates
  - id: positions
    resource: evidence/omni-split-compaction-20261216/range-windows.csv
    title: Localized probes across 32 windows
  - id: shifted
    resource: evidence/omni-split-compaction-20261216/move-scans.csv
    title: Profiles on the same table before and after adding points
  - id: idx
    resource: evidence/omni-split-compaction-20261216/index-cuts.csv
    title: Secondary index cuts with explicit and implicit primary key columns
  - id: order
    resource: evidence/omni-split-compaction-20261216/index-order.csv
    title: Boundary checks around two restarts
  - id: samples
    resource: evidence/omni-split-compaction-20261216/sample-counts.csv
    title: Scan counters with fixed data and increasing fanout
  - id: ranked
    resource: evidence/omni-split-compaction-20261216/rank-scans.csv
    title: Ranked scan samples before and after compaction
  - id: widths
    resource: evidence/omni-split-compaction-20261216/shape-scans.csv
    title: Comparison of eight schemas and row widths
  - id: placement
    resource: evidence/omni-split-compaction-20261216/mix-scans.csv
    title: Unprojected bytes distributed within and across ranges
  - id: bands
    resource: evidence/omni-split-compaction-20261216/bands-scans.csv
    title: Individual ranges around 1,000 rows
  - id: shifts
    resource: evidence/omni-split-compaction-20261216/edge-scans.csv
    title: One-key shifts and reversible payload rewrites
  - id: projection
    resource: evidence/omni-split-compaction-20261216/projection-scans.csv
    title: Payload visibility and Scan distributions for three projections
  - id: expiry
    resource: evidence/omni-split-compaction-20261216/expiry-keys.csv
    title: Equality and adjacent-key probes after expiration
  - id: empty
    resource: evidence/omni-split-compaction-20261216/admin-keys.csv
    title: Minimal request pairs without user data
  - id: admin-expiry
    resource: evidence/omni-split-compaction-20261216/admin-expiry.csv
    title: Repeated catalog checks with a previously unseen table key
  - id: api
    resource: https://docs.cloud.google.com/spanner/docs/reference/rest/v1/projects.instances.databases/addSplitPoints
    title: Database Admin AddSplitPoints
  - id: docs
    resource: https://docs.cloud.google.com/spanner-omni/create-split-points
    title: Create and manage Spanner Omni database split points
  - id: splitkeys
    resource: https://docs.cloud.google.com/spanner/docs/create-manage-split-points
    title: Index and primary table key parts
  - id: compaction
    resource: https://docs.cloud.google.com/spanner-omni/major-compaction
    title: Manually trigger major compaction in a Spanner Omni database
---

# Split points and major compaction on Spanner Omni

On single-server Spanner Omni `2026.r4-lts.3` and `2026.r6.1`, adding split points increased `Scan` executions. For the same table and unchanged data, one query still read 33,792 rows after the split points took effect. After the next manual compaction it read two. Both times it matched zero rows. To check the effect of a split, compare three observations separately. Which points does the catalog list? Which boundaries change `num_executions`? How many rows does the query scan?

These are local measurements only, and they do not imply that every split maps to one storage block. See [the earlier managed and Omni comparison](major-compaction-20261216.md) for the separate cross-engine tests.

## How many rows did each update put back in the scan?

On both Omni builds, we changed one payload near each end of a 33,792-row table while leaving every `CommitTs` unchanged. All four tables received the same rows and updates in the same commits. The first and second payload writes are `T1` and `T2`, and `S` is the maximum visible `CommitTs` (the last seed commit).

With 512-byte payloads and timestamp pushdown enabled, none of the three predicates matched any rows. The figures below are `rows_scanned` after the first manual compaction following the updates.

| Table | When we placed the split points | Scan executions | `> S` | `> T1` | `> T2` |
| --- | --- | ---: | ---: | ---: | ---: |
| WholeT | None | 1 | 33,792 | 33,792 | 0 |
| EarlyT | Before loading | 8 | 8,448 | 4,224 | 0 |
| LateT | Between T1 and T2 | 8 | 8,448 | 4,224 | 0 |
| DenseT | Before loading | 32 | 2,112 | 1,056 | 0 |

Before that compaction, all three predicates scanned zero live rows and had zero matches. A second compaction reproduced all the counts. Turning off pushdown scanned all 33,792 rows. `COUNT(*)` alone and a second projection summing payload lengths agreed on live rows scanned. Changing `> T2` to `>= T2` or `> T2 − 1 µs` reproduced the `> T1` column.

There was also a difference **with matches**. Before compaction, `>= S` returned 128 matching rows on both eight-range tables, while `EarlyT` scanned 4,224 rows and `LateT` scanned 33,792. The same eight `Scan` executions and the same boundary checks did not predict the same scan work. Both tables scanned 8,448 rows after compaction.

Independent queries over 32 consecutive windows of 1,056 keys localized the post-compaction scans. For `> S`, scans covered the ranges containing the two writes. For `> T1`, scans covered only the range containing the second write. All 32 windows of `WholeT` still scanned their entire interval. This is consistent with pruning at the observed range boundaries for this payload size, without establishing a mapping from splits to storage blocks.

We repeated the measurements with 64, 512, and 4,096 bytes per payload. Reversing the write order at 512 bytes moved the remaining reads for `> T1` to the opposite end of each split table, while leaving the totals unchanged. The [run records](evidence/omni-split-compaction-20261216/range-runs.csv) identify the pinned statistics package for each trial. Compare [the whole-table counters](evidence/omni-split-compaction-20261216/range-scans.csv) with [the individual windows](evidence/omni-split-compaction-20261216/range-windows.csv).

The projection mattered for one counter. Before compaction, `> S` scanned zero live rows either way, while adding the sum of payload lengths changed `deleted_rows_scanned` from zero to two with pushdown enabled. We had issued two updates and no deletes.

## Can a split isolate a single updated row?

Yes, after the next compaction in this single-server test. We placed boundaries on both sides of IDs `14` and `33,777` so each key occupied a one-row interval, and marked the start of the 128 rows with `CommitTs = S`. These eight points made nine ranges. All three tables had the same rows, and no data changed between the following measurements.

| When we measured MoveT | Scan executions | `>= S` | `> S` | `> T1` | `>= T2` | `> T2` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| After compacting the updated table | 1 | 33,792 | 33,792 | 33,792 | 33,792 | 0 |
| After adding the eight points | 9 | 33,792 | 33,792 | 33,792 | 33,792 | 0 |
| After compacting it again | 9 | 129 | 2 | 1 | 1 | 0 |

Only the first predicate matched any rows (`128`). The table with the points in place before loading reproduced the last row throughout these three stages, while the control without points reproduced the first row. The intermediate layout was already visible in `PROFILE`. A probe for either side of a boundary on the split table ran `Scan` once, and a query spanning the same pair ran it twice.

Separate interval queries account for the 129 reads, which include the final 128 rows and ID `14`. The two reads for `> S` fell in the one-key intervals containing the updates. The single read for `> T1` fell in the interval containing the second write. When we reversed the write order, that read moved from ID `33,777` to ID `14`.

We changed the second payload again at `T3`. For `> T3 − 1 µs`, the payload projection reported zero live rows and one deleted row before compaction. After compaction, it reported one live row in the divided tables and 33,792 in the uncut control, with no deleted rows, while `> T3` read zero in all three. These predicates returned no matches throughout.

The extra reads establish a boundary in reported `PROFILE` work without identifying which storage metadata the engine used.

See [the sequence of operations](evidence/omni-split-compaction-20261216/move-runs.csv) and [the nine intervals](evidence/omni-split-compaction-20261216/move-scans.csv).

## Does a higher Scan execution count mean fewer reads?

On a fresh 33,792-row table with no writes after the load, we compacted the table as one range and added split points in five rounds. `CommitTs >= S` kept returning 128 matching rows. With pushdown enabled, it scanned all 33,792 rows at **1, 2, 4, 8, 16, and 32** `Scan` executions. After another compaction at 32 ranges, the same query scanned 1,056 rows. With pushdown disabled, it still scanned 33,792 rows. The strict `> S` predicate with pushdown scanned zero live rows and returned zero matches throughout.

For the inclusive query, the `Scan` node reported these `scanned_rows` distributions. Each pair gives the default scan method first, and explicit `ROW` and `BATCH` gave the same second value.

| Measurement | Scan executions | Rows scanned | Mean | Standard deviation | Sum of bucket counts |
| --- | ---: | ---: | ---: | ---: | ---: |
| First compaction | 1 | 33,792 | 16,896 / absent | 16,896 / absent | 2 / absent |
| Eight ranges | 8 | 33,792 | 1,877.33 / 3,754.67 | 2,098.92 / 1,327.48 | 18 / 9 |
| All points added | 32 | 33,792 | 512 / 1,024 | 527.76 / 181.02 | 66 / 33 |
| Same points, compacted again | 32 | 1,056 | 16 / 32 | 129 / 181.02 | 66 / 33 |

At 32 ranges, the default histogram had 34 samples in the lowest bucket and 32 in the positive bucket. After compaction, those counts shifted to 65 and 1. With either forced method, the counts shifted from 1 and 32 to 32 and 1. When the total was zero, the histogram was absent. Bucket counts and `num_executions` answer different questions, and an unchanged sum of bucket counts can hide a change in work. See the [run settings](evidence/omni-split-compaction-20261216/sample-runs.csv) and [ten query controls](evidence/omni-split-compaction-20261216/sample-counts.csv).

### Does compaction alone explain the histogram?

We replayed `SELECT SUM(Id) FROM Ranked` on 10,000 rows, and checked an identically seeded table where we delayed the split points until after the first compaction. Both copies had the same results at the same range count.

| Ranges | Scan method | Mean | Standard deviation | Samples by bucket |
| ---: | --- | ---: | ---: | --- |
| 1 | Automatic | 5,000 | 4,000 | 1 in 256–1,024 and 1 in 4,096–16,384 |
| 1 | Row or Batch | absent | absent | absent |
| 8 | Automatic | 555.56 | 404.45 | 2 in 0–1, 8 in 64–256 and 8 in 256–1,024 |
| 8 | Row or Batch | 1,111.11 | 392.84 | 1 in 0–1 and 8 in 1,024–4,096 |

Each of the eight ranges contained 1,250 rows. The `Automatic` histogram and moments fit eight pairs of 1,000 and 250 plus two zeros. The one-range moments fit 1,000 and 9,000. The forced methods fit eight observations of 1,250 plus one zero in the split case. The measurements alone do not identify which internal operations produced the samples.

The same counters recurred before and after compaction at fixed boundaries, including on a single range. See the [trial settings](evidence/omni-split-compaction-20261216/rank-runs.csv) and [four aggregate controls](evidence/omni-split-compaction-20261216/rank-scans.csv).

### Did the width of an unread column matter?

Yes. In a [matched load](evidence/omni-split-compaction-20261216/shape-runs.csv) of eight tables with 10,000 rows each, we measured `SUM(Id)` and `COUNT(*)` without selecting the payload. A single-column primary key on the integer-only table reproduced the `Ranked` distribution, as did a timestamp column populated at commit time and a payload of 0 or 64 bytes. With a 512-byte payload, the eight-range `Automatic` scan instead gave a standard deviation of 621.13, with ten observations in `0–1` and eight in `1,024–4,096`. An integer, a fixed timestamp with or without the commit option, and the commit timestamp all gave that same [wider-row distribution](evidence/omni-split-compaction-20261216/shape-scans.csv).

We then [held the schema fixed](evidence/omni-split-compaction-20261216/mix-runs.csv) and changed how the bytes were distributed. For each pair or group below, the payload total was identical, and the default method gave eight executions, 10,000 rows, a mean of 555.56, and **18 samples** throughout this table.

| Payload bytes in total | Width in bytes and placement | SD | Bucket counts in ascending order |
| ---: | --- | ---: | --- |
| 1,200,000 | 120 in every row | 404.45 | 2 / 8 / 8 / 0 |
| 1,200,000 | 512 in the first range, 64 elsewhere | 437.44 | 3 / 7 / 7 / 1 |
| 2,880,000 | 288 in every row | 404.45 | 2 / 8 / 8 / 0 |
| 2,880,000 | 512 and 64 in alternating rows | 404.45 | 2 / 8 / 8 / 0 |
| 2,880,000 | 512 and 64 in alternating ranges, either order | 524.11 | 6 / 4 / 4 / 4 |

The buckets are `0–1`, `64–256`, `256–1,024`, and `1,024–4,096`. The changes fit a simple model. For each range made up of 512-byte payloads, replace the pair 1,000 and 250 with 1,250 and zero. The [individual runs](evidence/omni-split-compaction-20261216/mix-scans.csv) rule out an explanation based only on total row count, average payload size, and number of ranges.

On one [18,740-row table](evidence/omni-split-compaction-20261216/bands-runs.csv), we used 16 intervals, testing 64 and 512 bytes for each length in `999`, `1,000`, `1,001`, `1,023`, `1,024`, `1,025`, `1,250`, and `2,048`. For the `Automatic` full scan, the bucket counts summed to 34. The histogram, mean of 551.18, and standard deviation of 561.88 fit the same model before and after compaction. For each of these intervals of length `n`, the model uses `min(n, 1000)` and the remainder at 64 bytes, or `n` and zero at 512 bytes, plus two zeros for the query.

Checking the model [one interval at a time](evidence/omni-split-compaction-20261216/bands-scans.csv) has a trap. With `WHERE Id >= @lo AND Id < @hi` and no method hint, every interval had `scan_method=Row`, one execution, and no histogram, whereas the unrestricted query had `scan_method=Automatic`. Adding the bounds changed the plan.

### What changed when we moved a boundary by one key?

We used `SELECT SUM(Id)` for a full scan of [8,000 rows](evidence/omni-split-compaction-20261216/edge-runs.csv) and compared tables seeded together. One had eight ranges of 1,000 rows, while on the other two we shifted four alternating boundaries by one key to the left or right, giving four pairs of 999 and 1,001 rows in either order. All three `Automatic` scans reported eight executions, 8,000 live rows, zero deleted rows, and 18 samples.

The table shows counts in the buckets `0–1`, `1–4`, and `256–1,024`. We changed only the width of the unprojected column `V` after the first compaction, then restored the original values, checking the minimum and maximum lengths each time. Each query kept its own plan fingerprint and the same statistics package.

| Measurement | Visible bytes per payload | Equal intervals | Shifted intervals, either direction |
| --- | ---: | --- | --- |
| Before and after the first compaction with points | 64 | 10 / 0 / 8 | 6 / 4 / 8 |
| After widening the rows | 512 | 10 / 0 / 8 | 6 / 4 / 8 |
| After the next compaction | 512 | 10 / 0 / 8 | 10 / 0 / 8 |
| After restoring the rows | 64 | 10 / 0 / 8 | 10 / 0 / 8 |
| After the final compaction | 64 | 10 / 0 / 8 | 6 / 4 / 8 |

The four observations in `1–4` fit a remainder of one row in each 1,001-row range. They disappeared and returned only after compaction in this sequence. The uncut control always ran once. Its two samples fit 1,000 and 7,000 at first, then zero and 8,000, then 1,000 and 7,000 again. The [measurements](evidence/omni-split-compaction-20261216/edge-scans.csv) rule out a model based solely on the visible width at query time, while the read path responsible for the change remains unknown.

On both builds, we repeated the [same intervention](evidence/omni-split-compaction-20261216/projection-runs.csv) in fresh databases with two added projections, one summing `BYTE_LENGTH(V)` and one checking equality against both byte strings for ID 1,000. The length sum changed from 512,000 to 4,096,000 bytes and back immediately after the respective writes, and the two equality counts switched from `1 / 0` to `0 / 1` and back in the same steps.

All three projections shared the same live-row distribution at each step for a given table and scan method. On the shifted tables the four samples in `1–4` still disappeared and returned only after the respective compactions. The [1,008 profiles](evidence/omni-split-compaction-20261216/projection-scans.csv) show that projecting the updated column did not eliminate the delay.

## What did the index split points change?

We loaded 20,000 rows, updated both indexed columns, and compared two indexes per column. One index declared just the indexed column, while the other also named the primary key `Id`. For `A=0` and `B=2`, we set split points at IDs `5,000`, `10,000`, and `15,000`. Each equality matched 20 rows.

| Index definition | ID values listed in `SPANNER_SYS.USER_SPLIT_POINTS` | Scan executions | Deleted rows before compaction | After compaction |
| --- | --- | ---: | ---: | ---: |
| `(A)` | 15,000 | 4 | 4,980 | 0 |
| `(A, Id)` | 5,000, 10,000, 15,000 | 4 | 4,980 | 0 |
| `(B)` | 15,000 | 4 | 5,000 | 0 |
| `(B, Id)` | 5,000, 10,000, 15,000 | 4 | 5,000 | 0 |

The uncut index reads reported one `Scan` execution and the same deleted totals as the four-execution reads. The four 5,000-ID windows each returned five rows and counted 1,245 displaced `A` entries or 1,250 displaced `B` entries. After the first and second manual compactions, all four windows reported zero deleted rows, while the execution count stayed at four for the full equality. Exact reads at the last seed commit counted 5,000 matches throughout, including on the table itself.

We used the [two-key format](https://docs.cloud.google.com/spanner/docs/create-manage-split-points) for the implicit suffix, placing the index key `[0]` and table key `[5000]` in one request. For the explicit suffix, the index key alone was `[0,5000]`. In this comparison, all three explicit points went in one call per index, while the implicit points were sent separately in ascending order.

### Was it the last request or the largest ID?

On a fresh copy, we sent one point per RPC for all four indexes using IDs `15000,5000,10000` for `A` and `10000,15000,5000` for `B`. With the implicit primary key, `SPANNER_SYS.USER_SPLIT_POINTS` listed only the latest ID after each round. With the explicit primary key, it listed every submitted ID.

We checked each proposed boundary `k` with `Id BETWEEN k-1 AND k`. For each index, the equality went from one to two, three, and four `Scan` executions as we placed the points. Every boundary probe went from one execution to two only after we placed its point. With `B`, the probes returned zero matching rows, letting us check each boundary independently of returned row counts.

The same boundary probes and catalog entries survived two container restarts, one on each side of compaction. In both builds, the equality plan changed an aggregate variable from `v2` to `v1` after the second restart while the observed boundaries stayed in place. The catalog alone would have missed two effective boundaries on each implicit index. This observation concerns the tested registration sequence on Omni.

See the [initial runs](evidence/omni-split-compaction-20261216/index-runs.csv), [index totals and windows](evidence/omni-split-compaction-20261216/index-cuts.csv), [restart times](evidence/omni-split-compaction-20261216/index-restarts.csv), and [point-by-point results](evidence/omni-split-compaction-20261216/index-order.csv).

## What does an index split request identify?

An [empty table](evidence/omni-split-compaction-20261216/admin-keys.csv) was enough to reproduce the difference on single-server Omni. Use `SampleT(Id, A)` with primary key `Id` and two indexes on `(A)` and `(A, Id)`. Each entry below describes **one RPC**, with `+` separating the index key and the table key inside one split point.

| Index | First point | Second point | Result on both builds |
| --- | --- | --- | --- |
| `(A)` | `[7] + [11]` | `[7] + [22]` | `INVALID_ARGUMENT`, duplicate split point |
| `(A)` | `[8] + [11]` | `[8] + [11]` | Same error |
| `(A)` | `[1] + [11]` | `[2] + [11]` | Both listed |
| `(A, Id)` | `[7,11]` | `[7,22]` | Both listed |

Passing `[5,11]` as one key to `(A)` failed with a key-part count error. In the tests above, listing the same primary key separately under two different index keys succeeded. The observations are consistent with duplicate detection and `SPANNER_SYS.USER_SPLIT_POINTS` registration using the declared index key, while scan boundaries inferred with `PROFILE` can use the appended table key.

On a [fresh 20,000-row fixture](evidence/omni-split-compaction-20261216/expiry-runs.csv), we set all manual points to expire in the past. `SPANNER_SYS.USER_SPLIT_POINTS` was empty, yet the equality for `A=0` still ran `Scan` four times on both index forms, including after compaction and a restart. The three two-key probes still ran `Scan` twice each. These [expiry checks](evidence/omni-split-compaction-20261216/expiry-keys.csv) leave long-term merge behavior open. Use a fresh database to re-establish the unsplit control.

### Could an unregistered table key affect a listed point?

On both Omni builds, we registered table key `22` for the implicit and explicit forms under the same `A`, and gave the adjacent value of `A` identical registrations as a control. We then sent an expiration time in the past for **table key 99**, which we had never registered, and waited for four consecutive matching catalog reads without changing the registrations again.

- With the implicit suffix, the listed point for key `22` disappeared from `SPANNER_SYS.USER_SPLIT_POINTS`.
- With explicit `(A, Id)`, the point for key `22` remained listed.
- For the adjacent `A`, both listings remained.

We repeated this at `A=3,5,7`. In the middle trial on each build, the first read showed both expired points for `99`, and subsequent reads omitted them. A single immediate read would have been misleading. These [98 catalog reads](evidence/omni-split-compaction-20261216/admin-expiry.csv) cover empty tables only, so they say nothing about which ranges served user data.

## How to reproduce and check the measurements

We used [two pinned images](evidence/major-compaction-20261216/runtimes.json) in single-server mode and called the [Database Admin API](https://docs.cloud.google.com/spanner/docs/reference/rest/v1/projects.instances.databases/addSplitPoints) directly on the local gRPC port for manual split points (the [Omni guide](https://docs.cloud.google.com/spanner-omni/create-split-points) describes the CLI). We checked requested points, catalog metadata, and observed executions separately.

In total we collected 18,380 workload profiles from 32 trials and ran four more trials for catalog checks only. We compared 9,190 workload profiles per build. For each matched pair, the rows, plan fingerprint, Scan execution count, live and deleted row distributions, and reported remote call counts agreed. The time parameters refer to each database’s own commits. The runs included 78 completed manual compactions and 120 historical reads.

For each trial, create a fresh GoogleSQL database and follow [the templates and write order](evidence/omni-split-compaction-20261216/recipes.sql). Capture the commit timestamps, including those of payload updates, and pin optimizer version 9 and the new `analyze_*` package in query options, confirming both in each workload `PROFILE`. For every [manual compaction](https://docs.cloud.google.com/spanner-omni/major-compaction), wait for the operation to finish and check its type and error status. Times are UTC. Use database commit timestamps for the predicate bounds. For the order of operations, use the client observations (`write_acks`, `seed_at` and other completion times). In one run the first update's commit timestamp preceded the client's earlier compaction receipt by about 4 ms. The two clocks cannot order nearby events.

Compare `rows_scanned` and `deleted_rows_scanned` with the totals on the single `Scan` node, and read `num_executions` from its execution summary. For the timestamp predicates, the enabled plan had a `Timestamp Condition` on `Scan` and the disabled plan omitted it. `plans12` uses the first 12 hexadecimal digits of SHA-256 over deterministic `QueryPlan` protobuf bytes with execution stats and nonempty query advice removed.

### Reading the evidence

The [offline verifier](evidence/omni-split-compaction-20261216/verify.py) checks the recorded values. Run it with `python3 verify.py` from its directory. It makes no RPCs. Each workload run carries a digest of its independently collected measurement rows. The two catalog-only series retain separate rows per build. We retain a single copy of rows that agreed across both builds and, for the width comparison, across payload sizes for a given update order. The verifier checks each digest against these shared rows. We compared the original responses during collection. The compact archive cannot repeat that comparison for fields omitted from the shared rows. All workload profiles use the specified statistics package. The workload includes the targeted index boundary probes. Setup checks, catalog reads and historical reads are outside the profile counts.

- For the `range-scans` and `move-scans` timestamp counters the slash-separated numbers follow the predicate order in the SQL templates. A single value applies to every predicate. `on` and `off` indicate pushdown. `count` is the count alone and `sum` adds the payload length aggregate.
- `range-windows` lists the zero-based windows with positive reads. `move-scans` numbers the nine intervals from 1 to 9 in increasing key order. For example, `28` means that only intervals 2 and 8 reported live reads. A dash means none. Each complete measurement was compared with the sum of the corresponding interval reads.
- Index counters in `index-cuts` give the literal and bound equalities, the full range and the four quarters in order. Index boundary counters give the equality first, then the three pairs straddling IDs 5,000, 10,000 and 15,000. Empty registration cells mean the catalog listed no key for that condition.
- In `range-scans` and `move-scans`, plan fingerprints are ordered by operator (`>`, `>=`), then pushdown (on, off), then projection (count, sum). For `shape-scans` and `mix-scans` the hashes refer to `SUM(Id)` and `COUNT(*)`, in that order. The histogram trials kept one result after checking both query orders. The `bands-scans` row with `bytes=0` denotes the unrestricted query. Blank moments and histograms mean that the response omitted those fields.
- In `projection-scans`, the order is key only, payload length, then the two equality counts. The `hits` field lists matches for the 64-byte value first and the 512-byte value second. Each `scan12` entry is the first 12 hex digits of SHA-256 on a compact JSON array of the strings for execution count, remote calls, total, mean, standard deviation and histogram. The verifier recomputes this from the corresponding row in `edge-scans`.
