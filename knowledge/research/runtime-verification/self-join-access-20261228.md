---
type: Research Note
title: Self-join access paths across indexes, predicates, and optimizer versions
description: Managed Spanner and Omni 2026.r5.2 self-join comparisons across optimizer versions 3 through 9, with 216 initial conditions and a 420-position replay of SQL variants before and after adding an index.
status: draft
tags: [spanner, googlesql, optimizer, plan, profile, apply-join, indexes]
sources:
  - id: self-join-run
    resource: evidence/self-join-access-20261228/run.json
    title: Runtime identities, statistics packages, seed digest, and cleanup
  - id: self-join-cases
    resource: evidence/self-join-access-20261228/cases.py
    title: Visit fixture, SQL generator, and aggregate oracle
  - id: self-join-matrix
    resource: evidence/self-join-access-20261228/matrix.csv
    title: Per-engine optimizer settings, results, and scan counters
  - id: self-join-plans
    resource: evidence/self-join-access-20261228/plans.json
    title: Relational operator projections
  - id: self-join-samples
    resource: evidence/self-join-access-20261228/samples.jsonl
    title: Selected PLAN and PROFILE nodes and query counters
  - id: self-join-project
    resource: evidence/self-join-access-20261228/project.py
    title: Projection of the retained fields
  - id: self-join-verify
    resource: evidence/self-join-access-20261228/verify.py
    title: Offline matrix and sample verification
  - id: self-join-axes-inputs
    resource: evidence/self-join-access-20261228/axes.py
    title: Byte-reproducible seed, pair definitions and additive DDL
  - id: self-join-axes-run
    resource: evidence/self-join-access-20261228/axes-run.json
    title: Statistics packages, read snapshots and cleanup for both engines
  - id: self-join-axes-rows
    resource: evidence/self-join-access-20261228/axes.csv
    title: 420 positions on each engine and the earlier Omni CLI observations
  - id: self-join-axes-nodes
    resource: evidence/self-join-access-20261228/axes-nodes.jsonl
    title: Ordered plan nodes without execution statistics and their fingerprints
  - id: self-join-axes-verify
    resource: evidence/self-join-access-20261228/verify_axes.py
    title: Offline checks against the seed, earlier coverage and an optional CLI report
---

# Self-join access paths across indexes, predicates, and optimizer versions

Moving from Phase 0 to Phase 1 added the secondary index and refreshed statistics together, changing the hot inner join at `v9` from 8,296 to 213,096 rows scanned. Within Phase 1 under the same statistics package, a `JOIN@{JOIN_METHOD=HASH_JOIN}` hint returned that query to 8,296 rows scanned, and rewriting the four-tick delta as two explicit bounds reduced the window query from 213,096 to 520 rows scanned.

## Setup and parity

On 2026-12-28 UTC, we ran an independent synthetic GoogleSQL matrix on managed Spanner (one dedicated database, later deleted and verified `NOT_FOUND` with identical inventory) and Spanner Omni `2026.r5.2` (`linux/arm64`, single ephemeral container, removed afterward). Each engine loaded the same 8,192-row ordered seed in eight batches into `Visit (Id INT64 NOT NULL, Tenant INT64 NOT NULL, Tick INT64 NOT NULL, Score INT64 NOT NULL) PRIMARY KEY (Id)` with `Id = Tick = 0..8191` and `Score = (Id * 47) % 113`. Rows `0..2047` share hot `Tenant = 0`, and the remaining rows form 1,536 cold groups of four. Seed contents were verified before each phase with no later writes.

Phase 0 has no secondary index. Phase 1 adds `CREATE INDEX ByTenantTick ON Visit (Tenant, Tick) STORING (Score)`. In each phase, we ran `ANALYZE`, pinned `allow_gc = false`, configured the harness to wait at least 185 seconds after the new package appeared, and observed each condition once per engine using separate strong reads that explicitly requested that phase package and optimizer versions `v3` through `v9` for `PLAN` and `PROFILE`, confirming effective version and package from `PROFILE`. Statistics refreshed between phases, so package identity stayed fixed within each phase only. The managed record includes package visibility and first pair completion timestamps but no first request start time and omits managed instance configuration, while the Omni record retains package names without timestamps.

Both engines ran 108 conditions per phase (12 automatic shapes across seven versions plus four predicates across `hash` and `apply` at `v4`, `v6`, and `v9`), totaling 216 matched conditions and 432 `PLAN` and 432 `PROFILE` calls. Both engines matched an independent Python oracle on the aggregate row (`COUNT(*)`, `COALESCE(SUM(a.Id), 0)`, `COALESCE(SUM(b.Id), 0)`). In all 216 comparisons the engines agreed on effective versions, total rows scanned, physical scan rows and `num_executions`, and relational graph projections (original indices, ordered relational edges, selected metadata, no scalar details). Eight graph shapes appeared, and `PLAN` matched `PROFILE` per projection on all 432 pairs. Aggregate parity does not prove byte-equality or pairwise equivalence, and scan counts do not generalize to latency or causal rules.

## Minimal SQL and scan arithmetic

```sql
SELECT COUNT(*) AS Pairs, COALESCE(SUM(a.Id), 0) AS Lhs, COALESCE(SUM(b.Id), 0) AS Rhs
FROM Visit AS a
JOIN Visit AS b ON a.Tenant = b.Tenant AND b.Score > a.Score
WHERE a.Id >= 0 AND a.Id < 104
```

```text
Distributed Cross Apply / Cross Apply (Phase 1, v9 auto, hot [0, 104))
|-- Table Scan Visit [0, 104)   104 rows (1 execution)
`-- Index Scan ByTenantTick     212,992 rows (104 executions x 2,048 hot rows)
Total rows scanned              213,096 (repeated scans, not unique rows, 25.69x of 8,296)
```

## Key measurements

| Case | Phase and version | Operator or hint | Rows scanned |
| --- | --- | --- | --- |
| Hot `[0, 104)` inner residual | P0 -> P1, `v9` auto | `Hash Join` -> `Distributed Cross Apply` | `8,296` -> `213,096` (`25.69x`) |
| Hot `[0, 104)` inner residual | P1, `v9` hint | `JOIN@{JOIN_METHOD=HASH_JOIN}` | `8,296` |
| Hot `[0, 104)` delta vs window | P1, `v9` auto | 104 index executions each, 416 matches | `213,096` vs `520` (`104+416`) |
| Hot `LEFT JOIN` (`82`, `104`, `188`) | P1, `v3`/`v4` -> `v5`..`v9` | `Hash Join` -> `Distributed Outer Apply` | `8,274`->`168,018`, `8,296`->`213,096`, `8,380`->`385,212` |
| Cold `[2048, 2152)` `LEFT JOIN` | P1, `v3`/`v4` -> `v5`..`v9` | `Hash Join` -> `Distributed Outer Apply` | `8,296` -> `520` |
| Hot `[0, 104)` inner residual | P0, `v3`/`v4` -> `v5`..`v9` | `Distributed Cross Apply` -> `Hash Join` | `852,072` (`104+104*8,192`) -> `8,296` |

At `v9` on Phase 1, rewriting `b.Tick - a.Tick BETWEEN 1 AND 4` to `b.Tick > a.Tick AND b.Tick <= a.Tick + 4` dropped scans from `213,096` to `520` with identical 416 matches and sums `21,424` and `22,464` (equivalent only on this bounded non-null fixture). Before the index, the window query scanned `8,296` at `v9`, and `HASH_JOIN` after the index also scanned `8,296`. On the 104-row hot `LEFT JOIN`, `COUNT(*)` was `105,186`, including one unmatched outer row (`105,185` inner matches). Each SQL query returned one aggregate row. No single version, index, or hint wins across every shape or skew profile.

The boundary in these inputs was v4 to v5. The unindexed inner residual already scanned more rows on v3, so the effect was also present before v4. With 24 and 44 hot drivers, respectively, v4 scanned 196,632 and 360,492 rows against 8,216 and 8,236 at v5. For the indexed outer join, a new operator could either increase or decrease work as the key frequency changed. Compare within the same phase to hold the package fixed. A change across phases includes both the new access path and refreshed statistics.

## Evidence and reproduction

Artifacts live under `evidence/self-join-access-20261228` in [cases.py](evidence/self-join-access-20261228/cases.py), [run.json](evidence/self-join-access-20261228/run.json), [matrix.csv](evidence/self-join-access-20261228/matrix.csv), [plans.json](evidence/self-join-access-20261228/plans.json), [project.py](evidence/self-join-access-20261228/project.py), [samples.jsonl](evidence/self-join-access-20261228/samples.jsonl) (16 excerpts, eight conditions per engine, full plan nodes and selected `queryStats`), and [verify.py](evidence/self-join-access-20261228/verify.py). From that directory, run `python3 -B verify.py`, and use `seed()`, `statement(kind, start, size, method)`, and `matrix(phase)` in `cases.py` to reproduce batches and SQL.

## Replaying 420 observations across SQL, schema and optimizer versions

On 2026-12-28 UTC, we replayed 15 query pairs × two SQL variants × seven optimizer versions (`v3` through `v9`) × two schema phases on each engine. All 420 comparisons matched between managed Spanner and Omni `2026.r5.2` on effective versions, ordered plan nodes, total rows scanned, rows and executions per physical scan, and the `Pairs`, `Lhs` and `Rhs` values. All 840 aggregate rows matched the independent calculation in [cases.py](evidence/self-join-access-20261228/cases.py). These checks establish neither latency parity nor equality of individual joined pairs.

Only the step from `v4` to `v5` changed the plan nodes and rows scanned. It affected eight of the 30 SQL positions before the index and four of 30 after it. With `ByTenantTick`, the automatic `LEFT JOIN` switched from `Hash Join` to `Distributed Outer Apply`. For 104 outer rows this increased work on the hot key and reduced it on the cold keys. Forcing `HASH_JOIN` scanned 8,296 rows in both cases across all seven versions.

| Pair | Version | Before, baseline | Before, candidate | After, baseline | After, candidate |
| --- | --- | ---: | ---: | ---: | ---: |
| `left-104` | v4 | 8,296 | 8,296 | 8,296 | 8,296 |
| `left-104` | v5 | 8,296 | 8,296 | 213,096 | 8,296 |
| `left-cold` | v4 | 8,296 | 8,296 | 8,296 | 8,296 |
| `left-cold` | v5 | 8,296 | 8,296 | 520 | 8,296 |
| `residual-188` | v4 | 1,540,284 | 8,380 | 385,212 | 8,380 |
| `residual-188` | v5 | 8,380 | 8,380 | 385,212 | 8,380 |
| `bounded` | v5 | 8,296 | 8,296 | 213,096 | 520 |

All four numeric columns count rows scanned. The first three pairs compare automatic selection with `HASH_JOIN`. The `bounded` pair compares the delta predicate with explicit bounds under automatic selection. The index and statistics change together between phases. Compare SQL variants within a phase to hold both fixed.

The physical scan branches explain the reversal for the two indexed `LEFT JOIN` cases. Node numbers refer to the plans on each side of the version change. Intermediate operators and the in-memory batch scan are omitted. The physical index scan averaged 2,048 rows per execution for the hot key and four for the cold keys.

```text
v4  #2 Hash Join (BUILD_OUTER)
    |-- #7  Visit                 104 rows,   1 execution
    `-- #30 Visit               8,192 rows,   1 execution
            both cases          104 + 8,192 = 8,296 rows scanned

v5  #4 Distributed Outer Apply
    |-- #9  Visit                 104 rows,   1 execution
    `-- #35 ByTenantTick          104 executions
            hot                 104 + 212,992 = 213,096 rows scanned
            cold                104 +     416 =     520 rows scanned
```

The 420 positions cover 392 distinct combinations of schema, SQL and requested version. The 216 earlier conditions matched on the shared metrics. The additional 176 cover 112 `HASH_JOIN` cases varying the driving range or key frequency and 64 cases extending the 104-row hot join hints to `v3`, `v5`, `v7` and `v8`. The latter split evenly between `HASH_JOIN` and `APPLY_JOIN`. The remaining 28 positions repeat the hash variants of `hot` and `left-104` as baselines for `residual-join` and `left-join`. Each repeat matched its counterpart within the same phase and version.

### Capture and replay

The [earlier image ID](evidence/self-join-access-20261228/run.json) `09fbca681b51…` identifies the multi-platform OCI index for Omni `2026.r5.2`. Both 420-position Omni runs used its `linux/arm64` manifest `7b8bcc80c166…`, recorded as `omni.image_digest` in [axes-run.json](evidence/self-join-access-20261228/axes-run.json).

Both engines used the same 8,192 `Visit` rows in eight 1,024-row `INSERT` commits. We used the Go client on one dedicated managed GoogleSQL database and one disposable `linux/arm64` Omni container. Each phase ran `ANALYZE`, selected the newly appearing `analyze_*` name from `INFORMATION_SCHEMA.SPANNER_STATISTICS`, set `allow_gc=false` and waited at least 180 seconds from the freeze. We checked the seed and package before and after each phase. The managed database returned `NOT_FOUND` after deletion, the database inventory matched the original list, and the Omni container was removed.

For each phase, use one strong read-only transaction. Issue the 210 `PROFILE` requests in [cells()](evidence/self-join-access-20261228/axes.py) order, then 210 separate `PLAN` requests in the same order. Set both `optimizer_version` and `optimizer_statistics_package` in the request options on every call. Each `PROFILE` reported the requested version and its own phase's package (60 requests per version per engine). The `PLAN` responses omitted `queryStats`, so only `PROFILE` confirmed effective settings. [Run metadata](evidence/self-join-access-20261228/axes-run.json) records the package names, timestamps, seed checks, client versions and cleanup.

Every `PLAN` matched the nodes in its corresponding `PROFILE`. The [33 ordered node lists](evidence/self-join-access-20261228/axes-nodes.jsonl) include scalar expressions and metadata. The [Go fingerprint](https://github.com/apstndb/spanalyzer/blob/b0368e0f71f674ddc0b835ee50d73c3296e93064/profile/measurement.go) excludes execution statistics and query-level advice. The lists reduce to the same eight [relational projections](evidence/self-join-access-20261228/plans.json) as the earlier matrix. In [axes.csv](evidence/self-join-access-20261228/axes.csv), `plan` and `profile` identify JSONL records numbered from zero. Each position has three records. The archived `omni_cli` record agreed with both fresh runs on version, node fingerprint and physical scan counters. Its separate `plan` and aggregate fields are blank because the CLI matrix omitted them.

Run the [offline verifier](evidence/self-join-access-20261228/verify_axes.py) from `evidence/self-join-access-20261228` with Python 3.10 or newer. The four counts per pair and version follow the table column order above.

```sh
python3 -B verify_axes.py --table
```

The following optional replay uses Docker and [spanalyzer](https://github.com/apstndb/spanalyzer/blob/b0368e0f71f674ddc0b835ee50d73c3296e93064/cmd/spanalyzer/README.md) on Omni. Capture the report with the recorded `linux/arm64` image. The offline `--report` check compares both the platform and the manifest digest. Choose a new directory under the checkout's scratch area for the generated files. The managed comparison used the same generated SQL and DDL with the explicit Go client options above.

```sh
set -eu
out="$(git rev-parse --show-toplevel)/.tmp/self-join-420"
mkdir -p "$(dirname "$out")"
python3 -B axes.py "$out"
spanalyzer profile compare --fixture "$out/fixture.json" --capture "$out/pairs.json" \
  --phase-ddl "$out/add.sql" --compare-axes --optimizer-versions 3,4,5,6,7,8,9 \
  --omni-tag 2026.r5.2 --phase-wait 3m --fixture-timeout 35m --output json > "$out/report.json"
python3 -B verify_axes.py --report "$out/report.json"
```
