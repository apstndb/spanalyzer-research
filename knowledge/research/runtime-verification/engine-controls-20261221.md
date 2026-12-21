---
type: Research Note
title: STRING_AGG ordering and Emulator foreign keys
description: Cross two nonempty delimiters with constant sort keys in six local runtimes and check an archived Emulator 1.5.62 foreign key replay.
tags: [googlesql, aggregate, spanner-omni, emulator, foreign-key]
status: draft
sources:
  - id: reads
    resource: evidence/engine-controls-20261221/reads.jsonl
    title: Results and inspected images for the six local targets
  - id: emulator
    resource: evidence/engine-controls-20261221/emulator.json
    title: Preserved Emulator results for the December 17 replay
  - id: queries
    resource: evidence/reverification-20261215/focus/queries.json
    title: Original aggregate and system catalog controls
  - id: steps
    resource: evidence/emulator-1.5.60-20261208/upstream-issue-observations.json
    title: Foreign key fixtures and earlier observations
---

# STRING_AGG ordering and Emulator foreign keys

In six local GoogleSQL configurations, unhinted `STRING_AGG` returned `Internal` when the explicit delimiter matched a constant sort key. A colon in both positions or a vertical bar in both positions reproduced the original empty-string failure. The [earlier managed query](reverification-20261215.md) returned `a` for the empty-string case. We did not run the new two-row cases on managed Spanner.

## Crossing delimiters and sort keys

```sql
SELECT STRING_AGG(CAST(x AS STRING), ':' ORDER BY CAST(':' AS STRING), x) AS v
FROM UNNEST([2,1]) AS x
```

The input puts `2` before `1`, making the sort order and delimiter visible on success. Varying only the two string literals produced these results without a hint.

| Delimiter | Constant sort key | Result |
| --- | --- | --- |
| colon | colon | `Internal` |
| colon | vertical bar | `1:2` |
| vertical bar | colon | `1\|2` |
| vertical bar | vertical bar | `Internal` |

Omni 2026.r4-lts.3, r6.1, and r6.2 on linux/arm64 returned these results with `AUTO_PARAMETER` omitted or set to `OFF`, `ON`, or `AUTO`. Emulator 1.5.61 on linux/amd64 and 1.5.62 on linux/amd64 and linux/arm64 returned `InvalidArgument` on every explicitly hinted variant. The cross-engine comparison therefore uses only unhinted rows. These cases show a dependency on matching values in this query shape. The error code cannot locate an internal rewrite.

On December 21, 2026 UTC, each target ran 45 ordinary reads, extending the [29 earlier queries](evidence/reverification-20261215/focus/queries.json) with 16 new combinations. For the two repeated Omni targets and Emulator 1.5.61, all 16 original aggregate and 13 zero-row catalog checks matched the December 15 [prior statuses and row counts](evidence/reverification-20261215/focus/cases.tsv). Omni r6.2 matched r6.1, and both Emulator 1.5.62 targets matched 1.5.61. The schema checks use `WHERE FALSE LIMIT 0` and establish no behavior for nonempty results.

## Rechecking the saved Emulator results

All four original December 17, 2026 UTC issue streams were recovered (`1.5.60` and `1.5.61` on linux/amd64, plus `1.5.62` on linux/amd64 and linux/arm64), including their container inspection timestamps, exact runner, and full steps input. Each timestamp marks the inspection of one container. The 46 subsequent JSON lines were byte-identical across `1.5.61` and both `1.5.62` builds, so the [December 17 capture](evidence/engine-controls-20261221/emulator.json) stores the common results once alongside the original headers and per-stream hashes. Only the `score-catalog` and `export` steps for [#424](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/issues/424) differed on `1.5.60`. Both the `1.5.62` catalog and exported DDL showed `1` for `score_version`.

On December 21, the offline verifier reconstructed all four complete JSONL streams in memory, checked them against each original SHA-256 hash, checked the runner and input hashes, and independently compared both older baseline columns in [comparison.tsv](evidence/reverification-20261215/emulator/comparison.tsv) for call labels, statuses, affected row counts, returned rows, and exported DDL. No new writes ran.

- In [#426](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/issues/426), parent `(1,2,3)` requires child `(2,3,1)` for the reference to `(B,C,A)`. `CycleInverse` rejected that child and accepted `(3,1,2)`, which the anti-join found. `CycleCovered` accepted the valid child and rejected the invalid one.
- In [#427](https://github.com/GoogleCloudPlatform/cloud-spanner-emulator/issues/427), `sales_order` accepted order `100` referencing missing address `999`, and the anti-join returned that row. The first table and a table with a noncolliding name rejected the invalid reference.

## Replay

[The recorded reads](evidence/engine-controls-20261221/reads.jsonl) include each observed image, platform, and result. `ImageID` is the value recorded by container inspection for that image reference. On Omni r6.2, the requested digest matched `ImageID` and differed from `ManifestDigest`.

[The probe](evidence/engine-controls-20261221/reads.go.txt) uses Go 1.26.12, spanemuboost v0.5.1, and the Spanner Go client v1.96.2. It accepts only the pinned query file and a local Docker socket. Run one target at a time. The [offline check](evidence/engine-controls-20261221/verify.py) compares both evidence sets without opening a database.

From the research checkout, set `SPANALYZER` to a
[matching spanalyzer checkout](https://github.com/apstndb/spanalyzer/tree/f16b00d5a6c239eb851ec587080d3b4c30aa93cc).
Use a local Docker socket with no attached endpoint. The Emulator amd64
runs require native amd64 or emulation. The probe closes its disposable
container between targets.

```sh
set -eu
base="$PWD/knowledge/research/runtime-verification/evidence"
run="$base/engine-controls-20261221"
python3 -B "$run/verify.py"
scratch=$(mktemp -d)
cp "$run/reads.go.txt" "$scratch/reads.go"
(
  cd "$SPANALYZER/cmd"
  export GOTOOLCHAIN=go1.26.12
  go version
  go build -o "$scratch/reads" "$scratch/reads.go"
)
DOCKER_HOST=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
export DOCKER_HOST
for target in lts r61 r62 e61amd e62amd e62arm
do
  "$scratch/reads" "$target" "$base/reverification-20261215/focus/queries.json" > "$scratch/$target.json"
done
```

For the December 17 capture, the preserved [Emulator runner](evidence/engine-controls-20261221/runner.go.txt) took the full [original fixture](evidence/emulator-1.5.60-20261208/upstream-issue-observations.json) and read steps in issue order for 419 through 428. The runner is archival and performs writes. The offline check never executes it.
