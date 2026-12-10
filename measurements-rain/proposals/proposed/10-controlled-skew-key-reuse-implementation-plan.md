# Implementation Plan: Fixed Batches with Zipf-Weighted Write Sets

This supporting plan describes how to implement [PROP-10](10-controlled-skew-key-reuse.md). The user approved implementation on December 4, 2026. The trace generator, shared replay, runner integration, orchestration and analysis are implemented; the full pilot remains pending calibration and execution.

The review baseline is **1M existing keys, 200 distinct overwrites per batch, and exactly 100 batches per run**. Each batch uses Zipf weights without replacement, then restores all keys' eligibility for the next batch. The proposed first comparison uses exponents 0 and 2, evolving state, one saved trace seed, both database variants, and three process repeats. These defaults are implemented in the pilot runner.

## Intended result

The user can generate a validated trace once, replay the same requests in both variants, and inspect continuous latency through commit, phase wall/CPU measurements, and a separate Merkleization breakdown. Batch count and distinct-update count stay fixed as the weight exponent changes.

Reuse `qmdb_cpu`, `qmdb_breakdown`, the native accounting helpers, validated scratch snapshots, the shared storage descriptor, and existing internal instrumentation. The necessary new capability is saved distinct-key trace generation and sequence replay. Preserve existing benchmark commands and results.

```mermaid
flowchart LR
    T["1. Trace generator and validation"] --> R["2. Shared replay and boundary tests"]
    R --> P["3. Existing qmdb_cpu replay mode"]
    P --> D["4. Existing qmdb_breakdown replay mode"]
    D --> A["5. Archive, aggregate and plot"]
    A --> C["6. Calibrate and run pilot"]
```

## 1. Implement and test saved traces

**Files:** add `storage/src/qmdb/benches/reuse_trace.rs` and `storage/tests/qmdb_reuse_trace.rs`. Reuse canonical key handling and checksum/publication support from `common.rs`, `keys.rs`, and `artifact_io.rs` where compatible.

Define versioned configuration and batch records. Store `configuration.json`, `batches.jsonl`, and `checksum.sha256` in `measurements-rain/workloads/skew-reuse/<trace-id>/`. The trace contains ordered key IDs; deterministic values are reconstructed using the mapping in PROP-10. The stored trace bytes and checksums are authoritative for replay across machines.

Implement successive weighted sampling without replacement with weights `r^(-s)`. For each rank `r=1..K`, draw `U` strictly inside `(0,1)` and compute `ln(-ln(U)) + s*ln(r)`. Retain the `D` smallest `(score, key_id)` pairs with a bounded heap; map `key_id = rank - 1` through the existing canonical key mapping. Record the RNG and algorithm versions, use deterministic tie handling, and reject nonfinite scores/parameters or `D > K`. This avoids repeatedly drawing ordinary Zipf requests until enough unique keys appear.

Restore eligibility between batches and use separate random streams for selection and request ordering. Input generation, hashing, validation, and trace I/O happen before measurement. Record trace-generation duration separately, since scanning 1M candidates for each batch still has a cost; reuse each saved trace for all variant and process repeats.

Validate count, uniqueness, range, batch order, generator version, and hashes on both generation and loading. A valid checksum alone does not prove valid batch semantics. Reuse exclusive creation/publication patterns; do not assume an atomic rename by itself prevents overwriting an existing artifact.

**Done when:** the same saved trace prepares identical key/value/order sequences for both variants; the review baseline produces exactly 100 batches of 200 distinct IDs. Tests reject corrupt, truncated, re-signed-but-invalid, duplicate-key, out-of-range, and count-mismatched traces. Existing destinations remain protected.

**Sampling evidence:** compare heap selection with a full-sort reference using identical random draws on small inputs. Test `D=1` against ordinary normalized Zipf probabilities, `s=0` against uniform subset selection, and `D=K` against selection of every key exactly once. For small populations, compare two-key subset frequencies with an independently calculated successive-selection reference. Use seeded tests with stated statistical tolerances; do not compare unique-set frequencies with ordinary independent Zipf request frequencies. Verify that keys absent from one batch remain eligible for later batches.

## 2. Add shared sequence execution

**Files:** extend `storage/src/qmdb/benches/cpu_workload.rs`; add `storage/tests/qmdb_reuse_workload.rs`. Reuse `DbAny`, prepared-write staging, and `Recorder`/`Native`.

Add a sequence function that accepts an already opened database, prepared batches, lifecycle policy, and measurement adapter. Share the lifecycle between primary and diagnostic passes. Keep the preparation adapter small and local to the benchmark code; do not introduce a public production framework.

For each evolving-state batch, start one continuous wall timer and execute:

```text
preparation recorder:
    new_batch -> stage all writes -> merkleize -> retrieve root
application recorder:
    apply the exact prepared batch
commit recorder:
    await commit()
stop continuous timer
```

Merkleize once. Retain its output through root retrieval and pass that same object to application. The existing single-phase `measure()` cannot simply be invoked twice because it drops the prepared batch or prepares a second one.

Unchanged-state mode uses the same preparation path, stops its recorder, then disposes of the speculative batch. It performs no applications or commits and emits null/absent durable-latency fields. Evolving-state mode emits exactly 100 applications, commits, and continuous-latency records at the review baseline.

Keep phase-counter overhead inside the outer wall interval and identify it in the boundary version. Reuse empty-window CPU precision warnings without subtracting estimates. Exclude input preparation, trace I/O, database initialization, correctness checks, serialization, and teardown. Between batches, use only in-memory root/bounds checks; validate values after the sequence or in separate correctness tests to avoid warming the next batch's reads.

**Done when:** event-recording tests establish the order and boundaries, one Merkleization per batch, retained-batch identity, and the exact number of lifecycle calls. Small real databases under the deterministic runtime match a reference key-value map. Root equality is checked within each variant, not between different database representations. Storage failures terminate the run.

## 3. Extend the existing primary entry point

**Files:** extend `storage/src/qmdb/benches/cpu.rs` and, only where useful, its shared benchmark helpers. Retain the `qmdb_cpu` target in `storage/Cargo.toml`; no new benchmark executable is planned.

Add explicit generation and replay command paths while preserving legacy flag-based invocation. A proposed CLI shape is:

```text
qmdb_cpu generate-trace --keys 1000000 --updates 200 --batches 100
    --weight-exponent 2 --seed 99 --output <trace-dir>

qmdb_cpu replay --trace <trace-dir> --variant <variant>
    --mode evolving --output <result-dir>
```

These are proposed interfaces, not runnable commands yet. Derive counts and exponent from the validated trace; reject conflicting overrides rather than silently replacing them. Record the actual command, trace hashes, storage descriptor, lifecycle/commit policy, and actual batch count.

Prepare one independent scratch snapshot and open the database once per run. Prepare the full trace before replay. Record per-batch continuous wall time through commit, wall/user/kernel CPU samples per phase, precision warnings, observed overlap, distinct counts, roots, and relevant bounds. Preserve the single-phase result schema; give replay results their own explicit schema/boundary version.

**Done when:** both matched variants replay a small saved trace and generate complete, correctly labeled results. Existing `--phase merkleize|apply` invocations, help/argument handling, and Cargo's appended `--bench` marker still work. Existing snapshots remain unchanged and invalid/output-collision cases fail safely.

## 4. Reuse the detailed Merkleization breakdown

**Files:** extend `storage/src/qmdb/benches/breakdown.rs` and connect it to the same sequence function. Reuse `storage/src/qmdb/breakdown.rs` and the existing instrumentation in `any/batch.rs` and `current/batch.rs`.

Add a diagnostic replay command analogous to the primary command. Compile it with the existing `test-traits,bench-breakdown` features. Replace only the preparation measurement adapter with the existing `merkleize_breakdown()` path. Retain the prepared batch and database instead of returning only counters/root and dropping state.

Save all 11 preparation-stage wall timers, total/residual time, and seven structural counters for each batch. Keep application and commit as whole-phase measurements. If an instrumented continuous interval is recorded, label it diagnostic and exclude it from primary summaries.

Run this pass on an independent scratch copy of the same seed using exactly the same trace and persistence policy. Its stage bars explain its own preparation total, not a primary run's end-to-end result.

**Done when:** primary and diagnostic replays reach the same logical state/root within a given variant and lifecycle, while retaining separate timing series. Structural counters are present for every diagnostic batch. Existing single-batch breakdown commands and their instrumentation tests still pass. No new internal application/commit timers are required initially.

## 5. Add thin orchestration and analysis

**Files:** add thin scripts and documentation under `measurements-rain/experiments/skew-reuse/`; extend `run-cpu-telemetry.sh` only as needed to dispatch replay without changing its old behavior. Reuse `write-manifest.sh` and compatible existing artifact/aggregation/plotting helpers.

Generate and validate each trace once. Before execution, print the planned process count and batch/update totals. Alternate variant order across process repeats and rotate exponent order. Archive manifests, exact commands, logs, raw JSONL, summaries and figures using PROP-10's directory layout. Reject existing or incomplete destinations as successful reusable results.

Produce continuous-latency trajectories, phase wall/CPU measurements, observed overlap/inclusion frequencies, and diagnostic Merkleization-stage/counter plots. Label the weight exponent, fixed distinct-write count, batch count, measurement pass, cache policy, and commit policy. Preserve all batches; do not silently remove warm-up or pool dependent batch observations as independent process repeats.

**Done when:** fixture-based wrapper/aggregation tests verify counts, trace provenance, variant pairing, absent fields, failures and output protection. Summaries use run-level variability and clearly separate diagnostic timing. The existing CPU telemetry wrapper tests remain compatible.

## 6. Calibrate, then execute the initial pilot

This step begins only after implementation and focused checks pass and the user authorizes benchmark execution.

1. Run a small smoke sequence, for example 10K keys, 100 updates and eight batches, through both variants and lifecycle modes.
2. Verify required 1M-key masters and their provenance; preparation of missing masters is separate from reported batch latency.
3. Time one 1M-key/200-write/100-batch evolving run per variant. Include both weight exponents in this calibration if generation/runtime behavior differs materially. Record compilation, trace generation, setup/opening, replay phases, and teardown separately. Successful calibration cases may count toward the pilot only if they exactly match its declared configuration and complete provenance.
4. Review the actual runtime and batch trajectories before scheduling remaining repeats. The earlier 5-15-minute budget was provisional, not a measurement or a stopping guarantee.
5. Proposed primary pilot: exponents 0 and 2, two variants, one trace seed and three process repeats. This is 12 process runs, 1,200 batches, and 240,000 user updates at the review baseline. Generate two saved traces, not a new trace for every repeat.
6. Budget the diagnostic pass separately. A small initial diagnostic coverage proposal is one run per exponent/variant: four more runs and 400 batches. An unchanged-state comparison or additional seeds/exponents is a later explicit expansion.

**Done when:** the user can inspect the actual runtime, all declared samples, phase measurements, inclusion/overlap statistics, and the preparation breakdown. Determine any steady-state slice from the observed trajectories. A result showing no benefit is valid; success does not require a particular speedup or chunk count.

## Focused verification and review boundary

Extend/reuse existing checks in `storage/tests/qmdb_cpu.rs`, `storage/tests/qmdb_breakdown.rs`, snapshot tests, and `measurements-rain/scripts/tests/test-cpu-telemetry.py`, alongside the new trace/sequence tests. Prefer the repository's `just`/nextest workflow; if unavailable, use the equivalent focused Cargo/Python checks and record the fallback. Build primary and instrumented targets separately and check their legacy interfaces. Do not use a full benchmark matrix as a substitute for correctness tests.

Use normal repository checks applicable to the files/features changed. The plan does not require new dependencies, production QMDB changes, or a new standalone benchmark target. Reassess if implementation exposes a real compatibility issue rather than expanding scope silently.

## Implementation verification (December 4, 2026)

Implemented steps 1-5, including a shared `reuse_replay.rs` CLI/lifecycle module, `run.py`, `plot.py`, and `test_tools.py`. The existing CPU telemetry wrapper did not need changes. The new experiment runner reuses the existing manifest writer and both benchmark targets.

Focused Rust tests passed for trace generation, weighted selection, validation, phase boundaries, evolving-state contents, diagnostic root agreement, and existing breakdown behavior. Both targets compiled. Eight tiny native CLI replays passed across both variants, modes, and passes. Python orchestration/analysis checks and existing telemetry checks passed (one existing platform-specific test skipped). `just` and nextest are unavailable, so checks used Cargo/Python directly.

Clippy is blocked by pre-existing errors in `commonware-utils` under this compiler (`chunks_exact_to_as_chunks` and `needless_range_loop`). No production database files were changed. The 1M-key calibration and full pilot have not run; earlier runtime estimates remain unverified.
