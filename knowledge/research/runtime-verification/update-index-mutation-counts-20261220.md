---
type: Research Note
title: When an UPDATE rewrites a stored index entry
description: Compare 1,024 GoogleSQL commits on managed Spanner and two Omni builds, then isolate stored-column costs, read timing and signed zero on Omni.
tags: [managed-spanner, spanner-omni, mutation-count, secondary-indexes, dml]
status: draft
sources:
  - id: paired
    resource: evidence/update-index-mutation-counts-20261220/observations.json
    title: Per-runtime CommitStats and final reads with the baseline estimator
  - id: cases
    resource: evidence/update-index-mutation-counts-20261220/cases.py
    title: Schema, DML boundaries and buffered writes for the paired comparison
  - id: intermediate
    resource: evidence/update-index-mutation-counts-20261220/reads.json
    title: Matched LTS transactions with and without intermediate reads
  - id: unique
    resource: evidence/update-index-mutation-counts-20261220/unique.json
    title: Paired unique and non-unique index observations on Omni
  - id: compact
    resource: evidence/update-index-mutation-counts-20261220/compaction.json
    title: Table and covering reads before and after a completed compaction on Omni LTS
  - id: signed
    resource: evidence/update-index-mutation-counts-20261220/reciprocals.json
    title: Paired table and covering-index reciprocals on Omni
---

# When an UPDATE rewrites a stored index entry

Managed Spanner matched both Spanner Omni builds on all 1,024 GoogleSQL update transactions. Supplying an unchanged index key changes how stored values are counted. For an index on `K` storing `V`, writing both `K` and `V` via the Mutation API cost 4 mutations when both stayed unchanged and 7 when only `V` changed. When given the old row, the baseline estimator predicted 6 in both cases.

## Compare the entry when the write names a key

Both tables have columns `P, Id, K, J, V, W, X` and `PRIMARY KEY (P, Id)`. The indexes are non-unique. The row starts with `K='a', J='d', V='x', W='w', X='o'`. Each case updates an independent fresh row through the Mutation API (no DML). Both primary key columns and every supplied value column count toward the base row.

| Case | Index | Columns written besides the primary key | Base | Index | Total |
| --- | --- | --- | ---: | ---: | ---: |
| `Single-0` | `(K) STORING(V)` | `K='a', V='y'` | 4 | 3 | 7 |
| `Single-2` | `(K) STORING(V)` | `K='a', V='x'` | 4 | 0 | 4 |
| `Double-0` | `(K,J) STORING(V,W)` | `K='a', V='y'` | 4 | 4 | 8 |
| `Double-2` | `(K,J) STORING(V,W)` | `K='a', V='x'` | 4 | 0 | 4 |

The `Single` cases use `BSingle` and the `Double` cases use `BDouble`. `CommitStats` reports only the total. The base and index columns show a proposed attribution tested against controls.

For each non-unique index in this matrix, compare entries at each DML statement boundary and once across the buffered suffix. A `NULL_FILTERED` entry is absent if any indexed key column is `NULL`. When an update supplies an index key column, compare membership, keys, and all stored values. An unchanged entry adds zero. Count 1 for a removed entry and 1 plus all stored columns for a new entry. Under this rule, an unchanged `W` still contributes in `Double-0`.

When no index key column is supplied and the entry exists, count 1 plus the number of distinct stored columns written (if any), including writes of the old value. Updating an unrelated column adds no index work. For example, `Covered-35` writes the original `V` twice in the buffer, with 6 attributed to the base rows and 2 to the index. These observations concern mutation units only. They do not identify physical storage operations, write bytes, or latency.

## Separate the DML prefix from the buffered updates

For each ordered sequence, run the first 0 to all updates as separate DML statements, then send the remaining updates as buffered `UPDATE` mutations at commit. Every update in a transaction targets the same primary key.

| Two updates that restore the old entry | Both buffered | DML then buffered | Both DML |
| --- | ---: | ---: | ---: |
| `Regular-6` through `Regular-8`, K alone, `a → b → a` | 6 | 10 | 10 |
| `Covered-41` through `Covered-43`, K and V, `(a,x) → (b,y) → (a,x)` | 8 | 14 | 14 |

The original 560 transactions used five layouts, including an unindexed table and one with overlapping indexes. The additional 464 used four layouts varying composite keys, stored columns, and `NULL` filtering. Each runtime ran 306 buffered-only, 306 DML-only, and 412 mixed transactions. Each of the 1,324 DML statements affected one row. All 18 final reads through base tables and forced indexes matched across runtimes. The five seed commits are excluded.

## What the estimator can infer

Within the 464 additional transactions, the [baseline estimator](https://github.com/apstndb/spanalyzer/blob/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a/mutationcount/mutation_count_model.go) kept all 32 single buffered updates inside its broad schema-only interval. With old-row facts, `effective` missed 10 of those 32 updates, predicting 6 every time (5 cost 4, 2 cost 7, and 3 cost 8). [All ten comparisons](evidence/update-index-mutation-counts-20261220/misses.tsv) include the cases with `NULL` keys.

Across the full 1,024-transaction matrix, the same baseline with old-row facts missed 64 buffered totals and 10 DML totals, and left the 412 mixed totals with an open upper bound. The [revised estimator](https://github.com/apstndb/spanalyzer/blob/7b658c11e3041f3dc8531e454c759689cb2ea95f/mutationcount/mutation_count_model.go) matched all 1,024 totals exactly using row facts and no `CommitStats` input. Each DML statement receives an assertion of one affected row and the old image before that statement. Each buffered update receives the post-DML image before the buffered group. This estimate is conditional on the tested single-row `UPDATE`s. It does not justify adding arbitrary related writes or treating missing old values as `NULL`.

## Reproduce the comparison

Managed Spanner used one dedicated GoogleSQL database on December 20, 2026 UTC. Omni `2026.r4-lts.3` and `2026.r6.2` used separate local databases on `linux/arm64` for the two sets on December 19 UTC. Table names are disjoint. Managed replay followed LTS order. Compare by table and row ID because `2026.r6.2` ran tables in reverse order and shuffled rows differently. Each run used a multiplexed session, requested optimizer version 9 for SQL, and enabled `CommitStats`. No statistics package was pinned. Eight of the final managed reads used PROFILE and reported version 9. The other ten used normal execution. Count each successful commit once even when the server returns a precommit token first.

[Generate the cases](evidence/update-index-mutation-counts-20261220/cases.py), [inspect the recorded measurements](evidence/update-index-mutation-counts-20261220/observations.json), or [verify the comparison offline](evidence/update-index-mutation-counts-20261220/verify.py). Run the verifier from the evidence directory with `python3 -B verify.py`. The [managed probe](evidence/update-index-mutation-counts-20261220/probe.go.txt) requires a dedicated database and a separate decision to perform writes. The offline checks never create a database.

The `raw_measurement_sha256` fields identify private measurement exports, covering JSONL output for managed Spanner, compressed event streams for the main Omni matrix, and exported JSON for the additional controls. The offline verifier checks the retained managed probe source separately, while Omni producers and raw logs stay outside the repository. Compact results support offline comparisons, and only the managed probe is included for a live rerun of this matrix.

The [offline estimator driver](evidence/update-index-mutation-counts-20261220/estimate.go.txt) reads only the schema, operations and assertions. From this evidence directory, set `program` to an absolute path to the spanalyzer checkout under test. These commands require Go and Python 3.10 or newer. They create a fresh scratch directory. They neither submit writes nor require cloud credentials.

```sh
set -eu
dir=$(mktemp -d)
python3 -B cases.py "$dir"
cp estimate.go.txt "$dir/estimate.go"
cp probe.go.txt "$dir/probe.go"
go -C "$program" build -o "$dir/estimate" "$dir/estimate.go"
go -C "$program/tools" build -o "$dir/probe" "$dir/probe.go"
(cd "$dir" && ./probe validate && ./estimate <estimates.jsonl >report.jsonl)
python3 -B verify.py --estimates "$dir/report.jsonl"
```

Use `--baseline` instead of `--estimates` for output from `f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a`. Running `verify.py` with no arguments checks the recorded observations and an independent count calculation. It cannot verify a different program build.

The live probe uses the generated `requests.jsonl` in its working directory. It expects all 18 statements in `schema.json` already applied to an empty, dedicated GoogleSQL database. It accepts a full `SPANNER_Q14_DB` resource name with a database ID starting with `mq14`. Invoking it without `validate` commits writes and creates `managed.jsonl`. Database creation and removal are separate operations. The managed run used Go 1.26.12 and the Spanner Go client v1.96.2. The fixture was removed and its absence confirmed.

## Additional controls on Omni only

These separate GoogleSQL tests ran on Linux `amd64` on December 20, 2026 UTC. The LTS image was `2026.r4-lts.3`. The 751-commit index comparison and the initial 72 signed-value writes were repeated on `2026.r6.2`. These observations are outside the 1,024 managed comparisons. The `UNIQUE` and signed zero cases still need managed verification.

- **[Read timing](evidence/update-index-mutation-counts-20261220/reads.json).** Across 112 matched triples, inserting a primary key read or a forced index read between DML and commit never changed the total compared with skipping the read. Twelve forced reads returned no row because DML had removed the entry from the filtered index. Those reads saw the DML prefix, while the buffered suffix had yet to run.
- **[Grouping](evidence/update-index-mutation-counts-20261220/multiple.json).** The same per-key calculation matched 592 commits interleaving three primary keys and three overlapping indexes. A [second test](evidence/update-index-mutation-counts-20261220/packing.json) compared 36 pairs of ordered patches. Packing several rows into one `update.values` list matched sending them as separate mutations on both final rows and counts. Six more commits mixed column lists.
- **[Unique keys](evidence/update-index-mutation-counts-20261220/unique.json).** For `(K,J) STORING (V,W,X)`, updating an existing row with the original `K` and a different `V` cost 9 mutations on a plain index and 6 on a `UNIQUE` index. When an update named at least one key column and left the key unchanged, the unique index added 1 plus the number of changed stored columns, or 0 if none changed. Both builds agreed on all 751 commits, including 368 DML and Mutation API pairs and 15 buffered sequences.
- **[Replacement](evidence/update-index-mutation-counts-20261220/replacement.json).** For `(K) STORING (V,W)` with an existing entry, resending all five original cells through a Mutation API `REPLACE` cost 9 instead of 5 for an upsert. The 96 Mutation API upserts matched the 96 DML upserts, while `REPLACE` produced a different count in 44 of 96 comparisons. The separate 96 DML `INSERT OR REPLACE` attempts returned `Unimplemented` and supply no count.
- **[Representations](evidence/update-index-mutation-counts-20261220/values.json).** Writing a scalar `NaN` over `NaN` with an unchanged key counted as a change, whereas rewriting `[NaN]` did not. The reverse held when changing `+0` to `-0`. Two `FLOAT32` inputs that round to the same value could also leave the entry unchanged. Distinct JSON spellings can normalize to the same stored value.

### When a covering read disagrees with the table

In the [paired reads](evidence/update-index-mutation-counts-20261220/reciprocals.json) on both builds, sending the original `K` with a sign change between `+0` and `-0` cost 4 mutations. At the same read timestamp, the table returned the new sign while the forced covering index returned the old sign, and the SQL reciprocal also differed. Across `FLOAT32` and `FLOAT64`, two directions, and three repetitions, this occurred in all 12 Mutation API cases on each build and all 12 DML cases on `2026.r6.2`. Omitting `K` in the 12 matched Mutation API controls on each build cost 5, and both paths agreed. A follow-up Mutation API write to `V` alone restored agreement in the one LTS case and all 24 `2026.r6.2` cases rechecked in this series. This observation does not establish the physical storage mechanism.

A `divergent_v_only` suffix marks a Mutation API write supplying `V` alone after a divergent read, while the label prefix keeps the original channel (including cases that began with `DML`).

The following is the `FLOAT64` control with a representative row ID. Seed `(1, 1, 1, +0, 'w')` and issue a Mutation API update with `P=1, Id=1, K=1` and `V=-0`. Preserve the sign bit in both writes. For the DML variant, bind negative zero as `FLOAT64`. Use a fresh row per variant. Read both paths at the same snapshot and confirm a single table or index scan in PROFILE.

```sql
CREATE TABLE T64 (
  P INT64 NOT NULL, Id INT64 NOT NULL, K INT64, V FLOAT64, W STRING(4)
) PRIMARY KEY (P, Id);
CREATE INDEX I64 ON T64(K) STORING (V, W);

-- DML alternative to the mutation, tested on Omni r6.2
UPDATE T64 SET K=1, V=@v WHERE P=1 AND Id=@id;

SELECT V, IEEE_DIVIDE(1.0, CAST(V AS FLOAT64)) AS recip, IS_NAN(CAST(V AS FLOAT64)) AS is_nan
FROM T64@{FORCE_INDEX=_BASE_TABLE} WHERE P=1 AND Id=1 AND K=1;
SELECT V, IEEE_DIVIDE(1.0, CAST(V AS FLOAT64)) AS recip, IS_NAN(CAST(V AS FLOAT64)) AS is_nan
FROM T64@{FORCE_INDEX=I64} WHERE P=1 AND Id=1 AND K=1;
```

The reciprocal was `-Inf` on the table and `+Inf` on the index for this direction. See [Q14](optimizer-open-questions.md#q14) for the managed follow-up.

## Compaction control

A separate [96-commit experiment](evidence/update-index-mutation-counts-20261220/compaction.json) on Omni LTS used `FLOAT64`, one row per update, and three layouts. Each of the 48 DML commits had the same count as its buffered counterpart. The 32 unindexed rows had only a table path. For the other 64 rows, the table and index paths disagreed on 12 signs after the write. All 12 differences remained after the operation started by `CALL compact_all()` completed without an error. No write occurred between the two rounds of reads. Each table/index comparison used a single read timestamp.

For either index, omitting `K` made both paths agree. For a sign flip with `K` explicitly unchanged, supplying only `V` alongside `K` left the old sign in the index. Also changing `W` from `'w'` to `'x'` made both paths agree on the plain index (9 mutations), while the unique index kept the old sign (7 mutations). These observations distinguish whole-entry replacement from selective maintenance as candidate explanations, but they do not identify the underlying implementation.
