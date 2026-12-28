---
type: Research Note
title: Self-join access paths across indexes, predicates, and optimizer versions
description: Managed Spanner and Spanner Omni 2026.r5.2 comparison of 216 GoogleSQL self-join conditions across indexed and unindexed phases, predicate forms, join methods, and optimizer versions 3 through 9.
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
