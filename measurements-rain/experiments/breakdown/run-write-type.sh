#!/usr/bin/env bash
# Run write-type latency breakdown experiments for QMDB batch merkleization (overwrite vs insert vs delete).
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
measurements_root="$(cd "$script_dir/../.." && pwd)"
repo_root="$(cd "$measurements_root/.." && pwd)"

cd "$repo_root"

keys="${QMDB_BREAKDOWN_KEYS:-4000000}"
updates="${QMDB_BREAKDOWN_UPDATES:-2000}"
samples="${QMDB_BREAKDOWN_SAMPLES:-10}"
skew="${QMDB_BREAKDOWN_SKEW:-0}"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
run_id="${timestamp}-k${keys}-u${updates}-write-type-breakdown"
results_dir="$measurements_root/results/breakdown/$run_id"
mkdir -p "$results_dir"

echo "=========================================================="
echo "QMDB Write-Type Latency Breakdown Experiment"
echo "Run ID:     $run_id"
echo "Keys:       $keys"
echo "Updates:    $updates"
echo "Samples:    $samples"
echo "Results:    $results_dir"
echo "=========================================================="

echo "Building qmdb_breakdown executable..."
cargo bench -p commonware-storage --features test-traits,bench-breakdown --bench qmdb_breakdown --no-run

bench_bin=""
for f in $(ls -t "$repo_root/target/release/deps"/qmdb_breakdown-* 2>/dev/null); do
    if [ -x "$f" ] && [ ! -d "$f" ]; then
        bench_bin="$f"
        break
    fi
done
if [ -z "$bench_bin" ] || [ ! -x "$bench_bin" ]; then
    # Fallback to cargo bench invocation
    bench_cmd=(cargo bench -p commonware-storage --features test-traits,bench-breakdown --bench qmdb_breakdown --)
else
    bench_cmd=("$bench_bin")
fi

run_cell() {
    local variant="$1"
    local write_type="$2"
    local charge_flag="$3"
    local cell_name="$4"

    local out_dir="$results_dir/$cell_name"
    echo "----------------------------------------------------------"
    echo "Running cell: $cell_name (variant: $variant, write_type: $write_type, charge_creates: $charge_flag)"
    echo "Output: $out_dir"
    sync
    
    if [ "$charge_flag" = "1" ]; then
        QMDB_BREAKDOWN_CHARGE_CREATE_STEPS=1 "${bench_cmd[@]}" \
            --variant "$variant" \
            --keys "$keys" \
            --updates "$updates" \
            --write-type "$write_type" \
            --samples "$samples" \
            --skew "$skew" \
            --output "$out_dir"
    else
        "${bench_cmd[@]}" \
            --variant "$variant" \
            --keys "$keys" \
            --updates "$updates" \
            --write-type "$write_type" \
            --samples "$samples" \
            --skew "$skew" \
            --output "$out_dir"
    fi
}

# 1. any_unordered_btree standard cells
run_cell any_unordered_btree overwrite 0 any_unordered_btree_overwrite
run_cell any_unordered_btree insert 0 any_unordered_btree_insert
run_cell any_unordered_btree delete 0 any_unordered_btree_delete

# 2. any_unordered_btree diagnostic attribution check (charge creates)
run_cell any_unordered_btree insert 1 any_unordered_btree_insert_charge1

# 3. current_ordered standard cells
run_cell current_ordered overwrite 0 current_ordered_overwrite
run_cell current_ordered insert 0 current_ordered_insert
run_cell current_ordered delete 0 current_ordered_delete

echo "=========================================================="
echo "All breakdown runs completed. Generating plots & summary..."
PYTHON=""
for candidate in python3 /opt/homebrew/bin/python3 /usr/bin/python3; do
    if "$candidate" -c "import sys" 2>/dev/null; then
        PYTHON="$candidate"
        if "$candidate" -c "import matplotlib" 2>/dev/null; then
            break
        fi
    fi
done
[ -n "$PYTHON" ] || PYTHON="/usr/bin/python3"

"$PYTHON" "$script_dir/plot_sweep.py" "$results_dir" || true
"$PYTHON" "$script_dir/plot.py" "$results_dir" || true
"$PYTHON" "$script_dir/plot_segments.py" "$results_dir" || true

echo "Done! Results archived in $results_dir"
