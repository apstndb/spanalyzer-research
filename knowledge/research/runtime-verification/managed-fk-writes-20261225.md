---
type: Research Note
title: Writes and join counts after adding a composite foreign key on managed Spanner
description: Managed Spanner GoogleSQL replay on 2026-12-25 UTC of writes before and after DROP CONSTRAINT under three foreign key layouts, with fixed-row join counts and an outcome-by-outcome comparison with Spanner Omni.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, foreign-keys, dml, mutations, profile, runtime-verification]
sources:
  - id: managed-fk-writes-runner
    resource: evidence/managed-fk-writes-20261225/managed.py
    title: Journaled managed runner for the two frozen sequences
  - id: managed-fk-writes-capture
    resource: evidence/managed-fk-writes-20261225/capture.json
    title: Times, operation counts and digests of the two runs
  - id: managed-fk-writes-results
    resource: evidence/managed-fk-writes-20261225/fk.txt
    title: Outcomes, stored rows and join results of the repeated sequence
  - id: managed-fk-writes-verification
    resource: evidence/managed-fk-writes-20261225/verify.py
    title: Offline checks and comparison with Spanner Omni
---

# Writes and join counts after adding a composite foreign key on managed Spanner

On 2026-12-25 UTC, the write sequences from the [Spanner Omni controls](omni-boundary-controls-20261225.md#q20) ran against one dedicated GoogleSQL database on managed Spanner. The pilot used distinct table and constraint names to keep the two series independent.

**One standalone DML delete accounted for both differences.** Across 18 table pairs (two repeats of nine), 256 of 258 write transaction outcomes matched Omni. Each transaction counts once, even when it contains two statements. Once per repeat, deleting a stored unmatched child under the original declaration returned `INTERNAL` from `ExecuteSql` on managed Spanner and succeeded on Omni. The row remained on managed Spanner, so post-write row states matched in 240 of 258 steps. All 74 pilot trials matched across their seven recorded fields.

**Column order mattered even with the same pairs.** With the original declaration, `ADD CONSTRAINT` accepted an unmatched child and rejected the matching one. After a successful `ADD`, every tested child insert, child replacement, parent insert and parent delete returned `INTERNAL`, including writes that satisfied the constraint. Reordering both column lists together preserved the pairs and enforced them in every tested write. Using `PRIMARY KEY (Id)` for the child also worked in these tests.

On managed Spanner, with the same parent and unmatched child rows before `ADD`, after `ADD` and after `DROP`, the join count went from 0 to 1 and back to 0. Projecting both IDs returned no rows at all three points.

These observations apply to the layouts below on fresh tables with a single parent key value. They do not establish how either service enforces foreign keys internally or how other schemas behave.

## Layouts

The parent `P` has `PRIMARY KEY (A, B, C, D)` and starts with one row, `(1, 2, 3, 4)`. All three child layouts declare the same four column pairs, `CA = B`, `CB = C`, `CC = D` and `CD = A`. The paired layout permutes both column lists together so the logical pairs stay unchanged while matching the parent primary key order.

| Layout | Child primary key | Foreign key |
| --- | --- | --- |
| Original | `(CB, CC, CD, CA)` | `(CA, CB, CC, CD) REFERENCES P (B, C, D, A)` |
| Paired | `(CB, CC, CD, CA)` | `(CD, CA, CB, CC) REFERENCES P (A, B, C, D)` |
| ID key | `(Id)` | `(CA, CB, CC, CD) REFERENCES P (B, C, D, A)` |

Child tuples below are written in `(CA, CB, CC, CD)` order. Only `(2, 3, 4, 1)` matches the parent. Each layout started with no child, with that matching child, or with the unmatched `(4, 1, 2, 3)`.

`ADD CONSTRAINT` matched the [earlier validation tests](managed-first-use-20261224.md#q20). The original layout rejected the matching child and accepted the unmatched one, while the paired and ID layouts did the reverse.

## Writes while the constraint existed

| Write | Original | Paired and ID key |
| --- | --- | --- |
| Insert a matching child | `INTERNAL` | Succeeded (row inserted) |
| Insert an unmatched child | `INTERNAL` | `FAILED_PRECONDITION` |
| Replace the stored matching child with an unmatched one | Not reachable, since no matching child could be stored | `FAILED_PRECONDITION` |
| Replace an absent child with an unmatched one | `INTERNAL` | Not tested |
| Replace the stored unmatched child with the matching one | `INTERNAL` | Not reachable, since `ADD` rejected the stored child |
| Insert a parent into an empty parent table | `INTERNAL` | Succeeded (row inserted) |
| Insert a parent whose key already exists | `INTERNAL` | Not tested |
| Delete a parent without a matching child | `INTERNAL` | Succeeded (row deleted) |
| Delete a referenced parent | Not reachable, since no matching child could be stored | `FAILED_PRECONDITION` |
| Update a non-key parent column | Succeeded (row updated) | Succeeded (row updated) |
| Delete the stored matching child, DML or mutation | Not reachable | Succeeded (row deleted) |
| Delete the stored unmatched child with DML | `INTERNAL` | Not reachable, since `ADD` rejected the stored child |
| Delete an absent child with DML | Succeeded (no rows matched or changed) | Not tested |
| Delete an absent child with a mutation | `INTERNAL` | Not tested |

On the original layout, a DML delete targeting an absent child committed without changing any row. A mutation targeting an absent child returned `INTERNAL`. These deletes ran at different points in one sequence, which prevents an isolated comparison of the APIs. On the paired and ID layouts both deletes targeted a stored matching child and removed it. The mutation at step 8 on the original layout with the unmatched child stored combined a delete of that child and an insert of the matching child in one commit. We did not test deleting the unmatched child by mutation alone while the constraint was active.

The original layout required the [pilot trials](#pilot-trials) below to test an insert into an empty parent table. In the repeated sequence, the original parent could never be deleted while the constraint was active.

After each write transaction in the repeated sequence we read both tables with `FORCE_INDEX=_BASE_TABLE`. Every failed write left the observed rows unchanged. Every successful write that matched or inserted a row applied only the requested change.

### Where the errors appeared

Per repeat, 26 of the 31 writes on the original layout returned `INTERNAL`. All 13 DML errors came from `ExecuteSql`, and all 13 mutation errors came from `Commit`. No DML error in this sequence waited until commit.

Each DML replacement runs `DELETE` followed by `INSERT` in one transaction. With the unmatched child stored, `DELETE` failed first and `INSERT` was never sent. With no child stored, `DELETE` matched no row and `INSERT` failed.

## After the constraint was dropped or rejected

Each repeat attempted `ADD` on nine table pairs. Six accepted the constraint and later dropped it. The other three rejected it with `FAILED_PRECONDITION`.

After each successful `DROP`, four follow-up writes succeeded and changed the expected rows. These were a DML insert of an unmatched child, a mutation delete of that child, a non-key parent update with DML and a parent delete with a mutation. These four checks do not retry every write that failed under the constraint.

The same four writes also succeeded on the three pairs where `ADD` was refused. Because no constraint was ever active on those pairs, they provide no evidence about `DROP`.

## The join count at three points

On the original layout with `(4, 1, 2, 3)` stored, every tested key write failed, leaving the parent and child keys untouched until after `DROP`. Between the measurements, the non-key parent `Id` was updated from 100 to 200 and back to 100, so the stored rows were identical at all three checkpoints.

| Point | `COUNT(*)` over the join | Rows from the projection of both IDs | Named scan targets in the count plan |
| --- | --- | --- | --- |
| Before `ADD` | 0 | 0 | Parent and child |
| After `ADD` | 1 | 0 | Child |
| After `DROP` | 0 | 0 | Parent and child |

The base reads, the count and the projection ran as separate strong reads with no common read timestamp requested.

On Omni, the unmatched child had already been deleted before `DROP`, so the Omni post-`DROP` count could not test fixed rows. The managed result here agrees with the [earlier managed check on three-column keys](managed-integrity-20261222.md#the-count-changed-with-the-constraint).

All 54 join profiles per repeat on managed Spanner reported optimizer v9. With an active constraint, the count plan named only the child side. It named the child table on the original and ID layouts and a child index on the paired layout. The label `child-index(CD,CA,CB,CC)` comes from the index name in the plan. We did not inspect the index definition separately. The projection plan always named both base tables. Plans that read both base tables also included a `BatchScan` targeting a plan variable such as `$v4`, recorded as `batch` in the evidence separately from table and index targets. The named scan targets alone cannot establish physical I/O or the internal cause of the count change.

## Comparison with Spanner Omni

The [Omni runs](omni-boundary-controls-20261225.md#reproduction-and-offline-verification) on `2026.r6.3` (Linux arm64 and amd64) and `2026.r5.2` (Linux amd64) produced identical compact results. The totals below count each managed observation once across both repeats, comparing write success or error code separately from stored rows.

| Compared | Same | Different |
| --- | --- | --- |
| All write outcomes | 256 of 258 | 2 |
| Outcomes while the constraint existed | 184 of 186 | 2 |
| Outcomes after a successful `DROP` | 48 of 48 | 0 |
| Outcomes after a refused `ADD` | 24 of 24 | 0 |
| Stored rows after each write | 240 of 258 | 18 |
| `ADD` attempts, 12 accepted and 6 refused | 18 of 18 | 0 |
| `DROP` attempts, all accepted | 12 of 12 | 0 |
| Join counts and projections | 108 of 108 | 0 |
| Parent and child base tables named by the join plans | 108 of 108 | 0 |

The two differing outcomes came from the standalone delete at step 9 on table pair 2 in the first repeat and table pair 11 in the second. The first repeat used the following SQL.

```sql
DELETE FROM C2 WHERE CB = 1 AND CC = 2 AND CD = 3 AND CA = 4
```

This statement targets the stored unmatched child `(4, 1, 2, 3)` in `(CA, CB, CC, CD)` order. On managed Spanner, `ExecuteSql` returned `INTERNAL`, leaving the child row in place. Those two failures explain all 18 post-write row differences. In each repeat the child remained present after the delete and the eight subsequent writes. The post-`DROP` base reads differed for the same reason.

At step 7, the same `DELETE` had already failed as the first statement of a DML replacement on managed Spanner. The transaction also returned `INTERNAL` on Omni, so the transaction outcomes matched. The Omni evidence does not identify which statement failed. Because the standalone delete followed earlier failed writes on both engines, the sequence cannot separate the effect of prior write history, engine implementation or build.

The retained Omni files record scans of the two base tables only. They do not show whether the paired count plan scanned an index on Omni, nor do they record the effective optimizer version or the RPC that returned each error.

## Pilot trials

A second series ran once in the same database after the repeated sequence, using 74 fresh table pairs prefixed `PilotP` and `PilotC` so no trial shared tables with the sequence or another trial. Apart from that prefix, the inputs match the Omni pilot, which is likewise a single run on `2026.r6.3` `linux/arm64`. Agreement here does not generalize to other builds or platforms.

Of 74 pilot trials, 66 reached the target write and eight stopped at a rejected `ADD`. The 24 trials starting with empty tables also attempted a separate parent insert under the constraint before the child insert. The child tuples, in `(CA, CB, CC, CD)` order, were the matching `(2, 3, 4, 1)` and the unmatched `(4, 1, 2, 3)`, `(3, 4, 1, 2)` and `(9, 9, 9, 9)`.

| Pilot trials on the original layout, both APIs | Parent insert under the constraint | Tested write |
| --- | --- | --- |
| Constraint added to empty tables, then a parent and one of four children (8) | `INTERNAL` in all 8 | Child insert `INTERNAL` in all 8, with no parent stored |
| Parent stored before `ADD`, then one of four children (8) | Not applicable | Child insert `INTERNAL` in all 8 |
| Parent stored before `ADD`, no child, then a parent delete (2) | Not applicable | `INTERNAL` in both |
| Parent and unmatched child stored before `ADD`, then a parent delete (2) | Not applicable | `INTERNAL` in both |
| Matching child stored before `ADD` (4) | Not applicable | Not attempted, since `ADD` was refused |

In the first row, the parent insert and child insert ran in separate transactions. Because the parent insert failed first, those child insert errors occurred with an empty parent table. The second row isolates the child insert as the first write after `ADD` with the parent already stored.

On the paired and ID layouts, the parent insert succeeded in all 16 trials that added the constraint first. The matching child was inserted, the three unmatched children returned `FAILED_PRECONDITION`, and only the unreferenced parent could be deleted. Replacing the matching child with `(4, 1, 2, 3)` also returned `FAILED_PRECONDITION`, as did updating its referencing columns `(CA, CB, CC, CD)` to that tuple while leaving its primary key `Id` unchanged (tested on the ID layout only).

The spurious join count appeared in the pilot as well. In the two original-layout trials where parent deletion failed with the unmatched child stored, both managed Spanner and Omni returned a join count of 1 and no projected rows, even though no key pair matched.

### Reading the pilot file

Each value in `fk-pilot.txt` holds seven fields separated by `/`. In order, they record the `ADD` error, the parent insert, the tested write, the parent row count, the child row count, the join count and the first child ID in the projection (or `-` when the projection was empty or skipped).

- In the first field, `-` means `ADD` succeeded. In the second, `-` means the parent was committed before `ADD`.
- `ADD` was refused in 8 of the 74 pilot trials. The write was then skipped (`SKIP`) and the trial ended without final reads. The trailing `0/0/-/-` is a placeholder rather than an empty-table reading, since both seed rows were committed before `ADD`.
- The Omni file retains only these seven fields, omitting stored tuples, statements, error RPCs and plans, so the pilot comparison covers only these seven fields.

## What to do with an affected schema

In a disposable database, add the constraint to fresh tables and test inserting one matching and one unmatched child. If both return `INTERNAL`, permute both column lists together so the declared column pairs stay identical, and repeat both checks. Before relying on a `COUNT(*)` over a join, verify the stored key pairs with a query that projects columns from both tables.

Audit existing rows before adding a reordered constraint, because the original declaration may have admitted unmatched children.

## Next test

As a proposed follow-up, use a fresh pair of tables for each delete under the original constraint, with no earlier writes after `ADD`. Compare DML and mutation deletes of both the stored unmatched child and an absent child on managed Spanner and Omni. If the first DML delete of the stored unmatched child still differs, prior failed writes are not required for the discrepancy. Then test the remaining four-column child primary key permutations to map which declarations fail.

## Reproduction and offline verification

Both series ran in one dedicated GoogleSQL database using Python 3.13.7, `google-cloud-spanner` 3.72.3 and `grpcio` 1.86.1. The capture omits client versions, region and edition. After deleting the database, we confirmed that `GetDatabase` returned `NOT_FOUND` and that the database inventory matched its pre-run state. The repeated sequence ran from 05:34 to 05:48 UTC (1,069 operations) and the pilot trials from 05:48 to 09:07 UTC (647 operations). The private journal attributes about 99.8% of the pilot interval to the 149 DDL operations, including time spent polling for completion.

`managed.py` checks the digests of the two Omni producers before importing them, uses the managed endpoint and prefixes pilot table and constraint names. It journals each operation before sending it and never retries a write whose outcome is unknown. Neither run stopped or resent an operation. Resource names, raw plans, error messages and the journal are excluded from the archive.

| File | Contents |
| --- | --- |
| [`fk.txt`](evidence/managed-fk-writes-20261225/fk.txt) | One of two identical repeats, in the format of the Omni file |
| [`fk-pilot.txt`](evidence/managed-fk-writes-20261225/fk-pilot.txt) | The 74 pilot trials |
| [`plans.txt`](evidence/managed-fk-writes-20261225/plans.txt) | Effective version and named scan targets of each join |
| [`errors.txt`](evidence/managed-fk-writes-20261225/errors.txt) | RPC that returned each error. For DML, `ExecuteSql2` is the second statement of the transaction. For DDL, `operation` is the finished long-running operation |
| [`capture.json`](evidence/managed-fk-writes-20261225/capture.json) | Run times, operation counts and digests |

Run the offline check from the repository root without a database.

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-fk-writes-20261225/verify.py
```

The verifier checks the pilot trials against the declared pairs and against Omni. For the repeated sequence, it replays each write against the declared pairs, recomputes join results from stored rows, and separately compares outcomes, rows, joins and scans with Omni. It checks the date, order and UTC minutes of the run times. The repository inventory separately checks the exact file digests, including the recorded milliseconds. The verifier checks this archive. A fresh run has different timestamps and must be compared separately.

### Repeating the managed run

This is a manual procedure and not part of any routine check. It commits writes, may incur charges and leaves its tables behind.

1. Create a disposable GoogleSQL database for this run only. The runner requires it to be empty at the first start and its ID to end with the owner token. The token guards against a mistyped path. It does not prove who owns the database, so confirm that separately.
2. Install Python 3.13 and `google-cloud-spanner` 3.72.3, and set up Application Default Credentials. Unset `SPANNER_EMULATOR_HOST`. Set `DATABASE` to the full `projects/<project>/instances/<instance>/databases/<database>` path and `TOKEN` to a suffix of the database ID consisting of 8 to 16 lowercase letters or digits.
3. Use a fresh, ignored directory under `.tmp/` for the commands below. The runner locates the Omni producers relative to the repository root, two directories above its copy.
4. Run the commands below from the repository root. Delete the dedicated database and verify its absence when finished, including after a failed run. The runner never creates or drops a database.

```sh
set -eu
from=knowledge/research/runtime-verification/evidence/managed-fk-writes-20261225
work=.tmp/managed-fk-writes
mkdir -p "$work"
cp "$from/managed.py" "$from/normalize.py" "$work/"
python3 -B "$work/managed.py" preflight --database "$DATABASE" --owner-token "$TOKEN" --state "$work/live"
python3 -B "$work/managed.py" run main --database "$DATABASE" --owner-token "$TOKEN" --state "$work/live"
python3 -B "$work/managed.py" run pilot --database "$DATABASE" --owner-token "$TOKEN" --state "$work/live"
python3 -B "$work/normalize.py" "$work/live" "$work/out"
```

The state directory contains error messages and full plans. Keep it in an ignored path and out of the archive. Normalization requires two complete series from the same database and producers. It stops without output if the two repeats differ in their compact results, named scan targets, effective optimizer versions or recorded errors. Compare the newly generated files with the archived files before interpreting a difference.
