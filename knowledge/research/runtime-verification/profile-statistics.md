---
type: Research Note
title: How to read Spanner PROFILE statistics
description: Current evidence, counterexamples and next tests for queryStats, executionStats and their histogram fields.
tags: [spanner, spanner-omni, query-plan, profile, execution-statistics]
status: draft
sources:
  - id: omni-rechecks
    resource: omni-scan-rechecks-20261222.md
    title: What a zero-match scan counts on Spanner Omni
  - id: multi-timestamp
    resource: timestamp-columns-20261222.md
    title: Choosing a Timestamp Condition across multiple columns
  - id: managed-observe
    resource: managed-observe-20261222.md
    title: Index choice, grouping and read-only observation on managed Spanner
  - id: profile-api
    resource: https://docs.cloud.google.com/spanner/docs/reference/rest/v1/ResultSetStats
    title: ResultSetStats and PlanNode
  - id: operator-list
    resource: https://spanner-hacks.apstn.dev/operators/
    title: Community list of query and node fields
  - id: comparison
    resource: https://github.com/apstndb/spanalyzer/blob/877f4501b9f7e30972cb2fdfc0a8b6ce9b64f03e/cmd/spanner-query-gen/profile_compare.go#L944-L983
    title: Selected metrics in spanalyzer PROFILE comparisons
  - id: first-use
    resource: omni-plan-questions-20261222.md
    title: Statistics package timing and scan totals on Omni
  - id: clocks
    resource: omni-node-clocks-20261217.md
    title: End timestamps, operator windows and the field audit
  - id: fields
    resource: evidence/omni-node-clocks-20261217/fields.csv
    title: Field coverage for the three sets of records
  - id: resources
    resource: omni-profile-resources-20261219.md
    title: PROFILE under CPU and memory limits
  - id: spill
    resource: managed-hash-join-20261213.md
    title: Separate Hash Join tests with disk and pass counters
---

# How to read Spanner PROFILE statistics

Read `queryStats` for the whole request and `executionStats` for each plan node. The [REST reference](https://docs.cloud.google.com/spanner/docs/reference/rest/v1/ResultSetStats) exposes both as objects. The names below come from captures. The [field lists in Spanner Hacks](https://spanner-hacks.apstn.dev/operators/#queryplanprofile-%E3%81%AE%E6%A7%8B%E9%80%A0) are a starting point. Distinguish an absent field from an empty string, a reported zero and a positive value.

This is a working reference. **Observed** means a specific comparison or value appears in the linked evidence. **Hypothesis** means a rule fits those cases. **Open** marks what the measurements do not tell us. Keep the current interpretation here and link a dated run when it changes. The [field counts](evidence/omni-node-clocks-20261217/fields.csv) distinguish query records, node records and bucket entries. The [December 17, 2026 audit](omni-node-clocks-20261217.md#field-audit) includes both single-server Omni builds and a mixed archive. It found all 15 query fields, 17 node or summary fields and 9 metric or bucket properties in the community tables. The full sample contains 33 query fields, 21 node metrics, 5 summary fields and 9 metric or bucket properties. A field can be present throughout a sample without revealing what it measures.

Start with [query statistics](#query-statistics), [timing](#timing), [dispatch](#dispatch), [scan accounting](#scan-accounting), [buffering and spill](#buffering-and-spill) or [distributions](#distributions).

## Choosing a source

**Observed.** [A fixed plan digest](omni-profile-resources-20261219.md) or scan count does not guarantee similar execution costs. With eight concurrent `ByK` reads, median client completion time rose from `77.5745` to `123.382 ms` while both cells scanned `100` rows per query. Compare client completion, server elapsed time, queue delay, memory, and spill separately.

The [PROFILE comparison in spanalyzer](https://github.com/apstndb/spanalyzer/blob/877f4501b9f7e30972cb2fdfc0a8b6ce9b64f03e/cmd/spanner-query-gen/profile_compare.go#L944-L983) extracts selected fields for comparisons, including scan totals, execution counts on scans and Hash Join spill counters. If the comparison omits a field, inspect `queryStats` and the relevant node's `executionStats` in the original PROFILE before concluding that the server omitted it. Keep the node ID and the plan with the value. The same ID can refer to a different operator in another plan.

| Question | Start with | Check before interpreting |
| --- | --- | --- |
| Did a child keep working after its parent finished? | [End timestamps and latency](#timing) | Early termination can move the end timestamp without a comparable change in charged time. |
| How do the two distributed call counters relate? | [Caller and target counters](#dispatch) | A caller can issue several calls. The target can run fewer times. |
| How many rows did this query read? | [Query and Scan counters](#scan-accounting) | A search plan can report a query count without a Scan total. |
| How many observations does a histogram contain? | [Bucket counts](#distributions) | An execution can contribute multiple samples, and a nonempty bucket can display 0%. |

## Query statistics

| Fields | Current evidence | What would distinguish explanations |
| --- | --- | --- |
| `optimizer_version`, `optimizer_statistics_package` | **Observed.** Check the returned settings. Some older captures have an empty package name. A requested version can differ from the [reported version](optimizer-version-history.md). [Explicit statistics packages](ndv-index-choice-20261212.md) can change the index choice. | Record both request and response. Hold the data and version fixed when swapping packages. |
| `query_plan_creation_time`, `query_plan_cached`, `runtime_creation_time`, `runtime_cached` | **Observed.** [Fourteen records](evidence/omni-node-clocks-20261217/audit.csv) paired a plan cache hit with runtime creation. One previous Omni capture reported `query_plan_cached=true` and `runtime_creation_time=1.17 msecs`. The [cache controls](omni-optimizer-controls-20261212.md) also varied the session. | Warm the plan, then change only the session, bind types or statistics package. Track both flags and both creation fields separately. |
| `statistics_load_time` | **Open.** The value was the string `0` in all 36,092 audited records with query statistics, including first use of explicit packages. It stayed `0` in [five filtered counts and 72 joins](omni-plan-questions-20261222.md#first-filter-in-plan-or-profile) with 726 or 13,600 child reads per join. | Look for a nonzero control. Zero alone leaves no work, rounding and an inactive counter indistinguishable. |
| `query_text`, `auto_parameters`, `is_graph_query`, `trace_id` | **Observed.** These describe a request or aid correlation. The sample includes optional parameter and trace fields. It has no positive graph control. | Compare literal and bound forms and a graph query. Keep sensitive text, values and identifiers out of shared captures. |
| `rows_returned`, `time_to_first_row`, `bytes_returned` | **Observed.** The first-row field appeared exactly when `rows_returned` was positive in the audited requests. | Fix the row count and vary value width, nulls, schema and response framing. The byte count alone does not establish wire size. |
| `rows_scanned`, `deleted_rows_scanned`, `data_bytes_read` | **Observed.** In 5,822 records `rows_scanned` was positive while `data_bytes_read` was zero. Some search plans omitted the byte field altogether. See [scan accounting](#scan-accounting). | Compare the same projection before and after compaction and on repeated reads. Keep an absent field separate from an explicit zero. |
| `elapsed_time`, `cpu_time`, `server_queue_delay`, `locking_delay`, `filesystem_delay_seconds` | **Open.** Responses include units such as `msecs` even for a field ending in `_seconds`. Queue delay and file delay varied, while the clock runs did not isolate lock waits. | Introduce lock waits, storage reads and parallel work separately. Keep client wall time and the root node window alongside these values. |
| `client_wait_time` | **Open.** Both unary and streaming requests reported this field in the [large-result test](omni-node-clocks-20261217.md#when-the-child-ends-later). | Slow the streaming reader at a fixed result size, then vary the number of messages. |
| `remote_server_calls` | **Hypothesis.** The two counts track different sides of the distributed boundary. See [dispatch](#dispatch). | Test nested distributed calls, retries and cancellation, especially across multiple servers. |
| `memory_peak_usage_bytes`, `total_memory_peak_usage_byte`, `memory_usage_percentage` | **Open.** The two byte values can differ, and a displayed zero percent can appear with positive byte counts. | Fix row count and widen only a sort or hash input. Vary concurrency separately to identify the scope of each peak. |
| `remote_service_calls_returned`, `remote_service_calls_failed`, `remote_service_rows_returned`, `remote_service_rows_failed`, `remote_service_bytes_sent`, `remote_service_bytes_received` | **Observed.** The archive holds 18 records with these fields. They form a separate family from distributed calls. | Compare batches of different sizes and partial failures. Do not infer request counts from returned rows. |

## Node statistics

### Timing

- **Observed.** `execution_summary.execution_start_timestamp` and `execution_summary.execution_end_timestamp` were decimal Unix seconds in the clock tests. Store them as strings or integer microseconds. Both can be absent even when `execution_summary.num_executions` is present. Do not assume a child window fits inside its parent. In the [single-range controls](omni-node-clocks-20261217.md#when-the-child-ends-later), the same 64 rows and plan gave a late child with `LIMIT 64` and none with `LIMIT 65`.
- **Hypothesis.** Stopping at the last required row can leave a child open until cleanup. [Moving work into the final expression](omni-node-clocks-20261217.md#moving-the-same-work) widened the end gap without a comparable change to child latency. [Q18](optimizer-open-questions.md#q18) asks how to distinguish a late close from delayed recording.
- **Hypothesis.** `latency.total` accumulates time charged to the operator. Its window can include consumer time, and overlapping executions can push the total above the window. The [fixed-plan test](omni-node-clocks-20261217.md#latency-and-the-node-window) produced both directions at eight executions. [Q19](optimizer-open-questions.md#q19) tracks how to test for overlap. Keep `cpu_time` separate. Summing every node's CPU or latency can count nested work twice.
- **Open.** `execution_summary.num_checkpoints` and `execution_summary.checkpoint_time` appeared together on 10,533 nodes. [One Distributed Union](evidence/omni-node-clocks-20261217/field-excerpts.json) reported 12 checkpoints in one execution. The checkpoint count was a JSON number, while the execution count was a string. Vary row width, result message count and elapsed time separately before attributing a checkpoint to any of them.

### Dispatch

For a reported `remote_server_calls=A/B`, try this rule on a captured plan.

1. Sum `remote_calls.total` across all nodes to get B.
2. For each node with a positive total, follow `metadata.subquery_cluster_node` to the target node and sum the **target** nodes' `execution_summary.num_executions` to get A. Leave any missing reference or count unresolved.

**Observed.** In one [8-range query](evidence/omni-node-clocks-20261217/excerpts.json), the caller ran once and reported eight calls, while the target ran six times and the query reported `6/8`. A [join with two positive callers](evidence/omni-node-clocks-20261217/dispatch.csv) contributed 1 and 512 and reported `513/513`. A node with zero calls can still have an executing child.

**Hypothesis.** These are counts of reported calls and target executions. The rule reconciles the [audited counts](omni-node-clocks-20261217.md#field-audit). It cannot show when an execution was cancelled, which machines participated or whether a network hop occurred. Single-server runs still produce positive counts. The 1,120 recorded values of `local_parallel_execs` were all zero. See [Q4](optimizer-open-questions.md#q4).

**Control.** A [split aggregate](omni-cpu-zone-20261224.md#single-zone-controls) reported `8/8` through both endpoints and through the root alone. The network-interface deltas for a separate full payload read varied substantially by endpoint. Record the SQL, membership, queried endpoint and traffic window separately.

### Scan accounting

- **Observed.** The [correlated lookups](omni-predicate-options-20261219.md#correlated-lookups) show three states on the inner Scan. Computing the digest reported three seeks. Using the stored digest omitted the counter despite three executions. Disabling the lookup omitted Scan execution statistics entirely, while the query reported zero reads.
- **Observed.** On 40,196 nodes with all three counters, `scanned_rows.total` equalled `rows.total + filtered_rows.total` in the audit. Use `rows` for the operator output and `filtered_rows` for rows rejected at that stage. This identity alone cannot identify the rejecting predicate. [Deleted rows](major-compaction-20261216.md) have a separate `deleted_rows` counter that can change after an update or compaction without a SQL delete.
- **Counterexample.** On [insert-only Omni data](timestamp-columns-20261222.md#does-a-deleted-count-require-a-delete), `IS NOT NULL` on a half-NULL column reported 2,048 rows scanned plus 2,048 deleted even with no `Timestamp Condition`. A lower bound selecting the same IDs on a column with older values in place of NULLs gave 4,096 plus zero. On [managed Spanner and both Omni builds](timestamp-columns-20261222.md#same-matches-different-scan-counters), even SQL predicate order changed the two counters. Keep them separate and record which column was chosen.
- **Counterexample.** On [two Omni builds](omni-scan-rechecks-20261222.md#sql-null-and-the-deleted-counter), even ordinary integer and string columns produced nonzero `deleted_rows_scanned` under `IS NOT NULL`. On all-NULL data, a count alone reported zero deleted when both columns were omitted on every insert and 4,096 when both were explicitly set to NULL on one row. Adding a payload length sum gave 4,096 in both cases.
- **Observed.** After [overlapping payload writes](omni-scan-rechecks-20261222.md#which-writes-count), the deleted count for a single projected payload matched the union of touched keys when there was no compaction between writes. Record projection, cutoff and compaction order. Even with the same package and row counts, `data_bytes_read` varied in 35 of 96 repeated LTS queries.
- **Observed.** In [stored column controls](managed-observe-20261222.md#changing-only-the-stored-column) the non-covering `SUM` scanned 10,000 index and 10,000 base rows. The intermediate `BatchScan` had no `scanned_rows` counter. Removing the column left `COUNT(*)` at 10,000.
- **Counterexample.** Summing `scanned_rows.total` across nodes missed 233 archived query totals, all of which had search counters. A [search example](evidence/cross-engine-doc-delta-20261029/omni-lts.jsonl) reported four at query level with no matching node total. Keep the query total when node coverage is incomplete.
- **Open.** In the [earlier Omni runs](omni-node-clocks-20261217.md#earlier-observations), 89 query records had positive `filesystem_delay_seconds`. Both query and node values used milliseconds. The sum of reported node totals was within 0.01 ms of the query field. Vary the number of readers to check overlap. `Seek Count` depends on the [intervals and prefixes visited](seek-count-prefix-units-20261129.md). Test `Search Leaf Seeks`, `Search File Seeks`, `Search Bytes Read`, `Search Term Count` and `Search Backjoin Count` separately by changing one term, disjunction or projection at a time.

### Buffering and spill

- [Hash Join experiments](managed-hash-join-20261213.md) linked `HashJoin Extra Build Passes` to Probe executions. `ONE_PASS` could report zero or positive `Disk Usage (KBytes)` and `Rows Spooled`, alongside `Disk Write Latency (msecs)`. Absence and zero represent different cases.
- **Open.** Compare `Peak Memory Usage (KBytes)` and `Peak Buffering Memory Usage (KBytes)` on the same operator, since the latter can be positive when the former is zero. Vary row width and LIMIT across the spill threshold. For `Number of Batches`, vary key duplication separately from input size and [the package used on first execution](omni-optimizer-counterprobes-20261217.md#q7).

### Distributions

Check `unit` before comparing `total`, `mean` or `std_deviation`. A retained [queue capture](evidence/queues-20260918/plan.jsonl) reports latency in `secs`. The 16,353 multi-execution summaries in the clock study reported a latency mean consistent with the total after rounding. This observation does not identify the population behind every counter's mean or the divisor used for standard deviation. Use a known two-value sample to test the divisor.

**Observed.** In `histogram`, keep each bucket's `lower_bound`, `upper_bound`, `count` and `percentage`. Bucket counts can cover more samples than operator executions. They can even appear without an execution count. The [examples](evidence/omni-node-clocks-20261217/field-excerpts.json) include a histogram with counts 448 and 64 and percentages 87 and 12. In another, one sample out of 13,600 displayed as 0%.

**Hypothesis.** In the [audited buckets](omni-node-clocks-20261217.md#field-audit), the displayed percentage matched the integer part of `100 * count / sum(count)`, which can leave the sum below 100. Recompute proportions from `count`. [Q17](optimizer-open-questions.md#q17) tracks what generates each sample and how to test boundary values.
