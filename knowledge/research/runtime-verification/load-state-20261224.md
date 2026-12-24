---
type: Research Note
title: Join predicates and statistics before and after deleting active rows
description: Compare final joins after UNNEST and scans of distinct active keys across default statistics, frozen ANALYZE packages, soft deletes and physical deletes.
tags: [managed-spanner, spanner-omni, googlesql, optimizer, profile, secondary-indexes, runtime-verification]
status: draft
sources:
  - id: load-inputs
    resource: evidence/load-state-20261224/inputs.py
    title: DDL, seed, queries and package sequence
  - id: load-plans
    resource: evidence/load-state-20261224/measurements.json
    title: Relational plan projections, counters, result digests and package selections
  - id: load-verifier
    resource: evidence/load-state-20261224/verify.py
    title: Offline integrity and coverage checks
  - id: group-access
    resource: group-access-20261224.md
    title: Earlier grouped and distinct access paths
---

# Join predicates and statistics before and after deleting active rows

On December 24, 2026, managed Spanner and Spanner Omni `2026.r5.2` each selected different joins for two predicates that returned the same 62 rows. With a frozen statistics package at optimizer versions 6 through 9, changing `<` to `<>` increased the scan from 186 to 1,024 rows on both engines. The result narrows the scope of the [earlier finding](group-access-20261224.md#joining-after-unnest), which used `<`.

In a second comparison, index scans after marking or deleting 800 rows reported 200 rows scanned and 800 deleted rows scanned. Changing the requested statistics package did not change those counters on this input.

The fixture generator, compact measurement records and offline verifier live in [inputs.py](evidence/load-state-20261224/inputs.py), [measurements.json](evidence/load-state-20261224/measurements.json), and [verify.py](evidence/load-state-20261224/verify.py). Run `python3 -B verify.py` offline in that evidence directory to check both this dataset and the adjacent write dataset in [update-costs-20261224.md](update-costs-20261224.md).

The local `linux/arm64` runs used local image ID `sha256:09fbca681b5185bb223cae2b0d87276b47b7541f2a4901c4f28522f7ff27ce05`, and the independent `linux/amd64` runs used registry digest `sha256:7cc850b9f6a1846df120e66e2bfa75eb7d85d47ba13a711e2c189b5bab69a7a2`. These runtime identifiers were recorded outside the compact SQL and JSON evidence files and are not checked by `verify.py`. The hosts, clients and database layouts also varied.

## Final join after UNNEST

Using the base `Entries` fixture pattern from [group-access-20261224.md](group-access-20261224.md), `Entries` stayed fixed at 900 rows and every run returned the same verified 62 rows. Each query aggregated keys and `UpdatedAt` with `ARRAY_AGG` alongside grouped `MAX`, applied `UNNEST`, and performed a final join filtering either `item.UpdatedAt < d.max_upd` or `item.UpdatedAt <> d.max_upd`. The two predicates returned the same rows on this input.

Managed Spanner and Omni `arm64` each ran 36 `PLAN`/`PROFILE` pairs per stage at `PRE` (unrequested statistics package, empty string reported), `S1`, and `S2` on the same `Entries` table while mutating only unrelated `Events` tables between `S1` and `S2`. An independent Omni `arm64` database ran a `36`-pair `S1` control, totaling `252` `PLAN`/`PROFILE` pairs. Each `36`-pair block crossed `2` predicates (`<`, `<>`), `3` join settings (automatic, forced `Apply`, forced `Hash`), and API optimizer versions `4` through `9`. Requested version `5` always reported effective version `4`, while versions `4` and `6` through `9` reported the requested version.

| Join setting and stage | `<` rows scanned | `<>` rows scanned | Notes |
| --- | --- | --- | --- |
| Forced `Apply` (all stages, API v4–9) | 186 | 186 | 124 rows across `2` seeks on covering `EntriesByBucketValidUntil` plus `62` base lookups |
| Forced `Hash` (all stages, API v4–9) | 1,024 | 1,024 | `124` index rows plus `900` base-table rows |
| Automatic `PRE` (API v4–9) | 186 | 186 | Both engines selected `Apply` |
| Automatic `S1` and `S2` (API v4–5) | 186 | 186 | Both engines stayed on `Apply` |
| Automatic `S1` and `S2` (API v6–9) | 186 | 1,024 | Both engines switched `<>` to `Hash` (matching the independent `arm64` `S1` control) |

The package selection and elapsed time both changed. These observations cannot isolate the effect of statistics alone.

## Distinct active keys after an update or delete

Both tables started with 1,000 active rows where `RefKey` equaled `id mod 40` for `id` `0` through `199` and equaled `id` for the remaining 800 rows (840 distinct keys). Package `S1` was generated while all 1,000 rows were active. Next, 800 rows were either soft-deleted via `DeletedAt` updates in `Events` (4,800 mutations) or physically deleted in `HardEvents` (2,400 mutations), leaving 200 active rows and 40 distinct active keys, and package `S2` was generated after both changes. Unlike settled initially-inactive data, those 800 rows were active before mutation. No manual compaction ran.

Four histories per kind ran across 6 stages and `4` query paths at requested and reported optimizer version `9`, totaling `192` `PLAN`/`PROFILE` pairs. Managed Spanner (`managed`) and Omni `arm64` (`arm_paired`) each ran one database with both tables and `Entries`. The paired physical delete used `HardEvents`, `HardByDeleted` and `HardByActive`. Separate single-table databases on Omni (`arm_single` and `amd_single`) used the original `Events` names for both changes. The six ordered stages were initial unpinned, fresh `S1`, changed-default unpinned, stale `S1`, changed-fresh `S2`, and old-again `S1`.

- At changed-default unpinned (8 executions per setup), managed Spanner reported `S1` on 5 executions and an empty package name on `3`, Omni `arm64` reported an empty package name on `8` of 8 executions in each setup, and Omni `amd64` reported `S1` on `8` of 8 executions. An empty reported package name does not establish optimizer internals.
- Before the change (840 distinct keys), scans read 1,000 live rows and 0 deleted rows.
- After the change (40 distinct active keys), automatic selection chose `ByDeleted(DeletedAt, RefKey)` on `DeletedAt IS NULL`, matching the forced ordinary index path. Both `ByDeleted` and forced `NULL_FILTERED` `ByActive(IsActive, RefKey)` on `IsActive = TRUE` used two `Stream` aggregates and reported 200 rows scanned and 800 deleted rows scanned, with `Seek Count` equal to `1` on `ByDeleted` and omitted on `ByActive`.
- Base-table scans used two `Hash` aggregates and reported 1,000 rows scanned and 0 deleted rows scanned on soft-deleted `Events`, compared with 200 and 800 respectively on physically deleted `HardEvents`.
- Every `PLAN`/`PROFILE` pair retained identical relational projections. Treat live and deleted row counts as separate metrics without inferring sums or assuming persistence or compaction behavior.

In the earlier [purge control](group-access-20261224.md#distinct-active-keys), adding and then removing 800 extra active keys on an already mixed `Items` seed before `ANALYZE` left the ordinary index at 40 rows scanned, 41 seeks, and 0 deleted rows scanned. Here, starting with 1,000 active rows (840 distinct keys) and deleting 800 in `HardEvents` left the ordinary index at 200 rows scanned, 1 seek, and 800 deleted rows scanned for an equal count of 40 distinct active keys. These observations do not isolate which difference between the two setups accounts for the change.

For reproduction, create the tables in [inputs.py](evidence/load-state-20261224/inputs.py) and use `seed()` and the imported `ENTRIES` base seed. Apply `physical()` to the DDL and changes when the tables coexist. Use `queries()` for the joins and `distinct()` for the four read paths. Wait for the commit of `CHANGE` before sampling the modified rows. Pin named `ANALYZE` packages with `ALLOW_GC=false`, wait at least `180 s` after first visibility, and verify `optimizer_statistics_package` in `PROFILE`. For the `amd64` physical delete run, only the `allow_gc` value was retained, without its confirmation timestamp.

## Capture schema and clock boundaries

In [measurements.json](evidence/load-state-20261224/measurements.json), each SQL digest covers the original UTF-8 bytes. Other SHA-256 digests use compact sorted-key ASCII JSON, timestamps rendered with `isoformat()` and sorted decoded result rows preserving multiplicity. Each shape key takes the first 16 hexadecimal characters of the relational-node digest covering metadata and child link type and ID while excluding scalar text. Host and service clocks remain separate. In three local cases, the caller timestamp for the next read preceded the service commit timestamp by up to `32.037 ms` even though the caller waited for commit completion before checking results.
