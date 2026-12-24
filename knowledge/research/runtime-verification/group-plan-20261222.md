---
type: Research Note
title: Grouping, scans and DML plans on Spanner Omni
description: Compare GROUP BY sort placement, MAX scan optimization, and read-only versus read-write DML PLAN behavior across database roles on two local Spanner Omni builds.
tags: [spanner-omni, googlesql, profile, optimizer, group-by, dml, fine-grained-access-control]
status: draft
sources:
  - id: sql
    resource: evidence/group-plan-20261222/cases.py
    title: Schema, seed, grouping cases and statement controls
  - id: builds
    resource: evidence/group-plan-20261222/runtime.json
    title: Spanner Omni builds, statistics packages and clients
  - id: groups
    resource: evidence/group-plan-20261222/groups.csv
    title: Grouping measurements and sorted result digests
  - id: plans
    resource: evidence/group-plan-20261222/trees.json
    title: Relational operators, metadata and edges
  - id: roles
    resource: evidence/group-plan-20261222/roles.json
    title: Database role grants on Ledger
  - id: rpc
    resource: evidence/group-plan-20261222/statements.csv
    title: ExecuteSql outcomes and control-key readbacks
  - id: go
    resource: evidence/group-plan-20261222/go-plans.csv
    title: AnalyzeQuery checks with the Go client
---

# Grouping, scans and DML plans on Spanner Omni

On 2026-12-22 UTC, two dedicated local Spanner Omni GoogleSQL builds (`2026.r4-lts.3` and `2026.r6.2`) compared `partial` and `covered` grouping over 10,000 rows in `Ledger`. On both builds at v9, `GROUP @{GROUP_METHOD=STREAM_GROUP} BY TenantId, Bucket` scanned 10,000 rows either way, adding two `Minor Sort` nodes on `_BASE_TABLE` (`g03`) and no sort on `LedgerByBucket` (`g13`). With `GROUP_METHOD` omitted at v9, the base table used two Hash aggregates (`g02`) and the index used two Stream aggregates (`g13`). This evidence is local only, and replays belong on dedicated authorized disposable test targets.

Across the broader sweep, `GROUPBY_SCAN_OPTIMIZATION` governed `MAX(ShardId)` scan counts for `GROUP BY TenantId` (20 versus 10,000 rows) independently of `GROUP_METHOD` ([query syntax](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/query-syntax)). Standard DML `PLAN` required an explicit read-write transaction in these tests, and each read-write transaction was explicitly rolled back as a precaution. In the v9 `unordered` example, `memory_peak_usage_bytes` and `total_memory_peak_usage_byte` ranked `HASH_GROUP` and `STREAM_GROUP` in opposite directions, establishing no general ordering or latency bound.

The [managed follow-up](managed-observe-20261222.md#grouping-and-scan-optimization) compares these projections and permission outcomes. Its [stored column controls](managed-observe-20261222.md#changing-only-the-stored-column) keep index keys and data fixed on all three engines.

## Fixture and grouping controls

Each build created `Ledger` with primary key `(TenantId, ShardId DESC, Seq)` and `LedgerByBucket` on `(TenantId, Bucket) STORING (Amount)`, then inserted 10,000 deterministic rows via the Mutation API in ten batches of 1,000 (7,000 mutations each). After seeding, each run executed `ANALYZE`, selected the new `analyze_*` name from `INFORMATION_SCHEMA.SPANNER_STATISTICS`, pinned it with `ALTER STATISTICS ... SET OPTIONS (allow_gc=false)`, and passed it explicitly through `QueryOptions.optimizer_statistics_package` without reusing another database's package name ([cases.py](evidence/group-plan-20261222/cases.py), [runtime.json](evidence/group-plan-20261222/runtime.json)).

Using Python client `3.72.3` with separate read-only snapshots for `PLAN` and `PROFILE`, each build ran 45 SQL forms across 13 case families and optimizer versions v4 through v9 (540 pairs total across both builds). `GROUP_METHOD` varied across omitted, `HASH_GROUP`, and `STREAM_GROUP`, while `GROUPBY_SCAN_OPTIMIZATION` (omitted, `TRUE`, `FALSE`) applied only to the `max` case, with access paths fixed by `FORCE_INDEX` on `_BASE_TABLE` or `LedgerByBucket`. Run the two `SELECT` statements below separately.

```sql
SELECT TenantId, Bucket, SUM(Amount) FROM Ledger@{FORCE_INDEX=_BASE_TABLE} GROUP @{GROUP_METHOD=STREAM_GROUP} BY TenantId, Bucket
SELECT TenantId, Bucket, SUM(Amount) FROM Ledger@{FORCE_INDEX=LedgerByBucket} GROUP @{GROUP_METHOD=STREAM_GROUP} BY TenantId, Bucket
```

Every `PROFILE` reported the requested optimizer version and statistics package (`PLAN` effective settings were not inferred), and every result matched independent seed aggregation as a sorted multiset. Both builds agreed on counts, digests, and 18 reduced relational trees whose inputs reference original relational indices ([groups.csv](evidence/group-plan-20261222/groups.csv), [trees.json](evidence/group-plan-20261222/trees.json)). Within each pair, `PLAN` and `PROFILE` matched on reduced relational projections (excluding scalar nodes and execution stats, with a blank `seeks` field representing an absent `Seek Count`), yielding 171 scans of 10,000, 54 of 500, 9 of 1,000, and 36 of 20 per build.

| Selected case families (both builds) | Forced path and hint | Sort and aggregate shape | Rows scanned |
| --- | --- | --- | --- |
| `prefix` `(TenantId, ShardId)` or `permuted` `(ShardId, TenantId)` | `_BASE_TABLE`, `STREAM_GROUP` | Local and Global Stream, no sort | 10,000 |
| `gap` `(TenantId, Seq)` or `partial` `(TenantId, Bucket)` | `_BASE_TABLE`, `STREAM_GROUP` | Two `Minor Sort`, Local and Global Stream (`g03` at v9) | 10,000 |
| `covered` `(TenantId, Bucket)` | `LedgerByBucket`, `STREAM_GROUP` | No sort (`g13` at v9) | 10,000 |
| `unordered` `(Bucket)` | `_BASE_TABLE`, `STREAM_GROUP` | Two `Sort` (no `Minor Sort`) | 10,000 |
| `suffix_fixed` (`TenantId=7`, `ShardId`) | `_BASE_TABLE`, `STREAM_GROUP` | No sort | 500 |
| `partial_fixed` (`TenantId=7`, `TenantId, Bucket`) | `_BASE_TABLE`, `STREAM_GROUP` | Two `Minor Sort` (v4), one `Minor Sort` (v5–v7), one `Sort` (v8–v9) | 500 |
| `gap_fixed` (`ShardId=4`, `TenantId, Seq`) | `_BASE_TABLE`, all three group settings | No Aggregate (complete PK) | 10,000 (v4–v6), 1,000 with `Seek Count` 41 (v7–v9) |
| `max` (`GROUP BY TenantId`, `MAX(ShardId)`) | `GROUPBY_SCAN_OPTIMIZATION` omitted/`TRUE` vs `FALSE` | Pruning independent of `HASH_GROUP`/`STREAM_GROUP` | 20 (`Seek Count` 41) vs 10,000 |

Leading-key alignment gives no simple sort guarantee because `partial_fixed` changed shape across optimizer versions. With `GROUP_METHOD` omitted on `unordered`, v5 mixed local Hash, `Sort`, and global Stream (`g06`), while v4 and v6–v9 used both Hash aggregates. For `unordered` at v9, `memory_peak_usage_bytes` was 98 under `HASH_GROUP` and 32 under `STREAM_GROUP`, whereas `total_memory_peak_usage_byte` was 139,858 versus 589,984.

The [earlier managed and Omni Hash Join controls](managed-hash-join-20261213.md) similarly showed an execution mode hidden behind identical operator names, requiring `Extra Build Passes` and probe executions in `PROFILE`. Do not infer runtime behavior from a hint or `PLAN` alone.

## DML plan boundaries and database roles

With no database role, each build ran 18 baseline `PLAN` requests specifying v9 and the pinned package via `ExecuteSql` ([RPC](https://docs.cloud.google.com/spanner/docs/reference/rpc/google.spanner.v1#executesqlrequest), [statements.csv](evidence/group-plan-20261222/statements.csv)), covering one `SELECT` control and five DML statements across three transaction modes. Single-use strong read-only and explicit strong read-only accepted `SELECT` and rejected all five DML statements with `INVALID_ARGUMENT`. Explicit read-write accepted all six, including duplicate-key `INSERT` `PLAN`.

Sequence number `seqno` was 0 for `SELECT` or read-only requests and 1 for read-write DML. Each request used a fresh transaction, and every read-write transaction was explicitly rolled back as a precaution, including failures. Unrestricted readback `SELECT Seq, Amount FROM Ledger WHERE TenantId=1 AND ShardId=1 AND Seq IN (1,51)` always returned only `(1, 23)`, accepted `PLAN` responses returned plan nodes with zero result rows, and DML `PLAN` `rowCountExact` 0 does not certify a successful write. A blank `row_count_exact` in `statements.csv` means the counter was absent for a `SELECT` or failed request.

With `creator_role` set across 14 roles on `Ledger` including `LedgerNobody` with no grants ([roles.json](evidence/group-plan-20261222/roles.json)), each build ran all six statements (`SELECT` and five DML) in both `PLAN` and `NORMAL` on separate rolled-back read-write transactions (168 role checks per build, 372 statement controls total across both builds). `PLAN` and `NORMAL` permission decisions agreed in every case. `LedgerViewer` (`SELECT` only) denied every DML statement, while `INSERT` alone allowed literal `INSERT`, including `PLAN` for the duplicate `INSERT` that failed with `ALREADY_EXISTS` under `NORMAL` in a separate transaction.

Without `SELECT`, the keyed `UPDATE` and `DELETE` statements were denied even with the corresponding write privilege. For filtered `UPDATE` and `DELETE`, `SELECT` on the three filtered primary-key columns was sufficient alongside the matching write privilege, without claiming a demonstrated minimum. Removing `Seq` read denied `UPDATE`, `THEN RETURN Amount` additionally required `SELECT` on `Amount`, and every successful `NORMAL` DML affected one row before rollback.

An additional Go 1.26.12 cross-check using `cloud.google.com/go/spanner` `v1.96.2` `AnalyzeQuery` ran 108 separate calls across both local builds with the same six statements, requested optimizer v9, and explicit per-build statistics packages ([Go checks](evidence/group-plan-20261222/go-plans.csv)). Across default access (no `DatabaseRole`), `LedgerViewer` (`SELECT` on `Ledger`), and `LedgerMonitor` (adding `spanner_sys_reader`), single-use and explicit read-only paths rejected all five DML statements with `InvalidArgument`, while `ReadWriteTransaction` returning an error to trigger rollback planned all six under default access and returned `PermissionDenied` on DML for both roles. `SELECT` planned everywhere. In `go-plans.csv`, `rollback_requested` records the callback returning an error to request rollback. The Go checks record the single row `(1, 23)` returned on the same unrestricted control-key read after each call. The Go time window in `runtime.json` covers the retained run. Repeating the checks gave the same status codes and node counts.

## Scope and proposed follow-up

These results remain local to Omni and do not extrapolate to other SQL forms, managed Spanner, or minimum custom IAM permissions. The standard `roles/spanner.databaseReader` role ([IAM roles](https://docs.cloud.google.com/spanner/docs/iam)) lacks `spanner.databases.beginOrRollbackReadWriteTransaction` and `spanner.databases.write`, and no managed IAM experiment was run here. A [subsequent managed test](managed-dml-plan-20261224.md) checked a custom role without `write` and a separate named-role path. Never test DML privileges with production read-only credentials or broaden production roles.

The offline checks reproduce the sorted result digests from the seed and test the recorded counts and shapes for consistency. They cannot establish behavior on a new build. Run them from the repository root with [verify.py](evidence/group-plan-20261222/verify.py) (no database required).

```sh
python3 -B knowledge/research/runtime-verification/evidence/group-plan-20261222/verify.py
```
