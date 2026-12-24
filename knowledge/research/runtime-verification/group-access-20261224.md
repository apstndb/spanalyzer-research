---
type: Research Note
title: Grouped access paths after UNNEST and distinct active keys on managed Spanner and Spanner Omni
description: GoogleSQL comparison across managed Spanner and two Spanner Omni architectures covering final-join access paths after UNNEST, version 5 reporting, and ordinary versus NULL_FILTERED index scans for distinct active keys.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, optimizer, profile, secondary-indexes, runtime-verification]
sources:
  - id: group-access-measurements
    resource: evidence/group-access-20261224/measurements.json
    title: Pinned packages, relational nodes, scan counters, result digests and single-key updates
  - id: group-access-entries
    resource: evidence/group-access-20261224/entries.py
    title: Entries schema, seed, bindings and final join variants
  - id: group-access-items
    resource: evidence/group-access-20261224/items.py
    title: Items schema, histories, distinct queries and writes
  - id: group-access-verification
    resource: evidence/group-access-20261224/verify.py
    title: Offline verification of archived projections
---

# Grouped access paths after UNNEST and distinct active keys on managed Spanner and Spanner Omni

On December 24, 2026, we compared GoogleSQL join selection after `UNNEST` across managed Spanner and single-node Spanner Omni `2026.r5.2` on two architectures. Managed Spanner chose Apply Join automatically on all five tested table loads across API optimizer versions 4 through 9, whereas Omni switched to Hash Join with a full table scan on the two 9,000-row loads at effective versions 6 through 9. For distinct active keys, both engines sometimes read fewer rows through an ordinary index than through a `NULL_FILTERED` index. The number of `Stream Aggregate` operators alone did not distinguish the two paths.

## Joining after UNNEST

The [Entries inputs](evidence/group-access-20261224/entries.py) populate `Entries` across three buckets (`A`, `B`, and `C`) while the query selects buckets `A` and `B` and forces index `EntriesByBucketValid` only for the grouped input filtered by `ValidUntil > @ts`. The query groups by `GroupKey` with `HAVING COUNT(*) > 1`, aggregates `EntryId` and `UpdatedAt` structs with `ARRAY_AGG` alongside `MAX(UpdatedAt)`, unnests the array, and joins back to `Entries` by `EntryId` to project the older `EntryId` and non-stored `Payload`. Each qualifying pair yields one older row. The choice between a point lookup and a full scan concerns the final join. The `Cross Apply` used for `UNNEST` appears under either choice. A `Distributed Cross Apply` with a scan on `Entries` identifies the lookup in these plans.

Each load used one fresh `ANALYZE` package pinned by name, with the first measured `PLAN` starting at least 180 seconds after first catalog visibility and every `PLAN` followed by `PROFILE`. Across five loads, three final-join settings (automatic, `JOIN_METHOD=APPLY_JOIN`, and `JOIN_METHOD=HASH_JOIN`), and API optimizer versions 4 through 9, we ran 90 cases on each target. All three targets returned matching results and produced the forced scan totals below.

| Total rows | Older rows | Apply scanned rows | Hash scanned rows |
| ---: | ---: | ---: | ---: |
| 900 | 5 | 15 | 910 |
| 900 | 62 | 186 | 1,024 |
| 900 | 405 | 1,215 | 1,710 |
| 9,000 | 62 | 186 | 9,124 |
| 9,000 | 620 | 1,860 | 10,240 |

Managed Spanner chose Apply Join automatically in every case. Both Omni architectures chose Apply Join automatically at version 4 and at API version 5, and on all three 900-row loads at effective versions 6 through 9. Only the two 9,000-row loads diverged at effective versions 6 through 9, where Omni selected Hash Join and scanned the full base table. These five loads do not establish a general row-count threshold or predict latency.

On the 9,000-row, 620-output scale load under forced Hash Join across all three targets, the base table scan reported `Full scan` true with 9,000 `scanned_rows` and 694 scan output rows before the query returned 620 final rows, while the grouped input scanned 1,240 index entries for 10,240 live scanned rows in total. A `BloomFilterBuild` operator appeared in that plan, yet execution counters alone cannot show which filters account for the difference of 74 between the base scan output and the final result. Under forced Apply Join on the same load, the query scanned 1,240 index rows plus 620 base rows for 1,860 live scanned rows.

A fixed-output control on managed Spanner and `amd64` Omni held total rows at 900 and output rows at 62 while increasing qualifying rows from 124 to 200, 300, 450, 600, 750, and 900 by adding singleton groups. Both engines chose Apply Join automatically throughout. Each additional qualifying row contributed one more index entry while base lookups stayed at 62. Scans rose from 186 to 962.

## Effective version

For `Entries`, requesting optimizer version 5 through API query options reported effective version 4 in `PROFILE` query statistics. In the seven fixed-output loads, adding an explicit statement hint `@{OPTIMIZER_VERSION=5}` alongside API version 5 produced effective optimizer version 5. That version 5 plan replaced two `Hash Aggregate` operators with one `Stream Aggregate` operator while keeping the same scan work. In the `Items` workload below, API optimizer versions 4, 5, 6, and 9 all reported their requested effective versions. A CTE is present throughout the `Entries` comparison, so this experiment cannot isolate its role.

## Distinct active keys

The [Items inputs](evidence/group-access-20261224/items.py) compare read-only `SELECT DISTINCT RefKey` plans over active rows with both secondary indexes in place before seeding. Each load has its own `ANALYZE` package. For `DeletedAt IS NULL`, automatic selection matched forcing `ItemsByDeletedRef(DeletedAt, RefKey)`. The table defines `IsActive BOOL AS (IF(DeletedAt IS NULL, TRUE, NULL)) STORED`. For `IsActive = TRUE`, automatic selection matched forcing the `NULL_FILTERED` index `ItemsByActiveRef(IsActive, RefKey)`. Across 128 cases per target on managed Spanner and Spanner Omni `2026.r5.2` (`arm64` and `amd64`), all three targets agreed on selected relational shape, result digest, scanned rows, deleted rows, and `Seek Count`. API optimizer versions 4, 5, 6, and 9 all reported their requested effective versions, and every plan contained two `Stream Aggregate` operators.

| Total rows | Active rows | Distinct keys | Ordinary scanned | Ordinary seeks | Filtered scanned | Filtered seeks |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 200 | 40 | 40 | 41 | 200 | — |
| 1,000 | 200 | 2 | 2 | 3 | 2 | 3 |
| 1,000 | 200 | 200 | 200 | 1 | 200 | — |
| 1,000 | 900 | 40 | 40 | 41 | 40 | 41 |
| 1,000 | 40 | 40 | 40 | 41 | 40 | — |
| 5,000 | 1,000 | 200 | 200 | 201 | 1,000 | — |

A dash in the seek columns means the scan statistics omitted `Seek Count`. A missing counter does not establish zero seeks. On the 1,000-row baseline with 40 distinct active keys and 200 active rows, and on the 5,000-row load with 200 distinct active keys and 1,000 active rows, the ordinary index scanned one entry per distinct key with `distinct + 1` seeks, whereas the `NULL_FILTERED` index scanned every active row without a seek counter. The `NULL_FILTERED` path switched to distinct-key seeking on the two-distinct-key load and on the 900-active-row load. During the wait window of the two-distinct-key load on the `amd64` Omni repeat, auxiliary `INFORMATION_SCHEMA` and `COUNT` reads also ran, so this archive does not claim zero earlier access before measurement.

Two mutation-history controls before `ANALYZE` separated soft updates from hard deletions. Running four delete-and-restore cycles (eight commits updating the first 200 rows each time) matched the baseline live and deleted scan counts on both index paths. Inserting 800 active rows with new primary keys and the original 40 `RefKey` values and then deleting those rows before `ANALYZE` preserved the live scan totals, yet the `NULL_FILTERED` index path additionally reported 800 deleted rows scanned while the ordinary index path reported 0.

### Inactive key distribution

An additional six-load control on managed Spanner and `amd64` Omni held active rows at 200 across 40 distinct active keys while varying distinct inactive `RefKey` counts across 40, 200, and 800 under both a shared active-key namespace and a disjoint namespace. Each load ran with forced indexes at optimizer versions 4 and 9 with `GROUPBY_SCAN_OPTIMIZATION` omitted, set to `TRUE`, and set to `FALSE`. Across both versions, namespace overlap between active and inactive keys did not change the outcome. With the hint omitted, the ordinary index scanned 40 rows with 41 seeks only at 40 distinct inactive keys and scanned 200 rows with 1 seek at 200 and 800 inactive keys, whereas the `NULL_FILTERED` index always scanned 200 rows with `Seek Count` absent. Setting `GROUPBY_SCAN_OPTIMIZATION=TRUE` produced 40 scanned rows and 41 seeks on both indexes, while setting `GROUPBY_SCAN_OPTIMIZATION=FALSE` produced 200 scanned rows on both indexes with 1 seek on the ordinary index and `Seek Count` absent on the filtered index. These controls do not establish a universal threshold or an internal cost formula, and the two predicates still use different leading columns.

## Write cost

We measured single-row write amplification across four index layouts using a fresh `Items` table that retains stored `IsActive` even on the base layout, seeded with 1,000 base rows where `i000000` starts active. Each layout ran four separate one-row commits with `CommitStats` and read back `DeletedAt` and `IsActive` after every commit. DML commits ran the `UPDATE` statement from [items.py](evidence/group-access-20261224/items.py) with typed `@d` (`TIMESTAMP`) set to `2024-01-01` UTC to remove and `NULL` to restore, and Mutation API commits updated `(ItemId, DeletedAt)` for the same remove and restore transitions. Removing and restoring produced identical `mutation_count` totals on every tested layout and API across all three targets.

| Layout | DML `mutation_count` | Mutation API `mutation_count` | Increment over base |
| --- | ---: | ---: | ---: |
| Base table with stored `IsActive` | 3 | 4 | 0 |
| Ordinary index only | 5 | 6 | +2 |
| Filtered index only | 4 | 5 | +1 |
| Both indexes | 6 | 7 | +3 |

Over the same baseline, adding the ordinary index increased `mutation_count` by 2 whereas adding the `NULL_FILTERED` index increased it by 1 on both DML and the Mutation API. These counts measure mutation units only and make no claims about written bytes or commit latency.

## Reproduce the comparisons

All measurements ran on December 24, 2026 using GoogleSQL across one dedicated managed Spanner database and separate Spanner Omni `2026.r5.2` containers pinned to `linux/arm64` (`sha256:09fbca681b5185bb223cae2b0d87276b47b7541f2a4901c4f28522f7ff27ce05`) and `linux/amd64` (`sha256:7cc850b9f6a1846df120e66e2bfa75eb7d85d47ba13a711e2c189b5bab69a7a2`). The archive covers 423 `PLAN`/`PROFILE` pairs on managed Spanner, 423 on `amd64` Omni, and 218 on `arm64` Omni, plus 48 single-row write commits across the three targets.

| Series | Targets | Dimensions | Observed count |
| --- | --- | --- | ---: |
| `Entries` core | Managed, Omni `arm64`, Omni `amd64` | 5 loads, 3 join settings, 6 API versions | 90 pairs per target |
| `Items` core | Managed, Omni `arm64`, Omni `amd64` | 8 loads, 2 predicates with automatic and forced indexes, 4 API versions | 128 pairs per target |
| `Entries` fixed-output extended | Managed, Omni `amd64` | 7 loads, 19 cases including explicit v5 | 133 pairs per target |
| `Items` inactive-key extended | Managed, Omni `amd64` | 6 inactive loads, 2 indexes, 3 hint modes, 2 versions | 72 pairs per target |
| `Items` write commits | Managed, Omni `arm64`, Omni `amd64` | 4 layouts, 2 APIs, remove and restore | 16 commits per target |

Reload each synthetic input on fresh tables from [entries.py](evidence/group-access-20261224/entries.py) and [items.py](evidence/group-access-20261224/items.py) using `DDL` (or `TABLE` with `ORDINARY` and `FILTERED`), `COLUMNS`, `seed`, and `items.changes` on the eight core `Items` loads for pre-`ANALYZE` mutation histories. Run `ANALYZE`, protect the new `analyze_*` package with `allow_gc=false`, and wait at least 180 seconds after first catalog visibility before issuing the first measured `PLAN`. Pass the pinned package name and optimizer version through `QueryOptions` on every `PLAN` followed by `PROFILE`, without adding hints outside `queries(load)`, and bind `entries.PARAMS` (`s1` and `s2` as `STRING`, `ts` as `TIMESTAMP`). Compare returned rows as unordered lists sorted lexicographically while preserving row multiplicity. Each series contributes one run per target. The two core `amd64` series were repeated to retain `Seek Count`, which the initial exporter missed because of letter case. The repetitions agreed on corresponding result digests, projected shapes and row counts. Only the later runs enter the totals.

## Check the saved evidence

The archive [measurements.json](evidence/group-access-20261224/measurements.json) stores compact projections. We checked the raw `PLAN` and `PROFILE` pairs during collection for all 423 managed and 218 `arm64` runs. For `amd64`, the comparison uses per-case records with raw checks for the subset listed under `amd64_raw_check`. The archive omits raw payloads. Timing metadata records ages from first catalog visibility and keeps a `null` freeze timestamp on the `amd64` core `Items` loads where `allow_gc=false` protection was observed without a recorded timestamp. Projected plan nodes retain relational display names, metadata, and child roles with their original node index while omitting scalar payloads and timings. Compact table layouts are defined in `*_columns` fields, and result digests compute the SHA-256 of compact JSON over lexicographically sorted result rows with lexical key order and ASCII escaping.

The fixture hashes cover DDL, bindings, write definitions and update history. Each load also has hashes for the seed and the distinct SQL strings in query order. These are input checksums computed offline. Matching projections leave scalar expressions and other unrecorded fields open.

Run [verify.py](evidence/group-access-20261224/verify.py) offline from the repository root to check captured metrics against regenerated inputs.

```sh
python3 -B knowledge/research/runtime-verification/evidence/group-access-20261224/verify.py
```
