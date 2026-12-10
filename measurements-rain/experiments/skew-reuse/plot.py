#!/usr/bin/env python3
"""Summarize complete process runs; retain batch trajectories and diagnostic detail."""
import argparse
import csv
import json
import statistics
from pathlib import Path


def collect(root):
    completion = json.loads((root / 'complete.json').read_text())
    runs = []
    for path in sorted(root.glob('*/*/*/summary.json')):
        summary = json.loads(path.read_text())
        config = summary['configuration']
        rows = [json.loads(line) for line in path.with_name('samples.jsonl').read_text().splitlines()]
        if not summary['complete'] or len(rows) != config['trace']['batches'] or [r['batch_index'] for r in rows] != list(range(len(rows))):
            raise ValueError(f'incomplete run: {path}')
        runs.append((path, config, rows))
    if not runs:
        raise ValueError('no complete runs found')
    if len(runs) != completion['process_runs']:
        raise ValueError('completed process count mismatch')
    pairs = {}
    for path, config, _ in runs:
        pairs.setdefault(path.parent.parent, []).append(config)
    for parent, configs in pairs.items():
        if {c['variant'] for c in configs} != {'any_unordered_btree', 'current_ordered'} or len(configs) != 2 or len({c['trace_checksum'] for c in configs}) != 1 or len({(c['pass'], c['mode'], json.dumps(c['trace'], sort_keys=True)) for c in configs}) != 1:
            raise ValueError(f'invalid variant pair: {parent}')
    return runs


def summarize(runs):
    groups = {}
    for _, config, rows in runs:
        key = (config['pass'], config['mode'], config['trace']['weight_exponent'], config['variant'])
        means = {'preparation_wall_ns': statistics.mean(r['preparation']['sample']['wall_ns'] for r in rows)}
        if config['mode'] == 'evolving':
            means['end_to_end_ns'] = statistics.mean(r['end_to_end_ns'] for r in rows)
        for phase in ('preparation', 'application', 'commit'):
            if rows[0][phase] is not None:
                for metric in ('wall_ns', 'user_cpu_ns', 'system_cpu_ns'):
                    means[f'{phase}_{metric}'] = statistics.mean(r[phase]['sample'][metric] for r in rows)
        for metric, mean in means.items():
            groups.setdefault((*key, metric), []).append(mean)
    return [{'pass': key[0], 'mode': key[1], 'weight_exponent': key[2], 'variant': key[3], 'metric': key[4], 'process_runs': len(values), 'mean': statistics.mean(values), 'run_standard_deviation': statistics.stdev(values) if len(values) > 1 else None} for key, values in groups.items()]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('root', type=Path)
    p.add_argument('--plots', action='store_true', help='requires matplotlib')
    args = p.parse_args()
    runs = collect(args.root)
    summary = summarize(runs)
    destination = args.root / 'analysis'
    destination.mkdir()  # Protect previous analysis outputs.
    comparisons = []
    pairs = {}
    for path, config, rows in runs:
        pairs.setdefault(path.parent.parent, {})[config['variant']] = (config, rows)
    for path, pair in pairs.items():
        config, any_rows = pair['any_unordered_btree']
        _, cur_rows = pair['current_ordered']
        for metric in ('preparation_wall_ns', 'end_to_end_ns'):
            if metric == 'end_to_end_ns' and config['mode'] != 'evolving':
                continue
            value = lambda rows: statistics.mean(r['preparation']['sample']['wall_ns'] if metric == 'preparation_wall_ns' else r['end_to_end_ns'] for r in rows)
            baseline, current = value(any_rows), value(cur_rows)
            comparisons.append({'condition':str(path.relative_to(args.root)), 'pass':config['pass'], 'metric':metric,'current_minus_any_ns':current-baseline,'relative_overhead_percent':100*(current-baseline)/baseline if baseline else None})
    (destination / 'comparison.json').write_text(json.dumps(comparisons, indent=2))
    (destination / 'summary.json').write_text(json.dumps(summary, indent=2))
    with (destination / 'summary.csv').open('w') as file:
        writer = csv.DictWriter(file, fieldnames=list(summary[0])); writer.writeheader(); writer.writerows(summary)
    # Trace popularity is counted once per condition, not once per process repeat.
    popularity = {}
    for _, config, _ in runs:
        checksum = config['trace_checksum']
        if checksum in popularity:
            continue
        batches = [json.loads(line) for line in (Path(config['trace_path']) / 'batches.jsonl').read_text().splitlines()]
        from collections import Counter
        counts = Counter(key for batch in batches for key in batch['key_ids'])
        popularity[checksum] = {'weight_exponent': config['trace']['weight_exponent'], 'inclusion_counts': dict(sorted(counts.items())), 'batches': len(batches)}
    (destination / 'popularity.json').write_text(json.dumps(popularity, indent=2))
    if not args.plots:
        return
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    for path, config, rows in runs:
        series = {'preparation_wall_ns': [r['preparation']['sample']['wall_ns'] for r in rows], 'overlap': [r['overlap'] for r in rows]}
        if config['mode'] == 'evolving':
            series['end_to_end_ns'] = [r['end_to_end_ns'] for r in rows]
        for phase in ('preparation', 'application', 'commit'):
            if rows[0][phase] is not None:
                for metric in ('wall_ns', 'user_cpu_ns', 'system_cpu_ns'):
                    series[f'{phase}_{metric}'] = [r[phase]['sample'][metric] for r in rows]
        if config['pass'] == 'diagnostic':
            for metric in rows[0]['breakdown']:
                series[f'breakdown_{metric}'] = [r['breakdown'][metric] for r in rows]
        for metric, values in series.items():
            fig, ax = plt.subplots(figsize=(8, 4))
            ax.plot(range(len(rows)), values)
            ax.set(xlabel='Batch index', ylabel=metric, title=f"{config['pass']} | {path.parent.parent.name} | {config['variant']}\nD={config['trace']['updates']}, B={len(rows)}, cache retained, {config['commit_policy']}")
            fig.tight_layout(); fig.savefig(destination / f'{config["pass"]}-{path.parent.parent.name}-{config["variant"]}-{metric}.png'); plt.close(fig)
    for checksum, record in popularity.items():
        fig, ax = plt.subplots(figsize=(8, 4))
        points = sorted((int(k) + 1, v / record['batches']) for k, v in record['inclusion_counts'].items())
        ax.scatter([x for x, _ in points], [y for _, y in points], s=4)
        ax.set(xlabel='Key rank', ylabel='Fraction of batches including key', title=f"Observed inclusion, weight exponent {record['weight_exponent']}", xscale='log')
        fig.tight_layout(); fig.savefig(destination / f'popularity-{checksum}.png'); plt.close(fig)


if __name__ == '__main__':
    main()
