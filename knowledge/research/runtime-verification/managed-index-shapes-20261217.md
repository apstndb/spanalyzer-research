---
type: Research Note
title: Index keys and generated-column rewrites
description: Two SQL dialects on managed Spanner and two Omni builds agree on scans and insert mutations. A null-preserving CASE benefits from a rewrite that a plain LOWER predicate does not need.
tags: [managed-spanner, spanner-omni, googlesql, postgresql, secondary-index, generated-columns, profile, mutation-count]
status: draft
sources:
  - id: inputs
    resource: evidence/managed-index-shapes-20261217/fixture.py
    title: DDL, deterministic seed, SELECT statements and parameter types
  - id: runs
    resource: evidence/managed-index-shapes-20261217/runs.csv
    title: Runtime identities, requested and effective optimizer settings and insert counts
  - id: pairs
    resource: evidence/managed-index-shapes-20261217/measurements.csv
    title: Paired plans, ordered results and scan totals
  - id: groups
    resource: evidence/managed-index-shapes-20261217/group-plans.json
    title: Distinct Omni grouping plans with the partial count binding
  - id: key-controls
    resource: evidence/managed-index-shapes-20261217/key-runs.json
    title: Omni catalog, insert counts and positions of qualifying rows
  - id: nulls
    resource: evidence/managed-index-shapes-20261217/null-order.csv
    title: Explicit and default NULL ordering on Omni r6.1
  - id: index-keys
    resource: https://docs.cloud.google.com/spanner/docs/secondary-indexes
    title: Secondary indexes and stored columns
---

# Index keys and generated-column rewrites

On the table with an indexed generated column, replacing a null-preserving `CASE` filter with `email_lower` cut the scan from 1,000 rows to five. The simpler `LOWER(email)` filter already read five rows through that index.

## Compare equivalent queries first

On December 17, 2026 (JST), we tested GoogleSQL and PostgreSQL on managed Spanner and Spanner Omni `2026.r4-lts.3` and `2026.r6.1`. Each database had five tables with the same 1,000 rows, a primary key on `id` and at most one secondary index. The table with `email_lower` stores `LOWER(email)`. Four tenants have 250 rows each. For tenant 1, ten addresses match after lowercasing, five match the exact spelling and some addresses are NULL. Dates repeat, so `id` breaks ties.

```sql
SELECT id, created_at FROM peoplegen
WHERE tenant_id=@p1 AND LOWER(email)=@p2
ORDER BY created_at DESC, id LIMIT 5
```

Bind `p1` to 1 and `p2` to `alice@example.test` (the PostgreSQL version uses `$1` and `$2`). For the folded lookup, the IDs are 101, 301, 501, 701 and 901. For exact equality, they are 1, 201, 401, 601 and 801. These are separate workloads, so compare ordered results and column metadata within each one.

## Reads and writes with explicit order keys

In the table, exact means `email = @p2`, folded means `LOWER(email) = @p2` and the NULL test uses `LOWER(email) IS NULL`. The first four numeric columns give PROFILE `rows_scanned` without hints. All secondary indexes start with `tenant_id`. For this cross-engine comparison we kept the original DDL with both order keys explicit, `created_at DESC, id`. The last column reports the Mutation API `CommitStats.mutation_count` for one 1,000-row insert into each empty table after its DDL was applied.

| Keys after the tenant | Exact | Folded | Folded IS NULL | Group by folded value | Insert mutations |
| --- | ---: | ---: | ---: | ---: | ---: |
| No secondary index | 1,000 | 1,000 | 1,000 | 1,000 | 4,000 |
| Email, then order keys | 5 | 250 | 250 | 250 | 5,000 |
| Order keys, then email | 246 | 123 | 56 | 250 | 5,000 |
| Expression `lower(email)`, then order keys | 1,000 | 5 | 5 | 250 | 7,000 |
| Stored `email_lower`, then order keys | 1,000 | 5 | 5 | 250 | 7,000 |

The time-first index sought on the tenant, evaluated `LOWER(email)` as a residual predicate and avoided a sort for the page. The plain index scanned the tenant and used Sort Limit for that lookup. With the expression or generated key, the seek included the folded value and no page sort was present. Grouping ordered the 39 groups by descending count and then folded value, so a Sort remained.

For exact equality, the optimizer chose a table scan on both tables indexed by the folded value. Forcing their indexes read 250 index entries and 250 base rows, with no `scanned_rows` counter on the intervening BatchScan. These are read counts only. Timing, ongoing updates, storage and backfill costs were outside the test.

For the two unhinted lookups alone with these binds and a budget of one secondary index, let `p` be the fraction of folded lookups. The mean rows scanned are `5 + 245p` for the plain index, `246 - 123p` for time-first and `1000 - 995p` for the expression or generated column. As `p` rises, the smallest mean moves from plain to time-first to the two folded keys. The ties occur at `241/368` (65.49%) and `377/436` (86.47%). These thresholds depend on this data, the predicates and the five-row limit. They model only rows scanned.

## When rewriting helps

On `peoplegen`, the original `LOWER(email)` and `email_lower` both used `ixgen`, so the explicit rewrite saved no reads. The following alternative preserved NULLs and produced the same ordered output and metadata on this fixture.

```sql
CASE WHEN email IS NULL THEN NULL ELSE LOWER(email) END
```

The `CASE` form read 1,000 rows for both the equality and `IS NULL` pages. Using `email_lower` read five in each. All three expressions also agreed across the full 1,000-row projection.

The negative control `COALESCE(LOWER(email), 'alice@example.test')` turned NULL into a match. For this ordering, the equality page now contained the same IDs as the original `IS NULL` page (77, 837, 153, 913 and 229). The new `IS NULL` query returned zero rows and the projection changed. Reject this rewrite before comparing its cost. Matching a finite fixture alone cannot establish general SQL equivalence.

## What matched in the plans

Each of the six runs included 44 main cases and 12 expression controls. The four main queries ran unhinted on five layouts plus the direct rewrite. For each indexed variant we also forced its index. Each control tested one of four expressions in equality, `IS NULL` and full projection queries. Across all 336 pairs, each PROFILE returned version 9 and its requested statistics package. After removing only `executionStats`, the decoded `planNodes` arrays matched within every PLAN and PROFILE pair. Corresponding runs agreed on scan targets, rows scanned per scan and per query, ordered rows, column metadata and all five insert counts.

Compared with either Omni build, all 56 managed GoogleSQL plans and 45 of 56 managed PostgreSQL plans matched node for node. In the remaining 11 PostgreSQL grouping plans, the only differences were a local `COUNT()` output name and its two references. Omni used `v3`, `COUNT_FINAL($v3)` and `$v3`, while managed PostgreSQL used `v1`, `COUNT_FINAL($v1)` and `$v1`. A second managed pass in fresh multiplexed sessions ran the 11 grouping cases per dialect in reverse order, and all 22 extra pairs reproduced their original plans and reads. Compare the definition and uses together. This is a control for [variable resolution](optimizer-open-questions.md#q11). Each plan contains its own definition, so the change in spelling leaves the question of missing definitions open.

## Reproduce the comparison

For the original cross-engine test, run the [fixture generator](evidence/managed-index-shapes-20261217/fixture.py) with `gsql`, `pg` or `seed` to print inputs offline. The original probes used the Python Spanner 3.72.3 protobufs over gRPC with multiplexed sessions. In a disposable database, apply each table's DDL and insert the four supplied columns in one commit per table with `return_commit_stats=true`. After all five commits, run `ANALYZE` and find the new `analyze_*` entry in `information_schema.spanner_statistics`. Run `ALTER STATISTICS <package> SET OPTIONS (allow_gc=false)` in GoogleSQL and `ALTER STATISTICS spanner."<package>" SET OPTIONS (allow_gc=false)` in PostgreSQL. The managed catalog returned Boolean false and the string `NO`, respectively.

Run each SELECT in PLAN then PROFILE mode with strong single-use reads, setting `optimizer_version` to `9` and `optimizer_statistics_package` to the database's own package on both requests, and check the returned values in PROFILE. After cleanup, `GetDatabase` returned `NOT_FOUND` for both managed databases.

The [runs](evidence/managed-index-shapes-20261217/runs.csv) identify the packages and commits. Join the [measurements](evidence/managed-index-shapes-20261217/measurements.csv) to the [plan summaries](evidence/managed-index-shapes-20261217/plans.csv) and [ordered results](evidence/managed-index-shapes-20261217/results.csv). The [offline verifier](evidence/managed-index-shapes-20261217/verify.py) checks the expected rows, counts and plan comparisons, reconstructing the three linked changes from the [six distinct Omni baseline grouping plans](evidence/managed-index-shapes-20261217/group-plans.json) to check the managed PostgreSQL digests.

The `plan` and `profile` IDs are the first 12 hex digits of the SHA-256 digest of the corresponding node list without execution statistics. The result ID uses the ordered rows. The CSV files retain full digests. Hash input is compact UTF-8 JSON with sorted object keys and preserved array order. In `scan_totals`, values follow the order of the targets in the plan summary. A dash denotes an absent counter.

We checked the effective optimizer settings on every `PROFILE`, while `runs.csv` and `key-runs.json` retain one settings record per run. Each `profiles_sha256` hashes the case labels and raw `PROFILE` measurements in execution order. The input is a compact UTF-8 JSON array. Each inner array contains, in order, the dialect-prefixed case name, effective version and statistics package as strings, plan-node digest without `executionStats`, pipe-joined ordered targets and scan totals as strings, rows scanned and returned as integers, ordered-result digest and row-type digest.

The offline checks expand the consolidated per-kind results and shared Omni cases to verify each run separately without contacting a database. Managed session, catalog and cleanup fields are capture-time observations.

## Omni follow-up on implicit primary keys

Keep `id` in `ORDER BY`. With `PRIMARY KEY (id)`, the following index supplied `created_at DESC, id` without declaring `id` again in these Omni-only controls.

```sql
CREATE INDEX ixexpr ON peopleexpr (tenant_id, (lower(email)), created_at DESC)
```

The [secondary-index guide](https://docs.cloud.google.com/spanner/docs/secondary-indexes) includes missing base primary-key columns in the index key. On both Omni builds and both dialects, removing trailing `id` from the plain, expression and generated indexes left the original queries' plan nodes, reads and insert counts unchanged. The implicit suffix did not appear in the secondary index's `INFORMATION_SCHEMA.INDEX_COLUMNS` rows, so inspect the table's primary key as well.

Two controls show why column membership alone does not settle order. With `PRIMARY KEY (bucket, id)`, the folded page read six rows with Minor Sort Limit, while declaring `id` immediately after `created_at DESC` reduced reads to five with no sort. The seed has distinct IDs, yet that composite primary key alone does not guarantee globally unique IDs. With `PRIMARY KEY (id)`, putting `id DESC` in the index gave the five-row path to the descending query and left the ascending query at six. Preserve the logical tie-breaker. Compare the full order, including directions and remaining primary-key columns, before shortening a proposed index. This check applies to the ordinary non-unique indexes tested here.

### Key column or stored value?

For `LOWER(email) = @p2 ORDER BY created_at DESC, id`, the time-first index originally placed `id` **before** `email`. Dropping that interior key put `email` between `created_at DESC` and the inferred `id` suffix. For the folded page, Minor Sort Limit appeared. For exact equality, the optimizer could seek on `email`. Moving `email` to `STORING` in GoogleSQL or `INCLUDE` in PostgreSQL restored the original `created_at DESC, id` page order.

| Keys after tenant, with implicit ID unless shown | Exact | Folded | Insert mutations per 1,000 |
| --- | ---: | ---: | ---: |
| `created_at DESC, id, email` (original) | 246 | 123 | 5,000 |
| `created_at DESC, email` | 5 | 227 GoogleSQL, 226 PostgreSQL | 5,000 |
| `created_at DESC` with stored email | 246 | 123 | 6,000 |
| `(lower(email)), created_at DESC` with stored email | 250 | 5 | 8,000 |

Adding these layouts changes the two-query scanned-row model above. On `PRIMARY KEY (id)`, the lowest mean moves from the date-then-email key to the expression key with stored email at `245/467` (52.46%) for GoogleSQL and `245/466` (52.58%) for PostgreSQL. The extra 3,000 insert mutations stay outside that read calculation.

The detail query projects the original `email` and adds `created_at >= @p3` (January 2, 2025 UTC). Here `tenant_id` and `LOWER(email)` supply equality keys, `created_at` acts as both a range and an order key, and raw `email` is a separate projection. With only the expression index, the unhinted query scanned 1,000 table rows. Forcing the index read five entries and fetched five table rows. Storing `email` in the index gave a five-row index scan without a hint and cost 1,000 extra mutations for the 1,000 inserts. A column used inside an expression need not be stored when the expression alone answers the query.

### Why 227 versus 226?

On r6.1, a separate ordered query read all 250 tenant rows through the date-then-email index with no sort. With the GoogleSQL default, folded matches five and six occupied positions 106 and 227. With the PostgreSQL default, they occupied 105 and 226. In each case, the sixth match fell in the next matching date group and its position coincided with the page's scanned-row count.

The unhinted `time.auto.lookup` and `time.auto.null` plans had identical node arrays across dialects despite the different read counts. Varying [PostgreSQL index NULL ordering](https://docs.cloud.google.com/spanner/docs/reference/postgresql/data-definition-language) matched that split. With `email ASC NULLS FIRST`, the folded page and `IS NULL` page read 227 and 76 rows, matching GoogleSQL. With `email ASC NULLS LAST`, they read 226 and 100, matching PostgreSQL's default. For `IS NULL`, the fifth and sixth matches shared a date. The **seventh** was the first match on a different date, at position 76 or 100. Both tests fit a read into the next qualifying date group on this input. A fixed one-row lookahead would not explain both observations.

### Reproduce the additional controls

For these extra Omni tests, use the [key fixtures](evidence/managed-index-shapes-20261217/key_controls.py) with `gsql` or `pg` and `keys` or `nulls`, calling `inserts(variant)` for the seed columns and values. For `pair` and `first`, add `bucket = (id // 4) % 7` using integer division. The remaining inputs reuse the original seed. Both tests use fresh databases and the same per-database statistics procedure. The [key comparisons](evidence/managed-index-shapes-20261217/key-cases.csv) collapse identical observations on both builds per dialect (134 pairs each, 536 overall), and the [NULL-order test](evidence/managed-index-shapes-20261217/null-order.csv) adds 28 pairs on r6.1. The [receipts](evidence/managed-index-shapes-20261217/key-runs.json) retain package names, index columns, per-layout insert counts and match positions for the [offline checks](evidence/managed-index-shapes-20261217/verify_keys.py). None of these additional cases ran on managed Spanner.
