---
type: Research Note
title: When a child in a Spanner PROFILE ends after its parent
description: Single-server Omni controls for early stops, delayed consumer work, cumulative latency and the scope of query and node counters.
tags: [spanner-omni, profile, query-plan, latency, execution-statistics]
status: draft
sources:
  - id: interpretation
    resource: profile-statistics.md
    title: Current interpretations and counterexamples
  - id: prior
    resource: omni-optimizer-counterprobes-20261217.md
    title: Earlier 32 local runs
  - id: clocks
    resource: evidence/omni-node-clocks-20261217/excerpts.json
    title: Selected node clocks with bind values and call counts
  - id: phases
    resource: evidence/omni-node-clocks-20261217/runs.csv
    title: Runs, statistics packages and observation windows
  - id: queries
    resource: evidence/omni-node-clocks-20261217/templates.sql
    title: Fixture and query templates
  - id: distributed
    resource: https://docs.cloud.google.com/spanner/docs/query-operators-distributed
    title: Distributed operator latency
---

# When a child in a Spanner PROFILE ends after its parent

A child can record a later end even with **one execution, one range and zero reported remote calls**. On single-server Spanner Omni, moving the same expensive expression from an aggregate's input to its result increased the gap between parent and child end times by over a millisecond, while the child's reported latency barely changed. This fits deferred finalization. A timestamp alone cannot show whether the operator was computing.

See the [current interpretation](profile-statistics.md), [Q18](optimizer-open-questions.md#q18) and [Q19](optimizer-open-questions.md#q19). These measurements come from December 17, 2026 (JST) on `2026.r4-lts.3` (LTS) and `2026.r6.1` (r6.1). The managed examples below come from saved captures.

## When the child ends later

We tested three explanations. An early stop may leave a child open after the parent takes its last row. A fixed clock offset could make the child look late. The gap could also reflect extra work inside the child.

We measured each direct `childLinks` edge where both nodes had timestamps. The signed gap is **child end minus parent end**, in microseconds, so a positive value means the child ended later. We parsed the decimal timestamps in `executionStats.execution_summary` without floating point. The window is end minus start. We compared each non-local Distributed Union (DU) against its direct subquery child. “Non-local” distinguishes it from a node marked `call_type=Local` in the plan and does not identify a different host.

Start with 8,192 rows keyed from 0 to 8,191. Bind `@n=64` and try `@k=64` and `@k=65`. Both limits return the same 64 keys and produce the same public plan nodes once execution statistics are removed.

```sql
@{AUTO_PARAMETER='OFF'}
SELECT Id FROM ClockRows WHERE Id < @n ORDER BY Id LIMIT @k;
```

With one range and the parallelism hint omitted, each build ran this page query eight times per limit. The child ended later in **16 of 16** runs with `LIMIT 64` and **0 of 16** with `LIMIT 65`. At 65, the consumer must establish that no more rows qualify.

The table pools both builds and all seven ordered query forms, including filtering, sorting, offset and joins. It groups runs by whether the query filled its limit. For example, `LIMIT 64` belongs to the first row when 64 rows qualify and to the second when only 63 qualify.

| All seven forms in the stop series | Later endings / observations |
| --- | ---: |
| One range, limit reached | 464 / 464 |
| One range, short of the limit | 0 / 320 |
| One range, no limit | 0 / 96 |
| Eight ranges, limit reached, zero calls at that DU | 35 / 35 |
| Eight ranges, limit reached, positive calls at that DU | 0 / 429 |

The plan and split count alone could not predict the gap. In eight repeats of the same LTS page over eight ranges, the first run had zero calls and a gap of +7 µs. The next seven reported one call each, with gaps from −204 to −166 µs. Call counts were observations made after each execution.

The same effect appeared without an explicit SQL LIMIT. On one range, true `EXISTS` and `MIN(Id)` each produced 48 late endings in 48 runs, while false `EXISTS` and `MIN(Score)` produced none. With 64 matching rows, both unary and fully consumed streaming RPCs showed the same limit boundary across eight starting keys. A larger result of 4,096 rows took three streaming messages. On one range, the sign still followed whether the limit was reached. With eight ranges, the DU reported four calls and the gap was negative for either limit. Only the [wide series](evidence/omni-node-clocks-20261217/wide.csv) exposed `client_wait_time` in the new measurements. It appeared in 5 of 32 unary requests and 6 of 32 streaming requests, all with eight ranges. One streaming request explicitly reported zero. The other 53 requests omitted the field.

## Moving the same work

In one statement we made either the row expression or the final expression expensive. The qualifying row with `Id=32` contributes 32 to the sum, so both hashes take repetitions of the same two characters. We swapped `@fi` and `@fo` between 1 and 393,216, keeping `@slot` at 32 and `@n` at 64. Every request in this comparison scanned 64 rows and returned a single value of 32.

```sql
@{AUTO_PARAMETER='OFF'}
SELECT BYTE_LENGTH(SHA256(REPEAT(CAST(SUM(v) AS STRING),@fo)))
FROM (
  SELECT IF(Id=@slot, BYTE_LENGTH(SHA256(REPEAT(CAST(Id AS STRING),@fi))),0) AS v
  FROM ClockRows WHERE Id<@n ORDER BY Id LIMIT @k
);
```

The public plan placed the row expression in Aggregate and the output expression in Serialize Result. The child in this comparison is the inner Limit.

```text
0 Serialize Result     output hash
  1 Aggregate          input hash
    2 Limit
      3 Distributed Union
        4 Limit         end(4) - end(3)
          5 Distributed Union (Local)
            6 Filter Scan
              7 Scan
```

Each timing cell gives the LTS and r6.1 medians in µs over 12 passes per build on one range. The root window is for node 0, and each median is computed separately.

| LIMIT | Expensive expression | Root window | Child end gap | Child latency.total |
| --- | --- | ---: | ---: | ---: |
| 64 | Input | 1,493 / 1,556.5 | +23.5 / +19.5 | 50 / 40 |
| 64 | Output | 1,495.5 / 1,529 | +1,414.5 / +1,466 | 50 / 40 |
| 65 | Input | 1,520.5 / 1,538.5 | 0 / 0 | 50 / 40 |
| 65 | Output | 1,510.5 / 1,513 | 0 / 0 | 50 / 40 |

At 64 in these 48 runs, node 4 ended 6–41 µs after the root, while node 5 ended at the exact timestamp of node 3. At 65 the gap between nodes 4 and 3 was −1 or 0 µs. This placement effect argues against a fixed clock offset or a gap proportional to the child's charged work. The data cannot distinguish a deferred close from delayed timestamp recording.

[The other projections](evidence/omni-node-clocks-20261217/post.csv) included an outlier. In the LTS and r6.1 `agg` controls with a long output expression and LIMIT 64, median gaps were 649.5 and 706.5 µs, and one r6.1 gap reached 10,233 µs. The medians were zero for LIMIT 65.

## Split inputs

A positive call count did not rule out late endings. With eight ranges, `MIN(Id)` on r6.1 reported `remote_server_calls=6/8`. Node 3 reported eight calls and its child ran six times, ending 33 µs later.

We varied where work fell by hashing a large input at key 0 or at the other multiples of 256, with every row still passing. Across `MIN(Id)` and ordered `LIMIT 1`, the gap was positive in 1 of 720 runs with eight ranges and 23 of 720 with 32 ranges. Full `MIN(Score)` had none in 720 runs. The late cases included one `32/32` run with a +70 µs gap, while many cases with unequal numerators and denominators had no reversal. The observations do not identify a cancellation protocol.

## Latency and the node window

[Distributed operator latency](https://docs.cloud.google.com/spanner/docs/query-operators-distributed) can accumulate across parallel executions. We tested whether the node window always equalled `latency.total`. With a 256-byte input per row, we changed only the amount of data hashed by the consumer. Every query read 8,192 rows and returned 262,144.

```sql
@{AUTO_PARAMETER='OFF'}
SELECT SUM(BYTE_LENGTH(SHA256(REPEAT(Pad,@factor)))) FROM ClockRows;
```

The table gives the median Scan window and median Scan latency in µs for 12 passes under automatic scan selection with the parallelism hint omitted.

| Ranges and Scan executions | Factor | LTS window / latency | r6.1 window / latency |
| --- | ---: | ---: | ---: |
| 1 | 1 | 1,855 / 390 | 1,945 / 450 |
| 1 | 32 | 24,910.5 / 515 | 25,265.5 / 510 |
| 8 | 1 | 1,189 / 2,740 | 1,108 / 2,430 |
| 8 | 32 | 8,638 / 2,810 | 8,371.5 / 3,720 |

All 24 pairs at eight executions crossed from latency above the window to latency below it by more than 100 µs on each side. Across scan methods, parallelism settings and range counts, the heavier input lengthened the Scan window in all 1,080 pairs, and 171 crossed in that direction by the same margin. The results fit an accumulation of active intervals that can overlap or omit consumer work. We cannot reconstruct those intervals from two endpoints.

With 2, 4, 8 or 16 ranges and `USE_ADDITIONAL_PARALLELISM=TRUE`, the outer DU reported one more execution than the range count. Its latency exceeded the window by more than 100 µs in all 576 runs. With the hint omitted or false, it ran once and none of 1,152 runs exceeded that margin. Execution counts do not measure concurrent workers.

## Earlier observations

We rechecked the [previous 32 runs](omni-optimizer-counterprobes-20261217.md) separately. In 25,856 local profiles, 185,670 nodes supplied both timestamps. Of 132,494 direct timed links, 2,328 ended late across 1,982 requests, and every late link came from a DU reporting zero calls. Its child was Limit in 1,982 links and Serialize Result in 346. Positive gaps ranged from 3 to 255 µs, with median 8 and nearest-rank p95 of 24. One single-execution Scan reported 2.20 ms of latency in a 2.186 ms window. We used 10 µs as an analysis tolerance. This example exceeds it.

In the [archived comparison of v8 and v9](evidence/optimizer-version-history-20261213/trees/v9.json), node 2 ended 7 µs after node 1 in the managed capture with effective optimizer version 8. In [two archived Omni DML profiles](evidence/optimizer-version-history-20261213/trees/v6.json), Apply Mutations ran once with neither timestamp. No managed query was rerun. An earlier rendering check compared 9,738 execution summaries across 1,620 renderings against the recorded fields with [rendertree v0.3.5](https://github.com/apstndb/spannerplan/tree/27c03e83e32104f7f298015a6b15119e11fe5d13). They matched, including missing values. Renderings can reuse captures.

## Field audit

Across 9,568 new profiles, 64,656 nodes had both timestamps, and no child started earlier on 51,248 direct timed links. In 1,849 profiles, 1,882 links ended late, with 1,805 coming from a non-local DU. All other positive gaps were exactly 1 µs. These counts include ties in the denominator and require a strict positive sign for a late ending.

The [audit](evidence/omni-node-clocks-20261217/audit.csv) also covers the previous 25,856 local profiles and 688 archived records, including 20 version-history captures with node statistics only. Across the 36,092 records with query statistics, the [dispatch calculation](profile-statistics.md#dispatch) matched both counts. Of those, 15,348 reported positive calls, 136 had multiple positive callers and 1,224 had a smaller numerator. Summing the positive callers' own execution counts instead missed 14,006 numerators.

In 40,196 node records, all three fields were available and `scanned_rows.total = rows.total + filtered_rows.total`. In addition, 233 archived requests reported a positive query scan count and search statistics without any node-level `scanned_rows`. Do not substitute zero for the missing counter.

We checked [86,455 histograms](evidence/omni-node-clocks-20261217/buckets.csv). Every bucket percentage matched the integer part of its share of the histogram, and in 36,635 histograms the percentages did not sum to 100. We found 734 buckets with positive counts and zero percent. The [field reference](profile-statistics.md) tracks which interpretations remain open.

## Reproduction and evidence

Use the [SQL templates](evidence/omni-node-clocks-20261217/templates.sql) and the two [linux/arm64 image IDs](evidence/major-compaction-20261216/runtimes.json). Each [run](evidence/omni-node-clocks-20261217/runs.csv) used a new single-server container, one multiplexed session and strong single-use read-only transactions. We loaded the same fixture, ran `ANALYZE` once and pinned its new package in the request. We checked that name and optimizer version 9 in every measured PROFILE. No separate PLAN was required. Each case checked its result. The exploratory pilot and a rejected oversized `REPEAT` preflight are outside the counts.

Add only the split keys needed to advance from one range to the next range count. Check the split catalog and wait for two consecutive count queries with 8,192 rows and the requested number of Scan executions. Range counts describe this fixture and control query. Worker counts remain unknown.

| Run per build | Range counts | Measured requests per build | Passes per condition |
| --- | --- | ---: | --- |
| matrix | 1, 2, 4, 8, 16 | 2,248 | Eight for stop and control at 1 and 8 ranges, twelve for work at all sizes |
| confirm | 1, 8 | 992 | Eight for transport and post |
| skew | 8, 32 | 1,080 | Twelve |
| swap | 1, 8 | 464 | Twelve for swap, four for wide |

Each pass ran all conditions in its group, reversing the order on alternating passes and starting in opposite directions on the two builds. Vectors follow pass order within the same condition. Plan, result and schema identifiers abbreviate SHA-256 to 12 hex digits after comparison of full hashes. We used compact sorted-key JSON, preserving array order. Plan identity covers the returned `planNodes` with only `executionStats` removed. Results include the ordered row values. The schema identifies `rowType`.

- [Endings](evidence/omni-node-clocks-20261217/endings.csv) records the first timed non-local DU and its referenced child. For `stop`, n is the input cardinality and k is the limit. For `transport`, the last bind column gives the lower key. A dash means inapplicable. [Wide results](evidence/omni-node-clocks-20261217/wide.csv) include message counts and `client_wait_ms` in pass order for both RPCs. Each value keeps the reported milliseconds, with `-` for an absent field and `0` for an explicit zero.
- [Projections](evidence/omni-node-clocks-20261217/post.csv) and [median windows](evidence/omni-node-clocks-20261217/delay.csv) give the positive flag, limit and repeat factor. [Work placement](evidence/omni-node-clocks-20261217/swap.csv) includes the child's end relative to the root and the next node's end relative to the DU. [Skew](evidence/omni-node-clocks-20261217/skew.csv) pairs the signed gaps with query calls, direct child executions and reads.
- [Scan and aggregate windows](evidence/omni-node-clocks-20261217/work.csv) give end minus start and the corresponding latency totals for Scan, Aggregate and the outer DU. The `calls` and `executions` columns describe the outer DU. In this series only, both Scan and Aggregate executed exactly `ranges` times in every pass. In the [node excerpts](evidence/omni-node-clocks-20261217/excerpts.json) the original timestamp strings and latency units remain separate. DU means Distributed Union, LocalDU its local form, SR Serialize Result and Agg Aggregate.
- [Coverage](evidence/omni-node-clocks-20261217/coverage.csv) counts timed links and missing summaries per group. For Scan, over and under compare latency against the window with 10 µs tolerance. Across all 16,353 multi-execution summaries, the displayed latency mean times the execution count differed from the total by at most `5 * (count + 1)` µs. [Positive gaps](evidence/omni-node-clocks-20261217/late.csv) group by parent, child and call state. The [earlier counts](evidence/omni-node-clocks-20261217/previous.csv), [gap frequencies](evidence/omni-node-clocks-20261217/previous-gaps.csv) and [examples](evidence/omni-node-clocks-20261217/previous-excerpts.json) use the previous run IDs. The [column definitions](evidence/omni-node-clocks-20261217/ts-columns.yaml) identify the rendered fields.
- [Field counts](evidence/omni-node-clocks-20261217/fields.csv) use q for query, e for node metric, s for execution summary, m for metric property and h for histogram bucket. They count present, explicitly zero and empty values independently of omitted ones. For structured metrics, zero refers to the total. For `remote_server_calls` it refers to a zero numerator. See [examples](evidence/omni-node-clocks-20261217/field-excerpts.json) and [caller and target counts](evidence/omni-node-clocks-20261217/dispatch.csv). Each dispatch row groups equal reported fractions and positive-caller tuples. Vertical bars separate callers within one plan. A dash means no positive caller.
- The archive contains 668 retained JSONL records with node statistics and 20 [version-history](optimizer-version-history.md) captures. The latter use the per-capture PROFILE statistics at each node ID. The counts describe records, which can repeat an observation. The [offline verifier](evidence/omni-node-clocks-20261217/verify.py) checks the compact data, selected raw fields and version-history controls. Run `make check` at the repository root. This does not rerun Omni or reconstruct individual event streams.
