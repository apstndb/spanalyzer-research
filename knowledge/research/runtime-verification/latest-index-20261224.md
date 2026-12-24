---
type: Research Note
title: Descending latest-row indexes, scheme lookups, and batched apply joins on managed Spanner and Omni
description: Managed Spanner and Omni 2026.r5.2 GoogleSQL comparison on 2026-12-24 UTC across 8 loads and 348 PLAN/PROFILE pairs per engine testing descending latest-row indexes, DetailsByScheme fan-out, outer STREAM_GROUP sorts, and APPLY_JOIN batching.
status: draft
tags: [spanner, googlesql, optimizer, indexes, plan, profile, runtime-verification]
sources:
  - id: latest-index-0
    resource: evidence/latest-index-20261224/cases.py
    title: GoogleSQL DDL, eight data distributions and core statements
  - id: latest-index-1
    resource: evidence/latest-index-20261224/follow.py
    title: Batching and ordering controls
  - id: latest-index-2
    resource: evidence/latest-index-20261224/project.py
    title: Projection from paired responses to compact measurements
  - id: latest-index-3
    resource: evidence/latest-index-20261224/matrix.csv
    title: Per-statement choices, results and counters
  - id: latest-index-4
    resource: evidence/latest-index-20261224/plans.json
    title: Relational operator graphs
  - id: latest-index-5
    resource: evidence/latest-index-20261224/results.json
    title: Row multiset digests and partial-limit members
  - id: latest-index-6
    resource: evidence/latest-index-20261224/runtime.json
    title: Statistics packages, run times and full-table checks
  - id: latest-index-7
    resource: evidence/latest-index-20261224/verify.py
    title: Offline verifier for both engines
---

# Descending latest-row indexes, scheme lookups, and batched apply joins on managed Spanner and Omni

On 2026-12-24 UTC, a paired GoogleSQL study ran `348` `PLAN` and `PROFILE` pairs per engine across one disposable managed Spanner database and one local Spanner Omni `2026.r5.2` (`linux/arm64`) container. Extending [optimizer paths, CTE spools, pipe queries, and latest-row plans](optimizer-paths-20261224.md) and [grouping, scans, and DML plans on Spanner Omni](group-plan-20261222.md), the suite tests four practical index and join behaviors at optimizer version `9` with pinned `ANALYZE` statistics.

- A forced `NULL_FILTERED` descending index on `(TenantId, GroupId, CreatedAt DESC)` kept correlated latest-row reads at `49` scanned rows across depths `5`, `50`, and `500` when all rows were in the past, but future-dated `StartAt` rows raised scanned rows to `49 * (skipped + 1)` while emitting the same `49` rows.
- In combined `LEFT JOIN@{JOIN_METHOD=APPLY_JOIN}` queries without inner index hints, both engines kept the `Versions` base table even at depth `500` and chose `DetailsByScheme` even when non-interleaved. Forcing `VersionsLatestDesc` cut `Versions` scans from `196,000` to `392` on the `deep` load under `400`-row join fan-out.
- Ordering the `DISTINCT` driver subquery by `(TenantId, GroupId)` allowed an outer `STREAM_GROUP` aggregate to run without an immediate `Sort` below it, even over `Distributed Cross Apply`, while leaving an earlier `Sort` under `DISTINCT`.
- On the `wide` unordered `LIMIT 250` query with automatic inner paths, managed Spanner defaulted to unbatched `Outer Apply` (`1,742` total rows scanned) whereas Omni defaulted to `Distributed Outer Apply` (`1,960` rows). Setting `BATCH_MODE=TRUE` or `BATCH_MODE=FALSE` aligned both engines.

No latency or speed claims are made, and no internal cost-model rule is inferred.

## Descending latest-row index and future-dated rows

Both correlated forms (`ORDER BY v.CreatedAt DESC LIMIT 1` and `ANY_VALUE(STRUCT(v.StartAt, v.Payload) HAVING MAX v.CreatedAt)`) returned identical payloads across every load, including one `NULL` payload for `g00000` where all `CreatedAt` values were `NULL`. Every query forced `OrdersByFlags` on the outer `Orders` driver and filtered `v.StartAt <= CURRENT_TIMESTAMP() AND v.CreatedAt IS NOT NULL` without filtering `EndAt` or `DeletedAt`. Within a group, all non-null `CreatedAt` values were distinct, and ties could behave differently.

```sql
CREATE NULL_FILTERED INDEX VersionsLatestDesc
ON Versions(TenantId, GroupId, CreatedAt DESC)
STORING (EndAt, DeletedAt, Payload)
```

For both correlated forms across `50` outer drivers (`49` with non-null `CreatedAt`, `50` inner executions), rows scanned diverged sharply from rows emitted once future-dated `StartAt` rows (`2099` versus `2020`) sat ahead of the newest eligible row in `CreatedAt DESC` order.

| Load (depth, future rows per group) | Forced `VersionsLatestDesc` scanned | Forced `VersionsLatestDesc` emitted | Forced `_BASE_TABLE` scanned |
| --- | --- | --- | --- |
| `base` (`5`, `0`) | `49` | `49` | `245` |
| `medium` (`50`, `0`) | `49` | `49` | `2,450` |
| `deep` (`500`, `0`) | `49` | `49` | `24,500` |
| `future50` (`50`, `45`) | `2,254` | `49` | `245` |
| `future500` (`500`, `450`) | `22,099` | `49` | `2,450` |

With future-dated rows present, the descending index scanned `49 * (skipped + 1)` rows (`49 * 46 = 2,254` and `49 * 451 = 22,099`) before emitting one eligible row per non-null group, while the base table reported `5` or `50` scanned rows per eligible group under its `(TenantId, GroupId, StartAt)` key. Forced correlated `DESC` reads used a `Stream` aggregate with no `Hash` aggregate. On `wide` (`250` drivers, `249` non-null, depth `5`), latest-only `DESC` scanned `249` rows compared with `1,245` rows for grouped `DESC` (`ANY_VALUE` over all `5` rows per driver).

The base scan also reported `deleted_rows` separately. Its total matched the number of eligible start times in the all-`NULL` group, with `5`, `50` or `500` per latest-row query and eight times that count in the combined joins. The `deep` base lookup in the full join reported `196,000` scanned and `4,000` deleted. Every forced descending-index scan reported zero deleted. The seed used only inserts. The counter alone does not establish a SQL deletion, the identity of any particular row, or physical cost. See also [timestamp and NULL-density controls](timestamp-columns-20261222.md).

## Combined apply joins, index choice, and fan-out

Each `Details` group held `4` items across `32` schemes at a fixed `@start_at` (`2020-01-01` UTC). The choice of the latest `Versions` row had no bearing on this join key. Matching two schemes (`'00'` and `'01'`) expanded `50` drivers into `400` rows (`50 * 8`).

```sql
SELECT o.OrderId,
  (SELECT AS STRUCT v.StartAt, v.Payload
   FROM Versions AS v
   WHERE v.TenantId = o.TenantId AND v.GroupId = o.GroupId
     AND v.StartAt <= CURRENT_TIMESTAMP() AND v.CreatedAt IS NOT NULL
   ORDER BY v.CreatedAt DESC LIMIT 1).StartAt AS LatestStart,
  d.ItemCode
FROM Orders@{FORCE_INDEX=OrdersByFlags} AS o
LEFT JOIN@{JOIN_METHOD=APPLY_JOIN} Details AS d
  ON d.TenantId = o.TenantId AND d.GroupId = o.GroupId AND d.StartAt = @start_at
 AND ((d.Scheme = @s1 AND o.FlagA = '1') OR (d.Scheme = @s2 AND o.FlagB = '1'))
WHERE o.FlagA = '1' AND o.FlagB = '1' AND o.Done = '0'
LIMIT @lim
```

When neither `Versions` nor `Details` carried an index hint, both engines chose the `Versions` base table on every load, including `deep` (depth `500`) and `explicit` (which lists `StartAt` after `CreatedAt DESC` in the key instead of relying on the implicit primary-key suffix), and chose `DetailsByScheme` on every load, including `global` where `DetailsByScheme` was not interleaved in `Versions`. These observations establish neither a selection threshold nor a requirement for interleaving.

On `base` under full `400`-row expansion, `Details` scanned `400` rows on both paths while reporting `Seek Count` `649` on forced `_BASE_TABLE` versus `100` on automatic `DetailsByScheme`. Some scan nodes omit `Seek Count`, and an absent field must never be treated as zero. Because the correlated `Versions` lookup ran across the `400`-row join fan-out, forcing `VersionsLatestDesc` cut `Versions` rows scanned from `1,960` to `392` on `base` and from `196,000` to `392` on `deep` with the same `400`-row output.

## Outer stream grouping after distinct drivers

The grouped queries selected `DISTINCT TenantId, GroupId` from `OrdersByFlags`, joined `Versions` via `APPLY_JOIN`, and aggregated `ANY_VALUE(STRUCT(v.StartAt, v.Payload) HAVING MAX v.CreatedAt)` grouped by `ck.TenantId, ck.GroupId`.

| Driver order and `APPLY_JOIN` batching | Default outer aggregate | Immediate `Sort` below forced `STREAM_GROUP` | Earlier `Sort` under `DISTINCT` |
| --- | --- | --- | --- |
| Plain unordered driver, default batching | `Hash` | Present | Absent |
| Plain unordered driver, `BATCH_MODE=FALSE` (`base` and `wide`) | `Hash` | Present on both `base` and `desc` paths | Absent |
| `ORDER BY TenantId, GroupId` before `LIMIT`, default batching | `Stream` | Absent even with `Distributed Cross Apply` | Present |
| `ORDER BY TenantId, GroupId` before `LIMIT`, `BATCH_MODE=FALSE` | `Stream` | Absent | Present |

Ordering the driver subquery before `LIMIT` removed the immediate `Sort` below the outer `STREAM_GROUP` aggregate. Turning batching off alone left the immediate sort in place. In the ordered plans a sort still fed the inner `DISTINCT`.

## Wide partial limits and batching defaults

On `wide` (`1,000` groups, `250` drivers, depth `5`), the six core combined queries with unordered `LIMIT 250` diverged between engines. Managed Spanner chose `Outer Apply` and scanned `32` `Orders` base rows (`1,742` total rows scanned on the unforced `auto-auto` path), while Omni chose `Distributed Outer Apply` and scanned `250` `Orders` base rows (`1,960` total rows scanned). Both engines scanned `250` rows from `OrdersByFlags`.

```text
Managed default (wide, LIMIT 250)  -> Outer Apply             ->  32 Orders base scans (1,742 total)
Omni default    (wide, LIMIT 250)  -> Distributed Outer Apply -> 250 Orders base scans (1,960 total)
```

Thirty-six `wide` follow-up cases repeated the unforced inner query three times per combination across `LIMIT` `50`, `250`, `400`, and `2,000` with `BATCH_MODE` omitted, `TRUE`, or `FALSE` (joining the `12` unbatched grouped controls above for `48` follow-ups total), alongside `12` deterministic controls adding `ORDER BY o.OrderId, d.ItemCode, d.Scheme` (unique on this seed).

| `wide` `auto-auto` `LIMIT` | Managed default total scans | Omni default total scans | Explicit `BATCH_MODE=TRUE` (both) | Explicit `BATCH_MODE=FALSE` (both) |
| --- | --- | --- | --- | --- |
| `50` (unordered, 3 repeats) | `317` | `360` | `360` (`Distributed Outer Apply`) | `317` (`Outer Apply`) |
| `250` (unordered, 3 repeats) | `1,742` | `1,960` | `1,960` (`Distributed Outer Apply`) | `1,742` (`Outer Apply`) |
| `400` (unordered, 3 repeats) | `2,660` | `2,860` | `2,860` (`Distributed Outer Apply`) | `2,660` (`Outer Apply`) |
| `2,000` (unordered, 3 repeats) | `12,460` | `12,460` | `12,460` (`Distributed Outer Apply`) | `12,460` (`Outer Apply`) |
| `250` (`ORDER BY OrderId, ItemCode, Scheme`) | `1,974` | `3,710` | `3,710` | `1,974` |

Unordered partial limits gave different result multisets in six core comparisons and nine follow-ups, counting repeats. All contained only eligible rows and respected duplicate counts. Adding the deterministic `ORDER BY` produced identical rows and delivery order against expectation in all `12` size-by-mode combinations, while still changing scan work (`1,974` versus `3,710` at `LIMIT 250` defaults) until `BATCH_MODE` was specified explicitly.

At ordered `LIMIT 250` the wide query visited `250` base orders on both engines. The difference moved to `DetailsByScheme`, with `264` rows scanned on managed Spanner and `2,000` on Omni. Matching the output alone would miss that difference.

## Method, scope, and offline verification

The Omni image digest was `sha256:09fbca681b5185bb223cae2b0d87276b47b7541f2a4901c4f28522f7ff27ce05`. Both databases ran the same `48` DDL statements (`24` tables and `24` indexes across `8` suffix-separated loads) using Python `google-cloud-spanner` `3.72.3`. Outside the `348` measured pairs per engine (`288` core pairs, `48` follow-ups, and `12` ordered controls), each engine ran `36` empty-base `PLAN` smoke tests. After loading `555,600` rows per database, every row was verified against the seed before and after measurements. Each database generated one `ANALYZE` package pinned with `allow_gc=false` and waited at least `180` seconds after first observed visibility before running queries. Every separate `PLAN` and `PROFILE` request passed optimizer version `9` and the pinned package via `QueryOptions`, and every `PROFILE` response confirmed both effective values. Both the disposable managed database and the local Omni container were removed after the run.

To repeat the inputs in an empty GoogleSQL database, iterate `LOADS` in [cases.py](evidence/latest-index-20261224/cases.py). Apply `ddl(load)`, then insert `seed(load, table)` using `COLUMNS[table]` in table order and append the load suffix to the table name. The base, medium, deep, and future loads each have 200 groups. The `explicit` and `global` controls vary one index definition each relative to `medium`. One order in four passes the driver filter. Run `ANALYZE` once after loading all eight. Freeze the newly visible `analyze_*` package with `ALTER STATISTICS ... SET OPTIONS (allow_gc=false)`. Use the timing and request settings above for `inputs()` in [project.py](evidence/latest-index-20261224/project.py), binding `lim` as `INT64`, `start_at` as `TIMESTAMP` and `s1` and `s2` as `STRING`. The time predicate assumes the clock is between the two seed periods.

In the matrix, `flags` and `orders` count rows scanned on the driver index and its base table. `versions` and `details` count scanned rows, `v_rows` and `d_rows` emitted rows, `*_exec` executions, and `*_seeks` reported seeks. Empty fields indicate missing counters or absent scans. `deleted` and `v_deleted` preserve query-level `deleted_rows_scanned` and `Versions`-path `deleted_rows.total` separately. The zero-based `plan` and `profile` IDs use operator names, selected metadata and relational edges with table suffixes removed. These projections matched within all 696 pairs. Across engines they differed in 28 of 348 comparisons, all on `wide`. Total scanned rows differed in 18. The projections omit scalar expressions and runtime counters.

The retained artifacts live under `evidence/latest-index-20261224/` and include [cases.py](evidence/latest-index-20261224/cases.py) (DDL, seeds, and SQL), [follow.py](evidence/latest-index-20261224/follow.py) (follow-up controls), [project.py](evidence/latest-index-20261224/project.py) (offline projection from private raw JSON with no database access), [matrix.csv](evidence/latest-index-20261224/matrix.csv), [plans.json](evidence/latest-index-20261224/plans.json) (projected relational nodes), [results.json](evidence/latest-index-20261224/results.json), [runtime.json](evidence/latest-index-20261224/runtime.json), and [verify.py](evidence/latest-index-20261224/verify.py). Recheck the retained evidence offline from the repository root.

```sh
python3 -B knowledge/research/runtime-verification/evidence/latest-index-20261224/verify.py
```

### Next checks

- Repeat the latest-row index tests with `CreatedAt` ties and with `EndAt` or `DeletedAt` filters applied before and after selecting the latest row.
- Test `Details` lookups tied to the selected latest version `StartAt` in place of the fixed `@start_at` constant.
- Recheck `BATCH_MODE` defaults on future managed rollouts and newer Omni builds before relying on unhinted partial-limit scan counts.
