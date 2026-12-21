# Next checks

Follow the [verification register](knowledge/references/verification-register.md) to find the prior fixture and the trigger for a retest. The [December 15 results](knowledge/research/runtime-verification/reverification-20261215.md) narrow the immediate questions.

The [matched physical reader checks](knowledge/research/runtime-verification/managed-generated-reads-20261215.md) are complete. Repeat them when the engine, result mapping or generated code changes.

1. Repeat the lease controls with a managed fixture. Separate delayed delivery from token renewal and caller-visible write accounting.
2. Compare the 58 additional seek cases on managed Spanner with an explicit statistics package and effective optimizer version.
3. Compare [the two-row delimiter controls](knowledge/research/runtime-verification/engine-controls-20261221.md) on managed Spanner. Repeat the paired foreign key cases on the next Emulator build.

Obtain authorization for any new cloud fixture and its cleanup before running it.
