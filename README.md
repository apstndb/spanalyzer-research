# spanalyzer research

Use this archive to find which Spanner engine produced a result, reproduce the query and identify what to check next. Start with the [verification register](knowledge/references/verification-register.md) or [engine histories](knowledge/research/runtime-verification/index.md). The [optimizer history](knowledge/research/runtime-verification/optimizer-version-history.md) pairs documented changes with observed plans. The [write analysis](knowledge/research/write-analysis/index.md) covers mutation counts.

[spanalyzer](https://github.com/apstndb/spanalyzer) owns the CLI, analyzer, contracts, runnable probes and regression fixtures. This repository owns [dated investigations](knowledge/index.md) and [historical material](research/README.md). A result describes its recorded engine, data and date. Check the implementation and current service documentation before relying on it in a different environment.

The [December 15 recheck](knowledge/research/runtime-verification/reverification-20261215.md) shows why a successful code generation step alone cannot predict whether the generated reader will run.

## Verify a checkout

```sh
make check
```

The check uses Git, Go 1.26.12 and Python 3.10 or later. It reads local evidence and resolves pinned Go tools on the first run. It does not need an adjacent checkout, a database or cloud credentials. [Design and provenance](DESIGN.md) explains how to recover the original snapshot and verify it against an optional source clone. See [open checks](TODO.md) for outstanding experiments.

For optional [Grok Build Project trials](DESIGN.md#prepare-and-verify-external-research-trials), use the [trial workflow](DESIGN.md#schedule-experiments-and-check-their-results) to assign jobs to idle workers, check measurements offline, and account for time and cost.

## Follow a reference

CI runs `make links` after `make check` using Pandoc 3.14, pinned by digest. Locally, `make links` stays a separate offline command that runs with Python, Go, and Pandoc (tested with Pandoc 3.14) after `make check` loads the pinned Go modules. It checks local paths and Markdown headings in tracked files, including OKF `resource` entries, and checks that a reader can reach every Markdown page from this README. A directory link can lead to its `README.md`, and metadata and embedded images do not count as navigation.

```sh
python3 -B tools/check_links.py --to 'knowledge/research/runtime-verification/optimizer-open-questions.md#q9'
```

The command prints a shortest route to the page and checks the heading. Use `--from` to change the starting page or `--external` to list external URLs for separate verification. The checker uses Git path spelling and Pandoc's GitHub Flavored Markdown heading IDs. Stage new paths before running it.
