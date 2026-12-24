---
type: Research Note
title: Index choice, grouping and read-only observation on managed Spanner
description: Recheck two Omni suites on one GoogleSQL database, separate the statistics package from the engine, and isolate the effect of a stored column.
tags: [managed-spanner, spanner-omni, googlesql, profile, optimizer, indexes, group-by, dml, fine-grained-access-control]
status: draft
sources:
  - id: storage
    resource: storage-probes-20261222.md
    title: Original storage fixtures and Omni projections
  - id: ledger
    resource: group-plan-20261222.md
    title: Original Ledger grouping, role and statement matrix
  - id: runtime
    resource: evidence/managed-observe-20261222/runtime.json
    title: Statistics packages, clients, compactions and cleanup
  - id: packages
    resource: evidence/managed-observe-20261222/package-switch.csv
    title: Consecutive unhinted queries against the same rows
  - id: coverage
    resource: evidence/managed-observe-20261222/cover.csv
    title: Stored column removal and restoration
  - id: observe
    resource: evidence/managed-observe-20261222/observe.json
    title: Allowlisted CLI outcomes and masked examples
---

# Index choice, grouping and read-only observation on managed Spanner

On 2026-12-22 UTC, we repeated [the storage probes](storage-probes-20261222.md) and [the grouping and DML probes](group-plan-20261222.md) on a single managed Spanner GoogleSQL database. Switching only the requested statistics package on that database reproduced both unhinted audit access paths previously observed on Spanner Omni `2026.r4-lts.3` (LTS) and `2026.r6.2`. Across the `Ledger` matrix, all 270 grouping cases matched both Omni builds on reduced relational plans and scan counts, while memory counters differed on most cases.

## Reproducing the comparison

Run replays only on an authorized disposable database. We used the same managed database for five successive fixtures. We checked that the previous user tables were gone before loading the next schema.

1. The original [19-table schema](evidence/storage-probes-20261222/schema.sql) and [seed](evidence/storage-probes-20261222/fixture.py)
2. The [Ledger](evidence/group-plan-20261222/cases.py) grouping, role and statement fixture
3. The one-table `AscSeries` fixture
4. The two-table `AscSeries` and `DescSeries` fixture
5. The [timestamp controls](timestamp-columns-20261222.md)

After the runs finished, the database was dropped and both its absence and the original database inventory were verified. No IAM policy was modified.

Use the SQL statements and bindings linked from the original notes. After each load, run `ANALYZE`, read the newly generated `analyze_*` package name from `INFORMATION_SCHEMA.SPANNER_STATISTICS`, and pin it with `ALTER STATISTICS package_name SET OPTIONS (allow_gc=false)`. Pass both the package name and requested optimizer version as query options to `PLAN` and `PROFILE`, then confirm the effective version and package on `PROFILE` because `PLAN` alone cannot attest them. Each Omni container generated its own statistics packages. See the [run record](evidence/managed-observe-20261222/runtime.json) for package names, timestamps, client versions and completed compactions.

## Audit reads under two statistics packages

Both `AscAuditLogs` and `DescAuditLogs` held 1,000 rows and passed complete readback. Each unhinted query filtered `TypeCode='red'` and `TenantId='0'`, ordered by `CreatedAt` ascending or descending then `EventId`, and requested `LIMIT 1`. Package A was frozen immediately after the load. Package B was collected after write and contention probes ran on other tables. We held the audit rows fixed throughout the switch.

We ran the 12 unhinted cases at v4, v5 and v9 in A/B/A/B order (48 pairs), then extended the switch to v6 through v8 in A/B order (24 pairs). Each cell below shows `rows_scanned` for ascending / descending query order.

| Versions | Package | Access path | `AscAuditLogs` (ASC / DESC) | `DescAuditLogs` (ASC / DESC) |
| --- | --- | --- | --- | --- |
| v4 | A and B | FK backing index | 1 / 10 | 10 / 1 |
| v5 through v9 | A | FK backing index | 1 / 10 | 10 / 1 |
| v5 through v9 | B | Base table | 10 / 100 | 100 / 1 |

Returned top IDs matched within every query, and the `DescAuditLogs` query with `CreatedAt DESC` still read one row after switching paths. These [72 observations](evidence/managed-observe-20261222/package-switch.csv) show that switching the requested statistics package sufficed to reproduce both paths on one database. They do not isolate a specific statistic or establish causality for the earlier cross-build Omni difference. On `r6.2`, repeat runs stayed on the same access paths across their own two packages. Under a forced index scan, the direction aligned with the primary-key suffix read 1 row, while the opposite direction read 10 rows with a `Sort Limit`. Because only `TypeCode ASC` appeared as an explicit child index key in the catalog, discover the managed backing-index name on each target.

## Replaying the storage suite

After stripping package names, all 265 original 19-table managed pairs under A matched the [LTS projection](evidence/storage-probes-20261222/lts-measurements.json). Against [r6.2](evidence/storage-probes-20261222/r6-delta.json), eight access paths and six scan counts differed, all within the audit slice. Sorted result digests agreed across every case. The 265 pairs, 48 audit repeats, 240 one-table pairs and 96 two-table pairs account for 649 managed pairs in the original design. The 24-pair v6 through v8 extension has no version-matched Omni run. The six rejected hint cases are tracked separately.

| Probe area | Managed observation and Omni comparison |
| --- | --- |
| Logical deletion | After the two 9,000-row `Jobs` updates (36,000 and 27,000 mutations), both active-set queries read 1,000 live and 9,000 deleted entries. Only the `DeletedAt` equality path avoided deleted entries on the survivor tail. After the second completed compaction, both whole active-set queries read 1,000 live and 0 deleted entries. |
| Interleaving | With a missing parent, the strict child returned `NOT_FOUND` while the loose child committed with 3 mutations. With a parent present, both took 3 mutations and both joins read 1 parent and 10 children. |
| Contention | In separate multiplexed sessions with no retries, 30 child inserts and 3 blind note writes finished before holder release. Nine read-modify-write and allocation contenders remained in commit at the 550 ms check and returned `ABORTED`. See [timings](evidence/managed-observe-20261222/contention.csv) and [statements and final states](evidence/storage-probes-20261222/lts-actors.json). These wait observations do not identify physical lock extent. |
| Generated columns | Direct reads of the length, Tokyo day, lowercase prefix and lowercase equality columns scanned 1, 192, 117 and 1 rows across v4 through v9. The equivalent expressions matched those counts at v9, while the length expression still scanned 9,900 rows at v7 and v8. |
| Ordered reads | All [96 ordered pairs](evidence/storage-probes-20261222/ordered-reads.json) matched. Aligned `LIMIT 1` without a `Flag` filter read 1 row. With `GroupId ASC`, reversing just the `Seq` direction read 501 rows and used two `Minor Sort Limit` operators without a filter. It read 500 with a fixed group. Asking for `GroupId DESC, Seq DESC` without a filter read all 10,000 on both tables. |
| Disjunctions | At `@first=103` and `OFFSET 500`, width 2 read 899 rows while widths 0 and 1 read 1,103 rows. The unhinted width switched from 2 to 0 at v7. All [240 pairs](evidence/storage-probes-20261222/boundary-hints.json) matched, including emitted rows and present versus absent seek counts. Without `FORCE_INDEX`, the size hint failed with `INVALID_ARGUMENT` across all six versions. |
| Nullable keys | All [24 writes and readbacks](evidence/storage-probes-20261222/keys.json) matched. For DML `INSERT` and buffered `INSERT`, `INSERT_OR_UPDATE`, `REPLACE` and `UPDATE`, omitting `Bucket` cost 2 mutations and explicit `NULL` cost 3, including with `HIDDEN`. DML `DEFAULT` and the keyed DML update each cost 3 mutations. |

## Grouping and scan optimization

Across the 270 [Ledger cases](evidence/group-plan-20261222/groups.csv), managed Spanner agreed with both Omni builds on sorted outputs, all [18 projected trees](evidence/group-plan-20261222/trees.json), and scan and seek counts. At v9, streaming by `TenantId, Bucket` added two `Minor Sort` operators on the base table and none on `LedgerByBucket`. For `MAX(ShardId)`, omitting or enabling group-by scan optimization scanned 20 rows with 41 seeks, while disabling it scanned 10,000 rows. For each of the two [memory counters](evidence/managed-observe-20261222/group-memory.csv), 257 of the 270 values differed from each Omni build. On `GROUP BY Bucket` over the base table at v9, managed Spanner reported Hash/Stream values of 56 / 32 for `memory_peak_usage_bytes` and 139,816 / 589,984 for `total_memory_peak_usage_byte`, reversing the ranking between the two counters.

## Changing only the stored column

To isolate index coverage from key order, we kept the same 10,000 rows, the same per-engine v9 statistics package, and the forced `LedgerByBucket (TenantId, Bucket) STORING (Amount)` index keys fixed. Run the aggregate first, then repeat it after each [ALTER INDEX](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-definition-language#alter_index) completes. Use `covered` and `range` from [the grouping fixture](evidence/group-plan-20261222/cases.py) for the two query shapes. Replace `SUM(Amount)` with `COUNT(*)` for the negative control.

```sql
SELECT TenantId, Bucket, SUM(Amount)
FROM Ledger@{FORCE_INDEX=LedgerByBucket}
GROUP BY TenantId, Bucket;

ALTER INDEX LedgerByBucket DROP STORED COLUMN Amount;
ALTER INDEX LedgerByBucket ADD STORED COLUMN Amount;
```

| Aggregate query | Rows scanned with `Amount` | After dropping `Amount` | After restoring `Amount` |
| --- | --- | --- | --- |
| `SUM(Amount)`, full table (140 groups) | 10,000 | 10,000 index + 10,000 base | 10,000 |
| `SUM(Amount)`, `TenantId = 7`, grouped by `Bucket` (7 groups) | 500 | 500 index + 500 base | 500 |
| `COUNT(*)`, full / fixed tenant | 10,000 / 500 | 10,000 / 500 | 10,000 / 500 |

All [36 controls per engine](evidence/managed-observe-20261222/cover.csv) matched between managed Spanner and both Omni builds with `GROUP_METHOD` omitted, set to `HASH_GROUP` or set to `STREAM_GROUP`. The [relational projections](evidence/managed-observe-20261222/cover-trees.json) include an intermediate `BatchScan` for the non-covering `SUM`. It had no `scanned_rows` counter. The extra scanned rows came from the base-table back-join. Storing an aggregate input column can eliminate many base-table lookups even when the SQL aggregate emits only a few groups, while leaving seek keys unchanged and establishing no latency guarantee. Weigh backfill time, storage size and write overhead before adding stored columns.

## DML plans and roles

All 186 [statement controls](evidence/group-plan-20261222/statements.csv) and 54 [Go AnalyzeQuery calls](evidence/group-plan-20261222/go-plans.csv) matched both Omni builds, including plan node counts. Under default access, `SELECT` planned in all transaction modes, single-use and explicit read-only paths rejected all five DML forms, and read-write transactions planned all six statements. A duplicate `INSERT` passed `PLAN` and failed with `ALREADY_EXISTS` under `NORMAL` execution.

Across the 14 [database roles](evidence/group-plan-20261222/roles.json) and 168 role controls, `PLAN` and `NORMAL` permission outcomes agreed in every case. For the keyed `UPDATE` and `DELETE`, `SELECT` on the filtered key columns sufficed alongside the tested write grants. Removing `SELECT` on `Seq` denied the keyed `UPDATE`, and `THEN RETURN Amount` also required `SELECT` on `Amount`. The Python checks explicitly rolled back read-write transactions. The Go callback returned an error to request rollback. Every control-key read after a call returned only `(1, 23)`. All 10,000 rows also matched the original seed before the coverage controls. The [December 24 follow-up](managed-dml-plan-20261224.md) tested minimum IAM permissions on these paths separately.

## What the CLI could observe

We ran the [standalone command](https://github.com/apstndb/spanalyzer/tree/31f7b09b3e2dc11ffb67cc0f5334dbc34020e38c/cmd/spanalyzer) against the managed fixtures in a private directory because masked output retains identifiers. Set `DB` to the database path, `PACKAGE` to the frozen package identifier, and `END_UTC` to a completed minute boundary. Run the `observe plan` example during the audit fixture and `observe capture` during the `Ledger` fixture.

```sh
umask 077
cat > input.json <<EOF
{"sql":"@{OPTIMIZER_VERSION=9,OPTIMIZER_STATISTICS_PACKAGE=$PACKAGE} SELECT EventId FROM AscAuditLogs WHERE TypeCode = @code AND TenantId = @tenant ORDER BY CreatedAt DESC, EventId LIMIT 1","bindings":{"code":{"type":{"code":"STRING"},"value":"red"},"tenant":{"type":{"code":"STRING"},"value":"0"}}}
EOF
spanalyzer observe plan --database "$DB" --input input.json > plan.json
spanalyzer plan inspect --input plan.json
spanalyzer observe capture --database "$DB" --database-role LedgerMonitor \
  --interval minute --end "$END_UTC" --limit 100 > snapshot.json
jq '[.query_stats.status,.query_profiles.status,.index_columns.status]' snapshot.json
```

- `observe plan` reported the backing index under package A and the base table under package B, while separate `PROFILE` runs recorded 10 and 100 rows scanned. Quoting the package name inside the statement hint returned `InvalidArgument`. With `Amount` stored, the streaming aggregate produced the same six relational nodes under default access, `LedgerViewer` and `LedgerMonitor`. A separate default-access run went from 6 to 17 and back to 6 when we removed and then restored `Amount`. Submitting an `UPDATE` statement to `observe plan` exited with code 1 and emitted no plan.
- For two audit plans, three coverage plans and four [multiple-timestamp plans](timestamp-columns-20261222.md), running `spanalyzer observe mask --format profile --input -` on the raw `PLAN` response reproduced the decoded `observe plan` JSON in [all nine comparisons](evidence/managed-observe-20261222/mask-checks.json). In the non-covering stream plan the internal `BatchScan` target `$v4` disappeared during [masking](https://github.com/apstndb/spanalyzer/blob/31f7b09b3e2dc11ffb67cc0f5334dbc34020e38c/cmd/internal/querycli/observe_mask.go). The index and table scan targets `LedgerByBucket` and `Ledger` remained visible.
- Over the same six closed minutes ending at 14:06 UTC, `LedgerViewer` (`SELECT` on `Ledger`) returned 6 catalog rows, received `PermissionDenied` on both statistics sections, and exited with code 1. `LedgerMonitor` (adding `spanner_sys_reader`) and default access returned 100 statistics rows (`limited`), 0 sampled profiles (`empty`) and 6 catalog rows. A separate storage-fixture capture returned 2 profiles, one of which `spanalyzer profile inspect` read cleanly. Catalog rows reflected capture time. The stored column had a null ordinal, disappeared after `DROP STORED COLUMN`, and reappeared after restoration.
- With three synthetic request tags and `AUTO_PARAMETER=OFF`, raw SQL lengths of 143, 21,724 and 86,524 bytes appeared in `QUERY_STATS_TOP_MINUTE` as 143, 21,724 and 65,536 bytes. Only the longest statement set `TEXT_TRUNCATED` and `sql.incomplete`. The literal marker present in all three source statements did not appear in the captures. See [selected CLI output](evidence/managed-observe-20261222/observe.json). These short windows do not characterize sampling rates. Masking does not guarantee anonymity.

To exercise truncation, run these three synthetic v9 statements separately in `PROFILE` with a distinct request tag per statement and the same pinned package. The literal contents below are interchangeable test markers of the original lengths. Check that the unmasked `SPANNER_SYS.QUERY_STATS_TOP_MINUTE` entries contain the marker before testing its absence in the capture. If a statement has no entry in the completed window, its masking result is unknown.

```python
for i, value in enumerate(("marker=probe1234567", "probe1234567" * 1800, "probe1234567" * 7200), 1):
    sql = (f"@{{AUTO_PARAMETER=OFF}} SELECT TenantId, Seq FROM Ledger WHERE TenantId = {i} "
           f"AND Seq={i} AND CAST(Bucket AS STRING) != '{value}' LIMIT {4 + i}")
    assert len(sql.encode()) == (143, 21724, 86524)[i - 1]
```

## Offline checks

The [matching projections](evidence/managed-observe-20261222/matching-projections.json) record counts and SHA-256 digests for the managed rows that matched the shared Omni fixtures. The digest input is UTF-8 JSON with sorted object keys, ASCII escaping and no optional whitespace. The [coverage trees](evidence/managed-observe-20261222/cover-trees.json) store node index, display name, scan target, scan type and relational input indices in that order. The original trial files are reused only for fields that compared equal. Differences in package names, timings and memory are retained separately. The offline verifier strips per-run identities and timing fields, checks memory counters separately, and validates the package-switch and coverage tables without making database calls. Reduced relational trees and sorted digests do not establish full plan identity or output row order.

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-observe-20261222/verify.py
```
