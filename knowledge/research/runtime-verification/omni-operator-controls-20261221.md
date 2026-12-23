---
type: Research Note
title: Projection width, package use, optimizer v5 and signed zero on Omni
description: Four controls vary the returned payload, the first filter on a statistics package, the number of query references and the columns supplied to an update.
tags: [spanner-omni, googlesql, query-plan, profile, optimizer, mutation-count]
status: draft
sources:
  - id: inputs
    resource: evidence/omni-operator-controls-20261221/inputs.json
    title: Schemas, seeds, query variants and parameters
  - id: sort
    resource: evidence/omni-operator-controls-20261221/q6.csv
    title: Local sort output and client frames
  - id: batch
    resource: evidence/omni-operator-controls-20261221/q7.csv
    title: Package use, target column and read counts
  - id: version
    resource: evidence/omni-operator-controls-20261221/q8.csv
    title: Effective versions and scan targets
  - id: sign
    resource: evidence/omni-operator-controls-20261221/q14.csv
    title: Mutation counts and paired reads
  - id: checks
    resource: evidence/omni-operator-controls-20261221/verify.py
    title: Offline checks of the four controls
---

# Projection width, package use, optimizer v5 and signed zero on Omni

On 2026-12-21 we tested four [open questions](optimizer-open-questions.md) on GoogleSQL in Spanner Omni `2026.r4-lts.3` (`linux/amd64`, `sha256:d067a88c1ffa8dc5271d02fcf8e2ef7e2508804f32be6c0db8c0027d3401beab`). These 172 profiles and 48 write sequences used fresh local fixtures. The results below describe this build and do not establish managed Spanner behavior.

The [inputs](evidence/omni-operator-controls-20261221/inputs.json) retain the schemas, seed recipes, SQL and bindings. Run `python3 -B verify.py` with Python 3.10 or later from the [evidence directory](evidence/omni-operator-controls-20261221/verify.py) to check the case matrices and retained observations without starting a database.

## Q6

The 36 `PROFILE` runs at `v9` with an explicit `ANALYZE` package and `9` observed scan executions queried `10,000` rows with `LIMIT 1 OFFSET 68` ordered by `V,Id`. Local `Sort Limit` returned `145` candidates at width `1`. With a `32,768`-character payload, it returned `98–103` candidates inline and `96–104` in an outer projection. Discarding the payload before output or disabling distributed merge returned `145`. Every test returned `Id` `5724` in one client frame after scanning all `10,000` rows. Frame count and final rows do not explain the differing local row totals, and these observations do not place a physical merge.

Apply the eight `split_cuts` on `(K,Id)` and require two consecutive `COUNT(*)` profiles with nine scan executions. Use the same pinned package for all three passes, reversing the order for pass two. `more` requests additional parallelism. `offMore` also disables distributed merge. Bind `size` to the payload width. In the [sort profiles](evidence/omni-operator-controls-20261221/q6.csv), an empty `global_rows` means the plan contained no global `Sort Limit`. A global `Limit` can still appear. An empty `length` means the query returned only `Id`.

## Q7

Across `40` `PROFILE` runs under `v9`, two separate five-package runs each left one `ANALYZE` package idle and ran a single early filtered count on `G` across the others, with identical values in `G` and `H`. At least `125` seconds after the final `ANALYZE`, two passes in reverse orders joined on each package with a filter on `G` or `H`. Direct `G` comparisons (equality on either side, `BETWEEN`, selective and broad less-than) preceded `13,600` child reads for `G`, whereas no early query or `MOD(G,99)=0` preceded `726`. `H` always gave `726`. Selective counts matched `32` of `800` parents and the broad predicate matched all `800`. All runs read `17` parent rows, reported `1` batch, and returned the same `16` rows. Public nodes without execution statistics matched within each target column. Match count and column access alone do not explain the gap. The underlying mechanism remains unknown.

Use the same seed in two fresh databases. In each, follow `package_order` and disable garbage collection for each package. Apart from `idle`, run the corresponding `early` statement once with that package before generating the next. Run `pass1` and then its reverse after the wait. [Join profiles](evidence/omni-operator-controls-20261221/q7.csv) record `seconds` from package generation to early use, leaving that field and `prime_rows` empty for `idle`. The `shape` column holds the first 16 hex digits of SHA-256 over compact, key-sorted JSON of retained plan nodes with execution statistics removed. This compares visible fields only.

| Early count on G | Later G join reads | Later H join reads |
| --- | ---: | ---: |
| None, or `MOD(G,99) = 0` | 726 | 726 |
| `G = 0`, `0 = G`, `G BETWEEN 0 AND 0`, `G < 1` or `G < 25` | 13,600 | 726 |

## Q8

Across `96` profiles spanning `8` families and `1` to `6` `UNION ALL` arms requesting optimizer `v5` through the API, a statement `v5` hint kept all `48` hinted cases at `v5`. Without that hint, the first `v4` result appeared at arm `5` for a table, single-table or two-table view, constant unused CTE, and literal scalar subquery. Adding an extra reference to a table or two-table view in an unused CTE, or a scalar subquery reading a table, shifted the switch to arm `4`. At `4` arms, the two-table view scanned `40` rows under `v5`, while the unused CTE on a table scanned `20` rows under `v4` (matching the base query at `v5`). Counting query references before view expansion remains a tentative hypothesis because the service did not expose its rule. The one-table view used `SELECT P1.K FROM P1` after an attempt with unqualified `K` was rejected before the `96` profiles.

In each `one_arm` query repeat only the inner `SELECT MIN(K) AS v FROM …` separated by `UNION ALL`. Request API v5 throughout, adding `@{OPTIMIZER_VERSION=5}` only for `hint5`. No manual `ANALYZE` ran. In the [profiles](evidence/omni-operator-controls-20261221/q8.csv), `p1`, `p2` and `variable` count scan nodes targeting the two tables and `$vN` variables. The scalar subquery reading `P2` adds five rows scanned. The unused CTE reading `P2` adds none.

## Q14

Across `48` independent row sequences using Mutation API updates on `(K,J) STORING (V,W,X)` (plain versus `UNIQUE`, both signed-zero directions, `2` repeats), each snapshot pair read the same row through the base table and a covering index in one read-only transaction. The first update included unchanged `K`, reversed the sign of `V`, and set `W=1`. The table and covering index returned opposite signs in `24/24` `UNIQUE` cases and `0/24` plain cases, and the first update counted `6` mutations on `UNIQUE` versus `9` on plain. Writing `V` alone with its new sign or moving `J` from `5` to `6` restored agreement in all `8` `UNIQUE` cases for those actions. Reassigning unchanged `K` or `J` with the new `V`, touching unchanged `J` alone, or changing `W` alone left `16` differences. A final `K` move with `V` present restored agreement throughout. The gap was observable through `IEEE_DIVIDE(1.0,V)`. The [managed Q21 study](managed-integrity-20261222.md#q21) later tested the first update and the `J` move. The other second updates remain Omni-only.

For each [write sequence](evidence/omni-operator-controls-20261221/q14.csv), insert the listed `Id` with `K=Id+1000`, `J=5`, `W=X=0` and `V` equal to positive zero for `p2n` or negative zero for `n2p`. Preserve the sign when binding the floating-point value. Each update includes `Id` and runs in a separate commit. Use the first update above, then one row of the table below, then set `K=Id+100000` and supply the new `V` again.

| Second update | Supplied columns besides Id | Mutations | UNIQUE pairs still different |
| --- | --- | ---: | ---: |
| `vk` | Unchanged K and new V | 3 | 4/4 |
| `vj` | Unchanged J and new V | 3 | 4/4 |
| `j` | Unchanged J | 2 | 4/4 |
| `move` | J set to 6 | 7 | 0/4 |
| `v` | New V | 4 | 0/4 |
| `w` | W set to 2 | 4 | 4/4 |

The third update cost eight mutations in all cases. The `counts` column excludes the initial insert. The sign pairs give the table sign first and the covering index sign second, at the corresponding read timestamp. The two reads use the same read-only transaction at each step. [Q21](optimizer-open-questions.md#q21) asks whether the difference changes result membership.
