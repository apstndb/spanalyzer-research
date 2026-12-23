---
type: Research Note
title: How composite foreign key order affects child indexes and writes
description: Managed Spanner and Omni agree on 216 four-column layouts. Separate Omni trials vary the write path, primary key prefix and declaration order.
tags: [managed-spanner, spanner-omni, googlesql, foreign-keys, indexes, mutation-count]
status: draft
sources:
  - id: matrix
    resource: evidence/fk-key-permutations-20261221/cases.py
    title: Four-column schemas, seeds and DML
  - id: managed
    resource: evidence/fk-key-permutations-20261221/managed.csv
    title: Managed catalog, transaction outcomes and readback
  - id: omni
    resource: evidence/fk-key-permutations-20261221/omni.csv
    title: Omni catalog and write outcomes
  - id: controls
    resource: evidence/fk-key-permutations-20261221/controls.csv
    title: Additional three-column Omni inserts
  - id: probe
    resource: evidence/fk-key-permutations-20261221/probe.go.txt
    title: Managed probe with an offline input check
  - id: checks
    resource: evidence/fk-key-permutations-20261221/verify.py
    title: Offline checks of the two matrices
---

# How composite foreign key order affects child indexes and writes

On 2026-12-21, managed Spanner and Spanner Omni agreed on all 216 GoogleSQL cases, including 42 failed writes. Each case used the same schema, seed row and independent DML `INSERT` on both engines. Omni ran `2026.r4-lts.3` (`linux/amd64`). Catalogs matched across both engines on parent keys, foreign-key ordinals, child index keys, and observed generated names. Matching names in freshly created schemas do not show whether those names survive a restore.

## Four-column comparison

Three parent primary keys were tested as `(A,B,C)`, `(A,B,C,D)`, and `(D,A,B,C)`. For `(A,B,C)`, Spanner added a managed unique key on `(A,B,C,D)`, while the other two parents used their own primary keys. Each schema included all 24 permutations of the four parent columns in `REFERENCES` and three child primary keys per permutation (72 children per parent). Every key column was ascending `NOT NULL INT64`. Each child defined `(CA,CB,CC,CD,Id)`, referenced `P` with its first four columns, and received matching values for parent row `(1,2,3,4)` with `Id=100`. We used one dedicated managed database, dropped all test tables between layouts and checked that the schema was empty before each group. After the last group we deleted the database and confirmed that it was absent. Omni used three fresh databases. Each insert ran in its own transaction followed by a child read.

## How to read the permutation

Number the columns in `REFERENCES` from `1` using the parent physical key order, keeping FK declaration order. The forward order takes the child FK columns at those positions. The inverse order walks each physical parent key column and selects its paired child column. A self-inverse swap makes both orders identical. For `REFERENCES (B,C,A,D)` against `(A,B,C,D)`, the positions are `2,3,1,4`, so forward order is `CB,CC,CA,CD` and inverse order is `CC,CA,CB,CD`. Under the forward primary key, no child secondary index existed and the matching DML `INSERT` failed with `INTERNAL`. Under the inverse primary key, Spanner created a child secondary index in inverse order and counted `6` mutations.

| Child layout | Per parent | Total | Child secondary index | Outcome and mutation count |
| --- | ---: | ---: | --- | --- |
| 10 self-inverse permutations (forward and inverse PK tables) | 20 | 60 | None | Succeeded (1 row, 5 mutations) |
| 14 non-self-inverse permutations (forward PK) | 14 | 42 | None | Failed with `INTERNAL` (0 rows, no commit stats) |
| 14 non-self-inverse permutations (inverse PK) and 24 `Id`-only PKs | 38 | 114 | Inverse order | Succeeded (1 row, 6 mutations) |

The [earlier three-column study](fk-backing-index-predictability-20261112.md#write-controls-and-unexpected-failures) used the word `canonical` for the child index order and `inverse` for the order that omitted it. Here forward and inverse refer to the permutation of positions in `REFERENCES`. Compare the actual column tuples across the two studies.

The two child tables for each self-inverse permutation are distinct but share the same primary-key order. The 174 successful transactions returned `CommitStats.mutation_count`. All 42 managed failures occurred during DML execution and reported `Internal error encountered`. A separate strong read found the child table empty in each of those cases. No commit occurred, so a blank count has no numeric value.

The order test predicts whether a child index appears in these catalogs. It does not explain the cause of the errors or establish a general service guarantee. The prediction applies to the tested ascending, non-nullable keys with enforced constraints. It cannot supply a portable index name. See [Q15](optimizer-open-questions.md#q15) for the restore question.

## Three-column controls

Five additional GoogleSQL studies ran only on Spanner Omni `2026.r4-lts.3` (`linux/amd64`), attempting one independent insert with commit statistics per transaction. Of those attempts, 164 committed, 44 returned `INTERNAL` and 32 returned `FAILED_PRECONDITION`. Only successful writes have a mutation count. These `240` trials are separate from the `216` four-column pairs.

Here `ABC` abbreviates `(A,B,C)` on the parent and `(CA,CB,CC)` on the child. `F` and `I` denote the forward and inverse layouts above. A forward-only cycle is a forward prefix that differs from the inverse order.

In `seq` (`72`), parent key `ABC` or `CAB` crossed all `6` `REFERENCES` permutations with all `6` orders of a three-column child primary key per parent. Every combination outside the forward order created the inverse-order child index (`60` inserts at `4` mutations each). The `12` forward orders omitted the index (`8` succeeded at `3` mutations, `4` failed with `INTERNAL`).

In `suffix` (`24`), parent `ABC` showed that a trailing `Id` after the three-column child key preserves that rule. Placing `Id` before the inverse key or between the first and second forward columns produces an index. Only `2` attempts failed, both with trailing `Id` on the forward-only cycle.

In `slot` (`72`), `REFERENCES` `ABC`, `BCA`, and `CAB` crossed child FK lists `ABC`, `CAB`, and `BAC` across forward and inverse primary keys, testing distinct `(1,2,3)`, equal `(4,4,4)`, partial `(5,5,6)`, and absent `(7,8,9)` rows in corresponding FK order. All `6` forward-only cycles returned `INTERNAL` even for equal or missing parent values, while other missing parents returned `FAILED_PRECONDITION`. That rules out a simple mismatch that disappears when values are equal.

In `key` (`48`), `ABC`, `ACB`, `BCA`, and `CAB` crossed forward, inverse, and `Id`-only child primary keys (with `Id` on every table), comparing DML and Mutation API inserts on independent tables for present `(1,2,3)` and missing `(7,8,9)` parents. On both forward-only cycles, both paths returned `INTERNAL` for both parent states, with DML failing during execution and the Mutation API failing at commit. Other missing-parent attempts returned `FAILED_PRECONDITION`.

### Reordering column pairs

In `edge` (`24`), fixed child primary keys and values with `ALTER TABLE ADD CONSTRAINT` compared four alternatives crossing `REFERENCES` `BCA`, `CAB`, and `ABC` with forward and inverse primary keys. On each forward-only cycle, adding an ordinary inverse-order user index before or after the constraint still produced `INTERNAL`. Reordering both FK lists together into parent physical key order preserves every column pair, as the example below illustrates. Both failing cases then succeeded with a managed child index at `5` mutations, and on the inverse primary key the same reordering removed the managed index and reduced `5` mutations to `4`. A [later managed Spanner check](managed-integrity-20261222.md#q20) confirmed the matching insert after `ADD` on an empty child for `BCA`. The original order returned `INTERNAL` and the paired reorder committed with five mutations. The other cycle and explicit-index variants remain Omni-only. Neither study tested live migration or restore.

Use a fresh child for each variant, with parent `P(A,B,C)` containing `(1,2,3)`. The two alternatives pair `CA` with `B`, `CB` with `C` and `CC` with `A`.

```sql
CREATE TABLE P (A INT64 NOT NULL, B INT64 NOT NULL, C INT64 NOT NULL)
PRIMARY KEY (A, B, C);
INSERT INTO P (A, B, C) VALUES (1, 2, 3);

CREATE TABLE T (CA INT64 NOT NULL, CB INT64 NOT NULL, CC INT64 NOT NULL,
                Id INT64 NOT NULL) PRIMARY KEY (CB, CC, CA);

-- Pick one constraint per fresh fixture.
-- Original order. The matching INSERT returned INTERNAL.
ALTER TABLE T ADD CONSTRAINT F FOREIGN KEY (CA, CB, CC) REFERENCES P (B, C, A);
-- Paired reorder. Uncomment this instead of the statement above for the second run.
-- ALTER TABLE T ADD CONSTRAINT F FOREIGN KEY (CC, CA, CB) REFERENCES P (A, B, C);

INSERT INTO T (CA, CB, CC, Id) VALUES (2, 3, 1, 100);
```

Apply DDL separately from DML. For the two explicit-index controls, add `CREATE INDEX IX ON T(CC, CA, CB)` before or after the original `ALTER TABLE`. The [three-column rows](evidence/fk-key-permutations-20261221/controls.csv) record the child FK values in FK declaration order. `managed` lists service-created child index keys and `declared` lists user index keys. A fourth column `Id`, where present, has value `100`. All trials used DML except the `api` cases in `key`. [Q20](optimizer-open-questions.md#q20) covers enforcement after the paired reorder.

## Reproduction and evidence

Omni used the image digest `sha256:d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab`. Compare the [managed rows](evidence/fk-key-permutations-20261221/managed.csv) and [Omni rows](evidence/fk-key-permutations-20261221/omni.csv) by `parent` and `case`. `positions` records the one-based `POSITION_IN_UNIQUE_CONSTRAINT` values from `KEY_COLUMN_USAGE`. `parent_keys` is the referenced unique key and `keys` lists the child's explicit index keys in `INDEX_COLUMNS` ordinal order. The CSVs retain observed names as diagnostics. The `count` stage on Omni means a read after commit. Only the managed CSV retains the full readback.

Run [verify.py](evidence/fk-key-permutations-20261221/verify.py) with Python 3.10 or later in its evidence directory. This checks the two catalog projections, status, row counts, available mutation counts and all three-column controls without making a service call.

```sh
python3 -B verify.py
```

For the managed probe, copy [cases.py](evidence/fk-key-permutations-20261221/cases.py) and [probe.go.txt](evidence/fk-key-permutations-20261221/probe.go.txt) into an empty private directory. The original run used Go 1.26.12 and `cloud.google.com/go/spanner` v1.96.2. The following commands generate and validate the 216 inputs without opening a database.

```sh
python3 -B cases.py > cases.json
cp probe.go.txt main.go
go mod init example.com/fk-probe
go get cloud.google.com/go/spanner@v1.96.2
go mod tidy
go build -o probe .
./probe validate
```

A live run requires separate authorization for a disposable, empty GoogleSQL database. Its ID must be `mq15` followed by 16 lowercase hexadecimal characters. Set `SPANNER_Q15_DB` to its full resource name, leave `SPANNER_EMULATOR_HOST` unset and run `./probe` once. The probe writes `managed.jsonl`, drops the first two sets of tables and leaves the last set in place. The caller owns database creation, deletion and verification of deletion, including after errors. The probe never runs as part of the offline checks.
