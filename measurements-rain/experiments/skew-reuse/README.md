# Fixed batches with Zipf-weighted write sets

This experiment holds database size, distinct writes per batch, and batch count fixed. Keys are selected using weights `rank^(-s)` without replacement within each batch, and become eligible again in the next batch. The exponent describes the selection weights: observed inclusion frequencies differ from ordinary independent Zipf requests. Defaults: 1M seeded keys, 200 distinct overwrites, 100 batches, exponents 0 and 2, trace/value seed 99, three independent process repeats.

## Build

From the repository root, build the primary target without internal instrumentation. Keep it separate from the diagnostic build:

```sh
cargo build --release -p commonware-storage --bench qmdb_cpu --features test-traits --target-dir target/skew-reuse-primary
cargo build --release -p commonware-storage --bench qmdb_breakdown --features test-traits,bench-breakdown --target-dir target/skew-reuse-diagnostic
```

Use the executable paths reported by Cargo for `qmdb_cpu` and `qmdb_breakdown`. Standard Cargo uses `release/deps/<name>-<hash>`; this installation can place executables under `release/build/commonware-storage/<hash>/out/`. Verify each executable with `--help` (it must show the saved-trace commands), then pass its exact path below. Use existing snapshot preparation commands to prepare matching masters; `QMDB_SNAPSHOT_REUSE=required` remains the default. Missing/invalid masters fail rather than being silently reseeded. Small correctness tests do not require masters.

## Preview and execute

```sh
python3 measurements-rain/experiments/skew-reuse/run.py \
  --cpu-bin /absolute/path/to/qmdb_cpu-HASH --run-id pilot-01
```

The default prints all commands and counts. Add `--execute` to run them. Add `--diagnostic-bin /absolute/path/to/qmdb_breakdown-HASH` to include four separately labeled diagnostic runs. For calibration, use a separate run ID and `--repeats 1`; for a small smoke run also set `--keys 10000 --updates 100 --batches 8` with corresponding prepared masters. `--mode unchanged` measures speculative preparation without applying or committing batches.

The runner alternates variant order and rotates exponent order across repeats. It generates each missing trace once and reuses saved traces for both variants and all repeats. Trace loading validates checksums and semantics. Existing trace directories are never regenerated automatically; invalid ones fail at replay. Existing result directories are rejected.

Saved inputs: `measurements-rain/workloads/skew-reuse/<trace-id>/{configuration.json,batches.jsonl,checksum.sha256}`. Results: `measurements-rain/results/skew-reuse/<run-id>/<primary|diagnostic>/s<exponent>-repeat<N>/<variant>/`. The parent stores machine/code metadata, the exact schedule, command logs, and a completion marker written only after all commands succeed. Failed runs retain their logs and do not have that marker.

## Measurement boundaries

All trace generation/loading, key/value preparation, scratch cloning, database opening, correctness checks, JSON conversion, and output are outside measured batch intervals. A run opens one scratch database and retains caches across batches. OS caches are not cleared.

Each evolving batch has one continuous wall interval enclosing preparation counter start through commit counter finish. Preparation is `new_batch -> write -> merkleize -> root`; application consumes that exact prepared batch; commit awaits `commit()` once. Each phase records wall time plus process-wide user/kernel CPU across all threads. Counter overhead stays inside the outer interval and is not subtracted. Empty-window warnings flag CPU precision limits. In unchanged mode batch disposal happens after preparation timing, and end-to-end/application/commit fields are null. Final touched values are checked after evolving replay, avoiding reads between measured batches.

Diagnostic replay follows the same lifecycle on an independent scratch database, with 11 existing Merkleization stage timers, residual/total, and seven structural counters. Diagnostic latency must not be pooled with primary latency. It includes instrumentation overhead. Legacy single-phase commands retain their original timing boundaries.

## Sampling and reproducibility

The versioned sampler uses Commonware `TestRng` (rand 0.10.2 `StdRng`) and one open-interval uniform per candidate. It retains the smallest `ln(-ln(U)) + s*ln(rank)` scores in a bounded heap, with key-ID tie breaking. Selection and request ordering have separate seeded streams. Selection scans `K*B` candidates; generation can be expensive and its elapsed time is printed in the generation log. Saved trace bytes, hashes, and source revision are authoritative across machines; floating-point regeneration is not guaranteed bit-identical across platforms.

Key ID `i` maps to `SHA256(i as big-endian u64)`. Values are `SHA256("qmdb-reuse-value-v1" || value_seed_be_u64 || batch_index_be_u64 || key_id_be_u64)`. Batch indices start at zero. Values change when a key is reused. `overlap` is the fraction of this batch's keys also in its predecessor; batch zero has null overlap.

## Analyze

```sh
python3 measurements-rain/experiments/skew-reuse/plot.py measurements-rain/results/skew-reuse/pilot-01 --plots
```

Matplotlib is needed only for `--plots`. Analysis writes a new `analysis/` directory and protects existing analysis. It validates paired variants and complete batch counts, reports means per process followed by variation across process runs, and retains all batches. Outputs include phase CPU/wall summaries, end-to-end trajectories, overlap, observed inclusion frequencies, and all diagnostic stage/counter trajectories. No automatic warm-up removal or claim of steady state is made. With one trace seed, process-repeat variability does not estimate sensitivity to workload seeds.

## Focused checks

```sh
cargo test --offline -p commonware-storage --features test-traits,bench-breakdown --test qmdb_reuse_trace --test qmdb_reuse_workload --test qmdb_cpu --test qmdb_breakdown
python3 measurements-rain/experiments/skew-reuse/test_tools.py
```

The full 1M-key pilot is separate from these correctness checks. Calibrate generation, snapshot/opening, and commit time before committing to its runtime budget.

## Compact overview figures

For a completed experiment with two or more exponents, generate four presentation figures:

```sh
.venv/bin/python measurements-rain/experiments/skew-reuse/overview.py measurements-rain/results/skew-reuse/pilot-20261209-k1m-d200-b100
```

The new `analysis/overview/` directory contains PNG and PDF versions of preparation wall/CPU comparisons, end-to-end phase composition, overlaid batch trajectories, and grouped diagnostic attribution. Mean bars use process-run means, with each repeat shown as a dot and sample standard deviation shown as whiskers. Diagnostic plots use their own separately instrumented total, never the primary total. `chart-data.json` records the derived values and exact stage grouping. Existing overview output is protected from replacement.
