---
type: Research Note
title: Catalog projections and zero-row queries in GoogleSQL
description: Which system columns can be selected on Omni and Emulator, how zero-row probes change nested results, and when API optimizer version 5 reports version 4.
tags: [googlesql, information-schema, spanner-sys, spanner-omni, emulator, optimizer]
status: draft
sources:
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

To retrieve result metadata on the three tested Spanner Omni builds, send the original query in `PLAN` mode. Appending a literal `LIMIT 0` caused valid system queries containing `ARRAY<STRUCT<...>>` fields to fail. When a query must execute without returning rows, `LIMIT @n` bound to `INT64` zero preserved the ordered fields of every catalog wildcard tested here. Neither check decodes a nonempty application result.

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
