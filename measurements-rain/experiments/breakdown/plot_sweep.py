#!/usr/bin/env python3
"""Aggregate and plot QMDB latency breakdown across a sweep dimension (writesize, db-scale, or skew)."""

import argparse
import json
import os
import sys
from pathlib import Path

# Sub-stages in stacking order (bottom to top)
STAGES = [
    ("stage_writes_ns", "Batch Setup & Commit Header", "#aec7e8"),
    ("index_probe_ns", "In-Memory Index Lookups", "#c5b0d5"),
    ("journal_read_ns", "Log Disk Reads (Prior Values)", "#ff9896"),
    ("op_gen_ns", "Operation Generation and Predecessor Ordering", "#c49c94"),
    ("floor_scan_ns", "Compaction: Log Scan", "#dbdb8d"),
    ("floor_read_ns", "Compaction: Disk Reads", "#bcbd22"),
    ("floor_classify_move_ns", "Compaction: Revalidate & Copy", "#17becf"),
    ("ops_tree_merkleize_ns", "Operations Log Tree Merkleize", "#393b79"),
    ("current_overlay_ns", "State Chunk Bitmask Setup", "#e7ba52"),
    ("current_graft_ns", "State Tree Bitmap Grafting", "#ad494a"),
    ("unaccounted_ns", "Runtime & Async Overhead", "#7f7f7f"),
]

def main():
    parser = argparse.ArgumentParser(description="Plot QMDB breakdown sweep results.")
    parser.add_argument("results_dir", type=Path, help="Directory containing cell subdirectories with summary.json")
    parser.add_argument("--sweep-dim", choices=["writesize", "db_scale", "skew", "write_type", "auto"], default="auto",
                        help="Dimension that was swept across the cells")
    args = parser.parse_args()

    results_dir = args.results_dir.resolve()
    if not results_dir.is_dir():
        print(f"Error: {results_dir} is not a directory")
        sys.exit(1)

    # Discover cells
    cells = []
    for sub in sorted(results_dir.iterdir()):
        if not sub.is_dir():
            continue
        summary_file = sub / "summary.json"
        if not summary_file.exists():
            continue
        with open(summary_file) as f:
            data = json.load(f)
        cfg = data.get("configuration", {})
        cells.append((sub.name, cfg, data))

    if not cells:
        print(f"No cell summaries found in {results_dir}!")
        sys.exit(1)

    # Detect sweep dimension if auto
    sweep_dim = args.sweep_dim
    if sweep_dim == "auto":
        unique_updates = len({c[1].get("updates") for c in cells})
        unique_keys = len({c[1].get("keys") for c in cells})
        unique_skew = len({c[1].get("skew") for c in cells})
        has_write_types = any(
            any(w in c[0] for w in ["overwrite", "insert", "delete"])
            for c in cells
        )
        if has_write_types and unique_updates <= 1 and unique_keys <= 1 and unique_skew <= 1:
            sweep_dim = "write_type"
        elif unique_updates > 1:
            sweep_dim = "writesize"
        elif unique_keys > 1:
            sweep_dim = "db_scale"
        elif unique_skew > 1:
            sweep_dim = "skew"
        else:
            sweep_dim = "write_type"

    dim_info = {
        "write_type": {
            "key": "write_type",
            "label": "Write Mutation Type",
            "title_dim": "Write-Type Dimension",
            "x_fmt": lambda v: str(v),
        },
        "writesize": {
            "key": "updates",
            "label": "Write Size (updates per batch)",
            "title_dim": "Write Size Sweep",
            "x_fmt": lambda v: f"u={v}",
        },
        "db_scale": {
            "key": "keys",
            "label": "Database Scale (total seeded keys)",
            "title_dim": "Database Scale Sweep",
            "x_fmt": lambda v: f"{v//1_000_000}M keys" if v >= 1_000_000 else f"{v//1000}k keys",
        },
        "skew": {
            "key": "skew",
            "label": "Zipfian Access Skew (theta)",
            "title_dim": "Access Skew Sweep",
            "x_fmt": lambda v: f"skew={v:.1f}",
        },
    }[sweep_dim]

    x_key = dim_info["key"]

    # Parse and sort table rows
    rows = []
    for cell_name, cfg, data in cells:
        stages_dict = data.get("stages", {})
        counters_dict = data.get("counters", {})
        total_ms = stages_dict.get("total_ns", {}).get("mean", 0.0) / 1e6

        if sweep_dim == "write_type":
            if "insert_charge1" in cell_name:
                x_val = "Insert (ch=1)"
                sort_rank = 2
            elif "insert" in cell_name:
                x_val = "Insert"
                sort_rank = 1
            elif "delete" in cell_name:
                x_val = "Delete"
                sort_rank = 3
            elif "overwrite" in cell_name:
                x_val = "Overwrite"
                sort_rank = 0
            else:
                x_val = cfg.get("write_type", "unknown").capitalize()
                sort_rank = 99
        else:
            x_val = cfg.get(x_key, 0)
            sort_rank = x_val

        variant = cfg.get("variant", "unknown")
        write_type = cfg.get("write_type", "overwrite")

        row = {
            "cell": cell_name,
            "variant": variant,
            "write_type": write_type,
            "x_val": x_val,
            "sort_rank": sort_rank,
            "total_ms": total_ms,
            "keys": cfg.get("keys", 0),
            "updates": cfg.get("updates", 0),
            "skew": cfg.get("skew", 0.0),
            "final_ops": counters_dict.get("final_ops_len", {}).get("mean", 0.0),
            "floor_steps": counters_dict.get("floor_steps_requested", {}).get("mean", 0.0),
            "dirty_chunks": counters_dict.get("dirty_chunks_grafted", {}).get("mean", 0.0),
        }
        for s_key, _, _ in STAGES:
            row[s_key + "_ms"] = stages_dict.get(s_key, {}).get("mean", 0.0) / 1e6
            row[s_key + "_pct"] = stages_dict.get(s_key, {}).get("percent_of_total", 0.0)
        rows.append(row)

    rows.sort(key=lambda r: (r["variant"], r["sort_rank"]))

    # Console output
    print("\n" + "=" * 125)
    print(f"QMDB Latency Breakdown Sweep: {dim_info['title_dim']}")
    print("-" * 125)
    print(f"{'Variant':<22} | {dim_info['label'][:22]:<22} | {'Total (ms)':<10} | {'Journal (ms)':<12} | {'Tree Merkle (ms)':<16} | {'Graft (ms)':<10} | {'Ops':<6}")
    print("-" * 125)
    for r in rows:
        x_str = dim_info["x_fmt"](r["x_val"])
        print(f"{r['variant']:<22} | {x_str:<22} | {r['total_ms']:>10.2f} | {r['journal_read_ns_ms']:>12.2f} | {r['ops_tree_merkleize_ns_ms']:>16.2f} | {r['current_graft_ns_ms']:>10.2f} | {r['final_ops']:>6.0f}")
    print("=" * 125 + "\n")

    # Save sweep_summary.json and sweep_summary.csv
    with open(results_dir / "sweep_summary.json", "w") as f:
        json.dump(rows, f, indent=2)

    with open(results_dir / "sweep_summary.csv", "w") as f:
        header = ["cell", "variant", "write_type", "x_val", "keys", "updates", "skew", "total_ms", "final_ops", "floor_steps", "dirty_chunks"]
        for s_key, _, _ in STAGES:
            header.extend([s_key + "_ms", s_key + "_pct"])
        f.write(",".join(header) + "\n")
        for r in rows:
            vals = [str(r.get(col, "")) for col in header]
            f.write(",".join(vals) + "\n")

    # Generate plots if matplotlib is available
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        # -------------------------------------------------------------
        # 1. Multi-Subplot Stacked Chart (Preserved Legacy View)
        # -------------------------------------------------------------
        variants = sorted(list({r["variant"] for r in rows}))
        fig, axes = plt.subplots(len(variants), 1, figsize=(14, 6.5 * len(variants)), sharey=False)
        if len(variants) == 1:
            axes = [axes]

        for ax_idx, var in enumerate(variants):
            ax = axes[ax_idx]
            var_rows = [r for r in rows if r["variant"] == var]
            var_rows.sort(key=lambda r: r["sort_rank"])

            x_labels = [dim_info["x_fmt"](r["x_val"]) for r in var_rows]
            x_pos = np.arange(len(var_rows))
            width = 0.52

            bottoms = np.zeros(len(var_rows))
            for stage_key, stage_label, color in STAGES:
                heights = np.array([r[stage_key + "_ms"] for r in var_rows])
                ax.bar(x_pos, heights, width, bottom=bottoms, label=stage_label, color=color, edgecolor="black", linewidth=0.5)
                bottoms += heights

            # Annotate totals
            for i, total_val in enumerate(bottoms):
                ops = var_rows[i]["final_ops"]
                annot = f"{total_val:.2f} ms\n({ops:.0f} ops)"
                ax.annotate(annot, xy=(x_pos[i], total_val), xytext=(0, 4), textcoords="offset points",
                            ha="center", va="bottom", fontsize=8.5, fontweight="bold")

            v_title = "Any Unordered B-Tree" if "any" in var else "Current Ordered (Exclusion Proofs)"
            ax.set_title(f"{v_title}: Latency Breakdown vs {dim_info['title_dim']}", fontsize=13, fontweight="bold", pad=12)
            ax.set_ylabel("Wall-Clock Latency (ms)", fontsize=11, fontweight="bold")
            ax.set_xticks(x_pos)
            ax.set_xticklabels(x_labels, fontsize=10, fontweight="bold")
            ax.grid(axis="y", linestyle="--", alpha=0.5)
            ax.set_ylim(0, max(bottoms) * 1.25 if len(bottoms) > 0 and max(bottoms) > 0 else 1.0)
            ax.legend(bbox_to_anchor=(1.02, 1), loc="upper left", borderaxespad=0., fontsize=9)

        plt.suptitle(f"QMDB Batch Merkleize Latency Breakdown: {dim_info['title_dim']}", fontsize=15, fontweight="bold", y=0.99)
        plt.tight_layout(rect=[0, 0, 0.78, 0.97])

        out_png = results_dir / f"breakdown_{sweep_dim}_stacked.png"
        out_pdf = results_dir / f"breakdown_{sweep_dim}_stacked.pdf"
        plt.savefig(out_png, dpi=300, bbox_inches="tight")
        plt.savefig(out_pdf, bbox_inches="tight")
        plt.close()
        print(f"Rendered sweep stacked chart: {out_png}")

        # -------------------------------------------------------------
        # 2. Side-by-Side Paired Combined Chart (Shared Y-Axis)
        # -------------------------------------------------------------
        render_paired_combined_chart(results_dir, sweep_dim, dim_info, rows)

    except Exception as e:
        print(f"Plotting skipped/error: {e}")

def render_paired_combined_chart(results_dir, sweep_dim, dim_info, rows):
    import matplotlib.pyplot as plt
    import numpy as np

    # Group rows by condition
    if sweep_dim == "write_type":
        groups = []
        # Overwrite
        r_any_ov = next((r for r in rows if r["write_type"] == "overwrite" and "any" in r["variant"]), None)
        r_cur_ov = next((r for r in rows if r["write_type"] == "overwrite" and "current" in r["variant"]), None)
        if r_any_ov or r_cur_ov:
            bars = []
            if r_any_ov: bars.append(("Any", r_any_ov))
            if r_cur_ov: bars.append(("Current", r_cur_ov))
            groups.append(("Overwrite", bars))

        # Insert (standard production semantics, charge=0)
        r_any_ins = next((r for r in rows if r["write_type"] == "insert" and "insert_charge1" not in r["cell"] and "any" in r["variant"]), None)
        r_cur_ins = next((r for r in rows if r["write_type"] == "insert" and "current" in r["variant"]), None)
        if r_any_ins or r_cur_ins:
            bars = []
            if r_any_ins: bars.append(("Any", r_any_ins))
            if r_cur_ins: bars.append(("Current", r_cur_ins))
            groups.append(("Insert", bars))

        # Delete
        r_any_del = next((r for r in rows if r["write_type"] == "delete" and "any" in r["variant"]), None)
        r_cur_del = next((r for r in rows if r["write_type"] == "delete" and "current" in r["variant"]), None)
        if r_any_del or r_cur_del:
            bars = []
            if r_any_del: bars.append(("Any", r_any_del))
            if r_cur_del: bars.append(("Current", r_cur_del))
            groups.append(("Delete", bars))
    else:
        # Sweeps: writesize, db_scale, skew
        unique_x = []
        seen = set()
        for r in sorted(rows, key=lambda x: x["sort_rank"]):
            if r["x_val"] not in seen:
                seen.add(r["x_val"])
                unique_x.append(r["x_val"])

        groups = []
        for x_val in unique_x:
            g_label = dim_info["x_fmt"](x_val)
            bars = []
            r_any = next((r for r in rows if r["x_val"] == x_val and "any" in r["variant"]), None)
            r_cur = next((r for r in rows if r["x_val"] == x_val and "current" in r["variant"]), None)
            if r_any: bars.append(("Any", r_any))
            if r_cur: bars.append(("Current", r_cur))
            groups.append((g_label, bars))

    if not groups:
        return

    num_groups = len(groups)
    fig_w = max(15.5, min(26.0, num_groups * 2.2 + 5.0))
    fig_h = 8.5
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))

    w = 0.36
    gap = 0.14
    group_spacing = 1.70

    group_centers = []
    group_labels = []
    all_totals = []
    sub_ticks_x = []
    sub_ticks_labels = []

    # Calculate bar positions and heights
    plot_items = []
    current_center = 0.0
    for g_idx, (g_label, bars) in enumerate(groups):
        k_count = len(bars)
        if g_idx > 0:
            prev_k = len(groups[g_idx - 1][1])
            step = group_spacing + 0.35 * max(0, prev_k - 2) + 0.35 * max(0, k_count - 2)
            current_center += step
        center_x = current_center
        group_centers.append(center_x)
        group_labels.append(g_label)

        group_bar_entries = []
        for k_idx, (sub_label, r_data) in enumerate(bars):
            offset = (k_idx - (k_count - 1) / 2.0) * (w + gap)
            bar_x = center_x + offset
            sub_ticks_x.append(bar_x)
            sub_ticks_labels.append(sub_label)

            bottom = 0.0
            for s_key, s_label, color in STAGES:
                h = r_data.get(s_key + "_ms", 0.0)
                if h > 0:
                    ax.bar(bar_x, h, width=w, bottom=bottom, color=color,
                           edgecolor="black", linewidth=0.6,
                           label=s_label if (g_idx == 0 and k_idx == 0) else "")
                    bottom += h

            all_totals.append(bottom)
            ops = r_data.get("final_ops", 0)
            group_bar_entries.append((bar_x, bottom, ops, k_idx, k_count))

        plot_items.append(group_bar_entries)

    max_y = max(all_totals) if all_totals else 1.0

    # Smart collision-free bar annotations
    for g_idx, group_bar_entries in enumerate(plot_items):
        k_count = len(group_bar_entries)
        heights = [item[1] for item in group_bar_entries]

        for k_idx, (bar_x, bottom, ops, _, _) in enumerate(group_bar_entries):
            # Check proximity to neighbors in the same group
            has_close_neighbor = False
            is_shorter_than_neighbor = False

            if k_idx > 0:
                diff_left = abs(bottom - heights[k_idx - 1])
                if diff_left < 0.08 * max_y:
                    has_close_neighbor = True
                if heights[k_idx - 1] > bottom + 0.05 * max_y:
                    is_shorter_than_neighbor = True

            if k_idx < k_count - 1:
                diff_right = abs(bottom - heights[k_idx + 1])
                if diff_right < 0.08 * max_y:
                    has_close_neighbor = True
                if heights[k_idx + 1] > bottom + 0.05 * max_y:
                    is_shorter_than_neighbor = True

            # Determine Y-offset to stagger close numbers
            y_offset = 5
            x_offset = 0
            ha = "center"

            if has_close_neighbor:
                # In a pair where heights are nearly identical, stagger the second bar higher
                if k_idx % 2 == 1:
                    y_offset = 20
                else:
                    y_offset = 5

            # If shorter than neighbor, shift slightly away from taller neighbor so label doesn't touch column
            if is_shorter_than_neighbor:
                if k_idx == 0 and k_count > 1 and heights[1] > bottom:
                    x_offset = -3
                elif k_idx == k_count - 1 and heights[k_count - 2] > bottom:
                    x_offset = 3

            ops_str = f"({ops:,.0f} ops)"
            annot = f"{bottom:.2f} ms\n{ops_str}"

            ax.annotate(
                annot,
                xy=(bar_x, bottom),
                xytext=(x_offset, y_offset),
                textcoords="offset points",
                ha=ha,
                va="bottom",
                fontsize=7.2,
                fontweight="bold",
                bbox=dict(
                    boxstyle="round,pad=0.2",
                    facecolor="white",
                    edgecolor="#ced4da",
                    linewidth=0.5,
                    alpha=0.92,
                ),
            )

    # Sub-ticks directly under each bar (using axis transform so position is independent of data scale)
    for bx, blabel in zip(sub_ticks_x, sub_ticks_labels):
        ax.text(
            bx,
            -0.030,
            blabel,
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=8.5,
            fontweight="bold",
            color="#222222",
        )

    # Group labels below sub-ticks
    for cx, glabel in zip(group_centers, group_labels):
        ax.text(
            cx,
            -0.100,
            glabel,
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=11.0,
            fontweight="bold",
            color="#111111",
        )

    ax.set_xticks([])  # Hide default ticks in favor of cleanly separated 2-tier text

    ax.set_ylabel("Wall-Clock Latency (ms)", fontsize=12, fontweight="bold")
    ax.set_title(
        f"QMDB Latency Breakdown: {dim_info['title_dim']} (Any Unordered vs Current Ordered)",
        fontsize=14,
        fontweight="bold",
        pad=16,
    )
    ax.grid(axis="y", linestyle="--", alpha=0.5)
    ax.set_ylim(0, max_y * 1.22)
    ax.set_xlim(-0.9, current_center + 0.9)

    # Clean deduplicated legend for stages present in this sweep matching STAGES order
    import matplotlib.patches as mpatches

    present_keys = {
        s_key for s_key, _, _ in STAGES if any(r.get(s_key + "_ms", 0.0) > 0.0001 for r in rows)
    }
    legend_handles = [
        mpatches.Patch(facecolor=color, edgecolor="black", linewidth=0.6, label=s_label)
        for s_key, s_label, color in STAGES
        if s_key in present_keys
    ]

    ax.legend(
        handles=legend_handles,
        bbox_to_anchor=(1.02, 1),
        loc="upper left",
        borderaxespad=0.0,
        fontsize=9.5,
    )

    note_text = "Paired Head-to-Head Comparison on Single Shared Y-Axis: Left = Any Unordered B-Tree  |  Right = Current Ordered (Exclusion Proofs)"
    fig.text(
        0.42,
        0.015,
        note_text,
        ha="center",
        va="bottom",
        fontsize=8.5,
        bbox=dict(boxstyle="round,pad=0.5", facecolor="#f8f9fa", edgecolor="#ced4da", alpha=0.95),
    )

    plt.tight_layout(rect=[0, 0.08, 0.75, 0.96])

    out_paired_png = results_dir / f"breakdown_{sweep_dim}_paired.png"
    out_paired_pdf = results_dir / f"breakdown_{sweep_dim}_paired.pdf"
    plt.savefig(out_paired_png, dpi=300, bbox_inches="tight")
    plt.savefig(out_paired_pdf, bbox_inches="tight")
    plt.close()
    print(f"Rendered paired comparison chart: {out_paired_png}")

if __name__ == "__main__":
    main()
