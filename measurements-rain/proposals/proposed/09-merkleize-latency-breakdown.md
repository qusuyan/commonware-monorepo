# Proposal 09: In-Depth `merkleize()` Latency Breakdown & Stage Attribution

- **Proposal ID:** PROP-09
- **Status:** Proposed
- **Author:** Rain Sun
- **Created:** 2026-11-11
- **Target Files:**
  - [`storage/src/qmdb/any/batch.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/any/batch.rs)
  - [`storage/src/qmdb/current/batch.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/current/batch.rs)
  - [`storage/src/qmdb/benches/breakdown.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/benches/breakdown.rs) *(new)*
  - [`storage/Cargo.toml`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/Cargo.toml)
  - [`measurements-rain/experiments/breakdown/run.sh`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/experiments/breakdown/run.sh) *(new)*
  - [`measurements-rain/experiments/breakdown/plot.py`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/experiments/breakdown/plot.py) *(new)*

---

## 1. Problem Statement & Motivation

In the controlled write-type experiment ([`write-type/20261104T221033Z-u2000-r1`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/results/write-type/20261104T221033Z-u2000-r1/comparison.json); $K = 4\text{M}$ seeded keys, $u = 2,000$ write calls per batch, fixed 32-byte keys/values, MMB), we observed an unexpected **$\sim 6.9\times$ to $8.6\times$ latency gap** between **Insert (new write)** and **Overwrite/Delete** in `any::unordered_btree`, while `current::ordered` showed no speedup on inserts (in fact, running $13.2\%$ slower than overwrites):

| Configuration ($K=4\text{M}, u=2000$) | Overwrite (ms) | Delete (ms) | Insert (ms) | Insert vs. Overwrite |
| :--- | :---: | :---: | :---: | :---: |
| `any::unordered_btree::fixed::mmb` (`221033Z`, complete) | $7.77$ | $8.01$ | **$1.13$** | **$-85.4\%$ ($\sim 6.9\times$ faster)** |
| `current::ordered::fixed::mmb chunk=32` (`221033Z`, complete) | $10.76$ | $14.68$ | $12.19$ | $+13.2\%$ |
| `any::unordered_btree::fixed::mmb` (`192747Z`, exited 2) | $9.90$ | $8.03$ | **$1.15$** | **$-88.4\%$ ($\sim 8.6\times$ faster)** |

*(Note: An earlier run [`write-type/20261104T192747Z-u2000-r1`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/results/write-type/20261104T192747Z-u2000-r1/summary.csv) exited with status 2 during plotting; rerun `221033Z` confirmed the findings with full pairwise comparison JSON.)*

### Corroborating Empirical Evidence in Existing Results

1. **The Page Cache Cliff ([`db-scale/20261104T221915Z`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/results/db-scale/20261104T221915Z)):**
   Commonware's shared user-space page cache is configured to 64 MiB (`CACHE_PAGES = 16,384` $\times$ `4096` B).
   - At $K=1\text{M}$, the log fits in cache and `any_unordered_btree` overwrite takes **$1.43\text{ ms}$**.
   - At $K=4\text{M}$, the log blob is **$260.8\text{ MB}$** ($249\text{M}$ on disk, >4x cache size), and overwrite jumps to **$7.77\text{ ms}$** ($10.78\text{ ms}$ at $K=10\text{M}$).
2. **Kernel CPU Dominance on Overwrites ([`cpu-anchor-merkleize-any-k4m-u2k`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/results/cpu-anchor-merkleize-any-k4m-u2k/cpu/summary.json)):**
   For `any_unordered_btree` overwrite at $K=4\text{M}$, mean `wall_ns` is $7.65\text{ ms}$, `user_cpu_ns` is $9.43\text{ ms}$, and **`system_cpu_ns` is $15.57\text{ ms}$** (~62% of total CPU across 3.25 cores, with $2,153$ involuntary context switches). This points directly to scattered `pread` syscalls / OS page-cache misses when Commonware's cache misses.
3. **Locality Collapse on Skew ([`skew/20261104T221539Z`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/results/skew/20261104T221539Z)):**
   Under Zipf $s=2.0$ overwrites ($K=4\text{M}, u=2,000$), `any_unordered_btree` latency drops to **$0.85\text{ ms}$** because deduplication collapses historical reads, compaction steps, and cache misses.

### Why Existing Tooling Cannot Explain This Gap Empirically

1. **`merkleize.rs` (Criterion):** Times `new_batch() -> write() -> merkleize() -> root()` as a single opaque wall-clock block.
2. **`qmdb_cpu` (`run-cpu-telemetry.sh`):** Captures process-wide `getrusage` counters (`user_cpu_ns`, `system_cpu_ns`, context switches, page faults) across the entire batch, without internal phase attribution.
3. **`components.rs` (`qmdb_components`):** Benchmarks isolated, synthetic in-memory CPU primitives (1,024-item leaf hashing, `Mem` tree construction, bitmap toggles, grafted hashing). It deliberately omits B-Tree snapshot probes, journal disk/page-cache reads, compaction floor raising, and ordered predecessor resolution.

We need an **empirical, end-to-end stage breakdown** inside actual `merkleize()` executions against the 4M-key database snapshots to measure exactly how many microseconds and what percentage of total latency each internal phase consumes.

---

## 2. Hypothesized Root Causes to Quantify

Code inspection of [`any/batch.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/any/batch.rs) and [`current/batch.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/current/batch.rs) points to three structural asymmetries that this breakdown will measure directly:

1. **Zero Historical Journal Reads (`gather_existing_locations` & `read_ops`):**
   - On `Insert`, none of the $2,000$ fresh keys exist in `db.snapshot`. `gather_existing_locations` returns an empty `Vec`, so `read_ops(&locations, &[], &db.log)` returns immediately with **0 journal reads** and **0 deserializations**.
   - On `Overwrite` / `Delete`, all $2,000$ keys exist at scattered log positions across $4\text{M}$ entries, forcing unsorted batched journal reads across page-cache/disk sections.
2. **Inactivity Floor-Raise Bypass (`user_steps = 0` in `creates`):**
   - In `merkleize_with_floor_scan` (`Unordered` and `Ordered`), `emit()` increments `user_steps += 1` for existing-key updates/deletes, whereas the `creates` loop does **not** increment `user_steps`.
   - In `finish()`, `total_steps = user_steps + 1`. Thus, pure inserts execute `total_steps = 1` (advancing the floor by at most 1 active op for the previous commit), whereas pure overwrites execute `total_steps = 2001`—forcing 2,001 candidate bitmap scans, log reads (`read_ops_sharded`), classifications, and op moves to the tip (roughly doubling the final Merkleized batch from ~2,001 to ~4,001 leaves).
   - This design is an intentional QMDB invariant (`any/batch.rs:1649`: *"Fresh-key creates never consume a step"*): floor raising is calibrated to keep pace with *newly inactivated* operations. Overwrites and deletes inactivate 1 prior operation, whereas fresh creates inactivate 0 prior operations (only the prior `CommitFloor` is retired, hence `+1`).
3. **`current::ordered` Exclusion-Proof & Grafting Tax:**
   - Every insert in `current::ordered` executes ordered predecessor resolution (`prev_translated_key`), reads historical predecessor records (`read_ops`), and rewrites $K_{\text{prev}}$'s `next_key`.
   - Because predecessor updates increment `user_steps += 1` (~2,000 steps), the floor raise advances by another ~2,001 steps, submitting **~6,002 total ops** to `db.log.merkleize()` (~2,000 creates + ~2,000 predecessor rewrites + ~2,001 moved ops + 1 CommitFloor), roughly 3x `any` insert's 2,002 ops.
   - In addition, invalidating historical predecessor locations flips bits $1 \to 0$ in the activity bitmap, dirtying historical chunks and forcing `compute_current_layer` to re-read covering $h=8$ ops-tree nodes (`read_graft_inputs`) and re-graft ~4,000 dirty chunks.

---

## 3. Proposed Technical Design

### A. Feature-Gated Stage Instrumentation (`MerkleizeBreakdown`)

To guarantee zero overhead in production and untouched Criterion macro-benchmarks, instrumentation will be gated behind a Cargo feature flag (`bench-breakdown = []` in `storage/Cargo.toml`).

> [!IMPORTANT]
> **Async Task-Migration Safety**
> Tokio runtimes in Commonware use `tokio_worker_threads: 2`. Using `std::thread_local!` causes silent timing loss when futures migrate across worker threads over `.await` boundaries (`read_ops`, `db.log.merkleize`, `read_graft_inputs`). We pass `Option<&mut MerkleizeBreakdown>` directly through internal calls (or use `tokio::task_local!`), ensuring 100% thread-safe accounting and zero runtime overhead when `bench-breakdown` is absent.

#### Measured Stages & Exact Code Boundaries

We decompose the batch execution into 11 mutually exclusive timing buckets (plus `unaccounted_ns` as an instrumentation sanity check) and 7 structural counters:

```rust
#[derive(Clone, Copy, Debug, Default, serde::Serialize, serde::Deserialize)]
pub struct MerkleizeBreakdown {
    // --- Wall-clock stage durations (nanoseconds) ---
    pub stage_writes_ns: u64,          // new_batch + stage_prepared_writes + root()
    pub index_probe_ns: u64,           // snapshot.get probes + ordered prev_translated_key lookups
    pub journal_read_ns: u64,          // read_ops for mutations + prev_locations
    pub op_gen_ns: u64,                // emit/creates/rewrites + diff vec prep
    pub diff_sort_await_ns: u64,       // diff_sort await duration inside finish()
    pub floor_scan_ns: u64,            // fill_candidates bitmap scan inside finish()
    pub floor_read_ns: u64,            // read_ops_sharded candidate ops read
    pub floor_classify_move_ns: u64,   // parallel candidate classification + move-to-tip loop
    pub ops_tree_merkleize_ns: u64,    // db.inactive_peaks + db.log.merkleize() + diff_merge await
    pub current_overlay_ns: u64,       // current::build_chunk_overlay (0 for any)
    pub current_graft_ns: u64,         // read_graft_inputs + graft hashing + root (0 for any)
    pub total_ns: u64,                 // total timed iteration wall time
    pub unaccounted_ns: u64,           // total_ns - sum(stages)

    // --- Structural operation counters (per batch) ---
    pub existing_locs_read: u64,       // gather_existing_locations count
    pub prev_locs_read: u64,           // prev_locations count (ordered only)
    pub floor_steps_requested: u64,    // total_steps in finish()
    pub floor_candidates_read: u64,    // candidates read in floor raise
    pub floor_ops_moved: u64,          // ops moved to tip
    pub final_ops_len: u64,            // total ops submitted to db.log.merkleize()
    pub dirty_chunks_grafted: u64,     // chunk_indices_to_update.len() (0 for any)
}
```

#### Instrumentation Mapping in Source

1. **In `storage/src/qmdb/any/batch.rs`:**
   - **Unordered (`merkleize_with_floor_scan`, ~lines 2015–2182):**
     - Wrap `gather_existing_locations` $\rightarrow$ `index_probe_ns`.
     - Wrap `read_ops` $\rightarrow$ `journal_read_ns`, recording `existing_locs_read`.
     - Wrap `emit` / `creates` loops $\rightarrow$ `op_gen_ns`.
   - **Ordered (`merkleize_with_floor_scan`, ~lines 2231–2606):**
     - Pass 1: wrap `gather_existing_locations` $\rightarrow$ `index_probe_ns`, `read_ops` $\rightarrow$ `journal_read_ns` (`existing_locs_read`).
     - Pass 2: wrap `prev_translated_key` $\rightarrow$ `index_probe_ns`, `read_ops(&prev_locations)` $\rightarrow$ `journal_read_ns` (`prev_locs_read`).
     - Candidate sorting & predecessor rewrites $\rightarrow$ `op_gen_ns`.
   - **Shared `finish()` (~lines 1014–1330):**
     - Record `floor_steps_requested = total_steps`.
     - Inside the `while moved < total_steps` floor-raise loop:
       - Wrap `fill_candidates(...)` $\rightarrow$ `floor_scan_ns`.
       - Wrap `read_ops_sharded(...)` $\rightarrow$ `floor_read_ns`, accumulating `floor_candidates_read`.
       - Wrap `diff_sort.await` $\rightarrow$ `diff_sort_await_ns` (it is awaited at line 1145 before classification, or at line 1275 if read candidates are empty).
       - Wrap candidate classification + apply-to-tip loop $\rightarrow$ `floor_classify_move_ns`, recording `floor_ops_moved`.
     - Wrap `db.inactive_peaks` + `db.log.merkleize(...)` + `diff_merge.await` $\rightarrow$ `ops_tree_merkleize_ns`, recording `final_ops_len`.

2. **In `storage/src/qmdb/current/batch.rs`:**
   - **`compute_current_layer` (~lines 750–906):**
     - `inner.merkleize_with_floor_scan(...)` populates the `any`-layer timings and counters above.
     - Wrap `build_chunk_overlay(...)` $\rightarrow$ `current_overlay_ns`.
     - Wrap `read_graft_inputs(...)`, `graft_chunk_digests`, `grafted_batch.merkleize(...)`, and `compute_db_root(...)` $\rightarrow$ `current_graft_ns`, recording `dirty_chunks_grafted = chunk_indices_to_update.len() as u64`.

---

### B. Breakdown Benchmark Executable (`qmdb_breakdown`)

Create a standalone binary/benchmark target [`storage/src/qmdb/benches/breakdown.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/benches/breakdown.rs) (following the pattern of [`cpu.rs`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/benches/cpu.rs) rather than Criterion, so every iteration emits exact per-stage distributions without Criterion loop black-boxing):

- **Targeted Scope (Option A):**
  `--variant <any_unordered_btree|current_ordered> --keys 4000000 --updates 2000 --write-type <overwrite|insert|delete> --samples 10 [--skew 0] --output <DIR>`
  *(Note: Scoped strictly to the two variants with existing 4M master snapshots in `storage-seeds/`. `current_unordered_btree` is deferred to Phase 2 to avoid touching `snapshots.rs` or generating new master seeds.)*
- **Snapshot Reuse:**
  Uses [`snapshots::prepare`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/storage/src/qmdb/benches/snapshots.rs#L422) (APFS `clonefile` CoW) against the pre-seeded $4\text{M}$-key masters in `measurements-rain/storage-seeds/` (`s=true`, MMB, fixed 32-byte keys/values, warm retained page cache).
- **Timing Scope:**
  `stage_writes_ns` measures `batch = db.new_batch()` + `stage_prepared_writes` + `merkleized.root()`. `merkleize()` internal stages are measured within `batch.merkleize(db, None)`.
- **Outputs (`<DIR>`):**
  - `samples.ndjson`: One JSON record per sample containing all 11 stage durations (ns), `unaccounted_ns`, and all 7 structural counters.
  - `summary.json` / `summary.csv`: Per-stage mean, median, p95, min, max, standard deviation, and `% of total_ns`.

---

### C. Controlled `user_steps` Verification Experiment

To isolate how much of `any::unordered_btree`'s $8.6\times$ insert speedup comes from **zero journal reads** vs. the **floor-raise bypass (`user_steps = 0`)**:

1. Run the standard breakdown (`creates` does *not* increment `user_steps`) to establish the baseline split across the stages.
2. Add an experimental diagnostic toggle (e.g., `QMDB_BREAKDOWN_CHARGE_CREATE_STEPS=1` gated behind `bench-breakdown`) that sets `user_steps += 1` in the `creates` loop of `merkleize_with_floor_scan`.
3. Re-run `any_unordered_btree` with `WriteType::Insert` ($K=4\text{M}, u=2,000$). Comparing `charge=0` vs `charge=1` cleanly partitions the insert savings into:
   - **Savings from skipping initial key reads (`read_ops`)**: difference between `Overwrite` and `Insert (charge=1)`.
   - **Savings from skipping compaction floor-raise work (`floor_scan + floor_read + floor_move + 2x tree`)**: difference between `Insert (charge=1)` and `Insert (charge=0)`.

*(Note: Consult upstream/mentor intent on whether omitting `user_steps += 1` on `creates` is deliberate—because inserts append net-new live keys to the log rather than creating inactive/dead entries that increase the stale-to-active ratio—before considering any functional change to QMDB itself.)*

---

### D. Experiment Runner & Stacked Bar Visualization

Create [`measurements-rain/experiments/breakdown/`](file:///Users/rains/rainworkspace/UWMadison/cs698/commonware-monorepo/measurements-rain/experiments/breakdown):

1. **`run.sh`:**
   - Runs `qmdb_breakdown` (built with `--features test-traits,bench-breakdown`) across the matrix:
     - Variants (Option A): `any_unordered_btree`, `current_ordered`.
     - Write types: `overwrite`, `insert`, `delete`.
     - Scale: $K=4\text{M}, u=2,000$, 10 samples.
   - Archives manifests, `command.txt`, raw `samples.ndjson`, and aggregated `summary.csv` under `measurements-rain/results/breakdown/<run-id>/`.
2. **`plot.py`:**
   - Renders a **stacked bar chart** (`breakdown-merkleize.png` / `.pdf`) comparing configurations and write types side by side, grouping the sub-stages into clear visual bands:
     - **Stage Writes** (`stage_writes_ns`)
     - **Index Probes** (`index_probe_ns`)
     - **Historical Journal Reads** (`journal_read_ns`)
     - **Op Gen & Predecessor Maintenance** (`op_gen_ns`)
     - **Diff Sort Wait** (`diff_sort_await_ns`)
     - **Compaction Floor Raise** (`floor_scan_ns + floor_read_ns + floor_classify_move_ns`)
     - **Ops Merkle Tree Build** (`ops_tree_merkleize_ns`)
     - **Current Layer Bitmap & Grafting** (`current_overlay_ns + current_graft_ns`)
   - Overlays structural counter annotations (`existing_locs_read`, `prev_locs_read`, `floor_steps`, `moved`, `leaves`, `dirty_chunks`).

---

## 4. Validation & Correctness Guardrails

1. **Additive Closure Check:** Assert in unit/integration tests (`storage/tests/qmdb_breakdown.rs`) that `sum(stage_ns) <= total_ns` and `unaccounted_ns / total_ns < 5%` across both `any` and `current`.
2. **Counter Invariants:** Verify deterministically on small seeds ($K = 1,000, u = 100$):
   - `any` pure `Insert`: `existing_locs_read == 0`, `prev_locs_read == 0`, `floor_steps_requested == 1`, `floor_ops_moved <= 1`, `dirty_chunks_grafted == 0`.
   - `any` pure `Overwrite`: `existing_locs_read == unique_keys_written`, `prev_locs_read == 0`, `floor_steps_requested == unique_keys_written + 1`, `dirty_chunks_grafted == 0`.
   - `current::ordered` pure `Insert`: `existing_locs_read == 0`, `prev_locs_read > 0`, `floor_steps_requested > 1`, `dirty_chunks_grafted > 0`.
3. **Zero Upstream & `qmdb_cpu` Regression:**
   - When `bench-breakdown` is disabled, `cargo test -p commonware-storage` and `qmdb_cpu` Criterion/native benchmarks compile with zero extra branches or timer calls.
   - `bench-breakdown` is never included in `default`, `test-traits`, or `test-utils`.
   - `snapshots.rs` remains unmodified, preserving SHA-256 source hashes for `cpu-matrix-common.sh`.

---

## 5. Execution Checklist

- [ ] **Step 1:** Add `bench-breakdown` feature and `MerkleizeBreakdown` collector struct (`storage/Cargo.toml`, `storage/src/qmdb/breakdown.rs`).
- [ ] **Step 2:** Instrument `any/batch.rs` (`Unordered` + `Ordered` + `finish`) and `current/batch.rs` (`compute_current_layer`).
- [ ] **Step 3:** Add unit/integration verification test `storage/tests/qmdb_breakdown.rs`.
- [ ] **Step 4:** Implement `storage/src/qmdb/benches/breakdown.rs` reusing `snapshots::prepare` (Option A: `any_unordered_btree` and `current_ordered`).
- [ ] **Step 5:** Add `measurements-rain/experiments/breakdown/{README.md,run.sh,plot.py}` and run the $K=4\text{M}, u=2,000$ sweep.
- [ ] **Step 6:** Run the `user_steps` attribution check (`charge=0` vs `charge=1`) and document empirical findings in `measurements-rain/todos.md`.
