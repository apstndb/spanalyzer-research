---
type: Research Note
title: Composite foreign key validation and signed-zero index reads on managed Spanner
description: Managed Spanner reproduced four wrong ADD decisions on populated tables and 24 ID differences after signed-zero updates on Omni.
tags: [managed-spanner, spanner-omni, googlesql, foreign-keys, secondary-indexes, profile]
status: draft
sources:
  - id: inputs
    resource: evidence/managed-integrity-20261222/run.json
    title: Runtime scope and hashes of five Omni inputs
  - id: original
    resource: omni-plan-questions-20261222.md
    title: Omni fixtures and results for Q20 and Q21
  - id: fk
    resource: evidence/managed-integrity-20261222/q20-permutations.json
    title: Stored values and catalog observations after validation
  - id: signs
    resource: evidence/managed-integrity-20261222/q21.json
    title: Signed-zero write and read results on managed Spanner
  - id: verification
    resource: evidence/managed-integrity-20261222/verify.py
    title: Offline cross-engine checks
---

# Composite foreign key validation and signed-zero index reads on managed Spanner

On 2026-12-22, we reproduced the Q20 and Q21 findings from [Omni](omni-plan-questions-20261222.md) `2026.r4-lts.3` in one managed Spanner GoogleSQL database. Identical logical composite foreign-key column pairs did not always yield the same `ADD` validation outcome. In a second experiment, the base table and a covering index returned different IDs at the same timestamp after a signed-zero update. Compare the projected base values directly before relying on a join or a covering index to verify these writes.

[Inputs and scope](evidence/managed-integrity-20261222/run.json) record the five Omni input files by SHA-256 alongside the Python client (`3.72.3`, Python `3.13.7`). Q20 requested optimizer version 9 for the join and snapshot profiles. Q21 used the service defaults. The managed service build was unavailable, and no elapsed-time comparisons were made. Run `python3 knowledge/research/runtime-verification/evidence/managed-integrity-20261222/verify.py` from the repository root to check the retained comparisons offline.

## Q20

These runs reuse [the DDL and SQL](omni-plan-questions-20261222.md#q20) across both parent primary-key layouts `(A, B, C)` and `(Id)`, using one fresh parent and child pair per test. With parent `(A, B, C) = (1, 2, 3)` and child primary key `(CB, CC, CA)`, both declarations specify `CA = B`, `CB = C`, and `CC = A`, so the only logical match in `(CA, CB, CC)` order is `(2, 3, 1)`. The original declaration writes `(CA, CB, CC) REFERENCES P(B, C, A)`, and the reordered declaration writes `(CC, CA, CB) REFERENCES P(A, B, C)`.

Across all [24 attempts with existing children](evidence/managed-integrity-20261222/q20-permutations.json), each test waited for the `ADD` operation, inspected the resulting catalog, and verified stored rows independently. The original order admitted only `(3, 1, 2)`, whose physical child key `(CB, CC, CA)` equals `(1, 2, 3)`, and rejected the logical match `(2, 3, 1)`, producing two false accepts and two false rejects (four wrong decisions in total). The reordered declaration admitted only the valid permutation `(2, 3, 1)`. A positional check against the physical child key prefix fits these results, while internal behavior remains unverified.

The [22 separate controls](evidence/managed-integrity-20261222/q20.json) matched Omni on `ADD` outcomes, failure stages, DML status codes, committed mutation counts, keys, and stored rows.

| Control group (22 separate runs) | Original `(CA, CB, CC) REFERENCES P(B, C, A)` | Reordered `(CC, CA, CB) REFERENCES P(A, B, C)` |
| --- | --- | --- |
| Empty-child `ADD` | Succeeded, no managed child index | Succeeded, managed child index on `(CC, CA, CB)` |
| `INSERT` after empty `ADD` of matching child | `INTERNAL` | Committed, 5 mutations |
| `INSERT` after empty `ADD` of unmatched child | `INTERNAL` | `FAILED_PRECONDITION` |
| Existing matching child `(2, 3, 1)` | `ADD` failed, two deletes and update of `B` skipped | `ADD` succeeded, all three DML attempts returned `FAILED_PRECONDITION` |
| Existing unmatched child `(8, 9, 7)` | `ADD` failed | `ADD` failed |

Every successful `ADD` against the `(Id)` parent layout created a managed parent index on `(A, B, C)`. One setup transaction aborted before commit after schema changes, and we verified the empty tables before retrying setup separately.

### The count changed with the constraint

On eight fresh table pairs, separate from the 24 validation cases, we repeated [the Omni join test](omni-plan-questions-20261222.md#why-a-join-count-can-miss-the-violation). The [60 managed profiles](evidence/managed-integrity-20261222/q20-joins.json) matched Omni on returned rows, effective optimizer version, [relational node numbers and names](evidence/managed-integrity-20261222/q20-shapes.json), scan targets, per-Scan row counters and total rows scanned. The comparison covers those fields only.

We ran a direct count, a projection of both IDs and a count casting both sides of each comparison to `STRING`. Each ran before and after `ADD` and again after `DROP` if `ADD` succeeded. There were no intervening writes. For the unmatched child `(3,1,2)` with the original declaration, both parent layouts gave the following results.

| Observation | Before ADD | After ADD | After DROP |
| --- | --- | --- | --- |
| Direct join count | 0 | 1 | 0 |
| Parent Scan in the direct count | Present | Absent | Present |
| Total rows scanned by the direct count | 1 | 1 | 1 |
| Selecting both IDs | No rows | No rows | No rows |
| Count with both sides cast to `STRING` | 0 | 0 | 0 |

With parent key `(A,B,C)`, the parent Scan reported zero rows before `ADD` and after `DROP`. After `ADD` the operator disappeared. For the paired declaration with the matching child, the direct count stayed at 1 while total rows scanned went from 2 to 1 to 2.

In an extra managed control after each of the four successful additions, one read-only transaction read each table separately and ran all three joins at a single timestamp. Both unmatched cases returned the original rows, a count of 1, no ID pair and a cast count of 0. Both paired matches returned the ID pair `(101,100)` and two counts of 1. A single-table query can still use an index. In these transactions both parent reads with primary key `Id` used the managed parent index.

### A separate delete after validation

Using the four accepted pairs from the 24 `ADD` attempts, [a managed-only check](evidence/managed-integrity-20261222/q20-parent.json) forced `@{FORCE_INDEX=_BASE_TABLE}` on the two [single-table reads](evidence/managed-integrity-20261222/q20-base-shapes.json) and ran the three unmodified join queries at one timestamp per pair. Each single-table read scanned one base row. The same inconsistent counts and ID projections persisted on the two unmatched pairs. A follow-up `DELETE FROM P WHERE Id = 100` then failed at DML with `INTERNAL` in both invalid cases and with `FAILED_PRECONDITION` in both valid cases, and readback confirmed that parent and child rows stayed unchanged. Do not treat column reordering as a general workaround.

## Q21

The [48 managed sequences](evidence/managed-integrity-20261222/q21.json) matched [Omni](omni-plan-questions-20261222.md#q21) on update and key-move mutation counts, projected signs and reciprocals, and all three filtered ID lists across 144 snapshots. At the middle step, the covering index missed 12 IDs after a change to negative zero and returned 12 extra IDs after a change to positive zero. All paths agreed immediately after insertion and after the key move.

We used the [same DDL and SQL templates](evidence/omni-plan-questions-20261222/q21.json) for a plain and a `UNIQUE` index on `(K, J) STORING (V, W, X)`. Each sequence seeded a fresh `Id` through DML with `K = 1000 + Id`, `J = 5`, `W = X = 0`, `Payload = 'abc'` and `V` bound as positive or negative `FLOAT64` zero. One commit flipped the sign of `V`. The next changed `J` to `6`. Each cell covers DML and the Mutation API, both sign directions and two read orders.

The fractions count ID disagreements immediately after the sign change. The costs apply to that commit. In the managed run each seed cost 11 mutations and each key move cost 7.

| Update | Plain index | `UNIQUE` index |
| --- | --- | --- |
| Flip `V` only | 0/8, 4 mutations | 0/8, 4 mutations |
| Flip `V` and supply unchanged `K` | 8/8, 3 mutations | 8/8, 3 mutations |
| Flip `V`, set `W = 1` and supply unchanged `K` | 0/8, 9 mutations | 8/8, 6 mutations |
| Flip `V` and set `W = 1`, omitting `K` (managed only) | 0/8, 6 mutations | 0/8, 6 mutations |

At each stage, a single read-only transaction ran five queries. Three filtered on `Id=@id AND IEEE_DIVIDE(1.0,V)<0` through the table, covering index and back join. Two projected `V` and its reciprocal from the table and index. The second pass reversed the read order. The [six common plan shapes](evidence/managed-integrity-20261222/q21-shapes.json) matched the saved Omni nodes after removing execution statistics. Selecting `Payload` required a back join. The predicate still ran on the index side, so the back join always returned the covering query's IDs.

### Managed controls

For each of the 144 stages we opened a separate read-only transaction before the next write. An unhinted lookup by `Id` used the table. The following two queries had the same predicate and bindings. The second chose the covering index in all 144 profiles. The two queries disagreed in the same 24 cases as the original test. Each `K` identified one row in the fixture.

```sql
-- PlainT or UniqueT. Bind the current K and J as INT64.
SELECT Id FROM PlainT@{FORCE_INDEX=_BASE_TABLE}
WHERE K=@k AND J=@j AND IEEE_DIVIDE(1.0,V)<0;

SELECT Id FROM PlainT
WHERE K=@k AND J=@j AND IEEE_DIVIDE(1.0,V)<0;
```

| Row and key at the sign change | Direction | Forced table | Optimizer-chosen index |
| --- | --- | --- | --- |
| `PlainT`, `Id = 3`, `(1003, 5)` | Positive to negative zero | `3` | No rows |
| `UniqueT`, `Id = 48`, `(1048, 5)` | Negative to positive zero | No rows | `48` |

[Sixteen more sequences](evidence/managed-integrity-20261222/q21-vw.json) used fresh IDs 49 through 64 and the same five-read protocol. These updates omitted `K` while flipping `V` and setting `W = 1`. For the `UNIQUE` index, including and omitting `K` both cost six mutations. Including it produced eight discrepancies in eight cases. Omitting it produced none. Equal mutation counts alone cannot establish that the returned IDs agree.
