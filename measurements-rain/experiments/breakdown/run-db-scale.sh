#!/usr/bin/env bash
# Run database-scale latency breakdown sweep experiments for QMDB batch merkleization.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
measurements_root="$(cd "$script_dir/../.." && pwd)"
repo_root="$(cd "$measurements_root/.." && pwd)"

cd "$repo_root"

updates="${QMDB_BREAKDOWN_UPDATES:-2000}"
samples="${QMDB_BREAKDOWN_SAMPLES:-10}"
skew="${QMDB_BREAKDOWN_SKEW:-0}"
write_type="${QMDB_BREAKDOWN_WRITE_TYPE:-overwrite}"

# Allow passing custom key counts as arguments, or fallback to standard 1M-10M sweep
if [ "$#" -gt 0 ]; then
    keys_list=("$@")
else
    keys_list=(1000000 2000000 4000000 10000000)
fi

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
run_id="${timestamp}-u${updates}-db-scale-breakdown"
results_dir="$measurements_root/results/breakdown/$run_id"
mkdir -p "$results_dir"

echo "=========================================================="
echo "QMDB Database-Scale Latency Breakdown Experiment"
echo "Run ID:      $run_id"
echo "Updates:     $updates"
echo "Write Type:  $write_type"
echo "Samples:     $samples"
echo "Skew:        $skew"
echo "Keys:        ${keys_list[*]}"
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
    local keys="$2"
    local cell_name="${variant}_k${keys}"
    local out_dir="$results_dir/$cell_name"

    echo "----------------------------------------------------------"
    echo "Running: $cell_name (variant: $variant, k: $keys, write_type: $write_type)"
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

for keys in "${keys_list[@]}"; do
    run_cell any_unordered_btree "$keys"
    run_cell current_ordered "$keys"
done

echo "=========================================================="
echo "All db-scale runs completed. Generating plots & summary..."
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

"$PYTHON" "$script_dir/plot_sweep.py" "$results_dir" --sweep-dim db_scale || true

echo "Done! Results archived in $results_dir"
