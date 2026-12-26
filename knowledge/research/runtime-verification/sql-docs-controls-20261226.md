---
type: Research Note
title: GoogleSQL reference examples and query limits checked against managed Spanner and Spanner Omni
description: Comparison of 1,405 documented queries, math tables, and schema and query limits against two Omni builds, plus 397 focused cases that include managed Spanner.
status: draft
tags: [managed-spanner, spanner-omni, googlesql, documentation, limits, nan, floating-point, graph, full-text-search, runtime-verification]
sources:
  - id: sql-docs-examples
    resource: evidence/sql-docs-controls-20261226/examples.py
    title: Extraction and comparison of the documented examples
  - id: sql-docs-follow-up
    resource: evidence/sql-docs-controls-20261226/follow_up.py
    title: Focused cases for managed Spanner and Omni
  - id: sql-docs-limits
    resource: evidence/sql-docs-controls-20261226/limits.py
    title: Queries and schemas at each documented limit
  - id: sql-docs-results
    resource: evidence/sql-docs-controls-20261226/results.jsonl
    title: Observations on 2026.r6.3 and managed Spanner
  - id: sql-docs-verification
    resource: evidence/sql-docs-controls-20261226/verify.py
    title: Offline checks
---

# GoogleSQL reference examples and query limits checked against managed Spanner and Spanner Omni

**Five documented behaviors differed from our results, and five limit descriptions needed clarification.** We ran the GoogleSQL reference examples and documented limits on Spanner Omni `2026.r6.3` and `2026.r5.2` (`linux/arm64`) on 2026-12-26 UTC, and ran 397 focused cases on managed Spanner on 2026-12-25 UTC. The 24 cases with different rows all involved [`BETWEEN` with a literal `NaN` upper bound](#literal-nan-bounds-on-managed-spanner). Three `TOKENIZE_NUMBER` array-range refusals also differed in error wording while returning the same `INVALID_ARGUMENT` code.

Documentation text comes from a [mirror snapshot of 2026-12-24](https://github.com/apstndb/spanner-docs-mirror/tree/2bc1094118906bf216f2833ca0dffcc040b740c4). Check the live documentation before relying on or reporting a difference. In this note, version numbers identify the optimizer version requested by the client. These `NORMAL` queries did not record the effective version.

## Behavior that differs from the reference

All five differences below were observed on managed Spanner and both Omni builds.

| Documentation | Observed |
| --- | --- |
| [`STDDEV_SAMP` and `VAR_SAMP`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/statistical_aggregate_functions#stddev_samp) return `NaN` for `[10, 14, Infinity]` | `Infinity`. Two infinite inputs, or the tested input containing `NaN`, return `NaN` |
| [`CEIL`, `FLOOR`, `ROUND` and `TRUNC`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/mathematical_functions#ceil) of `FLOAT32` return `FLOAT64` | `FLOAT32`, for a constant and a column. `SQRT` returns `FLOAT64` as documented |
| [`ELEMENT_DEFINITION_NAME`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/graph-gql-functions#element_definition_name) prints the label `Owns` in its example | The name of the element table. This agrees with the description above the example |
| [`TOKENIZE_NUMBER([1, 10], min=>1, max=>10)`](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/search_functions#debug_tokenlist) prints range tokens | `INVALID_ARGUMENT`. Arrays need `comparison_type=>'equality'` |
| `DEBUG_TOKENLIST` prints `(boundary)` on the last token | `(end_boundary)`. At v1 the function is refused with a message that asks for optimizer v6 or above, although v5 accepts it |

Clients that decode the result of `CEIL` on a `FLOAT32` column by the documented `FLOAT64` type will see a different type code. Read the type from the result metadata instead.

Two timestamp examples differed from the printed results.

- Casting `2020-06-02 17:00:53.110+00:00` is [printed](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/conversion_functions#cast_as_timestamp) as `2020-06-03T00:00:53.11Z` and returned `2020-06-02T17:00:53.11Z` on both Omni builds and on managed Spanner with the default setting, v1 and v5.
- Adding 25 hours to `2021-05-02 00:01:02.345+00` is [printed](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/operators#interval_arithmetic_operators) as `2021-05-03 08:01:02.345+00` and returned `2021-05-03T01:01:02.345Z` on Omni. Only Omni ran that May example. The follow-up used a January date (`2021-01-02 00:01:02.345+00` + `INTERVAL 25 HOUR`) on managed Spanner and Omni, returning `2021-01-03T01:01:02.345Z`.

## Limits

Five documented [query and schema limits](https://docs.cloud.google.com/spanner/quotas) require a more exact reading to match runtime enforcement. The "Managed" column marks cases that were also run on managed Spanner with the same result.

| Documentation | Observed | Managed |
| --- | --- | --- |
| Interleaving depth 7, where a parent with one child has depth 1 | Seven tables, which is depth 6 by that count. The eighth is refused with "the limit is 8 tables". The [data model page](https://docs.cloud.google.com/spanner/docs/schema-and-data-model) says seven tables | Yes |
| 200 unions | 199 `UNION` operators, so 200 branches. 200 operators are refused | `UNION ALL` |
| 1 million characters per statement | 1,048,576 UTF-8 bytes. About 349,500 three-byte characters fit | Yes |
| 1,000 function calls | `+` counts as a function call. 1,000 additions work and 1,001 are refused | Yes |
| 100 joins in a graph query | A linear path stops at 30 hops on the limit of 60 nested subselects. At 50 hops the message names 100 joins | 30 and 50 hops |

On Omni only, the remaining tested limits accepted the documented value and refused the next one. We tested 1,000 `GROUP BY` columns, 10,000 values in `IN`, 10,000 parameters, 20 joins, 75 nested function calls, 35 nested `GROUP BY` clauses, 25 nested subquery expressions, 60 nested subselects, 1,000 `STRUCT` fields, 1,024 columns per table, 16 key columns in a table or index, 10 nested views, 128 indexes per table, 10 change streams per database, three per column and names of 128 characters. The limit of 50 subquery expression children was not resolved.

### Paths deeper than 100

**Quantified path bounds above 100 are accepted syntactically, and traversals that exceeded 100 steps failed at execution time with `ABORTED`.** A quantified path such as `{1,400}` parses without error on both engines. Its outcome depended on the data. On a chain with 89 edges the query returned rows. On a chain with 200 edges or a cycle it failed with `ABORTED` and "Limit of recursion depth (100) exceeded", even with `ANY SHORTEST`.

**`ABORTED` normally tells a client to retry the transaction.** Inside a read-write transaction, this error also carried `google.rpc.retryinfo-bin` on managed Spanner and Omni, despite a reproducible depth limit. Client-library retry behavior on this error was not tested. An upper bound of 100 avoided this error on the tested graphs.

## Literal NaN bounds on managed Spanner

**For a stored `NULL` in `F`, managed Spanner returned `NULL` for `F BETWEEN 0.0 AND CAST('nan' AS FLOAT64)` at v1, v5, v8 and v9, whereas both Omni builds returned `FALSE`.** Because [`BETWEEN` is documented](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/operators#comparison_operators) as two comparisons joined by `AND`, `NULL` is the expected result.

| Expression, stored `NULL` in `F` | Managed Spanner | Omni, both builds |
| --- | --- | --- |
| `F BETWEEN 0.0 AND CAST('nan' AS FLOAT64)` | `NULL` | **`FALSE`** |
| `F >= 0.0 AND F <= CAST('nan' AS FLOAT64)` | `NULL` | `NULL` |
| `F BETWEEN 0.0 AND @n`, `@n` is `NaN` | `NULL` | `NULL` |
| `F IN (CAST('nan' AS FLOAT64))` at v1 and v5 | **`FALSE`** | **`FALSE`** |
| `F IN (CAST('nan' AS FLOAT64))` at v8 and v9 | `NULL` | `NULL` |

Both `FALSE` and `NULL` drop a row from `WHERE`, but under `NOT` a `FALSE` result keeps the row. The 24 differences span three expressions (`F`, `F + 1`, and `F` with a column as the lower bound), four requested versions and two checks per expression (the value and the rows kept by `NOT`). We did not isolate a literal `NaN` lower bound or establish an internal cause. [The Omni controls](sql-paper-controls-20261226.md#literal-nan-bounds) show further forms, including literal `NULL` and `LEFT JOIN` controls that returned the expected result.

## Results shared by managed Spanner and Omni

Managed Spanner and both Omni builds agreed on the rows or error code for the other 373 cases. That includes an outer sign filter over `EXCEPT DISTINCT` that returned `-0` although the inner query alone returned no rows at v1, v5, v8 and v9 on all three targets. The [paper controls](sql-paper-controls-20261226.md#set-operations-over-signed-zeros) list the other set operations, which also agreed.

## Reference examples

**Of 1,405 extracted GoogleSQL reference queries run on Omni, 758 matched their printed output under the comparison rules below (23 in another row order), 89 differed in output, 135 succeeded with no printed result, and 423 failed.** [`examples.py`](evidence/sql-docs-controls-20261226/examples.py) selected query-like statements from `sql` and `googlesql` code blocks, created the sample graph and tables defined by the pages, and compared the printed tables. The extractor skipped blocks it classified as DDL, DML or syntax fragments.

| Queries | Count |
| --- | --- |
| Printed result matched, 23 of them in another row order | 758 |
| Printed result differed | 89 |
| Printed result, but the query failed | 86 |
| No printed result, query succeeded | 135 |
| No printed result, query failed | 337 |

The 89 differences include formatting, random or current values, encoded element IDs and column names. The archive retains up to three rows of printed and returned values for each. Of 423 failures, text patterns classified 92 as expected errors and 202 as possible missing objects. The remaining 129 failures received only partial review. These counts alone cannot establish errors in the reference.

All 198 special values in the mathematical function tables matched as literals and as parameters. Of 148 documented return types, only the four `FLOAT32` functions above differed.

Of 982 successful examples repeated on `2026.r6.3`, seven varied. Five returned random or current values that changed even on a repeat with the same settings. Two varied only under a change of setting. At v5, `STRING_AGG(DISTINCT ...)` without `ORDER BY` returned a different order. At v1, `DEBUG_TOKENLIST` was refused. We also tested v9 and `AUTO_PARAMETER='ON'`.

## Reproduction and limits

```sh
python3 -B knowledge/research/runtime-verification/evidence/sql-docs-controls-20261226/verify.py
```

To rerun on Omni, copy the producers and [`signed.py`](evidence/managed-signed-join-20261225/signed.py) into one directory two levels below the repository root, then pass the snapshot's `docs/docs.cloud.google.com/spanner/docs` directory and the output path `fixtures.json` to [`fixtures.py`](evidence/sql-docs-controls-20261226/fixtures.py) first. Run [`examples.py`](evidence/sql-docs-controls-20261226/examples.py) and [`tables.py`](evidence/sql-docs-controls-20261226/tables.py) with the `reference/standard-sql` subdirectory. [`variants.py`](evidence/sql-docs-controls-20261226/variants.py) expects `fixtures.json` in its working directory and takes the examples output as input. [`reduce.py`](evidence/sql-docs-controls-20261226/reduce.py) regenerates the archive from the private runs. Page text quoted in the archive is from Google Cloud documentation under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

- The managed cases ran once in the temporary database of the [join and delete study](managed-signed-join-20261225.md), after its cases, and that database was dropped afterward. `follow_up.py` accepts a managed database only after checking the owner token and the expected table set. It creates objects and writes data. Run it only in an explicitly authorized disposable database.
- None of the documentation-control producers logged source digests at runtime. `capture.json` records SHA-256 hashes of the source files present at reduction time, including `follow_up.py`. Its contents match the script retained with the managed results. Attribution to that run relies on file modification time. The mirror commit is recorded in this note.
- The comparison ignores whitespace, quotes and case and allows numeric tolerance. Text patterns classify failures. Minor formatting or rounding differences can pass as matches and some failures can be misclassified, so verify any individual example directly against the raw query, returned rows and live documentation before reporting a discrepancy.
- Omni results do not establish managed Spanner behavior or limits outside the 397 shared cases.
