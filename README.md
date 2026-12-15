# spanalyzer research

Use this archive to find which Spanner engine produced a result, reproduce the query and identify what to check next. Start with the [verification register](knowledge/references/verification-register.md) or [engine histories](knowledge/research/runtime-verification/index.md). The [optimizer history](knowledge/research/runtime-verification/optimizer-version-history.md) pairs documented changes with observed plans. The [write analysis](knowledge/research/write-analysis/index.md) covers mutation counts.

[spanalyzer](https://github.com/apstndb/spanalyzer) owns the CLI, analyzer, contracts, runnable probes and regression fixtures. This repository owns [dated investigations](knowledge/index.md) and [historical material](research/README.md). A result describes its recorded engine, data and date. Check the implementation and current service documentation before relying on it in a different environment.

The [December 15 recheck](knowledge/research/runtime-verification/reverification-20261215.md) shows why a successful code generation step alone cannot predict whether the generated reader will run.

## Verify a checkout

```sh
make check
```

The check uses Git, Go 1.26.12 and Python 3.10 or later. It reads local evidence and resolves pinned Go tools on the first run. It does not need an adjacent checkout, a database or cloud credentials. [Design and provenance](DESIGN.md) explains how to recover the original snapshot and verify it against an optional source clone. See [open checks](TODO.md) for outstanding experiments.
