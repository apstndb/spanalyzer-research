# Research ownership and reproduction

The [source snapshot](https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2) preserves the history before the split. Follow the linked program revision for the probe and prerequisites. Commands in earlier reports may assume the original combined layout. Reconstruct that layout in a new directory for historical replays. The original repository remains the home of implementation contracts.

Keep new work in the [OKF v0.3 bundle](knowledge/index.md). Record the date, image digest and platform or managed observation window, requested and effective settings, seed, SQL and binds, relevant results and a trigger for the next test. Preserve enough raw PLAN or PROFILE data for independent inspection. Name the previous result when a behavior changes.

## Upstream constraints and workarounds

A current release or documentation page cannot reconstruct a prior rollout. The [source snapshot](https://github.com/apstndb/spanalyzer/tree/1fa18f6a0215037e0ddf290f91a8abcf079382a2) retains original inputs. Keep digests and paths for material available only in that revision. Exclude routine logs, local paths, account and database identifiers, credentials, and third-party dumps from new contributions. Treat a matching checksum as evidence about the file, not proof of execution.

Publication inventories in the two repositories have separate owners. Never synchronize this bundle over the program catalog. A local publication manifest does not authorize a cloud operation.

## Recover the source and verify the split

The [import ledger](provenance/import.tsv) identifies the 3,207 paths assigned to the research archive at the split. It records their original SHA-256 values. An `imported` path may have repaired local or external links, redactions of paths and disposable database names, run instructions or an updated verifier. Use the original commit to check historical input hashes, including the plan vocabulary catalog's source digests. The [evidence manifest](knowledge/research/runtime-verification/evidence/artifact-sha256.json) hashes the retained files. `upstream-snapshot`, `empty-stream` and `routine-log` paths remain in the original commit. The guard checks those exact source-only paths. A producer may share the same bytes with another retained input, so review new copies by content as well. [Program links](provenance/program-links.tsv) record SHA-256 for linked files and Git tree IDs for directories at that commit.

For a historical investigation, use a full local clone of [spanalyzer](https://github.com/apstndb/spanalyzer) with the original commit available. The checker reads Git objects without checking out a branch. The optional restore command requires a **new directory outside all registered worktrees of both repositories** under an existing parent. Use the parent’s canonical path without symlinks. Its output includes historical material omitted from this archive. Keep that copy local.

```sh
export SPANALYZER_SOURCE=/path/to/spanalyzer
make source-check
python3 -B tools/verify.py --source "$SPANALYZER_SOURCE" --restore /path/to/new-directory
```

Follow the individual note for any older producer revision or patch. The recovered tree is the combined snapshot at the split. It cannot recreate cloud state or an earlier rollout.

## Offline checks

`make check` validates the register, the pinned OKF and language checks, the December 15 comparisons and the self-contained historical verifiers. `make source-check` also checks the original hashes, the survey column and documentation projections, and two verifiers that read earlier Git objects. The replay runs an enumerated list of offline assertion scripts on a temporary copy of the evidence. It does not start any database. The optional `make fk-check` uses `uv` and the retained Python requirements to verify the FarmHash observations and repeat the bounded prefix test.

The [JSON comparison](knowledge/research/runtime-verification/evidence/json-cross-engine-20261010/verify.py) follows the recorded pre-publication and retained digests for the two path-redacted files. The [FK name controls](knowledge/research/runtime-verification/evidence/fk-name-analysis-20261113/verify.py) use the lowercase function name exported by the pinned Python package. These are replay repairs. The original measurements stand.

## Publishing from a clean revision

`make publication` builds and validates a local manifest at the checked Git revision. The pinned checker runs with `--repository spanalyzer-research`. The [publication inventory](tools/okf-check/publication-inventory.json) uses the full owner URL `https://github.com/apstndb/spanalyzer-research`. References outside the bundle resolve to commit-pinned paths. A source link to the program keeps its own revision.
