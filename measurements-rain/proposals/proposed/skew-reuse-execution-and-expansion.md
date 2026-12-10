# Skew Benchmark Execution and Expansion

Run 100 batches of 200 distinct overwrites and check that the measurements and database evolution are sound. Larger write batches and more skew levels are deferred at the user's request. The main outcome is Merkleization preparation cost per batch and its trajectory; total runtime is used for budgeting.

## In scope

- Exactly 100 batches and 200 distinct existing keys per batch for the initial experiment.
- Carry forward the 1M-key database baseline, both Any and Current variants, saved weighted-without-replacement traces, and identical inputs across variants/repeats.
- Every evolving batch stages writes, Merkleizes once, retrieves the root, applies the prepared batch, and commits.
- Record phase wall/CPU measurements and end-to-end latency; collect existing Merkleization stages/counters in separate diagnostic runs.
- Save traces, configurations, raw measurements, comparisons and figures through the existing runner.
- Focus this execution plan on 100 batches of 200 writes; expansion is outside the current work.

## Agreed execution stages

1. Check readiness: correct manifest labels, separate release builds, seed database provenance, and output protection. Execution authorized and completed on December 9, 2026. Both master inventories/checksums were verified before and after the experiment; separate release builds and corrected metadata were used.
2. Calibrate one exponent/variant pair at the target size and record generation/setup/replay costs separately. Reuse it in the experiment only if its configuration and provenance match.
3. Complete the initial comparison at exponents 0 and 2. Carry forward three primary process repeats and one diagnostic replay per exponent/variant: 12 primary and four diagnostic runs.
4. Review correctness, overlap, phase boundaries, CPU precision, run variation and batch trajectories. Success does not require a speedup. Keep all batches unless a justified analysis window is explicitly declared.


## Preparation explained

- Seed databases are the starting databases containing 1M existing records. Both master directories are present; validate them through the existing configuration/root/bounds checks and clone an independent scratch copy for each replay.
- Sampled batches are separate workload inputs: generate and save exactly 100 batches of 200 distinct existing key IDs for each selected exponent, then validate their checksums and structure before timing.
- Release executables provide optimized primary and diagnostic runners, built separately so the primary measurements exclude detailed instrumentation.
- Manifest labels describe the run settings in saved metadata. Correct the known top-level labels before the experiment; this does not change sampling or database contents.

## Deferred

Larger write sizes and additional skew exponents are not part of this execution. Revisit them only after the user reviews the 100-by-200 results.

## Remaining uncertainty

The experiment completed successfully: 16 processes, 1,600 batches and 320,000 user overwrites. Trace generation and replay orchestration took 32.42 seconds, excluding compilation and analysis. Primary preparation measurements had no precision warnings; some shorter application/commit CPU windows were flagged and remain labeled. Three process repeats use one workload seed, so they do not establish sensitivity across workload seeds. Larger workloads remain deferred.

## Completed outputs

- [Run directory](../../results/skew-reuse/pilot-20261209-k1m-d200-b100/)
- [Validation](../../results/skew-reuse/pilot-20261209-k1m-d200-b100/validation.json)
- [Summary CSV](../../results/skew-reuse/pilot-20261209-k1m-d200-b100/analysis/summary.csv)
- [Uniform trace](../../workloads/skew-reuse/k1000000-d200-b100-s0-seed99-v1/batches.jsonl)
- [Concentrated trace](../../workloads/skew-reuse/k1000000-d200-b100-s2-seed99-v1/batches.jsonl)

Saved outputs include exact commands, elapsed process times, executable hashes/build features, seed provenance, relevant source snapshots, all raw phase/CPU data, diagnostic timers/counters, summaries and 258 figures. All 1,200 primary batch roots match their diagnostic references; all runs completed final touched-value checks. The master database contents were unchanged.
