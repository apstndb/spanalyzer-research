---
type: Research Note
title: Nullable predicates and optimizer requests in GoogleSQL
description: A cross-platform comparison of NOT IN, optimizer aliases, correlated hash expressions and nullable key lookups on pinned local runtimes.
tags: [spanner-omni, emulator, googlesql, profile, optimizer, seek]
status: draft
sources:
  - id: inputs
    resource: evidence/omni-predicate-options-20261219/cases.json
    title: The 85 SQL statements, bindings and variable request options
  - id: results
    resource: evidence/omni-predicate-options-20261219/summary.tsv
    title: Results by platform, engine, case and storage scan
  - id: profiles
    resource: evidence/omni-predicate-options-20261219/captures.json.gz
    title: Plan nodes, retained counters, result rows and package checks
  - id: seed
    resource: https://github.com/apstndb/spanalyzer/blob/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a/tools/spanner-query-plan-shape/predicate_seek_controls_omni_test.go
    title: Original correlated and nullable key fixtures
---

# Nullable predicates and optimizer requests in GoogleSQL

On December 19, 2026 (UTC), we ran 85 GoogleSQL inputs on Spanner Omni `2026.r4-lts.3` and repeated the 48 membership inputs on Emulator `1.5.59`. Each platform produced 133 successful results. The independent `linux/amd64` and `linux/arm64` runs agreed on every result multiset. All 37 Omni `PROFILE` pairs also agreed on effective optimizer version, plan nodes without execution statistics and the retained scan counters. We checked each statistics package against its own request before comparing runs.

These container observations cover the [pinned images](https://github.com/apstndb/spanalyzer/blob/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a/runtime_targets.json). They establish neither managed Spanner behavior nor a performance difference.

## Membership

On both engines, `NOT IN UNNEST` returned 14 `TRUE`, 6 `FALSE` and 28 `NULL` results per platform. Every literal agreed with its explicitly typed bind. A non-null match made `NOT IN` false even when the array included `NULL`. An empty typed array gave true even for a `NULL` needle.

| Needle | `[]` | `[NULL]` | `[1]` | `[2]` | `[1,NULL]` | `[2,NULL]` | `[1,1]` | `[2,2,NULL]` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | TRUE | NULL | FALSE | TRUE | FALSE | NULL | FALSE | NULL |
| 3 | TRUE | NULL | TRUE | TRUE | NULL | NULL | TRUE | NULL |
| NULL | TRUE | NULL | NULL | NULL | NULL | NULL | NULL | NULL |

N01–N48 alternate literals and `SELECT @needle NOT IN UNNEST(@haystack) AS answer` with `INT64` and `ARRAY<INT64>` binds. Each query returned one nullable boolean. A null array was outside this test.

## Optimizer version and statistics packages

For each query, V01–V15 requested the optimizer version through the API in the order shown below. The fixture used `T(Id INT64 NOT NULL, S STRING(MAX))`, primary key `Id`, index `TByS(S)`, IDs 1 through 1,000 and values `term0001` through `term1000`.

| Query | Omitted | `default_version` | `latest_version` | `8` | `9` | Storage scan | Rows read |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| V01–V05 count where `Id >= 10` | 9 | 9 | 9 | 8 | 9 | T | 991 |
| V06–V10 lookup by `S` | 9 | 9 | 9 | 8 | 9 | TByS | 1 |
| V11–V15 self-join forcing `TByS` on the second input | 9 | 9 | 9 | 8 | 9 | TByS | 1 |

Within each row, the five plans matched after removing execution statistics. The lookup returned ID 4. The self-join returned `(4, 'term0004')` with one index scan and no join operator. The named versions resolved to 9 on this build. Record the returned version on each new run.

After loading the data, we ran `ANALYZE` and selected the fresh `analyze_*` package from `INFORMATION_SCHEMA.SPANNER_STATISTICS`. All 15 explicit requests failed with `InvalidArgument` before the package was frozen or pinned. After `ALTER STATISTICS <package> SET OPTIONS (allow_gc=false)`, all 15 succeeded. Only the successful requests count toward the 133 results per platform.

| Platform | Rejected package (V01–V15) | Successful package (V01–V15) | Retry |
| --- | --- | --- | --- |
| linux/amd64 | `analyze_20261219_09_19_54UTC` | `analyze_20261219_09_23_26UTC` | New database and package |
| linux/arm64 | `analyze_20261219_09_32_18UTC` | `analyze_20261219_09_32_18UTC` | Same database, data and package |

The compact capture stores the rejected case IDs and the successful package names. All 15 amd64 errors named the rejected package in the suggested `ALTER STATISTICS` command. The arm64 probe passed the same package name before and after freezing it. Only that run held the fixture fixed. The H and K cases shared a second fixture with its own frozen package and an explicit request for version 9.

## Correlated lookups

H01–H16 forced an Apply Join. Three of four `GuardProbes` rows passed `p.Gate`. Each matched two `HashedEntries` rows on the digest and `PartB`. With the original predicate or the added `AND @enabled` bound to true, both forms read four outer and six inner rows and returned the same six pairs.

| Inner lookup | `BATCH_MODE` | Inner Filter Scan width | Inner Scan executions | Inner Seek Count |
| --- | --- | ---: | ---: | ---: |
| `SHA256(CAST(p.PartB AS STRING))` | FALSE or TRUE | 2 | 3 | 3 |
| `p.PartDigest` | FALSE or TRUE | 0 | 3 | absent |

Here the expression tracked the width difference across both batch settings. The [earlier fixture](reverification-20261215.md) had different widths and counts. With `@enabled` false or null, the query reported zero reads and neither table Scan carried execution statistics. Within each expression and batch setting, all three bound values shared the same plan nodes.

### Two ways to carry the digest

H13 and H14 both used the stored digest and batching. Adding `AND @enabled` with a true bind changed both the path of the outer value and the reported scan method. Of the eight H cases with `BATCH_MODE=TRUE`, only H13 reported `scan_method=Batch` on its BatchScan. The other seven reported `Row`. The excerpts follow the relevant child links and omit intermediate nodes. Numbers are plan node indexes.

```text
H13  original
  4  Create Batch       v5.Batch.PartDigest <- $PartDigest
 24  BatchScan $v5      batched_PartDigest  scan_method=Batch
 23  DataBlockToRow     batched_PartDigest' <- $batched_PartDigest
 33  Scan HashedEntries seek uses $batched_PartDigest'

H14  AND @enabled, TRUE
  4  Compute Struct     v1.PartDigest <- $PartDigest
  2  Create Batch       v2.Batch <- $v1
 23  BatchScan $v2      batched_PartDigest  scan_method=Row
 29  Scan HashedEntries seek uses $batched_PartDigest
```

Both plans included `KeyRangeAccumulator`. Looking only for a `Compute Struct` would miss the first path.

## Nullable key equality

K01–K06 compared `OptionalRecordsByMetric` with a copy of all seven rows keyed by `(Metric, RecId)`. With `AUTO_PARAMETER=OFF`, literal 20 and an `INT64` bind of 20 both read one row and returned `RecId=4`. Binding null to `Metric = @metric` read the two null entries on each path and returned no rows.

```text
K03 / K06     query rows scanned = 2, returned = 0
Split Range   ($Metric = @metric)
Filter Scan   residual ($Metric = @metric)                 rows = 0
  Scan        seek IS_NOT_DISTINCT_FROM($Metric, @metric)  rows = 2
```

All six widths were zero. The literal plan omitted the residual. With a bind, ordinary equality filtered the null-safe seek candidates. Here an executed Scan omitted `Seek Count`. The disabled H lookups omitted the entire Scan statistics object.

## Evidence and replay

The [inputs](evidence/omni-predicate-options-20261219/cases.json) contain SQL and per-case options. The [summary](evidence/omni-predicate-options-20261219/summary.tsv) has one line per storage Scan for PROFILE, so the two lines for an H case repeat query totals. A dash marks inapplicable fields on membership rows, `no stats` marks a missing statistics object and `absent` marks an omitted counter. The [capture](evidence/omni-predicate-options-20261219/captures.json.gz) retains plan nodes and separate Scan and Filter Scan counters keyed by node index. Plan digests cover the ordered node array without `execution_stats`, serialized as compact JSON with sorted object keys.

Run the [offline verifier](evidence/omni-predicate-options-20261219/verify.py) from the research root with Python 3.10 or newer.

```sh
evidence="$PWD/knowledge/research/runtime-verification/evidence/omni-predicate-options-20261219"
python3 -B "$evidence/verify.py"
```

For a live local replay, use a disposable export of the pinned [program source](https://github.com/apstndb/spanalyzer/tree/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a), Go 1.26.12, jq and a local Docker socket. Set `SPANALYZER_SOURCE` to a clone containing that commit and `DOCKER_HOST` to the local Unix socket. The [probe](evidence/omni-predicate-options-20261219/probe_test.go.txt) runs four disposable containers in sequence. It follows the arm64 procedure on either platform. For V01–V15 it checks all 15 rejections, freezes the same package and retries in the same database. Keep the output directory private.

```sh
set -eu
work=$(mktemp -d)
mkdir "$work/source" "$work/out"
git -C "$SPANALYZER_SOURCE" archive f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a > "$work/source.tar"
tar -xf "$work/source.tar" -C "$work/source"
pkg="$work/source/tools/spanner-query-plan-shape"
jq -n --arg file "$pkg/recorded_options_test.go" --arg real "$evidence/probe_test.go.txt" \
  '{Replace:{($file):$real}}' > "$work/overlay.json"
unset GOWORK DOCKER_CONTEXT SPANNER_EMULATOR_HOST TESTCONTAINERS_HOST_OVERRIDE
unset SPANNER_OPTIMIZER_VERSION SPANNER_OPTIMIZER_STATISTICS_PACKAGE
unset SPANALYZER_OMNI_IMAGE SPANEMUBOOST_ENABLE_OMNI_TESTS
unset SPANEMUBOOST_OMNI_ENDPOINT_FILE SPANEMUBOOST_EMULATOR_ENDPOINT_FILE
go -C "$work/source/tools" test -c -o "$work/replay.test" -tags=integration,omni \
  -overlay="$work/overlay.json" ./spanner-query-plan-shape
(cd "$pkg" && INPUT_CASES="$evidence/cases.json" OUTPUT_DIR="$work/out" \
  "$work/replay.test" -test.run='^TestPredicateOptionsReplay$' -test.count=1 -test.timeout=15m)
python3 -B "$evidence/verify.py" --replay-dir "$work/out"
```
