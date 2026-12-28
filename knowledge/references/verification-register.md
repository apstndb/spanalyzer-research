---
type: Reference
title: Verification register
description: Find an earlier investigation by topic, the condition that justifies a rerun and the comparison to make.
tags: [spanner, research, provenance]
status: draft
---

# Verification register

The register covers the original 100 Research Notes, 31 legacy documents and three survey reports. The [December 15 recheck](../research/runtime-verification/reverification-20261215.md) tested a subset. A topic groups material for the next decision. Its priority does not certify each claim or set an expiry date.

- P1 covers results that can change immediate advice to users.
- P2 needs a new condition that distinguishes two explanations.
- P3 preserves history until the evidence or its consumers change.

Use the [engine timelines](../research/runtime-verification/index.md) to find the observation date, target and previous result.

## P1 · SQL result shape and generated reads

**Trigger** — Changes to result conversion, generated readers or server result shapes.

The [matched physical replay](../research/runtime-verification/managed-generated-reads-20261215.md) confirmed that managed Spanner and four Omni images rejected the same five queries after generation succeeded. When a target changes, repeat both inputs and compare PLAN, result metadata and Go decoding separately. Keep the controls for zero rows and a non-NULL empty array.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/differential/cases.tsv)

- [Closed SQL choices on Emulator and Omni LTS, November 9](../research/runtime-verification/finite-sql-choices-20261109.md)
- [Inspection continuation and row deletion policy folding, November 8](../research/runtime-verification/inspection-feedback-20261108.md)
- [Unnamed result fields in generated Spanner readers](../research/runtime-verification/unnamed-generated-reads-20261203.md)
- [Optional Query Parameters: Design Notes](../../research/spanner-query-gen/OPTIONAL_PARAMS_DESIGN.md)
- [Optional Query Parameters: Prior Art Survey](../../research/spanner-query-gen/OPTIONAL_PARAMS_PRIOR_ART.md)

## P1 · Nullable predicates and NaN bounds

**Trigger** — A new Omni image, optimizer change, or the remaining `PROFILE` tests of the other bound. In the [matched Q22 replay](../research/runtime-verification/managed-nan-bounds-20261227.md), managed Spanner kept only IDs 2 and 3. [Omni 2026.r6.3](../research/runtime-verification/omni-counterprobes-20261226.md#q22) kept ID 1 as well in 16/144 PROFILE and 8/32 NORMAL pairs, and the [earlier unhinted `NORMAL` control](../research/runtime-verification/sql-docs-controls-20261226.md#literal-nan-bounds-on-managed-spanner) already showed the same result with column `H` (`NULL` on ID 1) and upper-bound literal `NaN`. Next run [`PROFILE` under `OFF`](../research/runtime-verification/optimizer-open-questions.md#q22) on the original amd64 image with zero supplied by a parameter or a non-`NULL` column. Test each position of the literal NaN and compare nullable results, IDs under `NOT`, scalar descriptions, and generated parameter values. The three-row PROFILE scan totals missed every difference.

## P1 · Emulator integrity and catalog parity

**Trigger** — Emulator image change, FK or metadata change.

Keep the `score_version` change separate from the orphan checks. Repeat orphan, key ordering, DDL export and graph controls against the next image. Preserve the physical name and NULL controls.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/emulator/comparison.tsv)

[The archived 1.5.62 replay](../research/runtime-verification/engine-controls-20261221.md#rechecking-the-saved-emulator-results) still shows both orphan rows on amd64 and arm64. Repeat the accepted and rejected child keys together when the image or FK implementation changes.

- [Cloud Spanner Emulator 1.5.57 source audit and unannounced changes](../research/runtime-verification/cloud-spanner-emulator-1.5.57-source-audit.md)
- [Cloud Spanner Emulator 1.5.57 verification](../research/runtime-verification/cloud-spanner-emulator-1.5.57-verification.md)
- [Cloud Spanner Emulator 1.5.60 verification](../research/runtime-verification/cloud-spanner-emulator-1.5.60-20261208.md)
- [Emulator issue candidates after the GQL ordering report](../research/runtime-verification/emulator-issue-candidates-20261031.md)
- [Emulator 1.5.59 open-issue runtime follow-up](../research/runtime-verification/emulator-open-issue-runtime-20261030.md)
- [FK backing-index predictability, November 12](../research/runtime-verification/fk-backing-index-predictability-20261112.md)
- [Identifying the backing index of a Spanner foreign key](../research/runtime-verification/fk-backing-index-resolution-20261118.md)
- [Foreign-key enforcement controls, 2026-11-13](../research/runtime-verification/fk-enforcement-20261113.md)
- [Managed and Omni FK full names, qualification and fingerprint hypotheses](../research/runtime-verification/fk-full-name-analysis-20261113.md)
- [Secondary versus n-gram index choice and Emulator 1.5.58](../research/runtime-verification/fts-index-choice-and-emulator-1.5.58-20260915.md)

## P1 · Queryability versus advertisement

**Trigger** — Surface fingerprint or observation changes, especially during rolling deployment.

Compare the ordered catalog projection, direct selection, zero-row results, nonempty decode and generator coverage separately. Record engine and image per column.

[Catalog projections](../research/runtime-verification/catalog-projections-20261219.md) covers 957 direct field reads per local image. On a catalog change, repeat the [managed and Omni comparison](../research/runtime-verification/catalog-projections-20261219.md#managed-spanner-comparison) by view name. Compare unsuffixed PLAN, literal and bound zero, then check both a nested column and a typed empty array across automatic parameter settings. Record the reported optimizer version and statistics package separately from the visible nodes.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/catalog/summary.json)

- [Managed INFORMATION_SCHEMA IS_INHERITED rollout, 2026-09-16](../research/runtime-verification/managed-information-schema-is-inherited-rollout-20260916.md)
- [GoogleSQL catalogs on managed Spanner, Omni and Emulator](../research/runtime-verification/managed-omni-emulator-catalogs-20261125.md)
- [Managed Spanner revalidation, 2026-09-25](../research/runtime-verification/managed-revalidation-20260925.md)
- [Managed Spanner revalidation, 2026-10-07](../research/runtime-verification/managed-revalidation-20261007.md)
- [Managed Spanner revalidation, 2026-10-09](../research/runtime-verification/managed-revalidation-20261009.md)
- [Managed SPANNER_SYS distribution-column rollout](../research/runtime-verification/managed-spanner-sys-distribution-columns-rollout-20260916.md)
- [Spanner Emulator versus managed Spanner INFORMATION_SCHEMA and SPANNER_SYS](../../survey/docs/spanner-schema-diff-report-20260309.md)
- [Spanner Emulator v1.5.52 versus managed Spanner INFORMATION_SCHEMA and SPANNER_SYS](../../survey/docs/spanner-schema-diff-report-20260429.md)
- [Spanner Emulator v1.5.53 versus managed Spanner INFORMATION_SCHEMA and SPANNER_SYS](../../survey/docs/spanner-schema-diff-report-20260509.md)

## P1 · Queue correctness

**Trigger** — Change in queue SDK, implementation or accounting.

Compare scalar and array renewal, expiry, invalid inputs and post-ACK delivery with a live control. Keep receive and renewal costs unknown without caller-visible commit evidence.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/queues/summary.tsv)

- [Managed queue privileges, indexed NaN predicates and ordinary-table upserts](../research/runtime-verification/managed-queue-search-upsert-20261121.md)
- [Managed Spanner queues verification, 2026-09-18](../research/runtime-verification/managed-spanner-queues-20260918.md)
- [Queue mutation counts on managed Spanner, November 10](../research/runtime-verification/queue-mutation-count-managed-20261110.md)
- [SpanBolt and Cloud Spanner Emulator queue leases](../research/runtime-verification/spanbolt-queue-lifecycle-20261211.md)

## P1 · GoogleSQL feature gates and parsers

**Trigger** — Parser or runtime dependency change, new upstream release or new function.

Pin known working and rejected controls. Repeat the [two-row delimiter controls](../research/runtime-verification/engine-controls-20261221.md#crossing-delimiters-and-sort-keys) after an engine change. On managed Spanner, check all four pairs before extending the earlier single-row observation. Treat parser, catalog, resolver and runtime as separate observations.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/focus/cases.tsv)

- [Nullable membership](../research/runtime-verification/omni-predicate-options-20261219.md#membership). On an image or binding change, compare all 48 nullable booleans per engine, including typed empty arrays.
- [GoogleSQL 2026.12.1 feature probes](../research/runtime-verification/googlesql-release-20261202.md)
- [GoogleSQL frontend releases and managed Spanner behavior](../research/runtime-verification/googlesql-release-deltas-20261125.md)
- [Parser and analyzer impact of the October 10 JSON verification](../research/runtime-verification/json-parser-analyzer-impact-20261010.md)
- [Managed quantified comparison probes, 2026-09-21](../research/runtime-verification/managed-quantified-comparisons-20260921.md)
- [Memefish origin audit, 2026-09-23](../research/runtime-verification/memefish-origin-audit-20260923.md)
- [Aggregate function and physical Agg type observations (2026-08-11)](../../research/spanner-query-plan-shape/AGGREGATE_FUNCTION_AGG_TYPE_OBSERVATIONS_2026-08-11.md)
- [GoogleSQL surface plan and capability observations (2026-08-11)](../../research/spanner-query-plan-shape/GOOGLESQL_SURFACE_CAPABILITY_OBSERVATIONS_2026-08-11.md)
- [GoogleSQL rewriter surface observations (2026-08-12)](../../research/spanner-query-plan-shape/REWRITER_SURFACE_OBSERVATIONS_2026-08-12.md)

## P2 · Seek and scan behavior

**Trigger** — Optimizer, input distribution or seek-rewriter change.

Repeat the expanded nullable and correlated fixture on managed. Separate emitted width, constraints, split bounds, missing counters and read work. Preserve the earlier tie and deletion controls.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/seek/summary.json)

- [Apply Join](../research/runtime-verification/omni-predicate-options-20261219.md#correlated-lookups) and [nullable keys](../research/runtime-verification/omni-predicate-options-20261219.md#nullable-key-equality). Repeat the 16 guard and six nullable key cases on managed Spanner. Compare query reads with node-level counter presence.
- [Managed Spanner query limits, graph casts and array-partitioned search indexes](../research/runtime-verification/managed-revalidation-20261127.md)
- [Spanner seek boundary controls for outer guards, expressions, nullability, and BETWEEN](../research/runtime-verification/seek-boundary-controls-20261211.md)
- [Seek expressions](../research/runtime-verification/seek-expression-controls-20261215.md). Controlled expression, guard, inequality, `BETWEEN`, and nullable-index probes across 228 Omni `PLAN`/`PROFILE` pairs on `2026.r4-lts.3` and `2026.r5.2` matched across both images, with a next test rerunning the existing `span2` and `span3` pair at `@x=30` across independent `Lo` distributions and separate split layouts at optimizer version 9 with pinned statistics.
- [Seek counts across nested index prefixes on managed Spanner and Omni](../research/runtime-verification/seek-count-prefix-units-20261129.md)
- [Seek width across separated integer ranges and parameter guards](../research/runtime-verification/seek-disjoint-intervals-20261201.md)
- [Typed functions in Seek Condition and Split Range](../research/runtime-verification/seek-type-function-atlas-20261202.md)
- [Predicate and join condition boundaries (2026-08-11)](../../research/spanner-query-plan-shape/CONDITION_BOUNDARY_OBSERVATIONS_2026-08-11.md)
- [Feedback draft: `seekable_key_size` reports 0 for all-equality point seeks](../../research/spanner-query-plan-shape/SEEKABLE_KEY_SIZE_FEEDBACK_DRAFT.md)
- [Timestamp-Ordered Shard Query Observations](../../research/spanner-query-plan-shape/TIMESTAMP_ORDERED_SHARD_QUERY_OBSERVATIONS.md)

## P2 · Optimizer version and statistics

**Trigger** — New version, new hint, effective version drift, or a workload that isolates a causal factor.

Track version-history rows separately. Rerun unisolated costs only with an observable discriminant. Require effective PROFILE version and named statistics package. Keep initial state and ANALYZE controls separate.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/options/profiles.tsv)

- [Index choice, grouping and read-only observation on managed Spanner](../research/runtime-verification/managed-observe-20261222.md). After a statistics or planner change, alternate two packages on unchanged rows and retain both the plan and the scan counts. For changes to observation or masking, repeat role checks at one fixed minute boundary and compare masked CLI plans with direct requests.
- [Grouping, scans and DML plans on Spanner Omni](../research/runtime-verification/group-plan-20261222.md). Retest on a disposable database after database role, optimizer version, or index layout changes, and compare the corresponding managed controls.
- [Minimum access observed for GoogleSQL DML plans](../research/runtime-verification/managed-dml-plan-20261224.md). After IAM, database role or client session changes, retest explicit read-write and inline starts with and without `write` and recheck the column omissions separately. Use only an authorized disposable fixture.
- [Offline operator fixtures for Spanner PLAN and PROFILE](../research/runtime-verification/operator-corpus-20261228.md) — replay when a renderer changes scan, join or recursive families. Recapture on a new engine before drawing conclusions about current operator selection.
- [Self-join access paths across indexes, predicates, and optimizer versions](../research/runtime-verification/self-join-access-20261228.md) — rerun when a new GoogleSQL optimizer version ships, a new Omni release changes `Hash Join` versus `Distributed Cross Apply` / `Distributed Outer Apply` selection, or secondary-index scan behavior on skewed self-joins needs reconfirmation. Use the [420-position replay](../research/runtime-verification/self-join-access-20261228.md#replaying-420-observations-across-sql-schema-and-optimizer-versions) to compare both SQL variants on each schema. Pin fresh statistics per phase and check effective options, ordered nodes and scan counters.
- [Optimizer paths, CTE spools, pipe queries, and latest-row plans](../research/runtime-verification/optimizer-paths-20261224.md). After optimizer version or statistics changes, retest the 9 distributions with duplicate and missing orders, ties, skew, non-forced controls, and separate validity filters before generalizing `APPLY_JOIN` seek pushdown or latest-row formulations. After CLI or optimizer changes, [replay the `s32` matrix](../research/runtime-verification/optimizer-paths-20261224.md#replaying-s32-with-the-cli) with a fresh pinned package. Check effective versions, scan and seek counts and both plan digests separately from row order and unordered `LIMIT` membership.
- [Foreign key validation, signed zero, package first use, and optimizer controls on Spanner Omni](../research/runtime-verification/omni-first-use-integrity-20261224.md). Recheck nested inputs at the version fallback boundary and compare nullable DDL separately for `GROUPBY_SCAN_OPTIMIZATION`. The managed follow-up below covers the two correctness questions and the timing question.
- [Grouped access paths after UNNEST and distinct active keys on managed Spanner and Spanner Omni](../research/runtime-verification/group-access-20261224.md). Retest with varied payload widths, fresh statistics packages across split layouts, and independent variation of inactive distinct-key counts.
- [Split boundaries inside key ranges, timestamp accounting, version fallback and writes after a composite foreign key on Spanner Omni](../research/runtime-verification/omni-boundary-controls-20261225.md). For the foreign key writes, continue from the managed replay below. Test a split between seed compaction and the first update. Recheck the seek and clipping rules when split placement or `SEEKABLE_KEY_SIZE` behavior changes.
- [Writes and join counts after adding a composite foreign key on managed Spanner](../research/runtime-verification/managed-fk-writes-20261225.md). On new builds, delete the stored unmatched child and an absent child on separate fresh tables, through DML and mutations. Check a matching and an unmatched insert after `ADD`.
- [GoogleSQL reference examples and query limits checked against managed Spanner and Spanner Omni](../research/runtime-verification/sql-docs-controls-20261226.md). On new builds, rerun the literal `NaN` upper bounds and the documented results that differed. Test how client libraries handle `ABORTED` from a path deeper than 100.
- [Predictions from the 2017 Spanner SQL paper tested on Spanner Omni](../research/runtime-verification/sql-paper-controls-20261226.md). On new optimizer versions, repeat the disjunctions and the generated queries. Use more than one server to test dispatch, and explain why dense runs took two fewer seeks for trailing keys outside the stored range.
- [Join predicates and statistics before and after deleting active rows](../research/runtime-verification/load-state-20261224.md). Hold the row population fixed and reverse the order of named and default package requests.
- [Single-row updates, index maintenance and commit waits on managed Spanner and Spanner Omni](../research/runtime-verification/update-costs-20261224.md). Reverse the DML and Mutation API order for fixed keys. Measure multiple participant counts on a dedicated managed deployment.
- [Managed replay of foreign key validation, signed-zero projections and statistics first use](../research/runtime-verification/managed-first-use-20261224.md). On new builds, test fresh and existing rows independently. Check zero signs in raw projections and conjunctions before attributing differences to an index update. Alternate sessions at a common timestamp with explicit packages and distinguish access choice from scan work.
- [Descending latest-row indexes, scheme lookups, and batched apply joins on managed Spanner and Omni](../research/runtime-verification/latest-index-20261224.md). Retest with `CreatedAt` ties, `EndAt` or `DeletedAt` filters, and latest-row-dependent `Details` timestamps before generalizing `VersionsLatestDesc` savings. Check `BATCH_MODE` defaults separately across engines whenever partial `LIMIT` scan totals diverge.
- [API version requests](../research/runtime-verification/omni-predicate-options-20261219.md#optimizer-version-and-statistics-packages). After a rollout, compare each alias with the numbered controls under one frozen package.
- [Open questions about Spanner query plans and execution](../research/runtime-verification/optimizer-open-questions.md) — update each question, its status and its next action here.
- [Foreign key validation and signed-zero reads on managed Spanner](../research/runtime-verification/managed-integrity-20261222.md). After the [four-column and initial-read controls](../research/runtime-verification/managed-first-use-20261224.md), compare writes on new table pairs and test typed `FLOAT32` separately.
- [Plan and result controls](../research/runtime-verification/omni-plan-questions-20261222.md). Compare distinct parent projections and base rows across DDL. Recheck signed zero in one snapshot and repeated field names by ordinal. Vary first use of each column under each package.
- [Saved Omni comparisons](../research/runtime-verification/omni-open-review-20261222.md). Change the bound on a trailing key, rows per sort group and placement of late writes. Compare the recorded SQL with the reads and the advisor's DDL with committed mutations.
- [PROFILE fields](../research/runtime-verification/profile-statistics.md) and [node timing controls](../research/runtime-verification/omni-node-clocks-20261217.md). Recheck the child end gap when a consumer stops early. Vary concurrency at fixed execution count to test which intervals contribute to latency.
- [Omni tests of Q7, Q9, Q16 and Q17](../research/runtime-verification/omni-optimizer-counterprobes-20261217.md). When the plan stays fixed, compare first use of the statistics package, columns touched and projected, distinct obsolete index entries and exact snapshots across compactions.
- [Q6 width and repeated-expression controls](../research/runtime-verification/omni-counterprobes-20261226.md#q6). Randomize order and compare identical statements before attributing a change in local output to an expression or split placement.
- [Q6, Q7, Q8 and Q14 on Omni](../research/runtime-verification/omni-operator-controls-20261221.md). Repeat the width, package and reference controls on new builds. Check the [effect on row selection](../research/runtime-verification/omni-plan-questions-20261222.md#q21) separately from write counts.
- [Q8, Q9, Q11 and Q17](../research/runtime-verification/omni-open-controls-20261220.md). Keep the fifth arm, gap placement, sibling subquery and edit distribution as controls when testing new variants.
- [What does a public Spanner plan leave open?](../research/runtime-verification/optimizer-open-questions-20261215.md)
- [Join type and method matrix](../research/runtime-verification/join-type-method-matrix.md)
- [Omni resource limits and PROFILE](../research/runtime-verification/omni-profile-resources-20261219.md). Vary placement at fixed build bytes and measure memory pressure during overlapping joins. Check client and server timings separately before attributing a change to the CPU quota.
- [When does a hash join read Probe again?](../research/runtime-verification/managed-hash-join-20261213.md)
- [Which optimizer changes carried over to managed Spanner?](../research/runtime-verification/managed-optimizer-replay-20261213.md)
- [How column distributions change index choice in a self-join](../research/runtime-verification/ndv-index-choice-20261212.md)
- [Large IN lists at optimizer versions 7 and 8](../research/runtime-verification/omni-large-in-20261212.md)
- [Effective optimizer versions and scan counts on Omni](../research/runtime-verification/omni-optimizer-access-20261213.md)
- [When does a v5 request use v4, and when does v5 scan the table?](../research/runtime-verification/omni-optimizer-controls-20261212.md)
- [What the plan misses about grouping and joins](../research/runtime-verification/omni-optimizer-joins-20261212.md)
- [Literal patterns, aggregation and back joins on Omni](../research/runtime-verification/omni-optimizer-patterns-20261213.md)
- [Omni query plans across optimizer versions and explicit statistics packages](../research/runtime-verification/omni-optimizer-statistics-matrix-20261212.md)
- [Reusing optimizer statistics across schema and data changes](../research/runtime-verification/omni-statistics-lifecycle-20261212.md)
- [GoogleSQL hints by Spanner optimizer history entry](../research/runtime-verification/optimizer-hints-20261214.md)
- [Spanner query optimizer versions and observed behavior](../research/runtime-verification/optimizer-version-history.md)
- [Factorized-mode plan observations (2026-08-11)](../../research/spanner-query-plan-shape/FACTORIZED_MODE_OBSERVATIONS_2026-08-11.md)
- [Hint Position Audit](../../research/spanner-query-plan-shape/HINT_POSITION_AUDIT_2026-08-04.md)
- [Optimizer Decision Control And Plan Observability](../../research/spanner-query-plan-shape/OPTIMIZER_DECISION_CONTROL_AND_OBSERVABILITY.md)
- [Optimizer version 9: real-instance observations and Omni probe design (2026-07-28)](../../research/spanner-query-plan-shape/OPTIMIZER_V9_REAL_INSTANCE_NOTES_2026-07-28.md)
- [Optimizer Version Matrix Observations](../../research/spanner-query-plan-shape/OPTIMIZER_VERSION_MATRIX_OBSERVATIONS.md)
- [Optimizer Version Rendered Examples](../../research/spanner-query-plan-shape/OPTIMIZER_VERSION_RENDERED_EXAMPLES.md)
- [Set-operation and DISTINCT hint observations (2026-08-04)](../../research/spanner-query-plan-shape/SET_OPERATION_DISTINCT_HINTS_2026-08-04.md)
- [Spanner Optimizer Versions And Hints](../../research/spanner-query-plan-shape/SPANNER_OPTIMIZER_AND_HINTS.md)

## P2 · Write counts and index alternatives

**Trigger** — Index replacement decision, mutation model or schema feature change.

Keep direct CommitStats, modeled intervals, byte samples and lifecycle costs apart. Prioritize a new transaction class, filtered membership or a same-key interaction over repeating fixed seeds.

- [Q13 short write histories](../research/runtime-verification/omni-counterprobes-20261226.md#q13). Recheck near an advice threshold over longer intervals. Compare changes from each database’s own baseline and verify the raw advice before accepting a summary.
- [When an index saves work on Spanner Omni](../research/runtime-verification/storage-probes-20261222.md). The [managed replay](../research/runtime-verification/managed-observe-20261222.md#replaying-the-storage-suite) covered the ordered disjunction, generated columns, descending foreign keys, nullable keys, interleaving and logical deletes. For new key layouts, fix statistics and compare both scan counters and CommitStats.
- [Composite foreign key order](../research/runtime-verification/fk-key-permutations-20261221.md). Compare the forward primary key prefix and inverse index key in all 216 paired cases. Use the [managed replay](../research/runtime-verification/managed-integrity-20261222.md#q20) to distinguish new writes from validation of existing rows.
- [When an UPDATE rewrites a stored index entry](../research/runtime-verification/update-index-mutation-counts-20261220.md). Recheck key and stored-column changes across DML and buffered updates when the estimator changes. Replay the 1,024 cases with old images. Keep the separate Omni controls distinct from managed observations.
- [What Spanner counts for a write](../research/runtime-verification/managed-transaction-bytes-20261219.md). Recheck the 246/247 and 32-bit boundaries after a byte-accounting change. Compare array and packed message updates, including a stored copy, and keep missing transaction tags separate from zero-byte writes. For a read-counter change, repeat the 96 Omni boundary cases on managed Spanner and vary the number of rows in one read.
- [Index keys and generated-column rewrites](../research/runtime-verification/managed-index-shapes-20261217.md). Recheck GoogleSQL after changes to expression matching, key order or NULL placement. Compare the full primary-key order and direction before omitting a trailing `id`. Vary the lookup mix and compare ordered results, scan targets and insert counts with and without `STORING`. PostgreSQL is an archived reference and needs no rerun.
- [Managed replay of the optimizer-8 PROFILE schema matrix](../research/runtime-verification/managed-profile-168-20261207.md)
- [Managed replay of the optimizer-9 PROFILE schema matrix and foreign-key scan](../research/runtime-verification/managed-profile-181-20261211.md)
- [Managed replay of the PROFILE selectivity fixtures](../research/runtime-verification/managed-profile-184-20261212.md)
- [Comparing index layouts with pinned statistics on managed Spanner and Omni](../research/runtime-verification/managed-profile-199-20261214.md)
- [Managed and Omni PROFILE and CommitStats across three index layouts](../research/runtime-verification/managed-profile-schema-20261204.md)
- [Mixed mutation-count upper bounds for disjoint primary keys](../research/runtime-verification/mixed-disjoint-key-bounds-20261112.md)
- [Mutation counts on Omni LTS.2 and Emulator, November 10](../research/runtime-verification/mutation-count-20261110.md)
- [Observed indexes and explicit mutation-count scenarios in plan reports](../research/runtime-verification/mutation-count-feedback-20261112.md)
- [Managed mutation-count integration, November 10](../research/runtime-verification/mutation-count-managed-20261110.md)
- [Testing Spanner index advice against an existing index](../research/runtime-verification/query-advice-index-replacement-20261214.md)
- [Singers mutation estimates and managed Spanner CommitStats](../research/runtime-verification/singers-mutation-count-managed-20261204.md)
- [Mixed mutation-count transactions and minimal retained evidence](../research/write-analysis/mixed-transactions-and-evidence-20261112.md)
- [Mutation-count analysis alternatives, November 10](../research/write-analysis/mutation-count-alternatives-20261110.md)
- [Mutation-count DDL and DML reference audit, November 10](../research/write-analysis/mutation-count-reference-audit-20261110.md)

## P2 · Runtime portability and integration

**Trigger** — Default image, CLI acquisition, proto, or boot path change.

Turn live descriptor checks into regression tests. Separate command-owned pins from measured image identities. Keep historical releases as comparisons.

[December 15 control](../research/runtime-verification/evidence/reverification-20261215/proto/report.json)

- [Catalog identity rules on Emulator and Omni, 2026-09-06](../research/runtime-verification/catalog-identity-20260906.md)
- [Remote function plans on Omni LTS.3, r5.2 and r6](../research/runtime-verification/omni-r6-integration-20261202.md)
- [Scan-local PLAN contracts and report collection on Spanner Omni, November 8](../research/runtime-verification/plan-report-access-paths-omni-20261108.md)
- [Compact PLAN summaries on Spanner Omni LTS, November 8](../research/runtime-verification/plan-summary-omni-lts-20261108.md)
- [Repository hardening verification, November 8](../research/runtime-verification/repository-hardening-20261108.md)
- [Emulator 1.5.59 and Omni r4 LTS.2 and r5.1 verification, November 8](../research/runtime-verification/runtime-upgrades-20261108.md)
- [spanemuboost v0.4.10-alpha.1 downstream compatibility, 2026-10-07](../research/runtime-verification/spanemuboost-alpha-downstream-20261007.md)
- [Spanner Omni 2026.r2.1-beta and managed-Spanner PLAN comparison on 2026-08-24](../research/runtime-verification/spanner-omni-2026.r2.1-beta-managed-plan-comparison-20260824.md)
- [Spanner Omni 2026.r2.1-beta retained runtime verification](../research/runtime-verification/spanner-omni-2026.r2.1-beta-verification.md)
- [Spanner Omni 2026.r3-beta verification](../research/runtime-verification/spanner-omni-2026.r3-beta-verification.md)
- [Spanner Omni 2026.r4-lts verification](../research/runtime-verification/spanner-omni-2026.r4-lts-verification.md)
- [Spanner Omni Plan Verification (2026-06-12)](../../research/spanner-query-gen/PLAN_REPORT_OPERATOR_COVERAGE_2026-06-12.md)

## P2 · Data layout, telemetry and contention

**Trigger** — A new controllable layout, age window or telemetry source.

Require fresh versus aged data, physical layout controls and repeated sessions before attributing effects to compaction, block boundaries or locks.

- [CPU limits and adding a server to a single Spanner Omni zone](../research/runtime-verification/omni-cpu-zone-20261224.md). Recheck a new scheduler, image or deployment mode with a fixed period, CPU eligibility and split layout. Confirm both server roles and compare endpoint traffic before inferring a route.

- [Managed Spanner replay of ORDER BY LIMIT, commit waits, and request tags](../research/runtime-verification/managed-order-limit-20261206.md)
- [ORDER BY LIMIT scans, commit contention, and request tags in Spanner Omni](../research/runtime-verification/omni-order-limit-replay-20261206.md)
- [Major compaction, index history and timestamp boundaries](../research/runtime-verification/major-compaction-20261216.md). Vary the write size and time between an update and compaction. Record deleted entries separately for each projection and confirm historical reads by their returned timestamps.
- [Deleted rows on Omni](../research/runtime-verification/omni-deleted-rows-20261220.md) records the Omni measurements. Repeat the two-compaction sequence at the same exact timestamp on managed Spanner and compare both access paths.
- [Split points and major compaction on Omni](../research/runtime-verification/omni-split-compaction-20261216.md). Record the requested and listed keys. Check each boundary with adjacent rows and compare the same predicates before adding points, after adding them and after the next compaction.
- [Choosing a Timestamp Condition across multiple columns](../research/runtime-verification/timestamp-columns-20261222.md). Repeat the insert-only NULL density sweep on managed Spanner. Vary placement at constant density, reverse predicate order and retain both scan counters before and after compaction.
- [What a zero-match scan counts on Spanner Omni](../research/runtime-verification/omni-scan-rechecks-20261222.md). On managed Spanner, separate projection from the overlap of updated keys, contrast omission and explicit NULL, and compare timestamp bounds before and after compaction. Repeat the six-package sequence on unchanged rows.
- [Timestamp Condition without tiered storage](../research/runtime-verification/timestamp-condition-20261207.md)

## P2 · GQL, search and remote functions

**Trigger** — Runtime or documentation changes affecting these specific paths.

Repeat ordered membership and LIMIT with unique tie breakers. Preserve dialect, endpoint validation, separate-index OR and AND, and evidence of execution separately.

- [Emulator GQL ordering is already broken in the first announced graph release](../research/runtime-verification/emulator-gql-ordering-release-bisect-20261031.md)
- [Emulator GQL ordering: verified loss of order metadata](../research/runtime-verification/emulator-gql-ordering-root-cause-20261030.md)
- [Remote Function endpoints and full-text search across indexes](../research/runtime-verification/remote-function-endpoints-and-search-branches-20261210.md)
- [GQL hint and optimizer-version observations (2026-08-11)](../../research/spanner-query-plan-shape/GQL_HINT_VERSION_OBSERVATIONS_2026-08-11.md)
- [GQL surface plan observations (2026-08-11)](../../research/spanner-query-plan-shape/GQL_SURFACE_OBSERVATIONS_2026-08-11.md)
- [N-gram Search Plan Observations (2026-08-13)](../../research/spanner-query-plan-shape/NGRAM_SEARCH_OBSERVATIONS_2026-08-13.md)

## P2 · Metadata lifecycle and managed SQL

**Trigger** — Documented behavior, dialect support, default, or drift changes.

Retain dated controls. Recheck the affected SQL, GQL, PostgreSQL, JSON or DDL cases with paired inputs instead of copying all release snapshots. Never infer actual object behavior from column availability.

- [Managed Spanner, Omni r4, and Emulator comparison, 2026-10-05](../research/runtime-verification/cross-engine-comparison-20261005.md)
- [Managed documentation cases on Omni r5, r4 LTS patch and Emulator 1.5.59](../research/runtime-verification/cross-engine-doc-delta-20261030.md)
- [JSON and Change Streams across managed Spanner, Omni r4, and Emulator 1.5.58](../research/runtime-verification/cross-engine-json-and-change-streams-20261010.md)
- [November 12 managed controls on Omni LTS, Omni r5 and Emulator](../research/runtime-verification/cross-engine-managed-recheck-20261112.md)
- [Spanner documentation delta through October 30, reviewed October 31](../research/runtime-verification/documentation-delta-review-20261031.md)
- [October 31 documentation controls across engines and memefish gaps](../research/runtime-verification/documentation-runtime-and-memefish-audit-20261031.md)
- [Managed Spanner ordinary column semantic options, 2026-09-18](../research/runtime-verification/managed-column-semantic-options-20260918.md)
- [Managed Spanner documentation-delta revalidation, 2026-10-29](../research/runtime-verification/managed-documentation-delta-revalidation-20261029.md)
- [Managed Spanner documentation history and incomplete preflight, 2026-10-21](../research/runtime-verification/managed-documentation-history-and-preflight-20261021.md)
- [Managed Spanner JSON and documentation-diff verification, 2026-10-10](../research/runtime-verification/managed-json-comparison-and-change-streams-20261010.md)
- [Managed placement metadata and function privileges on Omni r5.2 and Emulator](../research/runtime-verification/managed-placements-and-omni-privileges-20261124.md)
- [Managed Spanner September release verification, 2026-09-22](../research/runtime-verification/managed-release-notes-20260922.md)
- [Managed Spanner revalidation, 2026-09-29](../research/runtime-verification/managed-revalidation-20260929.md)
- [Managed Spanner revalidation, 2026-10-05](../research/runtime-verification/managed-revalidation-20261005.md)
- [Managed Spanner revalidation, 2026-10-11](../research/runtime-verification/managed-revalidation-20261011.md)
- [Managed Spanner revalidation and query-statistics documentation, November 5](../research/runtime-verification/managed-revalidation-20261105.md)
- [Managed Spanner revalidation and documentation audit, November 8](../research/runtime-verification/managed-revalidation-20261108.md)
- [Managed Spanner revalidation and parameterized views, November 12](../research/runtime-verification/managed-revalidation-20261112.md)
- [Managed Spanner revalidation and Omni differences review, November 3](../research/runtime-verification/managed-revalidation-and-omni-differences-20261103.md)
- [Managed Spanner trial revalidation, 2026-10-23](../research/runtime-verification/managed-trial-revalidation-20261023.md)
- [Managed vector index rebuild verification, 2026-09-19](../research/runtime-verification/managed-vector-rebuild-20260919.md)

## P3 · Signed zero in joins

**Trigger** — Reopen [Q21](../research/runtime-verification/optimizer-open-questions.md#q21) if an actual workload depends on the sign of zero or new evidence changes the explanation. Skip routine reruns on version changes.

- [Signed zero in right-side join predicates on managed Spanner and Spanner Omni](../research/runtime-verification/managed-signed-right-20261226.md). Compare the baseline and the `IF` guard with both zero signs in `R`. Trace the sign test to the original column.
- [Signed zero in join predicates and anti-join deletes on managed Spanner and Spanner Omni](../research/runtime-verification/managed-signed-join-20261225.md). Check matched pairs and surviving rows independently before drawing conclusions about an anti-join `DELETE`.

## P3 · PLAN vocabulary and historical candidates

**Trigger** — New node or missing PlanNode field, renderer or contract change.

Preserve the original evidence. Extract hard test inputs with provenance first. Re-run only when a new operator or renderer boundary appears.

- [Plan Contract Surface And Candidates](../../research/spanner-query-gen/PLAN_CONTRACT_CANDIDATES.md)
- [AI Function PLAN Observations (2026-08-13)](../../research/spanner-query-plan-shape/AI_PLAN_OBSERVATIONS_2026-08-13.md)
- [Compact-Tree-Metadata Plan Shape Observations](../../research/spanner-query-plan-shape/COMPACT_TREE_METADATA_OBSERVATIONS.md)
- [Operator Verification Follow-up](../../research/spanner-query-plan-shape/OPERATOR_VERIFICATION_FOLLOWUP.md)
- [Plan Vocabulary Inference Observations](../../research/spanner-query-plan-shape/PLANVOCAB_INFERENCE_OBSERVATIONS.md)
- [Query Execution Operator Plan Shape Observations](../../research/spanner-query-plan-shape/QUERY_EXECUTION_OPERATORS_OBSERVATIONS.md)
- [Unobserved Query Plan Probe Matrix (2026-07-10)](../../research/spanner-query-plan-shape/UNOBSERVED_PLAN_PROBE_MATRIX_2026-07-10.md)

## P3 · History, indexes and retention

**Trigger** — Archive policy or proposed relocation.

Preserve the change boundary, source, links and migration ledger. Revalidate hashes and consumers before any move.

- [Runtime Verification History Organization](../research/runtime-verification/organization.md)
- [Historical research evidence retention review, November 12](../research/runtime-verification/research-evidence-retention-20261112.md)
- [Legacy Research](../../research/README.md)
- [Resolved TODO Archive (snapshot 2026-06-12)](../../research/archive/RESOLVED_TODO_2026-06-12.md)
- [spanner-query-gen Research](../../research/spanner-query-gen/README.md)
- [spanner-query-plan-shape Research](../../research/spanner-query-plan-shape/README.md)
