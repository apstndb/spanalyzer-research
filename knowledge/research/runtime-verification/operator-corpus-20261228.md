---
type: Research Note
title: Offline operator fixtures for Spanner PLAN and PROFILE
description: Offline replay of six managed PLANs and four Omni PROFILEs with a bounded graph traversal and an arithmetic CTE control.
status: draft
tags: [spanner, googlesql, plan, profile, operators, graph, fixtures]
sources:
  - id: operator-corpus-manifest
    resource: evidence/operator-corpus-20261228/manifest.json
    title: SQL, evidence locations, runtime identities, expected operators and direct controls
  - id: operator-corpus-verify
    resource: evidence/operator-corpus-20261228/verify.py
    title: Offline reconstruction and consistency checks
  - id: operator-corpus-merge
    resource: evidence/operator-corpus-20261228/merge.json
    title: PLAN fixture for merge
  - id: operator-corpus-push-broadcast
    resource: evidence/operator-corpus-20261228/push-broadcast.json
    title: PLAN fixture for push broadcast
  - id: operator-corpus-distributed-semi
    resource: evidence/operator-corpus-20261228/distributed-semi.json
    title: PLAN fixture for distributed semi
  - id: operator-corpus-distributed-anti-semi
    resource: evidence/operator-corpus-20261228/distributed-anti-semi.json
    title: PLAN fixture for distributed anti semi
  - id: operator-corpus-remote-tvf
    resource: evidence/operator-corpus-20261228/remote-tvf.json
    title: PLAN fixture for remote tvf
  - id: operator-corpus-full-text
    resource: evidence/operator-corpus-20261228/full-text.json
    title: PLAN fixture for full text
  - id: operator-corpus-update
    resource: evidence/operator-corpus-20261228/update.json
    title: PROFILE fixture for update
  - id: operator-corpus-vector
    resource: evidence/operator-corpus-20261228/vector.json
    title: PROFILE fixture for vector
  - id: operator-corpus-minor-sort
    resource: evidence/operator-corpus-20261228/minor-sort.json
    title: PROFILE fixture for minor sort
  - id: operator-corpus-recursive
    resource: evidence/operator-corpus-20261228/recursive.json
    title: PROFILE fixture for recursive
---

# Offline operator fixtures for Spanner PLAN and PROFILE

`evidence/operator-corpus-20261228/` ([`manifest.json`](evidence/operator-corpus-20261228/manifest.json) and [`verify.py`](evidence/operator-corpus-20261228/verify.py)) packages 10 GoogleSQL `PLAN` and `PROFILE` fixtures (397 nodes, including scalars) without new managed Spanner calls. The first seven files store `QueryPlan` payloads (including the restored DML `PROFILE` with per-node counters and no `queryStats`), and the last three store captured `ResultSetStats`.

| Group | Files (nodes) | Named nodes and counters |
| --- | --- | --- |
| Managed `PLAN`, 2026-09-15, requested `v9` | [`merge.json`](evidence/operator-corpus-20261228/merge.json) (21), [`push-broadcast.json`](evidence/operator-corpus-20261228/push-broadcast.json) (38), [`distributed-semi.json`](evidence/operator-corpus-20261228/distributed-semi.json) (39), [`distributed-anti-semi.json`](evidence/operator-corpus-20261228/distributed-anti-semi.json) (39) | `Merge Join`, `Push Broadcast Hash Join` with an inner `Hash Join`, and `Semi Apply` plus `BatchScan` under both distributed apply variants |
| Managed `PLAN`, 2026-12-10, default | [`remote-tvf.json`](evidence/operator-corpus-20261228/remote-tvf.json) (11), [`full-text.json`](evidence/operator-corpus-20261228/full-text.json) (20) | `TVF`, `TVF` named `Search Query Conversion`, `Distributed Union` (`preserve_subquery_order=true`), `Search Predicate` |
| Omni `2026.r6.1` `PROFILE`, 2026-12-13, `v6` | [`update.json`](evidence/operator-corpus-20261228/update.json) (42) | `Apply Mutations`, `Distributed Cross Apply`, 24 scanned |
| Omni `2026.r6.3` `linux/arm64` `PROFILE`, 2026-12-28, explicit `v9` | [`vector.json`](evidence/operator-corpus-20261228/vector.json) (95), [`minor-sort.json`](evidence/operator-corpus-20261228/minor-sort.json) (20), [`recursive.json`](evidence/operator-corpus-20261228/recursive.json) (72) | Vector root and leaf plus `BatchScan` (12,288 seeds, 12,321 scanned, 20 returned), `Minor Sort Limit` with `Global` and `Local` call types (21 scanned, 10 returned, `OFFSET 5`), `Recursive Union` (node 4) and `Recursive Spool Scan` (node 21), 7 scanned, IDs `1,2,3` |

`update.json`, `vector.json` and `minor-sort.json` use explicit statistics packages after `ANALYZE`. In the same test setup on `2026.r4-lts.5` and `2026.r6.3` `linux/arm64`, the bounded path in graph `Roads` (17 people, 16 arcs) emits `Recursive Union` and `Recursive Spool Scan` in both `PLAN` and `PROFILE`, while the `WITH RECURSIVE` arithmetic probe fails with `INVALID_ARGUMENT` in both modes. Only the `2026.r6.3` graph `PROFILE` is retained in full, and `manifest.json` includes both controls.

## Verification and inspection

Run from the repository root to verify source hashes and reconstruct the seven archived files offline into a new directory.

```sh
python3 -IB knowledge/research/runtime-verification/evidence/operator-corpus-20261228/verify.py
python3 -IB knowledge/research/runtime-verification/evidence/operator-corpus-20261228/verify.py --extract NEW_DIR
```

For each case, pass its file as `--input` to `spanalyzer plan inspect` or `spanalyzer profile inspect` with `--output markdown`. Use JSON to inspect counts beyond the excerpt. The manifest uses zero-based node IDs and one-based source locations.

```sh
samples=knowledge/research/runtime-verification/evidence/operator-corpus-20261228
spanalyzer plan inspect --input "$samples/merge.json" --output markdown
spanalyzer profile inspect --input "$samples/recursive.json" --output markdown
```

## Scope and limits

- For the seven archived files the verifier reopens the pinned sources, rebuilds each plan and compares the bytes. For direct captures it checks retained bytes and metadata. The `recursion_controls` section in the manifest summarizes the paired graph and arithmetic probes. For observations without a retained plan the verifier checks internal consistency only.
- Coverage is limited to the named operator nodes, with no performance ranking, stable-shape claim, inferred feature support, or evidence that ordinary recursive SQL CTEs are supported.
- A physical `RELATIONAL` node can execute many times. Read separate server counters for executions and rows scanned.
