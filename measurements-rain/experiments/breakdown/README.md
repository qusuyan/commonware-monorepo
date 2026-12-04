# QMDB Latency Breakdown Experiment

This experiment instruments QMDB batch merkleization to break down the wall-clock execution time into 11 fine-grained stages and measure 7 structural counters.

## Background & Objective
Prior benchmarks (`write-type/20261104T221033Z-u2000-r1`) revealed a striking discrepancy:
- `any_unordered_btree` Insert is **~6.9x–8.6x faster** than Overwrite (~1.13 ms vs. ~7.77–9.90 ms).
- `current_ordered` Insert remains high (~12.19 ms vs. 10.76 ms Overwrite).

This experiment validates the two primary root causes:
1. **Zero Journal Reads:** Pure insert mutations do not exist in the snapshot, bypassing `read_ops` and saving ~2,000 cold random reads across the log.
2. **Floor-Raise Inactivity Bypass:** Net-new creates do not increment `user_steps` (`user_steps == 0`), bypassing compaction floor raising and halving the number of operations submitted to the ops Merkle tree (~2,002 ops vs. ~4,002 ops on overwrite).
3. **Predecessor Maintenance & Grafting in `current::ordered`:** Inserts in `current::ordered` resolve predecessors, perform historical reads, update predecessor `next_key` pointers (which increments `user_steps` by ~2,000, advancing the floor by ~2,001 steps and producing ~6,002 ops), dirtying historical chunks and requiring upper-tree grafting.

## Measured Stages
1. `stage_writes_ns`: `db.new_batch()` + `stage_prepared_writes` + `batch.root()`
2. `index_probe_ns`: `gather_existing_locations` snapshot probes + ordered `prev_translated_key` lookups
3. `journal_read_ns`: `read_ops` historical journal reads
4. `op_gen_ns`: mutation classification, diff generation, creates, and predecessor rewrites
5. `diff_sort_await_ns`: `diff_sort.await` duration inside `finish()`
6. `floor_scan_ns`: `fill_candidates` bitmap scan inside `finish()`
7. `floor_read_ns`: `read_ops_sharded` candidate ops read
8. `floor_classify_move_ns`: parallel candidate classification and move-to-tip loop
9. `ops_tree_merkleize_ns`: `inactive_peaks` + `db.log.merkleize` + `diff_merge.await`
10. `current_overlay_ns`: `build_chunk_overlay` (0 for any)
11. `current_graft_ns`: `read_graft_inputs` + `graft_chunk_digests` + `grafted_batch.merkleize` + `compute_db_root` (0 for any)
- `total_ns`: Total timed batch wall-clock time
- `unaccounted_ns`: `total_ns.saturating_sub(accounted_ns)`

## Structural Counters
1. `existing_locs_read`: Count of existing mutation keys found in snapshot
2. `prev_locs_read`: Count of predecessor locations read (ordered only)
3. `floor_steps_requested`: Target floor steps requested (`total_steps = user_steps + 1`)
4. `floor_candidates_read`: Candidates read from disk during floor raise
5. `floor_ops_moved`: Ops moved to tip
6. `final_ops_len`: Total ops submitted to `db.log.merkleize()`
7. `dirty_chunks_grafted`: Number of dirty chunks grafted into current layer

## Experiment Runners & Usage

The breakdown framework provides 4 dedicated runner scripts covering each evaluation dimension:

### 1. Write-Type Breakdown (`run-write-type.sh`)
Compares `overwrite`, `insert`, and `delete` across `any_unordered_btree` and `current_ordered` at fixed $K=4\text{M}, u=2,000$.
```bash
./run-write-type.sh
```
Outputs: `breakdown-merkleize-production.png`, `breakdown-segments-grid-production.png`, `comparison.csv`.

### 2. Write-Size Breakdown Sweep (`run-writesize.sh`)
Sweeps batch update count $u \in [200, 10000]$ at fixed $K=4\text{M}$ to measure how I/O, tree hashing, and compaction scale with batch size.
```bash
./run-writesize.sh [optional_updates_list...]
# Example: ./run-writesize.sh 200 1000 2000 5000 10000
```
Outputs: `breakdown_writesize_stacked.png`, `sweep_summary.csv`, `sweep_summary.json`.

### 3. Database Scale Breakdown Sweep (`run-db-scale.sh`)
Sweeps total seeded keys $K \in [1\text{M}, 10\text{M}]$ at fixed $u=2,000$ to measure how scattered journal reads and index lookups scale with database size.
```bash
./run-db-scale.sh [optional_keys_list...]
# Example: ./run-db-scale.sh 1000000 4000000 10000000
```
Outputs: `breakdown_db_scale_stacked.png`, `sweep_summary.csv`, `sweep_summary.json`.

### 4. Access Skew Breakdown Sweep (`run-skew.sh`)
Sweeps Zipfian access skew $\theta \in [0.0, 2.0]$ at fixed $K=4\text{M}, u=2,000$ to measure how update locality impacts cache hits and compaction relocations.
```bash
./run-skew.sh [optional_skew_list...]
# Example: ./run-skew.sh 0 0.5 0.8 1.0 1.2 1.5 2.0
```
Outputs: `breakdown_skew_stacked.png`, `sweep_summary.csv`, `sweep_summary.json`.

---

## Visualization & Plotting

### Unified Plotter for All Experiments (`plot_sweep.py`)
`plot_sweep.py` is the universal visualization tool for **all 4 breakdown experiments** (Write-Type, Write-Size, DB-Scale, and Access-Skew). It auto-detects the dimension, displays the console summary table, writes `sweep_summary.csv`, and produces the stacked `.png` and `.pdf` figures:

```bash
python3 measurements-rain/experiments/breakdown/plot_sweep.py <ANY_RESULTS_DIR>
```

### One-Click Render for All Latest Results
```bash
./measurements-rain/experiments/breakdown/render-all.sh
```

### Detailed 12-Panel Grid (Write-Type Only)
To produce the granular 12-panel sub-stage breakdown grid comparing individual phases across write types:
```bash
python3 measurements-rain/experiments/breakdown/plot_segments.py <WRITE_TYPE_RESULTS_DIR>
```

```
Outputs: `breakdown_skew_stacked.png`, `sweep_summary.csv`, `sweep_summary.json`.
