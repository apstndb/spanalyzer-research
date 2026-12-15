---
type: Reference
title: Repository Asset Inventory
description: Inputs used to verify archive contents and provenance.
tags: [spanner, provenance, fixtures]
status: draft
asset_families:
  - id: import
    paths:
      - provenance/*.tsv
  - id: validation
    paths:
      - tools/okf-check/*.json
      - tools/okf-check/legacy-research-*.txt
  - id: historical-sql
    paths:
      - research/spanner-query-plan-shape/optimizer-version-rendered-examples.sql
---

# Repository Asset Inventory

- The [retained-file hashes](../research/runtime-verification/evidence/artifact-sha256.json) describe the current evidence bytes. Producer receipts may hash the inputs before publication. A checksum confirms file identity only.
- The [source inventory](../../provenance/import.tsv) identifies every path at the split. The [program link inventory](../../provenance/program-links.tsv) pins external inputs to the [program snapshot](https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2). See [recovery](../../DESIGN.md).
- [Validation policy](../../tools/okf-check/) includes the publication inventory and the [legacy evidence mapping](../../tools/okf-check/planvocab-evidence.json).
- The [rendering examples](../../research/spanner-query-plan-shape/optimizer-version-rendered-examples.sql) accompany the historical optimizer observations.
