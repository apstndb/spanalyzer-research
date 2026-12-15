# Next checks

Follow the [verification register](knowledge/references/verification-register.md) to find the prior fixture and the trigger for a retest. The [December 15 results](knowledge/research/runtime-verification/reverification-20261215.md) narrow the immediate questions.

1. Run the five generated queries on a matched physical managed GoogleSQL schema. Compare PLAN acceptance, result metadata and Go decoding on empty and seeded data.
2. Repeat the lease controls with a managed fixture. Separate delayed delivery from token renewal and caller-visible write accounting.
3. Compare the 58 additional seek cases on managed Spanner with an explicit statistics package and effective optimizer version.
4. On the next engine change, rerun the orphan-row and aggregate-ordering controls. Preserve each observed change in its engine history.

Obtain authorization for any new cloud fixture and its cleanup before running it.
