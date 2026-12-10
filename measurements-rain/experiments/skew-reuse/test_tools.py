"""Focused runner/analysis checks; no database benchmark execution."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


class Tools(unittest.TestCase):
    def test_schedule(self):
        run = load('run')
        cases = list(run.schedule(['0', '2'], 3))
        self.assertEqual(len(cases), 6)
        self.assertEqual(cases[0][2], cases[2][2][::-1])
        self.assertEqual(cases[2][1], '2')

    def test_dry_run(self):
        result = subprocess.run([sys.executable, str(HERE / 'run.py'), '--cpu-bin', '/nonexistent', '--run-id', 'unit-test-preview'], capture_output=True, text=True, check=True)
        self.assertIn('12 processes, 1200 batches, 240000 updates', result.stdout)
        self.assertEqual(result.stdout.count(' replay '), 12)

    def test_experiment_metadata(self):
        from types import SimpleNamespace
        run = load('run')
        args = SimpleNamespace(keys=1_000_000, updates=200, batches=100, seed=99, mode='evolving', repeats=3)
        metadata = run.experiment_metadata(args, ['0', '2'])
        self.assertEqual(metadata['study_operation'], 'evolving_batch_replay')
        self.assertEqual(metadata['fixed_updates_per_batch'], 200)
        self.assertEqual(metadata['write_selection'], 'zipf_weighted_without_replacement')
        self.assertEqual(metadata['weight_exponents'], [0.0, 2.0])
        self.assertEqual(metadata['batches_per_process'], 100)

    def test_fixture_pairing_completion_and_run_variability(self):
        plot = load('plot')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "complete.json").write_text(json.dumps({"process_runs":4}))
            for repeat in range(2):
                for variant in ('any_unordered_btree', 'current_ordered'):
                    out = root / 'primary' / f's0-repeat{repeat}' / variant
                    out.mkdir(parents=True)
                    config = {'pass':'primary','mode':'evolving','trace':{'batches':2,'weight_exponent':0},'trace_checksum':'same','variant':variant}
                    (out / 'summary.json').write_text(json.dumps({'complete':True,'configuration':config}))
                    sample = {'sample':{'wall_ns':100 + repeat * 100,'user_cpu_ns':10,'system_cpu_ns':5}}
                    rows = [{'batch_index':i,'preparation':sample,'application':sample,'commit':sample,'end_to_end_ns':400 + repeat * 100} for i in range(2)]
                    (out / 'samples.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
            summary = plot.summarize(plot.collect(root))
            self.assertTrue(all(row['process_runs']==2 for row in summary))
            self.assertTrue(all(row['run_standard_deviation'] is not None for row in summary))
            path = out / 'samples.jsonl'; path.write_text('')
            with self.assertRaises(ValueError): plot.collect(root)


if __name__ == '__main__': unittest.main()
