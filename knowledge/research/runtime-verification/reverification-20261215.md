---
type: Research Note
title: December 15 cross-engine rechecks and replay priorities
description: Retest catalog reads, generated result shapes, foreign keys, aggregates, queues and seek behavior with explicit runtime and scope controls.
tags: [runtime-verification, google-sql, spanner, omni, emulator, coverage]
status: draft
sources:
  - id: observations
    resource: evidence/reverification-20261215/
    title: December 15 controls and compact observations
  - id: sweep
    resource: optimizer-hints-20261214.md
    title: Original optimizer and hint matrix
  - id: program
    resource: https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2
    title: Program snapshot for the local checks
---

# Cross-engine rechecks on December 15, 2026

The [verification register](../../references/verification-register.md) groups studies by the next decision. This pass tested selected cases on December 15 JST. Managed Spanner received read-only GoogleSQL queries. All database creation and writes ran on local containers. No PostgreSQL runtime was exercised.

The Omni targets were 2026.r4-lts.3 (LTS), 2026.r5.2, 2026.r6 and 2026.r6.1 on linux/arm64. Emulator targets varied by test. See [pins](evidence/reverification-20261215/differential/runtimes.json) and the batch-specific records below. No issue status or latest release was inferred. Counts across batches overlap.

**Next decision.** Preserve the measured query shapes as local regressions. For managed work, prioritize the physical schema and reader replay, then the lease controls, then the smaller seek matrix. Each needs a new disposable fixture. These are follow-up experiments.

## P1. Resolve differences that change advice to users

- **[Catalog reads](evidence/reverification-20261215/qualification/counts.json)**
  - In the September fixture (`24` array columns and `24` JSON string companions in `SPANNER_SYS`), bare and qualified names behaved alike on managed Spanner, Omni `2026.r4-lts.3`, and Omni `2026.r6.1`. All `24` arrays failed with `Unimplemented` under `LIMIT 0` and succeeded under `LIMIT 1`, while all `24` JSON strings succeeded with either limit. In a separate four-spelling control on `QUERY_STATS_TOP_MINUTE.CPU_SECONDS_DISTRIBUTION`, `WHERE FALSE` passed and `WHERE FALSE LIMIT 1` failed. For each spelling at `LIMIT 1`, 32 of 48 managed reads returned a row. Neither local image returned a row from those views. These results establish queryability for this fixture only.
  - *Next check* — Keep the unfiltered `LIMIT 1` probe and count decoded rows separately.
- **[Generated code](evidence/reverification-20261215/differential/cases.tsv)**
  - Of `70` historical queries, the analyzer accepted `10` that `PLAN` rejected on each of four Omni images. The other 60 split into 57 exact metadata matches, two name-only changes for anonymous fields and one query rejected by both sides. Current `vet` and `generate` both accepted `5` of those `10` (down from `7` generated in the historical record), covering windows, arrays of structs, search scoring, pending timestamps, and approximate distance. A managed CTE control with `0` and `2` rows reproduced failures for window expressions and direct `ARRAY_AGG(STRUCT(...))`, while both a typed empty-array fallback and an array subquery worked for the aggregate on both inputs (covering only part of the physical fixture).
  - *Next check* — Compare the same physical DDL, `PLAN` metadata, and generated Go reads on a disposable managed database before adding new diagnostics.
- **[Foreign keys and DDL](evidence/reverification-20261215/emulator/comparison.tsv)**
  - `2` of `46` Emulator checks changed between `v1.5.60` and `v1.5.61` on `linux/amd64` (both for `#424`), where catalog and exported DDL now expose `score_version` as `1` in the tested case. Orphan rows from `#426` and `#427` still appeared, while matched negative controls rejected invalid rows. No conclusion about issue status follows from this replay.
  - *Next check* — Keep these integrity checks on image upgrades.
- **[Aggregate ordering](evidence/reverification-20261215/focus/cases.tsv)**
  - On the minimal delimiter and order expression, managed Spanner returned `a`, while all four Omni targets and Emulator `v1.5.61` returned `Internal` with no hint. Changing the constant or dropping that sort key succeeded. Toggling auto-parameterization left the managed and Omni split unchanged, and Emulator rejected the explicit hint.
  - *Next check* — Replay the positive and negative controls after an engine change.
- **[Queues](evidence/reverification-20261215/queues/summary.tsv)**
  - In local tests with four distinct multiplexed sessions on Emulator `v1.5.60`, Emulator `v1.5.61`, and SpanBolt `0.7.0`, both a scalar inside an array and a bound array renewed a lease. Unknown input produced one row without a new token on both Emulator images and `InvalidArgument` on SpanBolt. `ACK` succeeded once, returned `NotFound` on retry, and no row arrived in the two follow-up windows for either binding. With two waiting receivers and a send `150` ms after start signals, each Emulator returned one message per trial in three `2`-second trials, and SpanBolt returned none. Preseeding yielded one message per trial on each target. Bounded waits cannot prove permanent loss.
  - *Next check* — Recheck with a matched managed queue, and keep `RECEIVE` and `RENEWLEASE` costs unknown until caller-visible accounting exists.

### Minimal controls to retain

The [matrix based on the September fixture](evidence/reverification-20261215/qualification/cases.json) tests spelling and limit independently. Compare these statements against the same runtime.

```sql
SELECT CPU_SECONDS_DISTRIBUTION FROM SPANNER_SYS.QUERY_STATS_TOP_MINUTE LIMIT 0;
SELECT CPU_SECONDS_DISTRIBUTION FROM SPANNER_SYS.QUERY_STATS_TOP_MINUTE LIMIT 1;
SELECT CPU_SECONDS_DISTRIBUTION FROM SPANNER_SYS.QUERY_STATS_TOP_MINUTE WHERE FALSE;
SELECT CPU_SECONDS_DISTRIBUTION FROM SPANNER_SYS.QUERY_STATS_TOP_MINUTE WHERE FALSE LIMIT 1;
```

In that order the codes were `Unimplemented`, `OK`, `OK`, `Unimplemented`. [Per-query counts](evidence/reverification-20261215/qualification/cases.tsv) distinguish acceptance with no rows from a populated sample. The 232 cases per engine include six extra columns and 16 spelling controls. Keep the current unfiltered `LIMIT 1` probe in [survey](https://github.com/apstndb/spanalyzer/blob/1fa18f6a0215037e0ddf290f91a8abcf079382a2/survey/spannersys/audit.go#L495).

The [ordering control](evidence/reverification-20261215/focus/queries.json) isolates one expression. Only the first query had the service split. Removing that key can change results in general, so use this control for regression testing.

```sql
SELECT STRING_AGG('a', '' ORDER BY CAST('' AS STRING), x) AS v FROM (SELECT 1 AS x);
SELECT STRING_AGG('a', '' ORDER BY CAST('z' AS STRING), x) AS v FROM (SELECT 1 AS x);
SELECT STRING_AGG('a', '' ORDER BY x) AS v FROM (SELECT 1 AS x);
```

### What the generated readers did

Seven local runtime configurations each ran 21 calls to 11 generated `*All` functions. The [147 calls](evidence/reverification-20261215/readers/calls.tsv) used Spanner Go client v1.96.2. Every Omni target rejected all five original shapes. On Emulator 1.5.59 (both architectures) and 1.5.61 (amd64), the direct aggregate returned a NULL array for empty input and two elements for seeded input. The search/score projection also executed there. Never infer a successful managed read from generation or an Emulator result.

For all seven configurations, the typed fallback and the array subquery decoded a non-NULL empty slice and both seeded elements. The two ordered variants decoded the exact expected order. The unordered fallback checked membership only. The search predicate and vector ordering controls returned ID 1 after seeding, and the ordered vector query reported distance zero. The separate [write probe](evidence/reverification-20261215/differential/summary.json) matched the stored timestamp to its commit. These observations use different valid contexts for the operations. Only the aggregate fallback and the array subquery were tested against both managed CTE cardinalities as well.

```sql
SELECT ARRAY_AGG(STRUCT(Id, S)) AS a FROM T;
SELECT COALESCE(ARRAY_AGG(STRUCT(Id AS Id, S AS S) ORDER BY Id),
                ARRAY<STRUCT<Id INT64, S STRING>>[]) AS a FROM T;
SELECT ARRAY(SELECT AS STRUCT Id, S FROM T ORDER BY Id) AS a;
```

[DDL for T](evidence/reverification-20261215/differential/rowtype.sql) · [Managed controls](evidence/reverification-20261215/readonly/observations.jsonl) · [All query shapes](evidence/reverification-20261215/differential/sql.tsv) · [Decoded values checked](evidence/reverification-20261215/readers/check.py) · [Returned types and errors](evidence/reverification-20261215/differential/findings.tsv)

### Catalog and lease boundaries

On the [100-case read matrix](evidence/reverification-20261215/catalog/cases.tsv), each Omni target matched 99 managed status codes. The aggregate ordering example accounted for the difference. This comparison includes smoke and repeated controls and excludes payload equality. Two managed metadata passes matched the November 5 and November 30 retained projections in column name, type and ordinal. The [column comparison](evidence/reverification-20261215/catalog/column-delta.tsv) uses the same catalog queries across engines.

| Advertised columns | Managed | Omni LTS and r5.2 | Omni r6 and r6.1 | Emulator 1.5.59–1.5.61 tested configurations |
| --- | ---: | ---: | ---: | ---: |
| INFORMATION_SCHEMA | 310 | 310 | 310 | 204 |
| SPANNER_SYS | 630 | 598 | 624 | 0 |

On r6 and r6.1 the six missing managed columns were the lock latency distribution and JSON companion across the three `TXN_STATS_TOP_*` views. The Emulator returned a direct supported-version result even though this column query advertised no `SPANNER_SYS` columns. A catalog count does not establish behavior or equivalent PLAN support.

In the [lease windows](evidence/reverification-20261215/queues/observations.tsv), the first poll began about 400 ms after expiration, the second around 3.1 s later than expiration. Both Emulator builds delivered in the first window and SpanBolt in the second for both original and renewed expiry. This was one sequence per target, with a successful receive changing the subsequent state. It cannot establish a delivery threshold. On the longer concurrent receive, the two Emulator expiry timestamps were about ten seconds apart. Counting these rows alone would overstate simultaneous delivery. Repeated trial columns in [the summary](evidence/reverification-20261215/queues/summary.tsv) describe one common sequence per target.

## P2. Repeat only with a discriminating control

- **[Hash and nullable lookups](evidence/reverification-20261215/seek/scans.tsv)**
  - Equal compact fields across `291` `PLAN` and `PROFILE` observations on each of the two Omni images support the measured hash and nullable lookup behavior. On the full `v9` hash example, a computed inner expression measured width `3` and `20` seeks, while a stored hash or tested CTE measured width `0` and omitted the seek counter for both batch settings.
  - Never turn missing counters into zeros, and prioritize managed replication of the `58` added cases.
- **Statistics and sweep discipline.** Record the requested and effective optimizer version and named statistics package. Require a new optimizer version, changed data distribution, or targeted new control to justify repeating large sweeps, and keep scan work separate from commit counts, storage bytes, and migration costs.
- **Observation lifecycle.** Keep dates and runtime identities when recording a new observation, and replace only superseded conclusions after validating every source link and consumer.

### Optimizer and statistics follow-up

The [97-case matrix](evidence/reverification-20261215/seek/probe.go.txt) combined 39 retained cases with 58 [additional cases](evidence/reverification-20261215/seek/extra.go.txt). Each ran PLAN at requested v5 and v9 plus PROFILE at effective v9. The [retained 117 observations](evidence/reverification-20261215/seek/summary.json) matched on LTS. A [second capture using inspected per-platform pins](evidence/reverification-20261215/seek/pinned.json) also matched all 291 compact observations per image. For r6.1 the locally tagged digest and the per-platform pin differ, with matching ordered [filesystem layer hashes](evidence/reverification-20261215/seek/image-layers.json). Only the second capture asserts in-process inspection. Equality applies to the retained fields and fixture.

- Both `BATCH_MODE` settings read 40 rows and returned 20 on the hash comparison. Width and seeks changed without changing these row counts. False and NULL guards lacked scan-local execution counters.
- A bound NULL with ordinary equality returned zero rows after reading two nullable index entries or one nullable primary-key entry. `IS NOT DISTINCT FROM` returned two and one respectively. The semantic distinction matters when interpreting residual filters.
- The [36 PROFILE cases](evidence/reverification-20261215/options/profiles.tsv) used each Omni database's own explicitly selected `analyze_*` package. At v7 all three choices read two rows. At v8 and v9 default and `USE_UNENFORCED_FOREIGN_KEY=TRUE` skipped the parent and read one. FALSE read two. All returned the valid child. The attempted database-level setting was rejected on each image. See the [exact statements](evidence/reverification-20261215/options/main.go.txt). A retention-period control succeeded. The [ALLOW_GC toggles](evidence/reverification-20261215/options/observations.json) changed the statistics metadata without an equivalent `ALTER STATISTICS` in exported DDL. These controls do not measure the generation interval or garbage collection.
- On [Omni LTS](evidence/reverification-20261215/proto/single-vs-duplicate.json), listing the same descriptor once and twice changed the configuration hash but preserved the merged descriptor and operator-tree hashes. The field and message queries reported eight and seven normalized operators. The report identifies a configured runtime pin. Its effective optimizer version and package are unrecorded. Promote this positive control to a tagged regression.

### What to replay from the December 14 optimizer data

This is an [offline recount](evidence/reverification-20261215/optimizer.json) of saved December 14 data. It adds no new cloud measurements. Of 378 cases, 340 succeeded on both services and the others did not reach PROFILE. Among the successes, 279 pairs matched the retained PLAN labels, 301 matched tree labels and 319 matched rows scanned. Of the 378 cases, 210 directly tagged 15 of the [43 history entries](evidence/reverification-20261215/optimizer.tsv). A blank tag does not imply a gap in the other studies. Two cases have two labels, so per-entry counts overlap.

| Prioritize next | Effective version | Managed reads | Omni reads | Distinguishing comparison |
| --- | ---: | ---: | ---: | --- |
| 5.1 | 4 | 110 | 50,010 | Repeat S1 sampling and force the driving alias separately |
| 6.3 | 5 | 24 | 12,000 | Roll back the same update after each forced base/index control |
| 6.1 and 7.3 | 6 | 724 | 1,444 | Replay the shared outer join once and compare its branches with forced Hash |
| 9.6 | 9 | 40 | 4,858 | Bind zero versus literal zero, then compare forced union and base paths and deleted rows |

These five labeled differences represent four requests. The other 16 scan-count differences were outside the history labels. See the [December 14 note](optimizer-hints-20261214.md#where-the-services-diverged) for the paired controls and the limits of attribution. Prioritize incremental evidence over reproducing the whole batch.

## Keep as history or wait for a new observable

- **Already followed up.** The November 25 graph candidates have a November 27 fixture. The October 31 interrupted run has a November 3 follow-up. Preserve partial runs as partial and link later observations. Do not interpret a historical resource reference as permission to change it.
- **Writes and storage.** Reopen on a new operation, change in index membership or observed discrepancy. Separate index coexistence from steady state, weigh per-operation costs by frequency and compare transaction bytes as well as mutations. Missing tags are missing evidence. Transaction byte averages do not measure physical storage or billing.
- **Timing and physical effects.** Keep timestamp pushdown and lock timing conditional on the measured fixture. Aged data, independent layout controls and repeated windows are needed to test storage hypotheses. A single local run cannot verify distributed bytes, optimizer estimates, or a multi-day retention policy.
- **Surface changes.** Replay GQL ordering with unique tie breakers, remote function validation, search-index choices and PostgreSQL controls when a relevant engine, schema or documented behavior changes. Keep PLAN acceptance separate from execution.

## Reproduction inputs

Run database probes only against dedicated test fixtures. The retained Go sources use the [program snapshot](https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2) or the accompanying module inputs. Copy `.go.txt` files into scratch with a `.go` extension. Keep each probe in its own directory.

- [Catalog statements](evidence/reverification-20261215/catalog/cases.json) and [targets](evidence/reverification-20261215/catalog/runtimes.json) distinguish normal reads from PLAN. [Aggregate controls](evidence/reverification-20261215/focus/queries.json) change one choice at a time.
- [Analyzer and runtime probe](evidence/reverification-20261215/differential/main.go.txt), [generator results](evidence/reverification-20261215/differential/cli.tsv), [reader fixture](evidence/reverification-20261215/readers/fixture.py) and [reader probe](evidence/reverification-20261215/readers/probe.go.txt) separate acceptance, execution and decoding. The reader fixture reconstructs the SQL and DDL in a fresh directory.
- [Emulator controls](evidence/reverification-20261215/emulator/main.go.txt) and [image identities](evidence/reverification-20261215/emulator/summary.json) scope the comparison. [Queue probe](evidence/reverification-20261215/queues/probe.go.txt) and [targets](evidence/reverification-20261215/queues/runtimes.json) record session use, delays and bounded receive windows.
