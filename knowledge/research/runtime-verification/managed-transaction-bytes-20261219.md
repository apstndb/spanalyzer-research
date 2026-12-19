---
type: Research Note
title: What Spanner counts for a write
description: Transaction bytes and index work for repeated writes, a foreign key, arrays, packed protocol buffers and keys near the 8 KiB limit, with matched read statistics.
tags: [spanner, spanner-omni, googlesql, mutations, indexes, arrays, statistics]
status: draft
sources:
  - id: measurements
    resource: evidence/managed-transaction-bytes-20261219/observations.json.gz
    title: Projected minute statistics, commit counts, read checks and index outcomes
  - id: comparison
    resource: evidence/managed-transaction-bytes-20261219/comparisons.tsv
    title: Results by operation and runtime
  - id: probe
    resource: evidence/managed-transaction-bytes-20261219/probe.go.txt
    title: GoogleSQL schema, typed mutations, read requests and collection queries
  - id: history
    resource: evidence/query-advice-20261214/index-replacement.json
    title: Earlier companion tables and index replacement measurements
  - id: transactions
    resource: https://docs.cloud.google.com/spanner/docs/introspection/transaction-statistics
    title: Transaction statistics
  - id: limits
    resource: https://docs.cloud.google.com/spanner/docs/secondary-indexes#index-key-size-limits
    title: Logical secondary index key sizes and enforcement
  - id: types
    resource: https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types#storage_size_for_data_types
    title: Storage size for data types
  - id: reads
    resource: https://docs.cloud.google.com/spanner/docs/introspection/read-statistics
    title: Read statistics and the scope of AVG_BYTES
  - id: encoding
    resource: https://protobuf.dev/programming-guides/encoding/
    title: Signed integers and packed repeated fields
---

# What Spanner counts for a write

On December 19, 2026 (UTC), managed Spanner and Spanner Omni `2026.r6.1` reported identical transaction `AVG_BYTES`, per-table insert and update totals, and mutation counts across 146 GoogleSQL tags. All 155 read tags returned identical values in matching projections, yet each reported different read `AVG_BYTES` across the two engines. Estimate writes from the operation sequence, old values and index definitions. Use read statistics to check projections and access paths.

The [comparison table](evidence/managed-transaction-bytes-20261219/comparisons.tsv) uses logical case IDs. The [captures](evidence/managed-transaction-bytes-20261219/observations.json.gz) retain the actual tags and intervals. A dash marks a missing or inapplicable value. The last column keeps the earlier r6.1 index measurements separate. Counts below refer to cases unless a row or transaction count is given.

| Family | Managed GoogleSQL | Omni `2026.r6.1` | Omni `2026.r4-lts.3` |
| --- | ---: | ---: | ---: |
| Original writes / reads | 146 / 155 | 146 / 155 | 90 / 77 |
| Array and scalar controls | 395 | 395 | 395 |
| Packed fields, stored arrays and mixed elements | 118 | 118 | 118 |
| Index key checks / tagged inserts | 30 / 12 | 30 / 12 | 30 / 12 |
| Index replacement, tags with bytes | 180 / 180 | 159 / 180 | — |
| Additional read boundaries | — | 96 | 96 |

All 525 additional tagged writes agreed across the three environments on mutation counts, transaction bytes and per-table totals. The 30 key checks also agreed. Two independent `linux/amd64` LTS instances repeated 48 integer-array cases and 52 string- or byte-array cases. All 100 matched the `linux/arm64` and managed runs on readback values, mutation counts and write bytes.

## How to count a transaction

Use a distinct transaction tag per operation and a request tag per read. `TXN_STATS_TOP_MINUTE.AVG_BYTES` is an average. `OPERATIONS_BY_TABLE` and its JSON projection sum inserts and updates, including index entries. Divide those totals by commit attempts only in the clean intervals here, and weight interval averages by those counts. Any gap to `AVG_BYTES` is an arithmetic remainder. Deletes and moves left gaps, though the API does not label those bytes as deletes. `CommitStats.mutation_count` is a separate measurement.

A [transaction statistics](https://docs.cloud.google.com/spanner/docs/introspection/transaction-statistics) row may cover several commits. We compared the structured and JSON fields wherever both were captured. The original Omni observations retained the JSON field. In the table, `insert_update_per_commit` lists bytes by table. The captures also contain the counts. For a single-row update to a scalar `INT64` in `Edge.X`, all 25 values cost 32 bytes. The [storage size guide](https://docs.cloud.google.com/spanner/docs/reference/standard-sql/data-types#storage_size_for_data_types) lists 8 bytes for an `INT64` and 8 bytes of overhead. Counting 16 bytes each for the key and the value explains the total. The counter does not report that split. The comparison below tests whether that shortcut transfers to arrays.

## Foreign keys and repeated writes

The DDL declares `ChildByParent` as a null-filtered user index storing `V`. Spanner also created a null-filtered index for the enforced foreign key on `Child.ParentId`. In `INFORMATION_SCHEMA.INDEXES` the index had both `SPANNER_IS_MANAGED` and `IS_NULL_FILTERED` set to true. `INDEX_COLUMNS` put `ParentId` first. Inserting a child with a valid parent wrote 48 bytes to `Child`, 48 to `ChildByParent`, and 32 to the managed index. Moving a child between valid parents averaged 176 bytes, with 112 from inserts and updates.

| Operation | Mutations | Child | User index | FK index | Remainder | AVG_BYTES |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Insert with NULL parent | 3 | 40 | 0 | 0 | 0 | 40 |
| Insert with parent 10 | 6 | 48 | 48 | 32 | 0 | 128 |
| Change parent 10 to 20 | 7 | 32 | 48 | 32 | 64 | 176 |
| Clear parent 20 | 4 | 24 | 0 | 0 | 64 | 88 |
| Delete with parent 10 | 3 | 0 | 0 | 0 | 80 | 80 |

The measured FK index was `IDX_Child_ParentId_N_3046A43EDD1DABDF`. The probe selected the only managed index on this table by its metadata. It did not parse the name. A schema with multiple foreign keys needs a separate mapping. A zero contribution above includes an absent insert or update entry.

Two buffered updates to `Probe.V` on one key contributed two base-table writes. The covering index contributed only its final value. A longer intermediate value raised the total from 112 to 616 bytes, though both transactions had six mutations and ended with the same eight-byte value. Moving `K` away and back in one transaction left no index entry in the insert and update breakdown.

| Buffered updates to one Probe row, in order | Mutations | Probe | ProbeByK | Remainder | AVG_BYTES |
| --- | ---: | ---: | ---: | ---: | ---: |
| `p1` · V of 8 bytes | 4 | 32 | 48 | 0 | 80 |
| `p2` · V of 8 then 8 bytes | 6 | 64 | 48 | 0 | 112 |
| `p3` · V of 512 then 8 bytes | 6 | 568 | 48 | 0 | 616 |
| `p4` · K moves 10 → 11 → 12 | 7 | 64 | 48 | 32 | 144 |
| `p5` · K moves 12 → 11 → 12 | 4 | 64 | 0 | 0 | 64 |

The old value matters even when the update omits it. To estimate the cost of moving a covering index key, include the old key and the value carried into the new index entry.

## Integer arrays and packed protocol buffers

The test updated one column in a table with an `INT64` primary key and no secondary indexes. An empty `ARRAY<INT64>` update measured 24 bytes. Across 173 singleton integer inputs and the NULL control, a NULL element or 0 through 246 added 1 byte, 247 through 4,294,967,295 added 5, and negative or larger integers added 9. Repeated elements added independently. These breakpoints describe the observed counter. The internal storage representation remains unknown.

A control wrote the same 21 integer lists to an array and two `PROTO` columns, each with one packed repeated field numbered 1. For `[-1]`, increases over empty were 9 bytes for the array, 3 for `sint64`, and 12 for `int64`. Only `sint64` grew when the element changed from 63 to 64. Returned `PROTO` bytes matched independent encodings including field tag and length. A simple packed ZigZag or `int64` varint model does not predict array write bytes.

| List | ARRAY increment | Packed sint64 increment | Packed int64 increment |
| --- | ---: | ---: | ---: |
| `[-1]` | 9 | 3 | 12 |
| `[1]` or `[63]` | 1 | 3 | 3 |
| `[64]` or `[127]` | 1 | 4 | 3 |
| `[128]` or `[246]` | 1 | 4 | 4 |
| `[247]` | 5 | 4 | 4 |
| `[16384]` | 5 | 5 | 5 |
| `[4294967295]` | 5 | 7 | 7 |
| `[4294967296]` | 9 | 7 | 7 |
| All integers from 0 through 246 | 247 | 433 | 369 |
| All integers from 0 through 512 | 1,577 | 965 | 901 |

[ZigZag](https://protobuf.dev/programming-guides/encoding/#signed-ints) maps −1 to 1 and +1 to 2. Both fit one varint byte. The eight-byte difference between their array writes also rules out a constant framing adjustment. For 16,384 zeros the array added 16,384 bytes. A NULL array and an empty array both measured 24, while `[NULL]` measured 25.

For the tested `ARRAY<STRING>` and `ARRAY<BYTES>` values, a non-NULL element added its payload length in bytes plus 1 byte through length 246 or 5 bytes from 247 through the largest tested length. Moving from 246 to 247 bytes added 5, while splitting 247 bytes across two shorter elements added 249 above empty. A `NULL` element added 1. For the integer array indexed with `STORING`, the stored copy added the element contribution a second time.

For the repeated values tested in `Shape`, the per-element increments were 1 for alternating booleans, 5 for `FLOAT32` 1.5, 9 for `FLOAT64` 1.5 and 11 for one fixed timestamp. These narrow controls say nothing about other timestamp values.

The [verifier](evidence/managed-transaction-bytes-20261219/verify.py) reconstructs 118 predictions from the width rules and an independent implementation of the packed wire encoding. It checks their digest and compares each prediction with the measurements. All 118 matched. The 21 lists include values used to fit the rule and new combinations. For `[NULL,0,246,247,NULL,4294967296,-1]`, elements contribute 27 bytes. Updating the base row and its stored index copy measured `(24 + 27) + (40 + 27) = 118` bytes. For two updates `[-1,247,0]` then `[1]`, the total was `39 + 25 + 41 = 105`. Reversing them gave `25 + 39 + 55 = 119`.

## Key limits and stored columns

At 8,192 logical key bytes, adding 16,384 payload bytes to a stored column raised `AVG_BYTES` from 16,444 to 49,212, adding 16,384 bytes to both the base table and index. Inserts and updates above the limit with the index already present returned `INVALID_ARGUMENT`. Building the non-interleaved index over an existing 8,193-byte key returned `FAILED_PRECONDITION`. Reducing it to 8,192 allowed the build.

The [documented 8 KiB rule](https://docs.cloud.google.com/spanner/docs/secondary-indexes#index-key-size-limits) counts the unencoded key. Include primary key columns that the index inherits from its base table. Count each shared key column once. A NULL part takes 2 bytes. Add 1 byte to a non-NULL value in a nullable key column. Stored columns are outside the byte and 16-key-column limits. The observations below cover the byte boundary for non-interleaved GoogleSQL indexes. We did not test the 16-column limit or interleaved backfill errors.

- `(K)` and `(K, Id)` both accepted 8,184 bytes of non-nullable `BYTES` plus the 8-byte `INT64` primary key. One more byte failed. Passing both parts to a direct read of the first index returned `FAILED_PRECONDITION`.
- The nullable `K` in `(K, L)` occupied 2 logical bytes for NULL, 1 for an empty byte string and 2 for a one-byte value. At 8,192 logical bytes the first insert measured 16,420 transaction bytes, the other two 16,430 each.
- Two nullable `STRING(1024)` values at four UTF-8 bytes per character produced `4096 + 4096 + 2 + 8 = 8202`. The rejected update left the prior row intact. At 8,192 bytes the two successful payload cases each counted six mutations.

## What reads can show

The `szrchfk` case exposed the generated index through `READ_COLUMNS`, which named its `_exists` marker. In this fixture, direct reads through each of the two indexes and the base table returned the same `Id` and `ParentId`, with read `AVG_BYTES` of 16 on managed Spanner and 23 on Omni. Reading an integer array of 100 zeros measured 114 and 521. Column operations cross-check interval activity, carry no request tag, and include setup work.

[Read statistics](https://docs.cloud.google.com/spanner/docs/introspection/read-statistics) describe data returned. Of the original 155 cases, managed values were smaller for 153 and larger for the scalar −1 and `[-1]`. Of the 395 additional controls only `[-64]` and `[-65]` had identical read averages. The matching projection and result checks establish that this difference can occur without changing the selected values. [Column operations](https://docs.cloud.google.com/spanner/docs/introspection/column-operations-statistics) recorded one read of the FK index existence marker in the source interval.

### Why the read averages can differ

For a single projected integer array, the managed counter followed the element widths above, while the Omni counter followed the size of a returned protobuf `ListValue`. In that value each `INT64` is a decimal string. For example, `[246]` and `[247]` read as 15 and 19 bytes on managed Spanner and 23 and 23 on Omni. For `[1]` and `[63]`, managed Spanner reported 15 for both. Omni reported 21 and 22.

We fitted the read counts to 155 original tags, 395 type controls, 118 message and array cases and 24 direct reads of the 12 key cases. The verifier reproduces all 692 pairs. This is a retrospective fit. The [documented read counter](https://docs.cloud.google.com/spanner/docs/introspection/read-statistics) excludes transmission overhead. A size match by itself identifies neither a server encoding nor the bytes sent on the network.

<details>
<summary>Two predictions and an independent test on both Omni builds</summary>

Let `F(n) = n + 1 + varint_width(n)`, where the width is the number of bytes needed to encode a nonnegative length in base 128. Fit `E(n) = F(6 + F(F(n)))`. For a single non-NULL integer array on managed Spanner, use `n = F(sum of element widths)`. For the tested Omni projections, use the sum of the protobuf sizes of the returned rows, each reconstructed as a `ListValue`. The constant 6 is empirical. The alternative `6 + F(F(F(n)))` adds it after the last length calculation.

The separate `framing` runs compared these two models. The client measured row sizes using `proto.Size` independently of the request-tag statistics. Both Omni builds matched `E(n)` in 96 of 96 cases. The alternative underestimated the same 14 cases by one byte. These 96 controls ran only on Omni.

| Input | Sum of row sizes | Add 6 last | Add 6 inside | Both Omni builds |
| --- | ---: | ---: | ---: | ---: |
| 22 zeros | 114 | 126 | 126 | 126 |
| 23 zeros | 119 | 131 | 132 | 132 |
| 24 zeros | 124 | 137 | 137 | 137 |
| 3,274 zeros | 16,376 | 16,391 | 16,392 | 16,392 |
| 24 rows with two columns | 3,031 | 3,046 | 3,046 | 3,046 |

</details>

## Index replacement

We replayed the 12-row Mutation API portion of the [December 14 index experiment](query-advice-index-replacement-20261214.md#count-bytes-as-well-as-mutations). A point read before commit gave 90 comparable tags. The single-use path gave 90 on managed Spanner and 69 in that earlier Omni capture. All 159 available pairs agreed, while 21 lacked an Omni average. Treat missing top statistics as missing data.

For 12 updates to `K` with an unchanged 512-byte `V`, measured bytes were 1,152 with the original index, 8,160 with both and 7,392 with only the covering index. The corresponding mutation counts were 48, 84 and 60. Dropping the original index saved 768 bytes per batch during this transition. The replacement still wrote 6,240 more bytes than the original. This experiment excludes backfill and does not measure throughput or billed storage.

A fresh r6.1 replay committed all 540 tagged transactions. Its minute table omitted the same 21 single-use tags as on December 14. They covered all 15 insert cases and the six value-only and same-value cases on the original index. The remaining 159 matched managed Spanner on byte averages and per-table insert and update counts and bytes. All 180 tags matched on mutation counts, including the 21 without a byte average. The point-read control provides an independent measurement for each operation. It does not fill the empty single-use cells.

## Reproduce the comparison

The [probes](evidence/managed-transaction-bytes-20261219/probe.go.txt) contain the DDL, typed inputs and statistics queries. The managed run used one new GoogleSQL database. We deleted it after measurement, confirmed `NOT_FOUND` and matched the original database inventory. No managed build number was available. The collectors used the [tools workspace](https://github.com/apstndb/spanalyzer/tree/f5317f7a3dd336f21d1a66fdd7c0329ac3c6500a/tools), Spanner Go client `v1.96.2` and `spanemuboost v0.5.1` for local instances. The local coordinator built with Go `1.27.5`. Image digests and UTC windows are in the captures. Local runs shared host resources. No timing comparisons are intended.

Run the [offline check](evidence/managed-transaction-bytes-20261219/verify.py) from the research checkout. The calculator takes an array of JSON integers or null elements. It models one update on the existing `Id = 1` row in `Packet` or `Copies`. `N` stores the integer list, `Z` uses packed `sint64`, and `I` uses packed `int64`. Only `Copies.N` has a stored index copy. A null element has no counterpart in these two packed repeated fields.

```sh
E=knowledge/research/runtime-verification/evidence/managed-transaction-bytes-20261219
python3 -B "$E/verify.py"
python3 -B "$E/verify.py" --array '[-1,0,246,247,4294967296]'
```

The second command estimates 25 bytes for the elements, 49 for the array update, 114 with the stored index copy and 37 or 46 for the two message updates. Reading just the array gives estimates of 39 bytes on managed Spanner and 55 on Omni.

<details>
<summary>Local reproduction and collection boundaries</summary>

The retained program combines the collection functions with a local runner. Use the pinned tools checkout, a local Docker Unix socket and the matching `linux/arm64` image. Each invocation starts and closes its own disposable database and container. Run only the families needed. From the research checkout, set `SPANALYZER_SOURCE` to the separate pinned checkout and `DOCKER_HOST` to the local socket.

```sh
E=knowledge/research/runtime-verification/evidence/managed-transaction-bytes-20261219
work=$(mktemp -d)
cp "$E/probe.go.txt" "$work/probe.go"
go -C "$SPANALYZER_SOURCE/tools" build -o "$work/probe" "$work/probe.go"
"$work/probe" r6 packet > "$work/packet.jsonl"
```

Select `r6` or `lts` and one of `fixture`, `edge`, `packet`, `key`, `index` or `framing`. The `edge` family includes deliberately invalid inserts, updates and backfill. All data is synthetic. The local runner accepts no managed endpoint. Capture output and check exit status before using a result.

- `fixture` uses an anchor point read, then buffered mutations with `ReturnCommitStats`. Each tagged result read runs three times except the direct FK-index read, which runs once. Three identical-value update tags each cover two commits. On managed Spanner six missing transaction tags were recovered in another minute. On r6.1 a further pass recovered five original tags. The local runner can replay the original sequence while assigning fresh tags only to missing cases. In the archive, Omni passes 3 and 5 are LTS subsets, 4 and 6 are the r6.1 baseline, and 7 supplies only its missing write statistics. Table and column activity includes setup and repeated work.
- `edge` reads key 999 and updates one column on key 1, with a separately tagged readback. Of the first 395 managed tags, 81 appeared in the transaction top table and all 395 appeared in the read top table. We repeated missing cases in batches of up to 60. The archive keeps the read and commit from the same clean pass. Managed rounds `d` and `f` each recorded at least one aborted commit. The captures retain both excluded rows under `omit_rounds`. The verifier checks the abort counts and confirms that the comparison uses replacement tags for the same inputs. The remaining records contain a single commit attempt per write.
- `packet` tests 63 list and message updates, then 55 stored-copy, wire-byte, mixed-value and order controls. Readbacks are checked against their inputs. The verifier independently reconstructs both packed encodings and the predictions. The embedded `FileDescriptorSet` is generated from two messages, each with a single repeated field named `values`.
- `key` checks 12 tagged inserts with base and direct index reads. The comparison table lists the shared byte average for the two reads within each engine. The 30 separate boundary checks, including error codes and resulting row sizes, are in `keyCheck` records under `edge`.
- `framing` reads 64 string arrays, 24 zero arrays, one mixed integer array and one array containing NULL. Six additional requests project two columns from 1 to 24 rows. The verifier regenerates both sets of predictions and checks the saved digest.
- `index` repeats each operation three times and checks the restored seed after each group. The new run uses both commit paths on the same tables at each stage. The December 14 comparison used separate databases. Tags beginning with `qread14s` include a point read and `qadv14s` tags use a single-use commit. Only compare complete intervals with the requested tag, counts and readback. A sampled top table can omit successful commits.

</details>
