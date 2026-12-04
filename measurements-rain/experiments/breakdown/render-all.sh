#!/usr/bin/env bash
# Render all visualization plots for the most recent QMDB breakdown experiment runs.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
measurements_root="$(cd "$script_dir/../.." && pwd)"
results_root="$measurements_root/results/breakdown"

# Detect Python interpreter with matplotlib
PYTHON=""
for candidate in python3 /Users/rains/miniconda3/bin/python3 /opt/homebrew/bin/python3 /usr/bin/python3; do
    if [ -x "$(command -v "$candidate" 2>/dev/null || echo "$candidate")" ]; then
        if "$candidate" -c "import matplotlib" 2>/dev/null; then
            PYTHON="$candidate"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "Error: Could not find Python interpreter with matplotlib installed." >&2
    exit 1
fi

echo "=========================================================="
echo "Rendering Visualizations with: $PYTHON"
echo "Results Directory: $results_root"
echo "=========================================================="

# 1. Latest Write-Type
latest_write_type=$(ls -td "$results_root"/*-write-type-breakdown 2>/dev/null | head -n 1 || true)
if [ -n "$latest_write_type" ]; then
    echo ""
    echo ">>> [1/4] Rendering Write-Type Plots: $(basename "$latest_write_type")"
    "$PYTHON" "$script_dir/plot_sweep.py" "$latest_write_type"
    "$PYTHON" "$script_dir/plot_segments.py" "$latest_write_type"
fi

# 2. Latest Write-Size
latest_writesize=$(ls -td "$results_root"/*-writesize-breakdown 2>/dev/null | head -n 1 || true)
if [ -n "$latest_writesize" ]; then
    echo ""
    echo ">>> [2/4] Rendering Write-Size Plots: $(basename "$latest_writesize")"
    "$PYTHON" "$script_dir/plot_sweep.py" "$latest_writesize"
fi

# 3. Latest DB-Scale
latest_db_scale=$(ls -td "$results_root"/*-db-scale-breakdown 2>/dev/null | head -n 1 || true)
if [ -n "$latest_db_scale" ]; then
    echo ""
    echo ">>> [3/4] Rendering Database-Scale Plots: $(basename "$latest_db_scale")"
    "$PYTHON" "$script_dir/plot_sweep.py" "$latest_db_scale"
fi

# 4. Latest Skew
latest_skew=$(ls -td "$results_root"/*-skew-breakdown 2>/dev/null | head -n 1 || true)
if [ -n "$latest_skew" ]; then
    echo ""
    echo ">>> [4/4] Rendering Access-Skew Plots: $(basename "$latest_skew")"
    "$PYTHON" "$script_dir/plot_sweep.py" "$latest_skew"
fi

echo ""
echo "=========================================================="
echo "All visualizations successfully rendered!"
echo "=========================================================="
