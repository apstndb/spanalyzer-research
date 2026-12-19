---
type: Research Note
title: Catalog projections and zero-row queries in GoogleSQL
description: Managed Spanner and Omni comparisons of literal and bound zero, automatic parameters, effective optimizer versions and visible plan nodes, with separate Emulator coverage.
tags: [googlesql, information-schema, spanner-sys, managed-spanner, spanner-omni, emulator, optimizer]
status: draft
sources:
  - id: managed-catalog
    resource: evidence/catalog-projections-20261219/managed.jsonl.gz
    title: Managed catalog probes and optimizer requests with statistics selection unspecified
  - id: managed-cross
    resource: evidence/catalog-projections-20261219/managed-cross.jsonl.gz
    title: Managed v5 and automatic parameter controls
  - id: managed-fixed
    resource: evidence/catalog-projections-20261219/fixed-managed.jsonl.gz
    title: Repeated managed probes with the retained statistics package specified
  - id: managed-fixed-cross
    resource: evidence/catalog-projections-20261219/fixed-managed-cross.jsonl.gz
    title: Repeated managed v5 controls with the retained package specified
  - id: managed-nodes
    resource: evidence/catalog-projections-20261219/managed-omni-nodes.json.gz
    title: Plan node digests for 51 views and two controls across four runtimes
  - id: managed-links
    resource: evidence/catalog-projections-20261219/managed-txn-links.jsonl.gz
    title: Managed Array Unnest child links across seven projections
  - id: inputs
    resource: evidence/catalog-projections-20261219/columns.tsv
    title: Advertisement and single-column reads across four images
  - id: shapes
    resource: evidence/catalog-projections-20261219/catalog.json.gz
    title: Catalog inventories, queries, bindings, ordered result fields and outcomes
  - id: controls
    resource: evidence/catalog-projections-20261219/controls.json.gz
    title: Effective versions and decoded arrays
  - id: second-platform
    resource: evidence/catalog-projections-20261219/crosscheck.json.gz
    title: Independent platform checks and incomplete Emulator attempts
---

# Catalog projections and zero-row queries in GoogleSQL

To retrieve result metadata on managed Spanner or the three tested Omni builds, send the original query in `PLAN` mode. Appending `LIMIT 0` can break valid projections of `ARRAY<STRUCT<...>>`. For a zero-row execution, use `LIMIT @n` bound to `INT64` zero. The [per-view results](evidence/catalog-projections-20261219/managed-views.tsv) separate this projection issue from the 51 views that reported v4 on an API v5 request.

## Managed Spanner comparison

On December 19, 2026 UTC, running `SELECT *` without a limit in `PLAN` returned all 100 ordered catalog signatures on managed Spanner (GoogleSQL), including the 19 that failed with a literal `LIMIT 0`. Bound zero preserved those signatures. Neither probe tests how a client decodes a populated row.

| Wildcard on managed GoogleSQL | Views | `LIMIT 0` | `LIMIT @n` with zero | `WHERE FALSE` |
| --- | ---: | ---: | ---: | ---: |
| `INFORMATION_SCHEMA` | 48 | 48 | 48 | 48 |
| `SPANNER_SYS` | 52 | 33 | 52 | 48 |

Counts are successes per mode, and `NORMAL`, `PLAN`, and `PROFILE` agreed on which views succeeded. The same 19 views failed with `Unimplemented` on managed Spanner and both r6 builds (six lock, six query, and six transaction statistics views, plus `VECTOR_INDEX_METRICS_HISTORY`). LTS accepted the three `LOCK_STATS_TOTAL_*` views, which lacked the nested lock wait distribution. LTS did not list `BATCH_OPERATIONS`. Adding `LIMIT 1` to `WHERE FALSE` reproduced all 19 managed literal-zero failures. All 56 managed `SPANNER_SYS` array-of-struct fields failed when projected separately with literal zero in `NORMAL`. Projecting their lengths or dropping nested fields made all of those literal-zero queries succeed.

The [view comparison](evidence/catalog-projections-20261219/managed-views.tsv) separates acceptance, column counts, and node counts. With bound zero, 97 of 100 managed views matched r6.1 and r6.2 on ordered fields. Each managed `TXN_STATS_TOP_*` view added `LOCK_LATENCY_DISTRIBUTION` and `LOCK_LATENCY_DISTRIBUTION_JSON_STRING` at positions 28 and 29. Excluding both fields in `PROFILE` restored the r6 signature and node count (27 fields, 550 nodes), though literal zero still failed. In the unmodified bound-zero `PLAN`, node counts also differed on `BATCH_OPERATIONS` and `GRAPH_OPERATION_EXECUTION_STATUS` despite matching fields. These captures record counts and metadata and cannot establish plan identity.

### Automatic parameters on managed Spanner

`AUTO_PARAMETER='ON'` made all 100 wildcards pass with literal zero in `PROFILE`, while the default, `'OFF'`, and `'AUTO'` kept the same 19 failures. Bound zero succeeded under all four settings. The second example uses the empty table `P` defined [below](#automatic-parameters-and-typed-arrays).

```sql
@{AUTO_PARAMETER='ON'} SELECT * FROM `SPANNER_SYS`.`TXN_STATS_TOP_MINUTE` AS a LIMIT 0;
@{AUTO_PARAMETER='ON'} SELECT ARRAY<STRUCT<Id INT64>>[] AS xs FROM P AS a LIMIT 1;
```

The first query succeeded. The second failed even with `LIMIT 1`, reporting a potentially null array of structs under `'ON'`, whereas the other three settings accepted that typed literal. All 288 cases (`SAMPLE_LOCK_REQUESTS`, `OPERATIONS_BY_TABLE`, the array subquery from `P`, and the typed empty array across six endings, four settings, and three modes) matched all three Omni images on status, ordered fields, and error messages. These observations do not reveal which literal was parameterized.

### Requested and reported v5

```sql
SELECT * FROM `INFORMATION_SCHEMA`.`COLUMNS` AS a LIMIT @n;
@{OPTIMIZER_VERSION=5} SELECT * FROM `INFORMATION_SCHEMA`.`COLUMNS` AS a LIMIT @n;
```

With `INT64` zero, the first query requested v5 through the API and `PROFILE` reported v4. The second used only the statement hint and reported v5. [Q8](optimizer-open-questions.md#q8) tracks what might cause that split.

Managed Spanner and all three Omni builds reported v4 by default and on API v5 for the same 51 views (48 `INFORMATION_SCHEMA` views plus `SPANNER_SYS.ROW_DELETION_POLICIES`, `SUPPORTED_OPTIMIZER_VERSIONS`, and `TASKS`), while the v5 hint yielded v5. Every other target, including `P`, reported v9 by default and v5 with either form. The reported versions matched API v1–4 and v6–9 and all nine statement hints. We ran the full managed version grid for both bound zero and `LIMIT 1` over all 100 views and `P` (3,838 requests). Omni covered bound zero throughout and seven `LIMIT 1` controls per build. All 2,033 overlapping version requests on LTS and 2,052 on each r6 build matched managed Spanner on the reported version. On managed, 18 of the 51 views returned a row with API v5 and `LIMIT 1` in each pass, so the v4 report did not require an empty result.

On managed Spanner, we tested each v5 request path separately across four automatic parameter settings, two forms of zero and 100 views (1,600 requests). All eight combinations of setting and limit preserved the v4/v5 split on the same 51 views. None of those 51 views were among the 19 literal-zero failures. For those 19, both v5 settings retained the literal-zero failures unless automatic parameters were forced on. The bound-zero queries still succeeded.

### Statistics package control

The first pass left statistics selection unspecified to match the Omni runs. Among 6,606 successful managed `PROFILE` requests, 3,712 reported the empty string and 2,894 reported `auto_20261219_16_00_01UTC`. In [the main capture](evidence/catalog-projections-20261219/managed.jsonl.gz), the first 1,403 successful `PROFILE` records reported the empty string. Empty and named reports then interleaved. Both values also interleaved in [the cross-check](evidence/catalog-projections-20261219/managed-cross.jsonl.gz). Each file records output from four workers, so the order of requests may differ. The timestamp in the package name precedes the 16:00:04 UTC start of the main capture. It does not establish when the package became available.

In the [retention control](evidence/catalog-projections-20261219/retention.jsonl), explicitly requesting that name before freezing it returned `InvalidArgument`. After changing `ALLOW_GC` from true to false, the same request on `CHANGE_STREAMS` succeeded, reporting the requested package and effective v4. We excluded the interrupted setup attempt from the totals. No manual `ANALYZE` ran.

We repeated the same 8,926 requests with the package specified. All 6,606 successful `PROFILE` responses named it. Each pass produced 8,399 successes and 527 expected `Unimplemented` results. The status, reported metadata, node count and reported optimizer version matched by request. One hundred `LIMIT 1` requests on 11 catalog and statistics views went from zero rows to one, including two reads of `INFORMATION_SCHEMA.SPANNER_STATISTICS`. Sampling time and concurrent workload both varied between passes, so we cannot attribute the row-count changes to package selection. The node and child-link checks below are separate from these totals.

### What the visible nodes show

The [node comparison](evidence/catalog-projections-20261219/managed-omni-nodes.json.gz) ran `LIMIT @n` with zero on the 51 views, `P`, and `SPANNER_SYS.TXN_STATS_TOP_MINUTE`. Each engine collected 318 profiles, covering API v4, API v5, the v5 hint alone, both v5 settings together, API v9, and a repeat of API v5. Managed requests specified the retained statistics package, while Omni reported the empty string. For each of the 51 views, the digest of ordered `PlanNodes` after removing only `execution_stats` matched across all six requests and all four engines. Combining API v5 with the v5 hint also reported v5, so the version field separates requests that the visible nodes do not. Neither digest equality nor the reported version proves which internal rules ran.

The transaction view tested whether the comparison detects a difference. Managed v4 and v5 both returned 674 nodes, while the position variable names on two `Array Unnest` child links differed. For example, node 574 kept child 579 and changed `by_table_proto_bytes_unnest_pos` to `by_table_proto_bytes'3_unnest_pos`. All three Omni builds returned 549 nodes with matching v4 and v5 digests for this control. At v9, node counts rose to 675 on managed and 550 on Omni.

The [managed projection check](evidence/catalog-projections-20261219/managed-txn-links.jsonl.gz) alternated API v4, v5, v5, and v4 across seven projections and the three `TXN_STATS_TOP_*` windows (84 profiles). Dropping both lock latency columns kept the two variable-name differences. Selecting either added column alone showed none. Selecting only `OPERATIONS_BY_TABLE` reproduced one different position-variable name per window. Child indices stayed fixed. These variable-spelling differences do not establish an internal rule, a cost difference, or an optimizer change.

## Catalog coverage

On December 19, 2026 UTC, we enumerated both schemas through `INFORMATION_SCHEMA.TABLES` and `COLUMNS`, then ran one qualified `SELECT a.column FROM schema.view AS a LIMIT 1` in `NORMAL` mode for each field in the pinned [INFORMATION_SCHEMA](https://github.com/apstndb/spanalyzer/blob/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a/information_schema_manifest.json) and [SPANNER_SYS](https://github.com/apstndb/spanalyzer/blob/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a/spanner_sys_manifest.json) manifests, including fields omitted from default projections. A readable field returned its name and type even when no row matched. These are local GoogleSQL observations. [Earlier managed results](managed-omni-emulator-catalogs-20261125.md) carry a separate date and scope.

| Image on linux/arm64 | INFORMATION_SCHEMA views | Fields listed / readable of 319 | SPANNER_SYS views | Fields listed / readable of 638 |
| --- | ---: | ---: | ---: | ---: |
| Omni 2026.r4-lts.3 | 48 | 310 / 310 | 51 | 598 / 598 |
| Omni 2026.r6.1 | 48 | 310 / 310 | 52 | 624 / 624 |
| Omni 2026.r6.2 | 48 | 310 / 310 | 52 | 624 / 624 |
| Emulator 1.5.62 | 30 | 204 / 204 | 1 | 0 / 3 |

The [957-field comparison](evidence/catalog-projections-20261219/columns.tsv) records one shared `SPANNER_TYPE` where listed, each engine's `ORDINAL_POSITION` (a dash when unlisted), and read state (`error`, `empty`, `null`, or `row`). The `absent_both` label describes the input snapshot. Of 99 such `SPANNER_SYS` fields, 59 read successfully on LTS and 85 on each r6 build. The 26 additions are 11 fields in `BATCH_OPERATIONS`, two lock wait distribution fields across six lock views, and `LATENCY_IMPACT_CORRELATION_SCORE` across three split views.

Of the 204 common `INFORMATION_SCHEMA` fields, 13 differed in ordinal position between Emulator and LTS (11 in `COLUMNS` and two in `SCHEMATA`). The Omni builds agreed on positions for all of their shared fields. Across all listed fields, after stripping length annotations from `SPANNER_TYPE`, the only difference from the directly projected type was Emulator `SCHEMATA.PROTO_BUNDLE`, noted below.

Nine manifest `INFORMATION_SCHEMA` fields labeled `docs_only_absent` were unlisted in all four images (`GRANTOR` and `IS_GRANTABLE` in four role grant views plus `TABLE_SYNONYMS.SYNONYM_TABLE_NAME`). Their direct reads failed with `InvalidArgument` because Omni could not find the column and Emulator could not find the containing view. On Omni only, `TABLE_SYNONYMS.SYNONYM_NAME` was readable. In `SPANNER_SYS.QUERY_RECOMMENDATIONS` and `SPANNER_SYS.SCHEMA_RECOMMENDATIONS`, all three Omni builds returned `Unimplemented` with the message `"A struct value cannot be returned as a column value"` for both bare namesakes and output-only aliases. That error is consistent with an unqualified name resolving to the whole row through the range variable, though it confirms neither an internal cause nor an Omni-specific gap. Qualifying the column (`X.X`) or adding a `FROM` alias succeeded.

## Zero-row shapes

The [Omni view comparison](evidence/catalog-projections-20261219/views.tsv) counts each advertised view once per build. For all six endings below, `NORMAL`, `PLAN`, and `PROFILE` agreed on acceptance and on the ordered fields of successful projections. An unsuffixed `SELECT *` also succeeded in `PLAN` mode, and all 48 `INFORMATION_SCHEMA` views passed every check.

| Ending of `SELECT *` on a `SPANNER_SYS` view with alias `a` | LTS successes | r6.1 successes | r6.2 successes |
| --- | ---: | ---: | ---: |
| `LIMIT 1` | 51/51 | 52/52 | 52/52 |
| `LIMIT @n` with 0 | 51/51 | 52/52 | 52/52 |
| `WHERE @b` with false | 51/51 | 52/52 | 52/52 |
| `WHERE FALSE` | 47/51 | 48/52 | 48/52 |
| `LIMIT 0` | 35/51 | 33/52 | 33/52 |
| `WHERE FALSE LIMIT 1` | 35/51 | 33/52 | 33/52 |

```sql
SELECT * FROM SPANNER_SYS.TXN_STATS_TOP_MINUTE AS a LIMIT 0;
SELECT * FROM SPANNER_SYS.TXN_STATS_TOP_MINUTE AS a LIMIT @n;
SELECT a.OPERATIONS_BY_TABLE FROM SPANNER_SYS.TXN_STATS_TOP_MINUTE AS a WHERE FALSE;
SELECT ARRAY_LENGTH(a.OPERATIONS_BY_TABLE) AS n FROM SPANNER_SYS.TXN_STATS_TOP_MINUTE AS a LIMIT 0;
```

Only the first query failed with `Unimplemented`. Every rejected `LIMIT 0` wildcard contained an `ARRAY<STRUCT<...>>` field, and excluding just those fields with `* EXCEPT (...)` restored all three literal probes. When selected individually, all 47 such fields on LTS and 53 on each r6 build failed under `LIMIT 0` and `WHERE FALSE LIMIT 1`. Only five failed under `WHERE FALSE` alone, covering `SAMPLE_LOCK_REQUESTS` in three `LOCK_STATS_TOP` windows and both percentile arrays in `VECTOR_INDEX_METRICS_HISTORY`. Projecting the array length passed both `LIMIT 0` and `WHERE FALSE` for all of those fields.

## Automatic parameters and typed arrays

Across four projections tested with six endings, forcing `@{AUTO_PARAMETER='ON'}` let `SAMPLE_LOCK_REQUESTS`, `OPERATIONS_BY_TABLE`, and the array subquery below pass every ending, but caused the typed empty array to fail even with `LIMIT 1` as a potentially null array of structs. With the hint omitted, `'OFF'`, or `'AUTO'`, the typed empty array passed all six endings while `LIMIT 0` failed on the other three projections.

```sql
CREATE TABLE P (Id INT64 NOT NULL) PRIMARY KEY(Id);
SELECT ARRAY(SELECT AS STRUCT b.Id FROM P AS b) AS xs FROM P AS a LIMIT 0;
SELECT ARRAY<STRUCT<Id INT64>>[] AS xs FROM P AS a LIMIT 1;
```

A separate `PROFILE` test bound `@xs` as `ARRAY<STRUCT<Id INT64>>`. Returning `@xs` directly or wrapping it in `IFNULL` with a typed empty array or an empty subquery failed under all four settings. The [earlier aggregate control](managed-generated-reads-20261215.md) used a different expression. Rebuilding the array preserved order and duplicates for `[9, 3, 9]`. Both null and empty inputs returned `[]`, distinguished by the `was_null` flag below. The inputs contained no null struct elements.

```sql
SELECT @xs IS NULL AS was_null,
       ARRAY(SELECT AS STRUCT v.Id FROM UNNEST(@xs) AS v
             WITH OFFSET AS pos ORDER BY pos) AS xs;
```

## Effective optimizer version

We compared the default setting, API requests 1 through 9, and statement hints 1 through 9 in `PROFILE` for every advertised view and the empty table `P`, using `LIMIT @n` with zero. On each Omni build, the same 51 views reported v4 by default and on an API v5 request, and v5 with `@{OPTIMIZER_VERSION=5}`. Those 51 views are all 48 `INFORMATION_SCHEMA` views plus `SPANNER_SYS.ROW_DELETION_POLICIES`, `SUPPORTED_OPTIMIZER_VERSIONS`, and `TASKS`. Every other target reported v9 by default and v5 on either v5 request. All other explicit versions matched their requests, and seven `LIMIT 1` controls followed the same pattern. These used `P`, `COLUMNS`, `SCHEMATA`, the three `SPANNER_SYS` views listed above and `TXN_STATS_TOP_MINUTE`. The reported statistics package was an empty string. [Q8](optimizer-open-questions.md#q8) remains open because these probes do not expose internal view expansion.

## Emulator and independent checks

Emulator listed `SPANNER_SYS.SUPPORTED_OPTIMIZER_VERSIONS` in `TABLES` with no fields in `COLUMNS`, yet direct selection returned `VERSION`, `RELEASE_DATE`, and `IS_DEFAULT`. In `NORMAL` `SELECT *`, Emulator returned `IS_DEFAULT`, `RELEASE_DATE`, `VERSION`, the reverse of Omni. That reversal is separate from the 13 `INFORMATION_SCHEMA` ordinal differences. Name fields explicitly when feeding a positional decoder. Completed Emulator `PLAN` checks returned metadata with zero plan nodes, including `SELECT *` on `SUPPORTED_OPTIMIZER_VERSIONS`. For `SCHEMATA.PROTO_BUNDLE`, the catalog reported `proto2.FileDescriptorSet` on all four images, while the wire type reported `google.protobuf.FileDescriptorSet` on Emulator and `proto2.FileDescriptorSet` on Omni.

In two separate incomplete Emulator attempts on `linux/amd64` and `linux/arm64`, `SELECT * FROM INFORMATION_SCHEMA.SCHEMATA AS a LIMIT 1` succeeded in `NORMAL` with one row, then timed out in `PLAN`. A subsequent health query also timed out. The `arm64` container exited with code 255 and no reported OOM kill. Both attempts were stopped, and this sequence does not establish the cause. The completed Emulator sweep read `INFORMATION_SCHEMA.SCHEMATA` column by column.

The completed `linux/arm64` runs retained 13,343 catalog query outcomes and 6,326 separate `PROFILE` controls. Independent `linux/amd64` runs on LTS and Emulator contributed 615 comparison observations, including overlapping queries and negative controls. We matched by mode, bindings and SQL after normalizing identifier quoting and whitespace in these templates. Where more than one local query matched, we checked every match. All matched on status, reported field signatures at the common level of detail, and presence of plan nodes. The catalog subset compared top-level types, while both array suites compared nested types. Ten row counts differed, all on `QUERY_STATS_TOP_MINUTE` (four with literal `LIMIT 1` and six with `LIMIT @n` bound to 1, one row on `arm64` and none on `amd64`). Those runs sampled different live statistics, so the difference does not establish an architecture effect. The two incomplete attempts are excluded.

## Reproduction

### Reproducing the Omni and Emulator comparison

[Offline verification](evidence/catalog-projections-20261219/verify.py) reads the three compact captures and checks both TSV files. Run the command below from the repository root, adding `--write` to rebuild both tables.

```sh
python3 -B knowledge/research/runtime-verification/evidence/catalog-projections-20261219/verify.py
```

The [catalog probe](evidence/catalog-projections-20261219/probe.go.txt) and [PROFILE controls](evidence/catalog-projections-20261219/controls.go.txt) each start a fresh, digest-pinned `linux/arm64` container on a local Docker socket and create only the empty table `P`. Use a clean [source checkout](https://github.com/apstndb/spanalyzer/tree/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a) with Go 1.27.5. Set `src` to that checkout and `evidence` to the evidence directory for this note, both as absolute paths. Run in an empty directory with `DOCKER_HOST` pointing to the local Unix socket and no external endpoint overrides.

```sh
set -eu
unset SPANNER_OPTIMIZER_VERSION SPANNER_OPTIMIZER_STATISTICS_PACKAGE
cp "$src/information_schema_manifest.json" "$src/spanner_sys_manifest.json" .
for program in probe controls; do
  cp "$evidence/$program.go.txt" "$program.go"
  go -C "$src/tools" build -o "$PWD/$program" "$PWD/$program.go"
  for image in lts r61 r62; do
    "./$program" "$image" > "$program-$image.jsonl"
  done
done
./probe emu > probe-emu.jsonl
```

The instructions above cover the completed `linux/arm64` programs. The offline verifier checks the actual source digests of those two included producers against the main captures. Separately, `crosscheck.json.gz` retains normalized observations, SQL, bindings, mode, and source and receipt digests for `linux/amd64`, plus the partial `arm64` pilot's observations and source digest. Their original programs and full receipts lie outside the published bundle. The verifier compares the 615 completed observations with the main captures and checks the two incomplete attempts separately. Digests alone cannot verify original execution. The main captures retain query text, bindings, status, metadata, plan-node counts, and selected `PROFILE` fields, while the second platform records plan presence. They omit raw system row contents and per-query timings. The array test retains synthetic inputs and decoded outputs.

### Reproducing the managed comparison

The [main probe](evidence/catalog-projections-20261219/managed.go.txt) and [v5 cross-check](evidence/catalog-projections-20261219/cross.go.txt) only read the selected database. Setup used one disposable GoogleSQL database with an empty `P` as defined above. Use the same source checkout and Go toolchain as the Omni commands. Start in an empty directory with application default credentials and pass the disposable resource name privately in `SPANNER_CATALOG_DB`. Each producer reads its source file to record its digest.

```sh
set -eu
unset SPANNER_EMULATOR_HOST SPANNER_OPTIMIZER_VERSION SPANNER_OPTIMIZER_STATISTICS_PACKAGE
cp "$evidence/managed.go.txt" managed.go
cp "$evidence/cross.go.txt" cross.go
run_catalog() {
  for name in managed cross; do
    go -C "$src/tools" build -o "$PWD/$name" "$PWD/$name.go"
    "./$name" > "$name.jsonl"
  done
}
run_catalog
```

For an explicit second pass, obtain a package name from the first pass and verify it in `INFORMATION_SCHEMA.SPANNER_STATISTICS`. In the disposable fixture only, run `ALTER STATISTICS <name> SET OPTIONS (allow_gc=false)`, substituting that name, and export it as `CATALOG_STATS_PACKAGE`. [The helper](evidence/catalog-projections-20261219/with_package.py) adds an explicit optimizer statistics package to the query options in both programs and records the requested name in each header.

```sh
python3 -B "$evidence/with_package.py" fixed
(cd fixed && run_catalog)
```

For the [node comparison](evidence/catalog-projections-20261219/nodes.go.txt) and [child-link detail](evidence/catalog-projections-20261219/txn.go.txt), keep both `SPANNER_CATALOG_DB` and `CATALOG_STATS_PACKAGE` set. Use a local Docker socket for the three Omni runs. Each creates and tears down its own fixture. On Colima, we set `DOCKER_HOST` to the local Unix socket and `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock` for the helper container. The node digest uses deterministic protobuf serialization of a `QueryPlan` containing only the ordered nodes after removing `execution_stats`. The second digest keeps each node's index, kind, display name, and child links. Compare the digests with the pinned toolchain.

```sh
for name in nodes txn; do
  cp "$evidence/$name.go.txt" "$name.go"
  go -C "$src/tools" build -o "$PWD/$name" "$PWD/$name.go"
done
./nodes managed > nodes-managed.jsonl
./txn > managed-txn-links.jsonl
for image in lts r61 r62; do
  ./nodes "$image" > "nodes-$image.jsonl"
done
```

The commands above run sequentially for simplicity. In each measured pass, the cross-check ran within the main probe’s time window on the same database. The second pass also included the managed node comparison and the child-link probe within that window. Statistics views may reflect activity from the probes themselves.

Remove the disposable database after the comparison. Separately from the offline checks, we verified `NOT_FOUND` on the managed fixture and confirmed that the database list matched its initial state.

To check the saved observations without connecting to a service, run the [offline verifier](evidence/catalog-projections-20261219/verify_managed.py) from the repository root, adding `--write` to rebuild the per-view table.

```sh
python3 -B knowledge/research/runtime-verification/evidence/catalog-projections-20261219/verify_managed.py
```
