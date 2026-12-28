---
type: Research Note
title: NaN range bounds and stored NULLs on managed Spanner and Spanner Omni
description: A literal NaN in BETWEEN changed the IDs kept by NOT on Omni. A matched managed replay and two local GoogleSQL builds preserved the nullable result.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, floating-point, null-semantics, optimizer, auto-parameter, query-plan]
sources:
  - id: managed-run
    resource: evidence/managed-nan-bounds-20261227/run.json
    title: Managed observation window, seed, statistics package and source digests
  - id: managed-pairs
    resource: evidence/managed-nan-bounds-20261227/pairs.csv
    title: Managed projections and ordered IDs from separate negated filters
  - id: profiles
    resource: evidence/managed-nan-bounds-20261227/profiles.jsonl
    title: Managed scalar descriptions and both engines' generated parameter maps
  - id: plan-samples
    resource: evidence/managed-nan-bounds-20261227/samples.jsonl
    title: Relational operators, expressions, columns and row totals for five pairs on both engines
  - id: replay
    resource: evidence/managed-nan-bounds-20261227/verify.py
    title: Offline comparison and exact SQL input generator
  - id: omni
    resource: evidence/omni-counterprobes-20261226/nan.csv
    title: Original Spanner Omni 2026.r6.3 observations
  - id: controls
    resource: evidence/omni-counterprobes-20261226/reference.json
    title: Local GoogleSQL evaluator builds, options and printed cells
---

# NaN range bounds and stored NULLs on managed Spanner and Spanner Omni

**Managed Spanner kept only IDs 2 and 3 under `NOT` in all 144 PROFILE pairs and all 32 NORMAL pairs.** Spanner Omni `2026.r6.3` also kept ID 1, whose `F` was `NULL`, in 16 PROFILE pairs and 8 NORMAL pairs. On Omni, changing a literal NaN bound to a `FLOAT64` parameter removed that extra row.

This matched replay extends the [earlier upper-bound control](sql-docs-controls-20261226.md#literal-nan-bounds-on-managed-spanner) to both endpoints and both outputs. Each pair first projects the predicate for each stored row, then runs a separate query with the negated predicate. A plain `WHERE` would discard both `FALSE` and `NULL`. Negation makes the difference visible to clients that only read IDs.

## Minimal example

Create `A` with `CREATE TABLE A (Id INT64 NOT NULL, F FLOAT64) PRIMARY KEY (Id)`. Insert `(1,NULL)`, `(2,1.5)` and `(3,-2.5)` in one batch.

```sql
SELECT Id,(F BETWEEN 0.0 AND CAST('nan' AS FLOAT64)) AS b FROM A ORDER BY Id;
SELECT Id FROM A WHERE NOT (F BETWEEN 0.0 AND CAST('nan' AS FLOAT64)) ORDER BY Id;
```

| Target | Projected Boolean for IDs 1, 2, 3 | IDs returned by `WHERE NOT` |
| --- | --- | --- |
| Managed Spanner | `NULL, FALSE, FALSE` | `2, 3` |
| Spanner Omni `2026.r6.3` | `FALSE, FALSE, FALSE` | `1, 2, 3` |
| Both local GoogleSQL builds | `NULL, FALSE, FALSE` | `2, 3` |

Moving NaN to the lower bound produced the same difference. On both Spanner targets, writing `F >= L AND F <= H` for the **stored column** preserved `NULL` at either bound. The same held for `BETWEEN` with a typed NaN parameter or `IEEE_DIVIDE(0.0,0.0)`. These controls cover this fixture only.

## Automatic parameterization

The [managed results](evidence/managed-nan-bounds-20261227/pairs.csv) and [Omni records](evidence/omni-counterprobes-20261226/nan.csv) agree on 128 of 144 PROFILE pairs. All differences involved `BETWEEN` with a literal `CAST('nan' AS FLOAT64)`. Each of the four versions produced the same split, with one difference per bound for each of the two affected settings.

| PROFILE setting | Pairs | Both outputs match | Omni also keeps ID 1 | Statements reporting `auto_parameters` per engine |
| --- | ---: | ---: | ---: | ---: |
| Hint omitted | 48 | 40 | 8 | 0 of 96 |
| `AUTO_PARAMETER='OFF'` | 48 | 40 | 8 | 0 of 96 |
| `AUTO_PARAMETER='ON'` | 48 | 48 | 0 | 96 of 96 |

With `ON`, the generated names and values [matched across engines](evidence/managed-nan-bounds-20261227/profiles.jsonl) for each statement. For literal bounds in either order the projection displayed `BETWEEN($F, @_auto_p0_float64_, @_auto_p1_float64_)`. The parameter map distinguished `(0, nan)` from `(nan, 0)` in that expression. With explicit `@n` only the finite literal became an automatic parameter. With `IEEE_DIVIDE` the map held three zeros. Treat the generated names as observations specific to this run.

**NORMAL reproduced each engine's own PROFILE results in 32 of 32 pairs.** Across engines, 24 pairs agreed. The other eight were the two literal `BETWEEN` orientations at all four requested versions. NORMAL covered only the omitted hint with literal or bound NaN and returned no effective optimizer settings. It supplies no ON or OFF comparison.

## Why scan totals miss the difference

Both statements in every PROFILE pair scanned three rows on each target. Managed Spanner retained `$F` in all 288 scalar lists. Omni lost the reference in both statements of the 16 differing pairs and projected a constant `false`. The other 128 pairs matched on the ordered scalar descriptions of both statements.

The [operator samples](evidence/managed-nan-bounds-20261227/samples.jsonl) cover five pairs per engine. Here is the unhinted upper-bound example at v5. The trees omit two common `Distributed Union` ancestors. The counts on `Scan` show rows scanned and rows emitted.

```text
Projection
  Managed  Serialize Result  $Id, BETWEEN($F, 0, nan)
           `- Scan A         Id, F     scanned 3   emitted 3
  Omni     Serialize Result  $Id, false
           `- Scan A         Id        scanned 3   emitted 3

Negated filter
  Managed  Serialize Result  $Id
           `- Filter Scan    NOT(BETWEEN($F, 0, nan))
              `- Scan A      Id, F     scanned 3   emitted 2
  Omni     Serialize Result  $Id
           `- Scan A         Id        scanned 3   emitted 3
```

The v5 lower-bound sample showed the same column and operator difference. The two engines agreed on the retained operators, expressions, columns and row counts in the other three samples (two comparisons, explicit binding and ON). Only the scalar comparison covers all 144 pairs.

The pattern fits a simplification on Omni that loses the input's nullability. The plans do not identify a specific rewrite or establish a service rollout. The [earlier `NORMAL` control](sql-docs-controls-20261226.md#literal-nan-bounds-on-managed-spanner) already showed the same ID 1 difference for `F BETWEEN H AND CAST('nan' AS FLOAT64)` with a column as the lower bound. Both `F` and `H` were `NULL` for that row. A second literal was unnecessary. [Q22](optimizer-open-questions.md#q22) tracks the remaining `PROFILE` checks with `AUTO_PARAMETER='OFF'`, a parameter or a non-`NULL` column opposite the literal NaN, testing both orientations.

## Reproduction and scope

- On 2026-12-27 UTC, [one disposable managed GoogleSQL database](evidence/managed-nan-bounds-20261227/run.json) ran all 352 measured statements from 20:09:02 to 20:09:40 in a single multi-use read-only snapshot. We checked the seed before and after measurement. After deletion, `GetDatabase` returned `NOT_FOUND` and the database inventory matched the initial inventory. The managed build was unavailable.
- The [Omni baseline](omni-counterprobes-20261226.md#q22) came from 2026-12-26 UTC on `2026.r6.3`, `linux/amd64`. This comparison reused those observations. Both producers used `google-cloud-spanner` 3.72.3 and the same [SQL templates and seed](evidence/omni-counterprobes-20261226/fixtures.json).
- After seeding, run `ANALYZE` and identify the new `analyze_*` package in `INFORMATION_SCHEMA.SPANNER_STATISTICS`. Set `allow_gc=false` on that package. Supply the local package name as `optimizer_statistics_package` on **both** statements in both modes. Managed used `analyze_20261227_20_07_50UTC` and Omni used `analyze_20261226_19_47_59UTC`. Every PROFILE statement reported its requested version and package.
- Set `optimizer_version` to 1, 5, 8 or 9. For each version run the three hint settings, both bound positions, three NaN sources and two predicate forms. Prefix both statements with `@{AUTO_PARAMETER='ON'}` or `@{AUTO_PARAMETER='OFF'}` when selected. Omission sends no hint. Bind `@n` as `FLOAT64` NaN (wire string `"NaN"`). Run the 32 NORMAL controls last.
- On 2026-12-27 UTC we reran [GoogleSQL `execute_query`](evidence/omni-counterprobes-20261226/reference.json) 2026.12.1 and 2026.12.3 on macOS arm64. Each build used a fresh temporary table for each of 12 unhinted pairs. Both preserved `NULL` and returned only IDs 2 and 3 throughout, matching managed Spanner for every shared form. The evaluator used no Spanner optimizer version, package or hint. [Reference invocation](omni-counterprobes-20261226.md#local-reference-control).

Run the [offline verifier](evidence/managed-nan-bounds-20261227/verify.py) from the repository root. The second command prints the exact ordered inputs as JSON Lines. Neither command contacts a database.

```sh
python3 -B knowledge/research/runtime-verification/evidence/managed-nan-bounds-20261227/verify.py
python3 -B knowledge/research/runtime-verification/evidence/managed-nan-bounds-20261227/verify.py --inputs
```

Join the CSV files on `(mode, case)`. In the managed CSV, `profile` selects an entry from `profiles.jsonl`. Both `project` and `not` contain the managed scalar descriptions. Where present, `auto_parameters` comes from managed Spanner and `omni_auto_parameters` comes from the saved Omni run. The `not_` columns belong to the filter. Empty profile columns in NORMAL rows indicate unavailable statistics. The observed ID lists come from the filter results independently of the Boolean check.
