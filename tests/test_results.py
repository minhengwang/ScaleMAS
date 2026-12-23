"""The runs in results/programbench/ were made with an earlier version of this code. This checks that the current code
sends the same agent inputs for their configuration: the system prompt re-rendered from each run.json is prompt.txt,
byte for byte; the first user message is the task line; and the tool definitions equal those the API echoed back in
the first logged response of each agent. No Docker, no API, no mini-swe-agent."""
import gzip
import json
import unittest

from helpers import ROOT
import run
from scalemas.prompts import prompt_for, task_line, tools

RUNS = sorted((ROOT / 'results' / 'programbench').glob('*/run.json'))
FLAGS = ('nostop', 'shared_work', 'private_work', 'compact', 'paper_prompt', 'round_decay')
VALUED = ('task', 'arm', 'model', 'effort', 'agents', 'seed', 'wall', 'actions', 'steps', 'max_output_tokens',
          'total_output_tokens', 'api_concurrency', 'api_timeout', 'cpus_per_agent', 'memory_per_agent', 'compact_at')


def args_of(config):
    """The run's settings, through the current CLI parser and its validation."""
    argv = ['--out', 'unused']
    for key in VALUED:
        argv += ['--' + key.replace('_', '-'), str(config[key])]
    argv += ['--' + flag.replace('_', '-') for flag in FLAGS if config.get(flag)]
    p = run.parser()
    a = p.parse_args(argv)
    run.validate(p, a)
    return a


def first_logged_tools(path):
    with gzip.open(path, 'rt') as f:
        for line in f:
            row = json.loads(line)
            if row.get('kind') == 'step':
                return row['response']['tools']
    raise AssertionError('no logged step in %s' % path)


class ResultsTests(unittest.TestCase):
    def test_ten_runs(self):
        self.assertEqual(len(RUNS), 10)

    def test_prompt_task_line_and_tools_are_unchanged(self):
        for path in RUNS:
            with self.subTest(task=path.parent.name):
                config = json.loads(path.read_text())
                a = args_of(config)
                self.assertEqual(a.decay_per_action, config['decay_per_action'])
                self.assertEqual(prompt_for(a).encode(), (path.parent / 'prompt.txt').read_bytes())
                self.assertEqual(task_line(a), 'Solve the ProgramBench task %s in /work.' % config['task'])
                for k in range(config['agents']):
                    logged = first_logged_tools(path.parent / 'trajectories' / ('agent_%d.jsonl.gz' % k))
                    # The API echoes each tool back with one extra key, output_schema: null.
                    self.assertTrue(all(t.pop('output_schema') is None for t in logged))
                    self.assertEqual(logged, tools(a.arm, a.shared_work))


if __name__ == '__main__':
    unittest.main()
