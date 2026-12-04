#!/usr/bin/env python3
"""Generate a comprehensive per-segment latency comparison across QMDB configurations."""

import json
import sys
from pathlib import Path

def render_grid_chart(cells, output_path_base, title, bar_configs, notes_text):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        import numpy as np

        major_segments = [
            ("journal_read_ns", "Historical Journal Reads (Log Disk I/O)", "ms"),
            ("ops_tree_merkleize_ns", "Ops Tree Merkleization (MMB/MMR Hashing)", "ms"),
            ("current_graft_ns", "Activity Chunk Grafting (State Roots)", "ms"),
            ("floor_read_ns", "Compaction Floor Reads (Amortized GC)", "ms"),
            ("index_probe_ns", "Index Probes (B-Tree Searches)", "ms"),
            ("op_gen_ns", "Op Generation & Predecessors", "ms"),
        ]

        labels = [c["label"].replace("Any: ", "Any:\n").replace("Current: ", "Current:\n") for c in cells]
        x = np.arange(len(labels))
        colors = [item[1] for item in bar_configs]

        fig, axes = plt.subplots(2, 3, figsize=(18, 11), sharex=True)
        axes = axes.flatten()

        for idx, (seg_key, seg_title, unit) in enumerate(major_segments):
            ax = axes[idx]
            vals = [c.get(seg_key + "_ms", 0.0) for c in cells]
            bars = ax.bar(x, vals, color=colors, edgecolor="black", linewidth=0.7)
            ax.set_title(seg_title, fontsize=11.5, fontweight="bold", pad=8)
            ax.set_ylabel(f"Latency ({unit})", fontsize=10.5, fontweight="bold")
            ax.grid(axis="y", linestyle="--", alpha=0.5)

            # Annotate values
            max_v = max(vals) if max(vals) > 0 else 1.0
            for i, v in enumerate(vals):
                if v >= 1.0:
                    text = f"{v:.2f} ms"
                elif v >= 0.01:
                    text = f"{v*1000:.0f} µs"
                else:
                    text = f"{v*1000:.1f} µs"
                ax.annotate(text, xy=(x[i], v), xytext=(0, 3), textcoords="offset points",
                            ha="center", va="bottom", fontsize=8.5, fontweight="bold")
            ax.set_ylim(0, max_v * 1.25)

        for ax in axes[3:]:
            ax.set_xticks(x)
            ax.set_xticklabels(labels, fontsize=9, fontweight="bold")

        plt.suptitle(title, fontsize=14.5, fontweight="bold", y=0.985)

        legend_handles = [
            mpatches.Patch(facecolor=color, edgecolor="black", label=f"Bar {i+1} [{label}]: {desc}")
            for i, (label, color, desc) in enumerate(bar_configs)
        ]

        fig.legend(handles=legend_handles, loc="lower center", bbox_to_anchor=(0.5, 0.08),
                   ncol=2, fontsize=8.5, frameon=True, facecolor="#f9f9f9", edgecolor="#cccccc",
                   title="Configuration Descriptions (What Each Bar Represents)", title_fontsize=10)

        if notes_text:
            fig.text(0.5, 0.015, notes_text, ha="center", va="bottom", fontsize=8.5,
                     bbox=dict(boxstyle="round,pad=0.5", facecolor="#fff8e7", edgecolor="#d4a373", alpha=0.95))

        plt.subplots_adjust(top=0.92, bottom=0.23, hspace=0.25, wspace=0.20)

        plot_png = output_path_base.with_suffix(".png")
        plot_pdf = output_path_base.with_suffix(".pdf")
        plt.savefig(plot_png, dpi=300)
        plt.savefig(plot_pdf)
        plt.close()
        print(f"Rendered: {plot_png}")

    except Exception as e:
        print(f"Plotting error: {e}")

def main():
    if len(sys.argv) < 2:
        print("Usage: plot_segments.py <results_dir>")
        sys.exit(1)

    results_dir = Path(sys.argv[1]).resolve()
    comparison_json = results_dir / "comparison.json"
    if not comparison_json.exists():
        print(f"Error: {comparison_json} not found")
        sys.exit(1)

    with open(comparison_json) as f:
        cells_all_raw = json.load(f)

    # Filter maps
    cells_all = cells_all_raw

    # Production cells (charge=0 only, label cleaned to 'Any: Insert')
    cells_prod = []
    for c in cells_all_raw:
        if c["cell"] == "any_unordered_btree_insert_charge1":
            continue
        c_copy = dict(c)
        if c_copy["cell"] == "any_unordered_btree_insert":
            c_copy["label"] = "Any: Insert"
        cells_prod.append(c_copy)

    # 1. Render Production-Only Segment Grid (Clean, 6 bars)
    bar_configs_prod = [
        ("Any: Overwrite", "#1f77b4", "Any: Overwrites 2,000 existing keys; reads 2,000 old ops from journal on disk"),
        ("Any: Insert", "#2ca02c", "Any: Inserts 2,000 brand new keys; 0 journal reads, advances floor 1 step (2,002 ops)"),
        ("Any: Delete", "#d62728", "Any: Tombstones 2,000 keys; reads 2,000 old ops from journal on disk (4,002 ops)"),
        ("Current: Overwrite", "#ff7f0e", "Current: Overwrites 2,000 keys; reads old ops + grafts 1,903 bitmap chunks"),
        ("Current: Insert", "#9467bd", "Current: Inserts 2,000 keys; must read 1,999 predecessors from disk + graft bitmap"),
        ("Current: Delete", "#e377c2", "Current: Deletes 2,000 keys; bridges predecessors + grafts bitmap (8,000 ops)"),
    ]
    notes_prod = (
        "KEY ARCHITECTURAL TAKEAWAYS (Production Align, K=4M keys, u=2,000 writes):\n"
        "• Historical Journal Reads (Log Disk I/O): Any: Insert takes only 1.3 µs (saving 5.65 ms) because new keys have no previous record to fetch from disk.\n"
        "  In contrast, Current: Insert takes 7.22 ms because exclusion proofs force QMDB to fetch each key's predecessor from the journal on disk.\n"
        "• Activity Chunk Grafting (State Roots): Takes ~1.9 ms exclusively in Current. Any does not track an active state bitmap and spends 0.0 µs.\n"
        "• Compaction Amortization: Any: Insert sets floor_steps=1 (saving 0.72 ms of floor reads and halving Merkle tree leaves to 2,002 ops)."
    )

    render_grid_chart(
        cells_prod,
        results_dir / "breakdown-segments-grid-production",
        "QMDB Production Sub-Stage Latency Breakdown (K=4M keys, u=2,000 ops)",
        bar_configs_prod,
        notes_prod
    )

    # Also save as default breakdown-segments-grid.png for convenience
    render_grid_chart(
        cells_prod,
        results_dir / "breakdown-segments-grid",
        "QMDB Production Sub-Stage Latency Breakdown (K=4M keys, u=2,000 ops)",
        bar_configs_prod,
        notes_prod
    )

    # 2. Render Diagnostic Segment Grid (All 7 cells)
    bar_configs_all = [
        ("Any: Overwrite", "#1f77b4", "Any: Overwrites 2,000 existing keys; reads 2,000 old ops from log"),
        ("Any: Insert (charge=0)", "#2ca02c", "Any: Inserts 2,000 new keys; 0 journal reads, floor_steps=1 (default)"),
        ("Any: Insert (charge=1)", "#8c564b", "Any: Inserts 2,000 new keys; 0 journal reads, forces floor_steps=2,001"),
        ("Any: Delete", "#d62728", "Any: Tombstones 2,000 keys; reads 2,000 old ops from log"),
        ("Current: Overwrite", "#ff7f0e", "Current: Overwrites 2,000 existing keys; reads old ops + grafts bitmap"),
        ("Current: Insert", "#9467bd", "Current: Inserts 2,000 keys; must read 1,999 predecessors + graft bitmap"),
        ("Current: Delete", "#e377c2", "Current: Deletes 2,000 keys; bridges predecessors + grafts bitmap"),
    ]
    notes_all = (
        "KEY TAKEAWAYS & ARCHITECTURAL MECHANISMS (Diagnostic View with charge=1):\n"
        "• Historical Journal Reads: Any: Insert takes only 1.3 µs vs 5.65 ms for Overwrite and 7.22 ms for Current: Insert.\n"
        "• Compaction Debt (charge=0 vs charge=1): Forcing floor_steps=2,001 adds +0.87 ms, proving disk I/O (not compaction) drives the gap.\n"
        "• Activity Chunk Grafting: Incurs ~1.9 ms exclusively in Current to maintain current state inclusion/exclusion proofs."
    )
    render_grid_chart(
        cells_all,
        results_dir / "breakdown-segments-grid-diagnostic",
        "QMDB Sub-Stage Microsecond Breakdown Across Configurations (Diagnostic)",
        bar_configs_all,
        notes_all
    )

if __name__ == "__main__":
    main()
