#!/usr/bin/env python3
"""Plan or run the fixed-batch pilot using existing compiled benchmark targets."""
import argparse
import hashlib
import time
import json
import shlex
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MEASUREMENTS = ROOT / 'measurements-rain'
VARIANTS = ('any_unordered_btree', 'current_ordered')


def schedule(exponents, repeats):
    for repeat in range(repeats):
        order = exponents[repeat % len(exponents):] + exponents[:repeat % len(exponents)]
        for exponent in order:
            yield repeat, exponent, VARIANTS if repeat % 2 == 0 else VARIANTS[::-1]


def experiment_metadata(args, exponents):
    return {'study_operation':'evolving_batch_replay' if args.mode == 'evolving' else 'speculative_preparation_replay',
            'keys':args.keys, 'fixed_updates_per_batch':args.updates, 'batches_per_process':args.batches,
            'write_type':'overwrite', 'write_selection':'zipf_weighted_without_replacement',
            'write_skew_exponent':None, 'weight_exponents':[float(s) for s in exponents],
            'trace_seed':args.seed, 'lifecycle':args.mode, 'primary_process_repeats':args.repeats,
            'commit_policy':'commit_each_batch_no_sync' if args.mode == 'evolving' else 'no_apply_or_commit',
            'primary_metric':'preparation_wall_and_cpu_per_batch',
            'batch_preparation_timed':True, 'sampled_input_generation_timed':False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cpu-bin', type=Path, required=True)
    p.add_argument('--diagnostic-bin', type=Path)
    p.add_argument('--run-id', required=True)
    p.add_argument('--keys', type=int, default=1_000_000)
    p.add_argument('--updates', type=int, default=200)
    p.add_argument('--batches', type=int, default=100)
    p.add_argument('--seed', type=int, default=99)
    p.add_argument('--exponents', nargs='+', default=['0', '2'])
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--mode', choices=['evolving', 'unchanged'], default='evolving')
    p.add_argument('--execute', action='store_true', help='otherwise print the complete schedule')
    args = p.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        p.error('run-id must be a single directory name')
    if not (0 < args.updates <= args.keys and args.batches > 0 and args.repeats > 0):
        p.error('require 0 < updates <= keys and positive batch/repeat counts')
    import math
    if any(not math.isfinite(float(s)) or float(s) < 0 for s in args.exponents):
        p.error('exponents must be finite and nonnegative')
    exponents = [format(float(s), '.12g') for s in args.exponents]
    if len(set(exponents)) != len(exponents):
        p.error('duplicate exponents')
    counts = len(exponents) * 2 * args.repeats
    diagnostic = len(exponents) * 2 if args.diagnostic_bin else 0
    print(f'Primary: {counts} processes, {counts * args.batches} batches, {counts * args.batches * args.updates} updates')
    print(f'Diagnostic: {diagnostic} processes, {diagnostic * args.batches} batches')
    base = MEASUREMENTS / 'results' / 'skew-reuse' / args.run_id
    if base.exists():
        p.error(f'output already exists: {base}')
    cpu = args.cpu_bin.resolve()
    diag = args.diagnostic_bin.resolve() if args.diagnostic_bin else None
    commands = []
    traces = {}
    for s in exponents:
        trace = MEASUREMENTS / 'workloads' / 'skew-reuse' / f'k{args.keys}-d{args.updates}-b{args.batches}-s{s}-seed{args.seed}-v1'
        traces[s] = trace
        if trace.exists():
            saved = json.loads((trace / 'configuration.json').read_text())
            expected = {'keys':args.keys,'updates':args.updates,'batches':args.batches,'weight_exponent':float(s),'seed':args.seed,'value_seed':args.seed}
            if any(saved.get(k) != v for k, v in expected.items()):
                p.error(f'existing trace configuration mismatch: {trace}')
        else:
            commands.append(([str(cpu), 'generate-trace', '--keys', str(args.keys), '--updates', str(args.updates), '--batches', str(args.batches), '--weight-exponent', s, '--seed', str(args.seed), '--output', str(trace)], None))
    for pass_name, binary, repeats in [('primary', cpu, args.repeats), ('diagnostic', diag, 1)]:
        if binary is None:
            continue
        for repeat, s, variants in schedule(exponents, repeats):
            for variant in variants:
                out = base / pass_name / f's{s}-repeat{repeat}' / variant
                commands.append(([str(binary), 'replay', '--trace', str(traces[s]), '--variant', variant, '--mode', args.mode, '--output', str(out)], out))
    for command, _ in commands:
        print(shlex.join(command))
    if not args.execute:
        return
    base.mkdir(parents=True)
    manifest_id = f'skew-reuse/{args.run_id}'
    subprocess.run(['bash', str(MEASUREMENTS / 'scripts' / 'write-manifest.sh'), manifest_id, 'skew-reuse', shlex.join(__import__('sys').argv)], cwd=ROOT, check=True)
    manifest_path = base / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest.update(experiment_metadata(args, exponents))
    manifest['executables'] = {name:{'path':str(binary), 'sha256':hashlib.sha256(binary.read_bytes()).hexdigest()}
                               for name, binary in [('primary',cpu),('diagnostic',diag)] if binary is not None}
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
    (base / 'schedule.json').write_text(json.dumps({'arguments': vars(args) | {'cpu_bin': str(cpu), 'diagnostic_bin': str(diag) if diag else None}, 'commands': [c for c, _ in commands]}, indent=2))
    for index, (command, output) in enumerate(commands):
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
        print(f'Executing command {index + 1}/{len(commands)}: {shlex.join(command)}', flush=True)
        started = time.monotonic()
        with (base / f'command-{index}.log').open('x') as log:
            subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        with (base / 'command-timings.jsonl').open('a') as timing:
            timing.write(json.dumps({'command_index':index,'elapsed_seconds':time.monotonic()-started,'command':command}) + '\n')
    (base / 'complete.json').write_text(json.dumps({'process_runs': counts + diagnostic}))


if __name__ == '__main__':
    main()
