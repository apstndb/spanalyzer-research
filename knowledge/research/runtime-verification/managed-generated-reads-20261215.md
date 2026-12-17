---
type: Research Note
title: Five generated Go readers on physical GoogleSQL schemas
description: Compare PLAN, result metadata and generated reads on empty and seeded tables in managed Spanner and four Omni images.
tags: [runtime-verification, google-sql, spanner, omni, code-generation, result-metadata]
status: draft
sources:
  - id: results
    resource: evidence/managed-generated-reads-20261215/observations.json
    title: Observed statuses, field types, PLAN summaries and decoded controls
  - id: queries
    resource: evidence/reverification-20261215/readers/config.yaml
    title: Original reader configuration and SQL
  - id: probe
    resource: evidence/managed-generated-reads-20261215/measure.go.txt
    title: Physical DDL, seed and measurement procedure
  - id: program
    resource: https://github.com/apstndb/spanalyzer/tree/846e64e02691318d258ebcedc9bed820be58e478
    title: Analyzer and generator revision
---

# Five generated Go readers on physical GoogleSQL schemas

All five [queries that passed generation but failed Omni PLAN](reverification-20261215.md#what-the-generated-readers-did) also failed on managed Spanner. Every query failed both before and after seeding. For each query, managed Spanner and four pinned Omni images returned the same status and whitespace-normalized diagnostic through PLAN, an independent ordinary query and the generated Go `*All` call.[^results]

The failures occurred **before Go row decoding**. PLAN returned no node list. The Spanner Go iterators exposed no result row type on any of the three paths. The field types below come from local inference.[^queries]

| Generated function | Inferred fields | Status in both phases | What the service rejected |
| --- | --- | --- | --- |
| `WindowExprAll` | `Id INT64, rn INT64, tot FLOAT64` | `Unimplemented` | Multiple analytic functions in one scan. Separate tests of `ROW_NUMBER() OVER (ORDER BY Id)` and `SUM(F64) OVER ()` also failed. |
| `DirectAggAll` | `a ARRAY<STRUCT<Id INT64, S STRING>>` | `Unimplemented` | The aggregate could return a NULL array of structs. The same diagnostic appeared with two rows present. |
| `SearchScoreAll` | `hit BOOL, sc FLOAT64` | `InvalidArgument` | `SEARCH` in the projection. The diagnostic requires `SEARCH` in `WHERE`. |
| `PendingTsAll` | `p TIMESTAMP` | `InvalidArgument` | `PENDING_COMMIT_TIMESTAMP()` in a `SELECT`. This query reads no table and ran in both phases. |
| `ApproxVecAll` | `a FLOAT64` | `InvalidArgument` | Approximate distance without the required `ORDER BY` and `LIMIT`. |

## What the controls returned

The six generated controls succeeded on both inputs on every target. In all 12 successful calls per target, local field names and types matched PLAN, ordinary query and generated-call metadata. The decoded values agreed with the ordinary query results.

| Reader | Empty input | Seeded input |
| --- | --- | --- |
| `BaselineAll` | Zero rows | Two rows, `(1, alpha)` and `(2, beta)` |
| `GuardAggAll`, `GuardUnnamedAll`, `ArraySubAll` | One row containing a non-NULL empty array | One row containing both elements |
| `SearchWhereAll` | Zero rows | ID 1 |
| `VectorOrderAll` | Zero rows | ID 1 at distance 0 |

For the direct aggregate, the smallest tested change was a typed fallback on the same table. It preserved the inferred field type and made the empty result an array the reader could decode. Only `GuardAggAll` and `ArraySubAll` specified element order among the three array controls.

```sql
SELECT ARRAY_AGG(STRUCT(Id, S)) AS a FROM T;
SELECT COALESCE(ARRAY_AGG(STRUCT(Id, S)), ARRAY<STRUCT<Id INT64, S STRING>>[]) AS a FROM T;
```

The search and vector controls changed more than one factor. They demonstrate working contexts without isolating a single cause.

- `SearchWhereAll` filtered indexed table `D`. A separate SQL-only query with `SCORE` in the projection and `SEARCH` in `WHERE` also succeeded on `D`. The failed projection used `T`, which has no search index.
- `VectorOrderAll` used a separate indexed three-dimensional `FLOAT32` fixture with ordering and a limit. The original used `D.Vec`, an `ARRAY<FLOAT64>` without a vector index. Its one seeded value had two elements. Exact `COSINE_DISTANCE` on `D` succeeded.
- The vector control was the only case where the captured PLAN node counts or relational operator names differed. In both phases managed Spanner, 2026.r4-lts.3 and 2026.r5.2 returned 80 nodes, including two `DataBlockToRow` operators. Versions 2026.r6 and 2026.r6.1 returned 87 nodes with no `DataBlockToRow`. The seeded Omni counts and values matched the [earlier vector control](evidence/reverification-20261215/differential/findings.tsv) (`contexts`, `populated`, `order`). This run also checked the empty-table plans. We did not compare latency or every PLAN field.

After the reads of `T`, a separate `UPDATE` set `T.Ts` to `PENDING_COMMIT_TIMESTAMP()` for ID 1. The stored value matched the commit timestamp on all five targets.

## Scope and replay

On December 15, 2026 JST, the [probe](evidence/managed-generated-reads-20261215/measure.go.txt) used one disposable managed GoogleSQL database and one local database per [linux/arm64 Omni image](evidence/reverification-20261215/differential/runtimes.json). Managed measurements ran from 03:29:44 to 03:32:29 UTC. After deletion, `GetDatabase` returned `NotFound`. The managed build was unavailable. No optimizer version or statistics package was requested. Effective settings were not collected.

Each database hosted three fixtures in sequence, starting each with an empty schema. `GetDatabaseDdl` returned identical statements on all targets for each fixture, unchanged through seeding.

| DDL | Seed |
| --- | --- |
| [Row types](evidence/reverification-20261215/differential/rowtype.sql) | `T(Id, S, F64)` received `(1, 'alpha', 1.0)` and `(2, 'beta', 2.0)`. |
| [Functions](evidence/reverification-20261215/differential/funcs.sql) | `D(Id, S, Vec)` received `(1, 'alpha beta', [1, 2])`. |
| [Vector control](evidence/reverification-20261215/readers/fixture.py) | `Vectors(Id, Vec)` received `(1, [1, 0, 0])`. |

Each phase used separate strong reads of unchanged data without binds. Per target, 11 generated queries and four SQL-only controls in two phases gave 30 PLAN requests, 30 ordinary queries and 22 generated calls. The probe checked the SQL submitted by each generated reader and inspected its iterator after the call. The [earlier 21 calls per target](evidence/reverification-20261215/readers/calls.tsv) ran the table-free `PendingTsAll` once. Repeating it in each phase accounts for the 22nd call here. The four SQL-only controls tested the individual windows, search scoring and exact distance.

[Verify the saved sample](evidence/managed-generated-reads-20261215/verify.py) offline from the research repository root. The verifier expands the shared fields for both phases and all recorded stages, then checks each target's digest of the 30 query observations, three schema exports and one timestamp update. The digest excludes run times and image identity. The verifier checks the Omni image pins separately. A separate `inferred_sha256` covers the 11 local row types, keyed by reader name and serialized as compact JSON with sorted keys and protobuf JSON field names. For the six successful readers the archive stores the matching type only once. A missing type or node list is recorded as `null`. A successful zero-row Go call has `rows: 0`, even if its outer slice is nil.

```sh
case_dir="$PWD/knowledge/research/runtime-verification/evidence/managed-generated-reads-20261215"
python3 -B "$case_dir/verify.py"
```

To [rebuild](evidence/managed-generated-reads-20261215/prepare.py), set `SPANALYZER_SOURCE` to a clean [spanalyzer checkout at 846e64e](https://github.com/apstndb/spanalyzer/tree/846e64e02691318d258ebcedc9bed820be58e478) and `SCRATCH` to a new absolute directory outside that checkout. The run used Go 1.26.12, Spanner Go v1.96.2 and spanemuboost v0.4.12. The build ran `vet`, `generate` and `check`. The generated source matched the [previous SHA-256](evidence/reverification-20261215/readers/summary.json).

```sh
python3 -B "$case_dir/prepare.py" "$SPANALYZER_SOURCE" "$SCRATCH"
```

With local Docker, run an individual image from the scratch directory. The image selectors are `lts`, `r52`, `r6` and `r61`.

```sh
(cd "$SCRATCH" && ./measure lts > lts.jsonl)
python3 -B "$case_dir/verify.py" --capture "$SCRATCH/lts.jsonl"
```

A managed replay requires separate authorization to create, seed and delete one dedicated GoogleSQL database. Supply a fresh, empty database whose ID matches `readercheck-[0-9a-f]{12}` through the process-only full resource name `GENERATED_READS_EMPTY_DATABASE`. Run `./measure managed` from scratch with ADC and no emulator endpoint. The probe writes data and drops fixture objects between groups. The caller owns database creation, deletion and the final absence check. Keep raw output private.

Recheck when the engine, reader generator or result mapping changes. A digest mismatch calls for inspecting individual results, including unordered array order and floating-point values, before attributing a change to the engine.

[^results]: [Measured statuses, diagnostics, result types, decoded values and PLAN summaries](evidence/managed-generated-reads-20261215/observations.json).
[^queries]: [Original reader configuration and SQL](evidence/reverification-20261215/readers/config.yaml).
