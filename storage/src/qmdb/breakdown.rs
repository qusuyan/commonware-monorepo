//! Detailed stage latency and structural operation counters for QMDB batch merkleization.

use serde::{Deserialize, Serialize};

/// High-resolution per-stage breakdown of a batch merkleization run.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct MerkleizeBreakdown {
    // --- Wall-clock stage durations (nanoseconds) ---
    pub stage_writes_ns: u64,
    pub index_probe_ns: u64,
    pub journal_read_ns: u64,
    pub op_gen_ns: u64,
    pub diff_sort_await_ns: u64,
    pub floor_scan_ns: u64,
    pub floor_read_ns: u64,
    pub floor_classify_move_ns: u64,
    pub ops_tree_merkleize_ns: u64,
    pub current_overlay_ns: u64,
    pub current_graft_ns: u64,
    pub total_ns: u64,
    pub unaccounted_ns: u64,

    // --- Structural operation counters (per batch) ---
    pub existing_locs_read: u64,
    pub prev_locs_read: u64,
    pub floor_steps_requested: u64,
    pub floor_candidates_read: u64,
    pub floor_ops_moved: u64,
    pub final_ops_len: u64,
    pub dirty_chunks_grafted: u64,
}

impl MerkleizeBreakdown {
    /// Calculate `unaccounted_ns` as `total_ns - sum(all_stages)`.
    pub fn finish(&mut self) {
        let accounted = self.accounted_ns();
        self.unaccounted_ns = self.total_ns.saturating_sub(accounted);
    }

    /// Sum of all 11 instrumented stages in nanoseconds.
    pub const fn accounted_ns(&self) -> u64 {
        self.stage_writes_ns
            + self.index_probe_ns
            + self.journal_read_ns
            + self.op_gen_ns
            + self.diff_sort_await_ns
            + self.floor_scan_ns
            + self.floor_read_ns
            + self.floor_classify_move_ns
            + self.ops_tree_merkleize_ns
            + self.current_overlay_ns
            + self.current_graft_ns
    }

    /// Header string for CSV serialization.
    pub const fn csv_header() -> &'static str {
        "stage_writes_ns,index_probe_ns,journal_read_ns,op_gen_ns,diff_sort_await_ns,floor_scan_ns,floor_read_ns,floor_classify_move_ns,ops_tree_merkleize_ns,current_overlay_ns,current_graft_ns,total_ns,unaccounted_ns,existing_locs_read,prev_locs_read,floor_steps_requested,floor_candidates_read,floor_ops_moved,final_ops_len,dirty_chunks_grafted"
    }

    /// Formats this measurement into a CSV row.
    pub fn to_csv_row(&self) -> String {
        format!(
            "{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
            self.stage_writes_ns,
            self.index_probe_ns,
            self.journal_read_ns,
            self.op_gen_ns,
            self.diff_sort_await_ns,
            self.floor_scan_ns,
            self.floor_read_ns,
            self.floor_classify_move_ns,
            self.ops_tree_merkleize_ns,
            self.current_overlay_ns,
            self.current_graft_ns,
            self.total_ns,
            self.unaccounted_ns,
            self.existing_locs_read,
            self.prev_locs_read,
            self.floor_steps_requested,
            self.floor_candidates_read,
            self.floor_ops_moved,
            self.final_ops_len,
            self.dirty_chunks_grafted
        )
    }
}
