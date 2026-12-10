# Proposal 10: Controlled Key Reuse for Skew Experiments

- **Proposal ID:** PROP-10
- **Status:** Implementation authorized; runners implemented, full pilot pending
- **Author:** Rain Sun
- **Created:** 2026-12-03
- **Updated:** 2026-12-04 (1M-key/200-write Zipf-weighted pilot, existing benchmark reuse, and measurement boundaries)
- **Related work:** [Access Skewness & Zipf](../implemented/03-access-skewness-zipf.md), [Timer Boundary Isolation](../implemented/04-timer-boundary-isolation.md), [Merkleize Latency Breakdown](09-merkleize-latency-breakdown.md)
- **Scope of this revision:** Saved trace generation, shared replay in existing runners, experiment orchestration, analysis, and focused correctness checks.
- **Implementation plan:** [Ordered changes, reuse points, and acceptance checks](10-controlled-skew-key-reuse-implementation-plan.md).

The agreed measurement focus is **continuous end-to-end database batch latency through `commit()`**, with separate phase timings and a detailed breakdown of Merkleization preparation. The revised study uses **1 million seeded keys and 200 distinct overwrites per batch**, selecting write sets with Zipf weights. Detailed instrumentation inside `apply_batch()` and `commit()` is deferred. The implemented pilot defaults to exactly 100 batches; section 10 records the configuration and later expansions.

## 1. Problem and research question

The existing Zipf experiment fixes **2,000 submitted write calls**, not 2,000 distinct updates. Sampling with replacement can select the same key repeatedly. The batch stores pending writes in a `BTreeMap`, so only the last value for each key survives into mutation resolution and Merkleization. Staging still processes every submitted call.

Our diagnostic for the first prepared batch at 4M keys and RNG seed 99 found:

- Uniform access: 2,000 calls and 2,000 distinct keys.
- Zipf exponent 1: 2,000 calls and 1,392 distinct keys.
- Zipf exponent 2: 2,000 calls and 62 distinct keys.

These are observations for that deterministic trace, not universal counts for each exponent. The diagnostic is in [qmdb_skew_diagnostics.rs](../../../storage/tests/qmdb_skew_diagnostics.rs). The generator and last-write-wins behavior are in [common.rs](../../../storage/src/qmdb/benches/common.rs) and [any/batch.rs](../../../storage/src/qmdb/any/batch.rs).

The existing study is valid as a **request-level experiment combining concentration and coalescing**. It cannot attribute lower latency solely to locality: the amount of surviving update work changes too. It also discards speculative batches, so active records do not migrate as the sequence progresses.

The proposed question is:

> With the number of distinct overwrites per batch fixed, how does key reuse across batches affect latency, CPU consumption, and the work needed to maintain current-state proofs?

There are two mechanisms to distinguish:

1. Reusing keys can reuse cached records and Merkle inputs while their locations remain unchanged.
2. Applying updates moves active records toward the log tip. Repeatedly updated keys can then occupy fewer activity-bitmap chunks, although compaction and newly encountered keys also affect the result.

The unchanged-state experiment investigates the first mechanism. An evolving-state experiment investigates their combined behavior as record placement changes. Their timing differences are not an exact additive decomposition of cache and placement costs.

## 2. Configuration and controls

Use the current controlled pair:

- `any::unordered_btree::fixed::mmb`.
- `current::ordered::fixed::mmb chunk=32`.

Both retain authenticated operation history and use the same nonpartitioned B-tree index implementation. The comparison still includes the combined Current ordered design; it does not isolate pure hashing or bitmap authentication alone.

User-selected configuration:

- Seeded keys `K = 1,000,000`.
- Distinct overwrites per batch `D = 200`.
- Fixed 32-byte keys and values, MMB, existing storage/cache/thread descriptor.
- Zipf weights select each batch's distinct write set. Eligibility is restored between batches.

Proposed pilot settings, pending review:

- `B = 100` batches per sequence, including the first batch, to obtain more batch observations with the smaller write size.
- Weight exponents `s = 0` and `s = 2`.
- One initial trace seed, `99`, with three independent process repeats.
- Evolving state first; add unchanged-state and diagnostic passes with separate budgets.

Use a fixed batch count in the existing benchmark executables' replay modes. Do not let Criterion calibration choose the sequence length. Inspect all batch trajectories before declaring a steady-state interval. More trace seeds and intermediate exponents are later expansions, not prerequisites for the first pilot.

This smaller database changes cache coverage relative to the old 4M-key study. Keep the cache policy explicit and treat the 1M-key results as a new configuration. In particular, the two variants have different record footprints and may sit on different sides of a cache-capacity threshold. A larger-database or cache-size sensitivity run can later test generality; do not infer the old configuration's behavior from the new pilot.

## 3. Zipf-weighted distinct write sets

### Selection semantics

Assign every existing key a fixed popularity rank `r` in `1..K` and weight `w(r) = r^(-s)`. Keep the rank-to-key mapping fixed throughout a trace. Rank `r` maps to the existing canonical key ID `r-1`; hashed keys avoid assuming that popularity rank denotes physical position.

For each of the `B` batches:

1. Select exactly `D` distinct keys using weighted sampling without replacement. Conceptually, each selection is proportional to the weights of the keys still eligible in that batch.
2. Remove selected keys from eligibility for that batch only. No request is silently dropped and no extra batches are created to accommodate repetitions.
3. Restore every key's eligibility before constructing the next batch. Popular keys can recur in any later batch, including after an absence.
4. Generate deterministic values, shuffle request order, and validate the batch outside measurement.

At `s=0`, selection is uniform without replacement. Larger exponents increase the selection bias toward popular ranks. There is no prescribed cross-batch overlap percentage; record the observed overlap and key frequencies.

Use an efficient weighted-without-replacement algorithm with these semantics. A candidate implementation uses exponential-race scores, selecting the `D` smallest `-ln(U_r)/w(r)` scores from independent `U_r` in `(0,1)`. Log-space evaluation avoids direct power underflow at small weights. A streaming bounded heap can limit selection memory. Pin the chosen algorithm and version, use deterministic tie handling, and verify its semantics on small populations. Avoid repeatedly drawing ordinary Zipf requests until `D` distinct keys happen to appear. Generating scores across `K` keys still has an offline cost, which must be recorded rather than assumed negligible; reuse saved traces across all repeats.

The generator rejects nonpositive `K`, `D`, or `B`, `D > K`, negative/nonfinite exponents, arithmetic/allocation overflow, and unsupported numeric ranges. The candidate pilot only needs exponents 0 and 2.

### Ordinary Zipf probabilities and the chosen batch rule

The user accepted weighted selection without replacement as suitable for the initial results. The Zipf weight formula itself is unchanged:

```text
w(r) = 1 / r^s
Ordinary Zipf: P(r) = w(r) / sum(w(j), j = 1..K)
```

Ordinary request sampling keeps these probabilities unchanged after each draw, so the same key can be selected repeatedly. For a distinct write set, let `S` contain keys already selected in the current batch:

```text
P(r | S) = 0                              if r is already in S
P(r | S) = w(r) / sum(w(j), j not in S)    otherwise
```

Reset `S` to empty for the next batch. Weight is a relative selection preference, not a prescribed repetition count or probability by itself. Generating a fixed number of these sets never creates extra batches to accommodate repetitions.

For an illustrative population of four keys with ranks 1-4 and `s=2`:

```text
Key:                         A       B       C       D
Weight:                      1       1/4     1/9     1/16
Initial probability:         70.2%   17.6%    7.8%    4.4%
After selecting A in a batch:  0%     59.0%   26.2%   14.8%
```

The last row is the distinct-key rule; ordinary Zipf requests would retain the initial probabilities. At `s=1.5`, rank 2 instead has weight about `0.354` and rank 4 has weight `0.125`. These labels identify the input weight exponent, not an assertion that the resulting update frequencies follow an unconstrained Zipf distribution.

### Meaning and limitations

- Every batch has `D` submitted calls and `D` surviving user mutations. Fixing the distinct update count across all skew conditions is required.
- This is a **Zipf-weighted write-set experiment**, not an ordinary independent Zipf request stream. Excluding repeated keys changes inclusion probabilities and caps any key at one appearance per batch. At `D=200`, one key can account for at most `1/200 = 0.5%` of update events across the trace; stronger weights cannot remove that cap.
- A smaller `D` reduces work but does not eliminate that statistical distinction. Inspect empirical key inclusion frequencies and overlap instead of testing them against the original independent-request Zipf probabilities.
- Define observed consecutive overlap as `|K_t intersect K_(t-1)| / D`; it is not Jaccard similarity. The first batch has no previous-batch overlap value. Do not assume a particular overlap, including 98%, from the exponent alone.
- Nearby numeric IDs do not imply nearby records. Use measured read costs, grafted chunks, and compaction work to investigate database effects.
- Fixing user updates does not force all internal work to be identical. Compaction, emitted operations, and grafted chunks remain measured outcomes.
- Preserve the original with-replacement Zipf results as a separate request-level study. An exact-overlap generator can be added later as an optional mechanism control with its own schema and rules; it is outside the initial pilot.

## 4. Saved traces and deterministic replay

Save immutable traces separately from measurements:

```text
measurements-rain/
  workloads/skew-reuse/<trace-id>/
    configuration.json
    batches.jsonl
    checksum.sha256
```

`configuration.json` records the schema/generator version, `K`, `D`, `B`, `sampling_method=zipf_weighted_without_replacement`, the exponent, fixed rank mapping, selection seed, value seed, RNG implementation/version, key/value mappings, and restored eligibility between batches. Overlap is an observed result, not an input parameter for this generator.

`batches.jsonl` contains one record per batch, in replay order. Each record stores `batch_index` and the ordered `key_ids` array. Configuration supplies the value seed; values are reconstructed deterministically before measurement.

Proposed canonical mappings:

```text
key   = SHA256(key_id encoded as a big-endian u64)
value = SHA256(fixed ASCII domain "qmdb-reuse-value-v1"
               || value_seed as big-endian u64
               || batch_index as big-endian u64
               || key_id as big-endian u64)
```

The key mapping matches the current canonical keyset scheme. The value domain is a benchmark-data version marker, not a production protocol namespace. Record and test its exact bytes. The batch index changes values for repeated keys across batches. Use separate RNG streams for key selection and request ordering so value-generation changes cannot silently change the key trace.

`checksum.sha256` pins the exact bytes of both the configuration and batch file. Each result manifest also pins these hashes. Validation must check structure and semantics as well as checksums: a correctly checksummed but malformed trace must still be rejected.

Load, validate, resolve key IDs, and prepare values for the entire sequence before starting the replay. Reuse the same prepared trace in both variants and both lifecycle modes. Existing validated keysets and seed snapshots remain the source of database preparation.

Create trace directories without overwriting existing files. Publish a complete validated trace atomically; an incomplete generation attempt must not be accepted as a reusable trace.

## 5. Two lifecycle modes

### A. Unchanged state

Open one independent scratch seed per process run. For every prepared batch:

```text
create batch -> stage writes -> merkleize -> retrieve root -> discard batch
```

Retain the same database instance and its cache across the sequence. Its root and operation bounds must remain unchanged after each discard.

This mode measures reuse at fixed record locations. On the unchurned seed, repeatedly accessing a scattered hot set does not move its active records into fewer historical bitmap chunks. Grafting time may nevertheless change because it includes reads and scheduling as well as hashing. Do not label this mode a measurement of physical record clustering or assume that only journal-read time can change.

### B. Evolving state

Open one independent scratch seed per process run. Replay the same prepared sequence:

```text
create batch -> stage writes -> merkleize -> retrieve root
             -> apply batch -> commit -> next batch
```

Use **commit after every applied batch** as the initial policy. Record commit wall/CPU time separately; exclude it from the Merkleization and application intervals. Commit is a durability operation, not an OS-cache-only flush. It also flushes Merkle nodes without guaranteeing all recovery-related state is persisted. See [journal/authenticated.rs](../../../storage/src/journal/authenticated.rs), [any/db.rs](../../../storage/src/qmdb/any/db.rs), and [current/db.rs](../../../storage/src/qmdb/current/db.rs).

The existing `sync()` operation has stronger persistence/recovery guarantees and is not part of the initial per-batch policy. A buffered sequence without per-batch commit would be a separate, explicitly labeled experiment, not interchangeable data.

After the end-to-end timer stops, verify that the installed root equals that batch's prepared root within the same variant. Use only in-memory root/bounds checks between measured batches. Validate values after the sequence or in separate correctness tests: reading values between batches could warm records for the next batch even when those reads are outside timing. Roots from Any and Current are not expected to equal one another. Any mutation/storage failure terminates that scratch run; do not continue collecting samples from a potentially inconsistent instance.

This mode captures changing active locations and compaction state. High reuse may reduce the number of affected bitmap chunks after migration, but do not promise a fixed 8-20 chunks, equal cache benefits for both variants, or a particular relative-overhead direction.

An optional follow-up can freeze a pre-churned seed and replay speculative batches on it. Comparing this with an unchurned seed requires recording log bounds, floor state, and compaction work; the two snapshots differ in more than record placement alone.

## 6. Measurement boundaries and outputs

### Agreed scope

- Hold the number of distinct user updates fixed in every batch across all main-study skew conditions. The intended question is whether concentrated reuse changes database latency, CPU, and current-state proof maintenance cost at the same update volume. Matching a smaller distinct count only between pairs is insufficient for this study.
The primary result is continuous end-to-end batch latency on evolving state. Retain separate timings for preparation, application, and commit so changes in one phase remain visible. The diagnostic pass explains the preparation phase using the existing Merkleization instrumentation. Deeper internal breakdowns of application and commit are deferred until the whole-phase results justify them.

Here, end-to-end means the database work from starting a prepared batch through durable journal commit. It excludes client/network time, request generation, database startup, and a stronger `sync()` operation.

```mermaid
flowchart LR
    I["Prepare inputs and open seed<br/>Outside timers"] --> P
    subgraph E["Continuous end-to-end wall timer"]
        P["Preparation<br/>Phase timer"] --> A["apply_batch()<br/>Phase timer"]
        A --> C["commit()<br/>Phase timer"]
    end
    C --> V["Root checks and output<br/>Outside timers"]
```

The preparation node contains the existing detailed Merkleization breakdown in the separate diagnostic pass.

### Primary continuous and phase timers

Prepare inputs and open/check the scratch seed before timing. For every evolving-state batch:

```text
START continuous batch wall timer
    START preparation wall/CPU window
        new_batch -> stage prepared writes -> merkleize -> retrieve root
    STOP preparation window; retain that exact prepared batch
    START application wall/CPU window
        apply_batch(prepared_batch)
    STOP application window
    START commit wall/CPU window
        await commit()
    STOP commit window
STOP continuous batch wall timer

Check root/bounds and record the result outside all timers.
Continue with the updated database for the next batch.
```

The continuous wall interval encloses the phase recorders so no database work is omitted between phases. Stop it after the commit phase recorder returns and before correctness checks or serialization. It therefore includes the small cost of phase-clock/CPU-counter calls and transitions. Record that overhead through empty-window diagnostics; do not subtract it or assume phase wall times must sum exactly to the continuous wall time.

For each batch, record:

- **`end_to_end_wall_ns`:** one continuous interval covering preparation, application, and commit in that batch. Report this directly, not by adding independently summarized phase means.
- **`prepare_wall_ns`:** batch creation, staging all `D` prepared writes, Merkleization, and root retrieval. It excludes application and speculative disposal.
- **`apply_wall_ns`:** the `apply_batch()` call on the exact prepared batch.
- **`commit_wall_ns`:** the awaited `commit()` call, measured separately even though it is also inside the continuous interval.
- **Per-phase user and kernel CPU time:** native accounting across all process threads, excluding children. Preserve normalization and precision warnings from the existing accounting helpers. Do not present the sum of phase CPU samples as an independently measured whole-cycle CPU interval.

Commit performs durability work. Its inclusion makes this a latency through durable journal commit; it does not guarantee all recovery-related database state has been persisted. Record `commit_each_batch` and `sync_each_batch=false` in the manifest.

Snapshot cloning/opening, trace I/O and validation, key/value generation, correctness checks, result serialization, and final cleanup stay outside all reported intervals. Prepared-batch disposal is outside the preparation timer in unchanged mode. This is a new, explicitly versioned measurement boundary; existing single-phase CPU measurements include disposal and remain separately labeled.

In unchanged-state mode, measure preparation, stop its recorder, and discard the batch. Report application, commit, and durable end-to-end fields as null or absent, not zero. Do not relabel speculative preparation as durable end-to-end latency.

### Separate Merkleization diagnostic pass

Replay the same trace and lifecycle/commit policy from an independent copy of the same seed with `bench-breakdown` enabled. Call `merkleize_breakdown()` once and retain its prepared batch for application in evolving mode. Reuse the shared replay path so the primary and diagnostic executions have the same lifecycle.

Reuse the existing 11 stage timers:

1. `stage_writes_ns`: batch creation, staging, and root retrieval.
2. `index_probe_ns`: index lookups.
3. `journal_read_ns`: historical-record reads.
4. `op_gen_ns`: mutation classification and operation generation, including ordered maintenance where applicable.
5. `diff_sort_await_ns`: the exposed wait for the diff-sort task.
6. `floor_scan_ns`: compaction-candidate scans.
7. `floor_read_ns`: compaction-candidate reads.
8. `floor_classify_move_ns`: candidate revalidation and movement.
9. `ops_tree_merkleize_ns`: operation-log Merkleization.
10. `current_overlay_ns`: bitmap overlay construction.
11. `current_graft_ns`: graft input reads, hashing, grafted-tree work, and canonical-root computation.

Retain `total_ns` and `unaccounted_ns`. The residual is unaccounted time, not proven runtime or async overhead. These are stage wall times, not stage CPU attribution.

Record all seven structural counters: `existing_locs_read`, `prev_locs_read`, `floor_steps_requested`, `floor_candidates_read`, `floor_ops_moved`, `final_ops_len`, and `dirty_chunks_grafted`.

`dirty_chunks_grafted` includes newly graftable transitions as well as changed historical chunks. Historical journal reads can hit caches and do not measure physical SSD reads. Collect existing cache/read telemetry where supported; otherwise treat cache behavior as an interpretation consistent with the measurements.

Whole-phase application and commit timers remain available in the diagnostic pass. An instrumented continuous interval may also be saved, but must be labeled diagnostic and excluded from the primary latency series. Plot the detailed Merkleization stages against the preparation total from that same diagnostic execution; do not present them as an exact decomposition of the primary run's end-to-end latency.

### Per-batch records and figures

Each record includes trace hash, seed, repeat, variant, lifecycle mode, measurement pass, batch index, Zipf weight exponent, observed overlap, submitted/distinct update counts, continuous latency where applicable, phase wall/CPU samples, precision warnings, applicable counters, prepared root, and operation/floor bounds.

Produce three views: primary end-to-end latency by batch index; primary phase timings and CPU; and diagnostic preparation-stage timings and structural counters by batch index. Label the measurement pass and commit policy in each figure. Plot generation and aggregation occur after replay.

## 7. Result organization and analysis

```text
measurements-rain/
  experiments/skew-reuse/
    README.md
    generate.sh
    run.sh
    plot.py
  results/skew-reuse/<run-id>/
    manifest.json
    command.txt
    output.log
    any_unordered_btree/
      configuration.json
      samples.jsonl
      summary.json
    current_ordered/
      configuration.json
      samples.jsonl
      summary.json
    comparison.json
    summary.csv
    figures/
```

The run ID identifies lifecycle mode, measurement pass, weight exponent, trace seed, and process repeat. The manifest pins code revision/dirty state, trace hashes, seed identity/root, storage descriptor, machine/runtime/compiler, instrumentation features, actual batch count, cache and commit policies, and timing boundaries. Each variant gets an independent scratch snapshot; saved masters remain immutable.

Retain Commonware caches across batches after initialization and use the same initial cache policy for all cases. Record that the OS page cache is not cleared; do not call these cold-SSD experiments. Alternate variant order across process repeats and rotate exponent-condition order so concentration does not always increase with elapsed experiment time.

Report continuous end-to-end latency through commit, preparation/application/commit wall times and CPU consumption, Current-versus-Any gaps for both end-to-end and preparation latency, and structural trajectories by batch index. Keep primary and diagnostic timing series visibly separate. Use run-level summaries and variability across trace seeds/process repeats; consecutive batches in one process are dependent observations, not independent process repeats. Any steady-state slice must be explicit and justified by the trajectories.

At the proposed `B=100`, the first primary pilot would contain `2 exponents * 1 lifecycle mode * 2 variants * 1 trace seed * 3 process repeats = 12 process runs`, or 1,200 batches and 240,000 user updates overall. Each run performs 20,000 updates, half the update events in the earlier 20-batch/2,000-write candidate, but commits five times as many batches. Total time is not guaranteed to fall: first measure trace generation, database preparation, and each phase in a calibration run. Budget diagnostic and unchanged-state passes separately. With 200-write batches, retain CPU-resolution warnings for short phases and avoid false precision.

## 8. Planned code changes: reuse existing infrastructure

Extend the existing `qmdb_cpu` and `qmdb_breakdown` executables with explicit sequence-replay modes. A separate `qmdb_reuse` bench target and a second standalone runner are not needed for the initial implementation. Primary builds continue to require `test-traits`; diagnostic builds additionally enable `bench-breakdown`.

### Reuse directly

- [DbAny and batch traits](../../../storage/src/qmdb/any/traits.rs) already expose the batch, apply, persistence, root, and read operations needed by both variants. There is no identified storage-API incompatibility requiring changes to production QMDB.
- [snapshots.rs](../../../storage/src/qmdb/benches/snapshots.rs) supplies validated immutable masters, isolated scratch preparation, initial-state checks, and provenance.
- [merkleize_config.rs](../../../storage/src/qmdb/benches/merkleize_config.rs) supplies the matched storage/cache/thread descriptor. Use it rather than copying configuration from a different benchmark.
- [common.rs](../../../storage/src/qmdb/benches/common.rs) supplies canonical key handling, variant types, and prepared-write staging.
- [bench/src/cpu.rs](../../../bench/src/cpu.rs) supplies native measurement, normalization, and CPU/wall samples. Reuse the `Recorder`/`Native` interface in [cpu_workload.rs](../../../storage/src/qmdb/benches/cpu_workload.rs), rather than implementing another CPU clock.
- Existing `merkleize_breakdown()` and `MerkleizeBreakdown` supply the diagnostic stages and counters. No second set of production instrumentation is proposed.
- Existing manifest/archiving helpers should supply common environment provenance. New wrappers should orchestrate trace cases and add trace-specific metadata, rather than duplicate those helpers.

### Extend existing entry points

- `storage/src/qmdb/benches/cpu.rs`: add a replay command path with continuous end-to-end wall timing and native per-phase measurements over a saved sequence, retaining the existing single-phase CLI and behavior.
- `storage/src/qmdb/benches/breakdown.rs`: add a replay path that retains the prepared batch and database for the separate Merkleization diagnostic pass. The current single-batch harness returns counters/root and drops the database; the new path must support sequence continuation.
- `storage/src/qmdb/benches/cpu_workload.rs`: add one shared sequential execution path used by both replay entry points. Place the continuous wall timer around all phase windows. Keep preparation measurement replaceable between primary and instrumented passes while sharing application, persistence policy, batch progression, and correctness checks. Reuse the same sequence path for unchanged and evolving modes.
- `measurements-rain/scripts/run-cpu-telemetry.sh`: add replay-specific argument handling or delegate to a thin replay wrapper while preserving the existing CLI, output protection, and environment recording.

The exact replay CLI syntax is an implementation detail to settle during the small smoke implementation. It must be unambiguous with the old `--phase merkleize|apply` interface and recorded verbatim in `command.txt`.

Do not implement a sequence by calling the existing single-phase `measure()` twice. Its Merkleization branch discards the prepared batch; its application branch prepares another one outside timing. Sequence replay must Merkleize once, retain that exact prepared batch, and either discard or apply it according to the lifecycle policy.

### Necessary new components

- `storage/src/qmdb/benches/reuse_trace.rs`: the saved-trace format, distinct-key workload generation, semantic validation, deterministic reconstruction, and checksums. These capabilities do not exist in the old random generator.
- `storage/tests/qmdb_reuse_trace.rs`: focused generator and trace-validation tests.
- `storage/tests/qmdb_reuse_workload.rs`: small deterministic-runtime tests for sequence state and phase boundaries.
- `measurements-rain/experiments/skew-reuse/`: thin orchestration, usage documentation, and sequence-specific aggregation/plots. Reuse existing compatible summary/statistics and plotting utilities rather than copying whole scripts.

### Why the older lifecycle benchmarks are references, not drop-in runners

[generate.rs](../../../storage/src/qmdb/benches/generate.rs) and [scale.rs](../../../storage/src/qmdb/benches/scale.rs) already use [gen_random_kv](../../../storage/src/qmdb/benches/common.rs) to execute mutation, Merkleization, application, and commit in sequence. Their lifecycle establishes that the required database calls already compose.

However, `gen_random_kv` combines seeding with generated random writes/deletes, uses probabilistic churn-batch commit boundaries, allows repeated keys, and has no saved-trace or per-phase measurement interface. The `generate` benchmark reports an aggregate duration including input generation/seeding. The `scale` runner's current dispatch uses different Any/MMR/index configurations from this study. Neither can satisfy the new experiment by changing only a batch-size flag.

Preserve those benchmarks' existing semantics. Reuse their execution pattern and the underlying APIs, and add only the missing prepared-trace sequence behavior to the existing measurement infrastructure. Extract a shared helper when it removes real duplication; avoid a broad generic benchmark framework or changes to unrelated callers merely to unify superficially similar loops.

Current implementation references:

- [merkleize.rs](../../../storage/src/qmdb/benches/merkleize.rs): current timer and discard behavior.
- [cpu_workload.rs](../../../storage/src/qmdb/benches/cpu_workload.rs): native phase accounting pattern.
- [snapshots.rs](../../../storage/src/qmdb/benches/snapshots.rs): validated scratch seeds and provenance.
- [breakdown.rs](../../../storage/src/qmdb/benches/breakdown.rs): instrumented measurements and counter serialization.
- [MerkleizeBreakdown](../../../storage/src/qmdb/breakdown.rs): existing stage/counter definitions.

The earlier Zipf runner remains a separate study. Any correction to its documentation should state that lower work and locality are combined, rather than replacing its historical numbers with new results.

## 9. Validation and acceptance criteria

### Trace validation

- Deterministic replay, recorded generator/version, and verified byte checksums.
- Exactly `B` consecutive batch indices; exactly `D` request IDs per batch.
- Exactly `D` distinct IDs, all within the validated existing-key range.
- Compute observed overlap for consecutive pairs; no overlap value on batch 0. Do not reject a valid weighted trace for failing to match a prescribed percentage.
- Restore eligibility between batches, including keys absent from intermediate batches. Do not enforce the old exact-overlap candidate's no-return rule.
- Check uniform-without-replacement behavior at `s=0` and weighted selection against small-population reference probabilities. Do not compare unique-set inclusion probabilities with independent Zipf request frequencies.
- Cover repeated keys across batches, one-batch traces, `D=1`, `D=K`, invalid exponents, insufficient per-batch populations, overflow, invalid IDs, malformed/truncated files, incorrect counts, and valid-checksum semantic corruption.
- Identical prepared keys/values/order across variants; deterministic changing values for a key reused across batches.

### Runner validation

- Small deterministic-runtime databases confirm unchanged roots/bounds after discard.
- Evolving replay matches a reference key-value map and has the correct root after each application within each variant.
- Fixed-state mode performs zero applications/commits; evolving mode performs exactly `B` applications and commits under the initial policy.
- Timing-boundary tests verify that setup, value generation, validation, serialization, and the other lifecycle phases are excluded from each phase's interval.
- Continuous-boundary tests verify that the evolving-state interval contains all three phases, awaits commit, and stops before result checks/serialization. Every successful evolving run emits exactly `B` continuous-latency records; unchanged-state runs emit no durable end-to-end samples.
- Verify that the prepared batch is Merkleized once and then passed to application. The primary and diagnostic paths must not prepare a second batch to obtain a different measurement.
- Validate logical key/value contents after replay or in separate correctness tests, avoiding value reads that would warm the next measured batch. Between-batch checks use only in-memory root/bounds information.
- Diagnostic output contains all existing Merkleization stage timers and seven structural counters. It identifies application and commit as whole-phase timings and keeps instrumented end-to-end samples out of primary summaries.
- Primary and diagnostic runs agree on logical final state for the same lifecycle/trace; their timings are not required to match.
- Output refuses existing destinations, retains failure status/provenance, and does not accept incomplete runs as successful results.
- Existing `qmdb_cpu` single-phase and `qmdb_breakdown` single-batch commands retain their CLI, schemas, and timing boundaries. Sequence replay uses explicitly identified new outputs; legacy CPU measurements that include batch disposal are not silently redefined.

### Execution order after review

The [implementation plan](10-controlled-skew-key-reuse-implementation-plan.md) describes files, dependencies, and completion checks for each step:

1. Implement the saved trace format, weighted sampler, semantic validation, and focused tests.
2. Add shared sequence execution and prove the continuous/phase timing boundaries on small databases.
3. Extend `qmdb_cpu` with primary replay while retaining existing commands and result contracts.
4. Connect `qmdb_breakdown` to the same sequence logic and existing preparation instrumentation.
5. Add thin orchestration, provenance checks, paired aggregation, and figures.
6. After authorization to execute, smoke-test and calibrate the 1M-key/200-write configuration before scheduling remaining pilot repeats.

Acceptance means the new experiment can distinguish a change in user-update count from changes in reuse and evolving database work. It does not require a speedup, lower relative overhead, or fewer grafted chunks; those remain empirical outcomes.

## 10. Review decisions

### Agreed scope

- Use 1 million seeded keys and 200 distinct overwrites in each batch of the revised skew study.
- Use Zipf weights to select each distinct write set, restore key eligibility between batches, and measure overlap as an outcome. Preserve the fixed distinct update count across every skew condition.
- Use this weighted selection without replacement for the initial results, accepting that the output frequencies differ from ordinary independent Zipf requests. The initial experiment does not redistribute a pre-sampled request stream into a variable number of batches.
- Measure the full evolving-state batch through `commit()` with one continuous wall interval.
- Preserve separate preparation, `apply_batch()`, and `commit()` phase wall/CPU measurements.
- Focus detailed internal instrumentation on Merkleization preparation using the existing timers and counters. Defer internal application/commit breakdowns until phase measurements justify them.
- Extend existing benchmark entry points and share sequence logic. Preserve the current single-phase commands and their timing contracts.
- Implementation was authorized on December 4, 2026. Steps 1-5 are implemented; see the implementation plan for checks and remaining calibration.

### Pilot defaults and later coverage

- **Pilot defaults:** the implementation plan uses exactly 100 batches per run, exponents 0 and 2, seed 99, three process repeats, and evolving state first. These defaults were authorized for implementation; every compared condition uses the same batch count.
- **Diagnostic coverage and later controls:** a proposed first diagnostic pass runs each exponent/variant once, adding four runs. Unchanged-state controls and more trace seeds/exponents remain separately budgeted expansions. Review this coverage with the pilot before implementation; no broad matrix is automatically scheduled.

The user authorized implementation with these defaults on December 4, 2026. Small correctness and CLI smoke checks have passed. Runtime estimates still require the 1M-key calibration; the full pilot has not run.

### Rejected alternative

The matched ordinary-Zipf/remapped-control design was rejected for the main experiment. It would equalize duplicate patterns and distinct counts within each comparison pair, but those counts could still shrink as the Zipf exponent increases. The user requires the same distinct update count across batches and skew conditions. Preserve the original request-level Zipf results as historical context; do not use that paired-control option as the main correction.
