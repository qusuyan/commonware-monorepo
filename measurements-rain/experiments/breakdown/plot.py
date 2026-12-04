#!/usr/bin/env python3
"""Plot stacked bar chart and print comparative analysis for QMDB latency breakdown."""

import json
import os
import sys
from pathlib import Path

def render_stacked_chart(cells_data, stages, output_path_base, title, note_text):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        labels = [item[1] for item in cells_data]
        x = np.arange(len(labels))
        width = 0.52

        fig, ax = plt.subplots(figsize=(13.5, 9.2))

        bottoms = np.zeros(len(labels))
        bars = []

        for stage_key, stage_label, color in stages:
            heights = []
            for _, _, data in cells_data:
                mean_ns = data.get("stages", {}).get(stage_key, {}).get("mean", 0.0)
                heights.append(mean_ns / 1e6)  # convert to ms
            heights = np.array(heights)
            p = ax.bar(x, heights, width, bottom=bottoms, label=stage_label, color=color, edgecolor="black", linewidth=0.5)
            bars.append(p)
            bottoms += heights

        # Add total label on top of each bar
        for i, total_val in enumerate(bottoms):
            cnt = cells_data[i][2].get("counters", {})
            f_steps = cnt.get("floor_steps_requested", {}).get("mean", 0)
            f_ops = cnt.get("final_ops_len", {}).get("mean", 0)
            g_chunks = cnt.get("dirty_chunks_grafted", {}).get("mean", 0)

            annot = f"{total_val:.2f} ms\n({f_ops:.0f} ops"
            if g_chunks > 0:
                annot += f", {g_chunks:.0f} graft"
            annot += ")"
            ax.annotate(
                annot,
                xy=(x[i], total_val),
                xytext=(0, 4),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=8.5,
                fontweight="bold",
            )

        ax.set_ylabel("Wall-Clock Latency (ms)", fontsize=12, fontweight="bold")
        ax.set_title(title, fontsize=13.5, fontweight="bold", pad=14)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=12, ha="right", fontsize=9.5, fontweight="bold")
        ax.legend(bbox_to_anchor=(1.02, 1), loc="upper left", borderaxespad=0., fontsize=9.5)
        ax.grid(axis="y", linestyle="--", alpha=0.5)
        ax.set_ylim(0, max(bottoms) * 1.25)

        if note_text:
            fig.text(0.5, 0.015, note_text, ha="center", va="bottom", fontsize=8.5,
                     bbox=dict(boxstyle="round,pad=0.5", facecolor="#fff8e7", edgecolor="#d4a373", alpha=0.95))

        plt.subplots_adjust(top=0.92, bottom=0.18, right=0.76, left=0.08)
        plot_png = output_path_base.with_suffix(".png")
        plot_pdf = output_path_base.with_suffix(".pdf")
        plt.savefig(plot_png, dpi=300)
        plt.savefig(plot_pdf)
        plt.close()
        print(f"Rendered: {plot_png}")
    except ImportError:
        print("matplotlib not installed; skipping graphical plot generation.")

def main():
    if len(sys.argv) < 2:
        print("Usage: plot.py <results_dir>")
        sys.exit(1)

    results_dir = Path(sys.argv[1]).resolve()
    if not results_dir.is_dir():
        print(f"Error: {results_dir} is not a directory")
        sys.exit(1)

    # 1. Full diagnostic set
    cell_order_all = [
        ("any_unordered_btree_overwrite", "Any: Overwrite", "#1f77b4"),
        ("any_unordered_btree_insert", "Any: Insert (charge=0)", "#2ca02c"),
        ("any_unordered_btree_insert_charge1", "Any: Insert (charge=1)", "#8c564b"),
        ("any_unordered_btree_delete", "Any: Delete", "#d62728"),
        ("current_ordered_overwrite", "Current: Overwrite", "#ff7f0e"),
        ("current_ordered_insert", "Current: Insert", "#9467bd"),
        ("current_ordered_delete", "Current: Delete", "#e377c2"),
    ]

    # 2. Production-only set (charge=0 only, standard production semantics)
    cell_order_prod = [
        ("any_unordered_btree_overwrite", "Any: Overwrite", "#1f77b4"),
        ("any_unordered_btree_insert", "Any: Insert", "#2ca02c"),
        ("any_unordered_btree_delete", "Any: Delete", "#d62728"),
        ("current_ordered_overwrite", "Current: Overwrite", "#ff7f0e"),
        ("current_ordered_insert", "Current: Insert", "#9467bd"),
        ("current_ordered_delete", "Current: Delete", "#e377c2"),
    ]

    def load_cells(cell_order):
        res = []
        for cell_key, label, _ in cell_order:
            cell_path = results_dir / cell_key / "summary.json"
            if not cell_path.exists():
                continue
            with open(cell_path) as f:
                data = json.load(f)
            res.append((cell_key, label, data))
        return res

    cells_all = load_cells(cell_order_all)
    cells_prod = load_cells(cell_order_prod)

    if not cells_all:
        print("No cell summaries found!")
        sys.exit(1)

    # Stages in stacking order (bottom to top)
    stages = [
        ("stage_writes_ns", "Stage Writes & Root", "#aec7e8"),
        ("index_probe_ns", "Index Probes", "#c5b0d5"),
        ("journal_read_ns", "Historical Journal Reads", "#ff9896"),
        ("op_gen_ns", "Op Gen & Predecessors", "#c49c94"),
        ("diff_sort_await_ns", "Diff Sort Wait", "#f7b6d2"),
        ("floor_scan_ns", "Floor Scan", "#dbdb8d"),
        ("floor_read_ns", "Floor Sharded Reads", "#bcbd22"),
        ("floor_classify_move_ns", "Floor Classify & Move", "#17becf"),
        ("ops_tree_merkleize_ns", "Ops Tree Merkleize", "#393b79"),
        ("current_overlay_ns", "Current Overlay", "#e7ba52"),
        ("current_graft_ns", "Current Grafting", "#ad494a"),
        ("unaccounted_ns", "Unaccounted", "#7f7f7f"),
    ]

    # Console comparison table
    print("\n" + "=" * 115)
    print(f"{'Cell / Configuration':<28} | {'Total (ms)':<10} | {'Read Ops':<9} | {'Floor Req':<9} | {'Moved':<6} | {'Final Ops':<9} | {'Dirty Chunks':<12}")
    print("-" * 115)

    comparison_rows = []
    for cell_key, label, data in cells_all:
        stages_dict = data.get("stages", {})
        counters_dict = data.get("counters", {})
        total_ms = stages_dict.get("total_ns", {}).get("mean", 0.0) / 1e6
        journal_read_ms = stages_dict.get("journal_read_ns", {}).get("mean", 0.0) / 1e6
        floor_steps = counters_dict.get("floor_steps_requested", {}).get("mean", 0.0)
        floor_read = counters_dict.get("floor_candidates_read", {}).get("mean", 0.0)
        floor_moved = counters_dict.get("floor_ops_moved", {}).get("mean", 0.0)
        final_ops = counters_dict.get("final_ops_len", {}).get("mean", 0.0)
        dirty_chunks = counters_dict.get("dirty_chunks_grafted", {}).get("mean", 0.0)

        print(f"{label:<28} | {total_ms:>10.2f} | {floor_read:>9.0f} | {floor_steps:>9.0f} | {floor_moved:>6.0f} | {final_ops:>9.0f} | {dirty_chunks:>12.0f}")

        row = {
            "cell": cell_key,
            "label": label,
            "total_ms": total_ms,
            "journal_read_ms": journal_read_ms,
            "floor_steps": floor_steps,
            "floor_read": floor_read,
            "floor_moved": floor_moved,
            "final_ops": final_ops,
            "dirty_chunks": dirty_chunks,
        }
        for s_key, _, _ in stages:
            row[s_key + "_ms"] = stages_dict.get(s_key, {}).get("mean", 0.0) / 1e6
            row[s_key + "_pct"] = stages_dict.get(s_key, {}).get("percent_of_total", 0.0)
        comparison_rows.append(row)

    print("=" * 115 + "\n")

    # Save comparison.json & comparison.csv
    with open(results_dir / "comparison.json", "w") as f:
        json.dump(comparison_rows, f, indent=2)

    with open(results_dir / "comparison.csv", "w") as f:
        header = ["cell", "label", "total_ms", "journal_read_ms", "floor_steps", "floor_read", "floor_moved", "final_ops", "dirty_chunks"]
        for s_key, _, _ in stages:
            header.extend([s_key + "_ms", s_key + "_pct"])
        f.write(",".join(header) + "\n")
        for r in comparison_rows:
            vals = [str(r.get(col, "")) for col in header]
            f.write(",".join(vals) + "\n")

    # 1. Render Production-Only Stacked Chart (Clean, 6 production cells)
    note_prod = (
        "KEY PRODUCTION INSIGHTS (K=4M keys, u=2,000 writes):\n"
        "• Any: Insert (1.24 ms) is ~8.6x faster than Any: Overwrite (8.04 ms). Inserts perform 0 historical journal reads (saving 5.65 ms of disk I/O)\n"
        "  and advance the compaction floor by 1 step instead of 2,001 (saving 0.72 ms and halving the Merkle tree to 2,002 operations).\n"
        "• Current: Insert (12.16 ms) cannot shortcut: exclusion proofs force reading 1,999 predecessor records (7.22 ms) and grafting 1,919 dirty bitmap chunks (1.94 ms)."
    )
    render_stacked_chart(
        cells_prod,
        stages,
        results_dir / "breakdown-merkleize-production",
        "QMDB Production Merkleize Latency Breakdown (K=4M keys, u=2,000 ops)",
        note_prod
    )

    # Also save as primary breakdown-merkleize.png for convenience
    render_stacked_chart(
        cells_prod,
        stages,
        results_dir / "breakdown-merkleize",
        "QMDB Production Merkleize Latency Breakdown (K=4M keys, u=2,000 ops)",
        note_prod
    )

    # 2. Render Diagnostic Stacked Chart (Including charge=1)
    note_diag = (
        "KEY ARCHITECTURAL FINDINGS (Diagnostic View):\n"
        "• Any: Insert (charge=0, 1.24 ms) vs Any: Insert (charge=1, 2.11 ms): charging full compaction adds +0.87 ms (4,002 ops).\n"
        "• Overwrite (8.04 ms) vs Insert charge=1 (2.11 ms): even with identical compaction debt, Overwrite is ~3.8x slower due to 5.65 ms of journal reads.\n"
        "• Current: Insert (12.16 ms) incurs 7.22 ms of predecessor reads + 1.94 ms of activity chunk grafting to maintain exclusion proofs."
    )
    render_stacked_chart(
        cells_all,
        stages,
        results_dir / "breakdown-merkleize-diagnostic",
        "QMDB Merkleize Latency Breakdown (Diagnostic: Includes Forced Compaction charge=1)",
        note_diag
    )

if __name__ == "__main__":
    main()
