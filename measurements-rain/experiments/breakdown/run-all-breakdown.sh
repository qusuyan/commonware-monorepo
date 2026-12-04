#!/usr/bin/env bash
# Execute all 4 QMDB Latency Breakdown Experiments sequentially.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=========================================================="
echo "Starting Suite of 4 Breakdown Experiments"
echo "Start Time: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "=========================================================="

echo ""
echo ">>> [1/4] Running Write-Type Breakdown Experiment..."
"$script_dir/run-write-type.sh"

echo ""
echo ">>> [2/4] Running Write-Size Breakdown Sweep..."
"$script_dir/run-writesize.sh"

echo ""
echo ">>> [3/4] Running Database-Scale Breakdown Sweep..."
"$script_dir/run-db-scale.sh"

echo ""
echo ">>> [4/4] Running Access-Skew Breakdown Sweep..."
"$script_dir/run-skew.sh"

echo ""
echo "=========================================================="
echo "All 4 Breakdown Experiments Successfully Completed!"
echo "End Time: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "=========================================================="
