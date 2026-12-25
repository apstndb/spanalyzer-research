---
type: Research Note
title: Split boundaries inside key ranges, timestamp accounting, version fallback and writes after a composite foreign key on Spanner Omni
description: Spanner Omni GoogleSQL controls on 2026-12-25 UTC that separate competing explanations for extra seeks, clipped scans, deleted-row counts, v5 requests that run as v4, and INTERNAL errors after adding a composite foreign key.
status: draft
tags: [spanner-omni, googlesql, optimizer, foreign-keys, splits, profile, runtime-verification]
sources:
  - id: boundary-controls-probe
    resource: evidence/omni-boundary-controls-20261225/probe.py
    title: Producer for the seek, clipping, timestamp and version series
  - id: boundary-controls-fk
    resource: evidence/omni-boundary-controls-20261225/fk.py
    title: Producer for the foreign key write sequence
  - id: boundary-controls-runs
    resource: evidence/omni-boundary-controls-20261225/runs.json
    title: Images, platforms and output digests of each run
  - id: boundary-controls-verification
    resource: evidence/omni-boundary-controls-20261225/verify.py
    title: Offline comparison with counts and outcomes derived from the inputs
---

# Split boundaries inside key ranges, timestamp accounting, version fallback and writes after a composite foreign key on Spanner Omni

On 2026-12-25 UTC, five questions from the [open list](optimizer-open-questions.md) ran on disposable single-server Spanner Omni with GoogleSQL. Each fixture was built so that two explanations predict different numbers.

- An added seek comes from a cut inside the range of a requested key prefix. The key need not be missing. ([Q1](#q1))
- Clipping follows the bounds written in the query, including unconstrained trailing key columns. It does not follow the stored rows. ([Q3](#q3))
- The deleted-row count with a Timestamp Condition differed when a split between or inside the updated key sets preceded seed compaction and both updates. Neither the early split beyond both sets at 3000 nor the split at 1024 added after both updates changed the count. ([Q9](#q9))
- An API request for v5 ran as v4 from five table references in eight query forms. Nesting over one table and seven `UNNEST` inputs alone did not trigger the change. ([Q8](#q8))
- After `ADD CONSTRAINT` with the original column order, child inserts and parent key writes failed with `INTERNAL`, even when they satisfied the constraint. The paired order enforced the declared pairs. The four operations tested after `DROP CONSTRAINT` succeeded. ([Q20](#q20))

The rules below fit every retained measurement. They describe counters and outcomes on these builds. They do not show how Omni implements them, and managed Spanner was not tested.

Q1, Q3, Q9 and the Q20 join profiles requested optimizer v9 through the API. The compact files for those series omit the effective version. Only Q8 compares requested and reported versions. For Q1 and Q3, the cuts below are the requested split points. Two consecutive full scans reported the expected number of Scan executions. This checks the range count but cannot establish the exact split locations.

## Q1

The table key was `(A, Pos, Marker)`. Queries asked for `A IN UNNEST(@a) AND Pos IN UNNEST(@p)` with `SEEKABLE_KEY_SIZE=2`, so each requested pair covered every `Marker`. A cut at `(2, 35, 0)` falls inside the pair `(2, 35)`. A cut at `(2, 35, INT64_MIN)` falls on its lower edge.

| Cuts | Extra seeks for a prefix query including positions 35 and 285 |
| --- | --- |
| Inside missing position 35 | 1 |
| Inside existing position 30, before or after its row | 1 |
| On the lower edge of 30 or 35 | 0 |
| Two cuts inside position 35 | 2 |
| Inside 35 and inside 285, or inside 35 under two requested prefixes | 2 |
| Inside 35 under an unrequested prefix | 0 |
| Inside 35 under the requested but empty prefix `A = 4` | 1 |

For all 132 prefix requests, `Seek Count` equaled the number of requested `A` values times the number of requested positions, plus one for each cut strictly inside a requested pair. The earlier explanation, one extra seek per missing position at a cut, fit 84 of those 132 requests.

The other 132 requests were point controls. Adding `Marker = 9` and setting `SEEKABLE_KEY_SIZE=3` fixed the entire key. No cut added a seek.

## Q3

The query read `Pos BETWEEN 100 AND 103 OR Pos BETWEEN 200 AND 203` under one prefix, with one stored row per position and `SEEKABLE_KEY_SIZE=0`. All forms returned the same eight rows.

| Cut | Trailing column free | `Marker = 0` |
| --- | --- | --- |
| None | 104 | 104 |
| In the gap, at `(2, 150, 0)` | 8 | 8 |
| `(2, 200, INT64_MIN)` | 8 | 8 |
| `(2, 200, 0)` | 104 | 8 |
| `(2, 200, 1)` | 104 | 104 |
| `(2, 103, 0)` | 104 | 104 |
| `(2, 103, 1)` | 104 | 8 |
| `(2, 104, INT64_MIN)` | 8 | 8 |

Within each split, the scan covered one contiguous span from the first to the last bound that intersected it. A cut separated the intervals only when it lay after the full end bound of the first and no later than the full start bound of the second. The cut at `(2, 103, 1)` is the discriminating case. It lies after the last matching row of the first interval, yet the free form still read 104 because its first interval extends to the largest `Marker`.

## Q9

Each table held 4,096 rows inserted in one commit. The early splits were added after seeding and before seed compaction. After that compaction, one commit changed only `P` on keys 0–63, and another changed only `Q` on keys 2048–2111. No timestamp changed. Queries used a strict lower bound equal to the commit timestamp of the seed, so they matched no rows.

With timestamp pushdown enabled, after both updates and before the final compaction, the scans reported zero scanned rows and the following deleted-row counts. The last column covers both `COUNT(*)` alone and a projection reading only the unchanged payload `R`.

| Cut | Read `P` | Read `Q` | Read both | Read neither |
| --- | ---: | ---: | ---: | ---: |
| None | 128 | 128 | 128 | 0 |
| 1024, between the two sets, before seed compaction | 64 | 64 | 128 | 0 |
| 3000, after both sets, before seed compaction | 128 | 128 | 128 | 0 |
| 2080, inside the second set, before seed compaction | 96 | 128 | 128 | 0 |
| 1024, after the writes | 128 | 128 | 128 | 0 |

The late cut raised Scan executions from one to two without changing the counts. A model that groups keys by the early ranges fits the counts. Reading a changed column counts all keys changed in its range, including keys where only the other column changed. The 96 for a cut at 2080 is the 64 keys changed through `P` plus the 32 `Q` keys on the same side.

After the last compaction, every deleted count was zero. The scan read 4,096 rows, except 3,000 with the cut at 3000, where the second range held no change. With pushdown disabled all 125 cases scanned 4,096 rows and reported zero deleted.

The early split preceded both seed compaction and the updates. The late split followed both. The experiment rules out a single table-wide count for this fixture, but cannot tell whether compaction or the updates determined the grouping.

## Q8

Every form was requested through the API at v5 with one to seven inputs, or three to seven for the mixed form, and repeated with a v5 statement hint.

| Form | API v5 reported v4 |
| --- | --- |
| Joins, `UNION ALL`, scalar subqueries over distinct tables or one repeated table, `ARRAY` subqueries, `EXISTS`, nested `IN` | From five table references |
| Two joined tables plus scalar subqueries | From five table references in total |
| Seven nested derived tables over one table | Never |
| Scalar subqueries over seven standalone `UNNEST` inputs | Never |

Of 68 API requests for v5, 24 reported v4. All 68 requests with a v5 statement hint stayed at v5. This series did not mix tables with `UNNEST`. API requests for v4, v6, v7 and v9, checked with four to six inputs, reported the requested version. The earlier CTE cases have a lower threshold and are not covered by this count. Read the effective version from the query statistics before attributing a plan to v5.

## Q20

The parent `P` held one row, `(A, B, C, D) = (1, 2, 3, 4)`. Three child layouts declared the same column pairs:

- **Original** — `PRIMARY KEY (CB, CC, CD, CA)` and `FOREIGN KEY (CA, CB, CC, CD) REFERENCES P (B, C, D, A)`.
- **Paired** — the same key, with both lists reordered as `(CD, CA, CB, CC) REFERENCES P (A, B, C, D)`.
- **ID key** — the original lists on a child with `PRIMARY KEY (Id)`.

The only matching child is `(CA, CB, CC, CD) = (2, 3, 4, 1)`. As in the [earlier validation tests](omni-first-use-integrity-20261224.md#q20), `ADD CONSTRAINT` on the original layout rejected that row and accepted the unmatched `(4, 1, 2, 3)`. The new question is what happens to writes afterward.

| Write while the constraint existed | Original | Paired and ID key |
| --- | --- | --- |
| Insert a matching child | `INTERNAL` | Succeeded |
| Insert an unmatched child | `INTERNAL` | `FAILED_PRECONDITION` |
| Replace the stored child | `INTERNAL`, even with the matching child | `FAILED_PRECONDITION` with an unmatched child |
| Insert a parent into an empty parent table | `INTERNAL` | Succeeded |
| Delete a parent without a matching child | `INTERNAL` | Succeeded |
| Delete a referenced parent | No matching child could be stored | `FAILED_PRECONDITION` |
| Update a non-key parent column | Succeeded | Succeeded |
| Delete the child with DML | Succeeded | Succeeded |

Child inserts and replacements, parent inserts and deletes, and parent updates gave the same outcome through DML and mutations. Every failed write left the base rows unchanged. While the constraint was active on the original layout, child inserts and replacements and parent inserts and deletes failed. Non-key parent updates and DML child deletes succeeded.

Deleting an absent child differed between the two routes on the original layout. For the same absent key and the same stored rows, an earlier mutation returned `INTERNAL` and a later DML `DELETE` committed without matching a row. The two ran in sequence, so this is not an isolated comparison of the APIs. While the constraint was active, deletion of a stored child by mutation was tested only on the paired and ID layouts.

Only the pilot on `2026.r6.3` `linux/arm64` tested a parent insert into an empty parent table on the original layout. The other rows come from the sequence repeated on every platform listed below.

After a successful `DROP CONSTRAINT` on the original layout, a child DML insert, a child mutation delete, a non-key parent DML update and a parent mutation delete all succeeded. The sequence did not retry every failed operation.

The join results also changed. With the unmatched child `(4, 1, 2, 3)` stored, `COUNT(*)` over the join returned 0 before `ADD` and 1 afterward, on unchanged rows. A projection of both IDs returned no rows at either point. Its plan scanned both base tables, while the count plan no longer named the parent base table. This series deleted the child before `DROP`, so its later count of 0 does not test the effect of dropping the constraint. The [managed run with fixed rows](managed-integrity-20261222.md#the-count-changed-with-the-constraint) does.

The producer recorded scans only when the target was one of the two base tables. While the constraint existed, the count plan named neither base table in the paired layout and only the child in the ID layout. These records do not show whether the plans read an index instead.

**Practical check** — In a disposable database, test both a matching and an unmatched child after adding the constraint. If the original layout returns `INTERNAL`, try the paired declaration on fresh tables. Reorder both lists together to preserve column pairs and check both outcomes again.

## Reproduction and offline verification

The runs used `2026.r6.3` and `2026.r5.2` on `linux/amd64`, and `2026.r6.3` on `linux/arm64`. Within each series, the compact results were identical after normalization. [runs.json](evidence/omni-boundary-controls-20261225/runs.json) lists the image digest, platform and producer digest of each run. Its `output_sha256` hashes the normalized compact lines, and `output` says where they came from:

- **printed** — The producer printed the normalized text directly. This covers all eight `linux/amd64` runs and the second `linux/arm64` version run.
- **regenerated** — The `linux/arm64` seek, timestamp, first version and pilot foreign key runs used earlier producers without compact output. The lines were generated offline from their saved raw records.
- **relabeled** — The `linux/arm64` foreign key sequence also printed the table pair number in each case label. `printed_sha256` keeps the digest of that original text, which the verifier reconstructs.

The first foreign key series, with 74 trials, ran once on `2026.r6.3` `linux/arm64`. It supplies the insert into an empty parent table and a child key update.

The compact files keep counters, stored rows and a short digest of each query result. They merge identical repeats in the seek and clipping series, and keep one of the two identical sets of foreign key table pairs. The normalized foreign key digest covers both sets. The `compact()` docstring in `fk.py` mentions a leading count that the script never prints. The file is kept as executed. Full PROFILE payloads were not retained, so the evidence cannot show plan details beyond the recorded base-table scans and counters. Full-scan execution counts corroborate the number of ranges only.

One early seek run failed while removing its container after collecting all results. It is excluded from the list and matched the later clean run.

Check the evidence from the repository root without a database:

```sh
python3 -B knowledge/research/runtime-verification/evidence/omni-boundary-controls-20261225/verify.py
```

The verifier checks the compact files and run digests, derives expected counts from the declared cuts and bounds, and replays foreign key writes against a small model. To rerun a series, use Docker and `google-cloud-spanner` 3.72.3. Each command starts a disposable local server. Run from the repository root and keep raw output outside the archive.

```sh
set -eu
dir=knowledge/research/runtime-verification/evidence/omni-boundary-controls-20261225
image=us-docker.pkg.dev/spanner-omni/images/spanner-omni:2026.r6.3
out=$(mktemp -d) || exit 1
python3 -B "$dir/probe.py" "$image" seek "$out/seek.json"
python3 -B "$dir/probe.py" "$image" stamp "$out/stamp.json"
python3 -B "$dir/probe.py" "$image" version "$out/version.json"
python3 -B "$dir/probe.py" "$image" fk "$out/fk-pilot.json"
python3 -B "$dir/fk.py" "$image" "$out/fk.json"
```

The `seek` series includes Q3. The `fk` mode of `probe.py` runs the pilot. Use `fk.py` for the repeated sequence. Compare the printed `COMPACT_SHA256` with `output_sha256` for the series in `runs.json`. The raw JSON includes run-specific data.

### Next tests

- Replay the write sequence for the original and paired layouts on an authorized disposable managed database.
- Compare Q1 and Q3 on managed Spanner only where split placement can be confirmed independently.
- For Q9, compact the seed, then add the split at 1024 before either update. Check whether reading `P` counts 64 or 128.
- Combine one table-reading CTE with joins and scalar subqueries to find why it lowers the v5 threshold.
