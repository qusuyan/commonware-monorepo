#!/usr/bin/env bash
# Run access-skew latency breakdown sweep experiments for QMDB batch merkleization.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
measurements_root="$(cd "$script_dir/../.." && pwd)"
repo_root="$(cd "$measurements_root/.." && pwd)"

cd "$repo_root"

keys="${QMDB_BREAKDOWN_KEYS:-4000000}"
updates="${QMDB_BREAKDOWN_UPDATES:-2000}"
samples="${QMDB_BREAKDOWN_SAMPLES:-10}"
write_type="${QMDB_BREAKDOWN_WRITE_TYPE:-overwrite}"

# Allow passing custom skew values as arguments, or fallback to standard 0-2.0 sweep
if [ "$#" -gt 0 ]; then
    skew_list=("$@")
else
    skew_list=(0 0.5 0.8 1.0 1.2 1.5 2.0)
fi

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
run_id="${timestamp}-k${keys}-u${updates}-skew-breakdown"
results_dir="$measurements_root/results/breakdown/$run_id"
mkdir -p "$results_dir"

echo "=========================================================="
echo "QMDB Access-Skew Latency Breakdown Experiment"
echo "Run ID:      $run_id"
echo "Keys:        $keys"
echo "Updates:     $updates"
echo "Write Type:  $write_type"
echo "Samples:     $samples"
echo "Skew list:   ${skew_list[*]}"
echo "Results:     $results_dir"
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
    bench_cmd=(cargo bench -p commonware-storage --features test-traits,bench-breakdown --bench qmdb_breakdown --)
else
    bench_cmd=("$bench_bin")
fi

run_cell() {
    local variant="$1"
    local skew="$2"
    # Replace decimal point in directory name for cleanliness
    local skew_suffix="${skew//./_}"
    local cell_name="${variant}_s${skew_suffix}"
    local out_dir="$results_dir/$cell_name"

    echo "----------------------------------------------------------"
    echo "Running: $cell_name (variant: $variant, skew: $skew, write_type: $write_type)"
    echo "Output:  $out_dir"
    sync

    "${bench_cmd[@]}" \
        --variant "$variant" \
        --keys "$keys" \
        --updates "$updates" \
        --write-type "$write_type" \
        --samples "$samples" \
        --skew "$skew" \
        --output "$out_dir"
}

for skew in "${skew_list[@]}"; do
    run_cell any_unordered_btree "$skew"
    run_cell current_ordered "$skew"
done

echo "=========================================================="
echo "All skew runs completed. Generating plots & summary..."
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

"$PYTHON" "$script_dir/plot_sweep.py" "$results_dir" --sweep-dim skew || true

echo "Done! Results archived in $results_dir"
