---
type: Research Note
title: Minimum Access Observed for Managed Spanner GoogleSQL DML Plans
description: Managed Spanner verification on 2026-12-24 UTC measuring IAM permissions and database-role SQL privileges required to generate GoogleSQL DML plans in read-write transactions.
status: draft
tags:
  - spanner
  - googlesql
  - dml
  - plan
  - iam
  - fgac
  - database-roles
  - runtime-verification
sources:
  - id: managed-dml-plan-runtime
    resource: evidence/managed-dml-plan-20261224/runtime.json
    title: Managed Spanner runtime metadata and session controls
  - id: managed-dml-plan-rpc
    resource: evidence/managed-dml-plan-20261224/rpc.csv
    title: Direct RPC matrix for DML and SELECT plans
  - id: managed-dml-plan-go
    resource: evidence/managed-dml-plan-20261224/go.csv
    title: Go client IAM, named-role, and column-privilege observations
  - id: spanner-iam
    resource: https://docs.cloud.google.com/spanner/docs/iam
    title: Spanner IAM reference
  - id: spanner-configure-fgac
    resource: https://docs.cloud.google.com/spanner/docs/configure-fgac
    title: Database role configuration
  - id: spanner-fgac-privileges
    resource: https://docs.cloud.google.com/spanner/docs/fgac-privileges
    title: SQL privileges
---

# Minimum access observed for GoogleSQL DML plans

This note records a managed Spanner verification run on 2026-12-24 UTC measuring the minimum IAM permissions and database-role SQL privileges observed for planning 10 GoogleSQL DML statements in read-write transactions.

## Write authority and safety boundaries

Permissions that allow generating a DML `PLAN` can also authorize real writes. Do not grant these credentials to an untrusted caller just to inspect query plans. In addition, a successful `PLAN` does not establish that the DML statement would succeed at execution time.

Candidate DML statements ran in `PLAN` mode only. No candidate write executed, and no commit was submitted for those transactions. The controls checked the 10,000-row count, one original key, the absence of `Seq=51`, and the `Bucket` and `Amount` formulas. Fixture setup used the Mutation API. These observations apply to the Spanner API directly and are separate from `spanalyzer observe plan`, which enforces a non-locking `SELECT`-only input policy and does not accept DML.

## Two access paths

### Database-scoped IAM without a database role

Without a database role, three database-scoped IAM permissions sufficed to create a new session, plan all 10 DML statements in read-write transactions, and roll back. Deleting a regular session required a fourth permission separately.

| Operation | Permission checked | Notes |
| --- | --- | --- |
| Create a new session | `spanner.sessions.create` | Omitting it blocked session creation. The Go client used a multiplexed session |
| Begin or roll back a read-write transaction | `spanner.databases.beginOrRollbackReadWriteTransaction` | Omitting it blocked transaction start. It was not independently revoked after beginning a transaction |
| Plan all 10 DML statements in read-write transactions | `spanner.databases.write` | Omitting it blocked DML planning. `spanner.databases.select` was not needed even for `INSERT … SELECT` and `THEN RETURN` |
| Delete a regular session | `spanner.sessions.delete` | Required separately to delete a regular session |

Standalone `SELECT` plans were denied without `spanner.databases.select`. A single-use read-only transaction rejected DML even when all three permissions above were granted.

### Named database role with fine-grained access control

With fine-grained access control, `spanner.databases.useRoleBasedAccess` together with the predefined `roles/spanner.databaseRoleUser` restricted to the test role names by IAM conditions sufficed without the three database-wide permissions above. As recorded in the session controls in [runtime.json](evidence/managed-dml-plan-20261224/runtime.json), session creation with a listed role required both grants and failed with only the database permission or only the conditional role binding. The database contained both `LedgerWriter` and `LedgerDenied`. The conditions restricted the resource type to database roles and matched listed names with `resource.name.endsWith`. With both grants, `LedgerWriter` succeeded while the unlisted `LedgerDenied` and the default session were denied. Once a listed role was selected, that role's SQL grants determined which statements could be planned.

## SQL privileges by statement

| Statement on `Ledger` | Privileges observed |
| --- | --- |
| Literal `INSERT` of all five columns | `INSERT` on every supplied column |
| `UPDATE` setting `Amount` to a constant with all three key predicates | `UPDATE` on `Amount` plus `SELECT` on `TenantId`, `ShardId`, and `Seq` |
| Keyed `DELETE` | `DELETE` plus `SELECT` on `TenantId`, `ShardId`, and `Seq` |
| `UPDATE` reading the old `Amount` or returning `Amount` | Also `SELECT` on `Amount` |
| `INSERT` returning `Amount` | Also `SELECT` on `Amount` |
| `UPDATE` setting `Amount` to a constant or `DELETE` with `WHERE TRUE` | The corresponding write privilege alone |
| `INSERT` from `SELECT` on `Ledger` | `INSERT` on all supplied columns plus `SELECT` on every source column referenced in this query |

## Reading the controls

Look up the permission letters in `runtime.json`. Batch `f05` (`CBW`) succeeded on every explicit read-write DML plan. With `CB` (`f02`), the session and transaction opened but planning the writes returned `PermissionDenied`. Adding `select` instead of `write` (`f03`) allowed both standalone reads and still denied the DML. In `f07` the explicit transaction could not start. In `f08` neither session type could be created. These session failures have no statement rows. The Go IAM controls have batch IDs `g01` through `g05`. In the column phase, `all` means that no column was omitted.

## Evidence and scope

- [runtime.json](evidence/managed-dml-plan-20261224/runtime.json) captures managed Spanner runtime metadata and session controls for both access paths, including regular and multiplexed session behavior.
- [ddl.json](evidence/managed-dml-plan-20261224/ddl.json) and [statements.json](evidence/managed-dml-plan-20261224/statements.json) give the schema and the 12 statements. Load the [deterministic seed](evidence/group-plan-20261222/cases.py) in batches of 500 rows per tenant. Request optimizer version 9 and the pinned manual statistics package recorded in `runtime.json`. `PLAN` alone does not attest the effective settings.
- [rpc.csv](evidence/managed-dml-plan-20261224/rpc.csv) records 576 attempts across explicit read-write transactions (`rw`), inline starts (`inline`), and single-use read-only controls (`single`). Of these, 48 stopped at `begin`. Each successful session batch covers both session types and both RPCs on all 12 statements for `rw`, plus four unary statements per session type for each of `inline` and `single`.
- [shapes.json](evidence/managed-dml-plan-20261224/shapes.json) maps each shape ID to nodes with index, display name, kind and ordered child links (type, child index, variable). The reference is batch `f01` for the same statement, session type, RPC and transaction mode. All 230 successful DML plans matched control node and edge shapes for the corresponding transaction and RPC path, while five `SELECT` controls differed in scalar labels (`Parameter` versus `Constant`). These shape checks do not establish full plan equivalence.
- [go.csv](evidence/managed-dml-plan-20261224/go.csv) records Go client observations using `cloud.google.com/go/spanner` v1.96.2 with `ReadWriteTransaction` and `AnalyzeQuery`. The transaction callback returned an error to request rollback. It contains 60 IAM checks, 216 named-role checks, and 144 column-grant checks.
- [roles.json](evidence/managed-dml-plan-20261224/roles.json) documents the 18 initial database roles covering 216 observations with two `SELECT` controls per role. All 84 shared cases matched the [Omni LTS and r6.2 runs](group-plan-20261222.md) and their [managed replay](managed-observe-20261222.md) in status and node count. Only this managed run exercised actual service-account IAM.
- [columns.json](evidence/managed-dml-plan-20261224/columns.json) records the effective grants for the 144 column checks in `go.csv` after updating grants on `LedgerNobody` and `LedgerInsertPartial`, removing one column at a time alongside an all-columns control, with DDL and effective column privileges read from `INFORMATION_SCHEMA`.
- [cleanup.txt](evidence/managed-dml-plan-20261224/cleanup.txt) confirms the original database inventory and removal of temporary grants, the temporary service account, and two custom roles on one disposable database. The operator used short-lived impersonation credentials and created no service account key. This setup detail is separate from the cleanup record.

These findings apply only to the tested statements and configuration and do not establish universal permission rules across other Spanner DML forms or deployments.

## Offline recheck

Run [verify.py](evidence/managed-dml-plan-20261224/verify.py) with Python 3 and no cloud credentials to recompute and check the stored observations.

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-dml-plan-20261224/verify.py
```

## References

- [Spanner IAM reference](https://docs.cloud.google.com/spanner/docs/iam)
- [Database role configuration](https://docs.cloud.google.com/spanner/docs/configure-fgac)
- [SQL privileges](https://docs.cloud.google.com/spanner/docs/fgac-privileges)
