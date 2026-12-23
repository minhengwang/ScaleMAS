import asyncio
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scalemas.store import Store
from scalemas.runtime import Budget, Runner, Docker
from scalemas.prompts import tools, prompt
from scalemas.task_text import AGENSH_DIR, AGENSH_SUBSTITUTIONS, agensh_text, task_parts
import run
import score
from helpers import needs_mini


class PromptTests(unittest.TestCase):
    def test_programbench_text_is_the_official_plus_agensh_text(self):
        block = '\n\n'.join(task_parts())
        for arm in ('scalemas', 'no_weight', 'nocomm'):
            text = prompt(arm, 300, 21600)
            self.assertIn(block, text)
            self.assertIn('/reference/executable', text)
            self.assertIn('it is `root:root 0111`', text)
            self.assertNotIn('/opt/pbench', text)
            self.assertNotIn('mattermost', text)

    def test_agensh_copies_are_unchanged_and_substitutions_exact(self):
        # microsoft/Agensh @ 2dae4e14, tasks/programbench/prompts/ (THIRD_PARTY_NOTICES.md)
        sums = {'objective.txt': '9f5fbae48e83763237d7f18bbf860bdfd944b8e46f9435f00559904f57619fd6',
                'delivery.txt': '295f2efe4a28f551d533471b53c74f2fa8f05f016f6178c71369e282be613417'}
        for name, digest in sums.items():
            self.assertEqual(hashlib.sha256((AGENSH_DIR / name).read_bytes()).hexdigest(), digest)
            text = agensh_text(name)
            for old, new, _ in AGENSH_SUBSTITUTIONS[name]:
                self.assertNotIn(old, text)
                if new:
                    self.assertIn(new, text)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.s = Store(lambda text: len(text.split()))

    def add(self, text='alpha', refs=None, rationale='observed behavior'):
        return self.s.publish(text, 'result', rationale, refs or [])['id']

    def test_reference_atomicity_and_exact_address(self):
        self.add()
        for refs, rationale in [(['Message0', 'Message2'], 'Message0 helped and Message2 helped'),
                                (['Message0'], 'Message01 helped'),
                                (['File:missing'], 'File:missing helped')]:
            with self.assertRaises(ValueError):
                self.add(refs=refs, rationale=rationale)
        self.assertEqual(len(self.s.messages), 1)
        self.assertEqual(self.s.weights, [0])

    def test_unique_citations_and_decay(self):
        self.add()
        self.s.tick()
        self.add(refs=['Message0', 'Message0'], rationale='Message0 supplied the observation')
        self.assertAlmostEqual(self.s.weights[0], .3)
        self.s.tick()
        self.assertAlmostEqual(self.s.weights[0], .294)
        self.add(refs=['Message0'], rationale='Message0 supplied the baseline')
        self.assertAlmostEqual(self.s.weights[0], .294 + .3 * (1 - .294))

    def test_search_normalization_and_weight(self):
        self.add('alpha')
        self.add('alpha')
        self.add('unrelated')
        self.s.weights = [0, .8, .99]
        self.assertEqual([r['id'] for r in self.s.search('alpha')], ['Message1', 'Message0'])
        self.s.citation_weight = False
        self.assertEqual([r['id'] for r in self.s.search('alpha')], ['Message0', 'Message1'])
        self.assertEqual(self.s.search('absent'), [])

    def test_search_includes_rationale(self):
        self.add(rationale='zebra')
        self.assertEqual(self.s.search('zebra')[0]['id'], 'Message0')

    def test_limits_and_hidden_metadata(self):
        for _ in range(12):
            self.add()
        self.assertEqual(len(self.s.search('alpha')), 8)
        with self.assertRaises(ValueError):
            self.s.visit(['Message0'] * 9)
        with self.assertRaises(ValueError):
            self.add(refs=['Message0'] * 33)
        with self.assertRaises(ValueError):
            self.add('word ' * 1025)
        for row in self.s.search('alpha'):
            self.assertEqual(set(row), {'id', 'sub_task', 'artifact', 'rationale', 'refs', 'referenced_by'})

    def test_recent_backlinks_and_no_recursive_expansion(self):
        self.add()
        for _ in range(10):
            self.add(refs=['Message0'], rationale='Message0 supplied the baseline')
        view = self.s.visit(['Message0'])[0]
        self.assertEqual(view['referenced_by'], ['Message%d' % i for i in range(10, 2, -1)])
        view['refs'].append('bad')
        self.assertEqual(self.s.messages[0]['refs'], [])

    def test_resource_has_no_citation_weight(self):
        self.s.publish('checked file', 'result', 'File:abc supplied the input', ['File:abc'], {'File:abc'})
        self.assertEqual(self.s.weights, [0])

    def test_journal_preserves_failed_agent_work(self):
        with tempfile.TemporaryDirectory() as d:
            journal = Path(d) / 'store.jsonl'
            self.s.journal = journal
            self.s.tick()
            self.add()
            self.assertEqual(len(self.s.visit(['Message0'])), 1)
            records = [json.loads(s) for s in journal.read_text().splitlines()]
            self.assertEqual([r['event'] for r in records], ['step', 'publish'])


class BudgetTests(unittest.TestCase):
    def test_concurrent_reservations(self):
        b = Budget(100)
        self.assertEqual(b.reserve(80), 80)
        self.assertEqual(b.reserve(80), 20)
        self.assertEqual(b.reserve(80), 0)
        b.settle(80, {'output_tokens': 10, 'input_tokens': 40})
        self.assertEqual(b.reserve(80), 70)
        self.assertEqual(b.input_tokens, 40)

    def test_unknown_usage_retains_reservation(self):
        b = Budget(100)
        b.reserve(100)
        with self.assertRaises(RuntimeError):
            b.settle(100, None)
        self.assertEqual(b.reserve(100), 0)


def response(*calls):
    return dict(status='completed', output=list(calls) if calls else
                [dict(type='message', role='assistant', content=[dict(type='output_text', text='done')])],
                usage=dict(input_tokens=10, output_tokens=5))


def call(name, **args):
    return dict(type='function_call', name=name, call_id='call-' + name, arguments=json.dumps(args))


class Client:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    async def create(self, payload):
        self.requests.append({**payload, 'input': list(payload['input'])})
        value = self.replies.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class Box:
    async def shell(self, command):
        return {'exit_code': 0, 'output': command}

    async def read_file(self, path, offset):
        return dict(resource='File:abc', content='data', path=path, offset=offset)


class RuntimeTests(unittest.TestCase):
    def run_agent(self, replies, **options):
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d])
            for key, value in options.items():
                setattr(a, key, value)
            client = Client(replies)
            async def scenario():
                runner = Runner(a, lambda s: len(s.split()), client)
                runner.deadline = time.monotonic() + 60
                return await runner.agent(0, Box()), runner
            result, runner = asyncio.run(scenario())
            return result, runner, client

    @needs_mini
    def test_publish_search_visit_shell_final(self):
        result, runner, client = self.run_agent([
            response(call('shell', command='echo hello')),
            response(call('publish_message', sub_task='checked parser', artifact='works', rationale='tested', refs=[])),
            response(call('search_datastore', query='parser')),
            response(call('visit_messages', message_ids=['Message0'])), response()])
        self.assertEqual(result['status'], 'final')
        self.assertEqual(result['actions'], 4)
        self.assertEqual(runner.store.step, 4)
        self.assertEqual(runner.budget.used, 25)
        outputs = [x for x in client.requests[-1]['input'] if x.get('type') == 'function_call_output']
        self.assertIn('Message0', outputs[-1]['output'])

    @needs_mini
    def test_rejections_consume_actions_then_force_final(self):
        result, runner, client = self.run_agent([
            response(call('visit_messages', message_ids=['Message99'])), response()], actions=1)
        self.assertEqual(result['status'], 'final')
        self.assertEqual(result['actions'], 1)
        self.assertEqual(runner.store.step, 1)
        self.assertEqual(client.requests[-1]['tool_choice'], 'none')

    @needs_mini
    def test_nocomm_has_no_substrate_tools(self):
        self.assertEqual({t['name'] for t in tools('nocomm')}, {'shell', 'read_file'})
        result, runner, _ = self.run_agent([
            response(call('publish_message', sub_task='x', artifact='y', rationale='z', refs=[])), response()], arm='nocomm')
        self.assertEqual(result['status'], 'final')
        self.assertEqual(runner.store.messages, [])

    @needs_mini
    def test_resources_and_api_error(self):
        result, runner, _ = self.run_agent([
            response(call('read_file', path='README', offset=0)),
            response(call('publish_message', sub_task='read file', artifact='data',
                          rationale='File:abc supplied the input', refs=['File:abc'])), RuntimeError('offline')])
        self.assertEqual(result['status'], 'error')
        self.assertEqual(len(runner.store.messages), 1)
        self.assertGreater(runner.budget.reserved, 0)

    @needs_mini
    def test_incomplete_response_is_not_success(self):
        value = response()
        value['status'] = 'incomplete'
        result, _, _ = self.run_agent([value])
        self.assertEqual(result['status'], 'incomplete_response')

    @needs_mini
    def test_multiple_calls_cannot_exceed_action_limit(self):
        result, runner, _ = self.run_agent([
            response(call('shell', command='one'), call('shell', command='two')), response()], actions=1)
        self.assertEqual(result['actions'], 1)
        self.assertEqual(runner.store.step, 1)

    @needs_mini
    def test_malformed_json_also_decays(self):
        bad = call('shell', command='unused')
        bad['arguments'] = '{'
        result, runner, _ = self.run_agent([response(bad), response()])
        self.assertEqual(result['actions'], 1)
        self.assertEqual(runner.store.step, 1)

    @needs_mini
    def test_peer_failure_does_not_erase_published_work(self):
        async def scenario(d):
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d])
            client = Client([
                response(call('publish_message', sub_task='parser', artifact='found', rationale='tested', refs=[])),
                RuntimeError('failed agent'),
                response(call('search_datastore', query='parser')), response()])
            runner = Runner(a, len, client)
            runner.deadline = time.monotonic() + 60
            # Deterministic scripted responses; verify persistence after a peer
            # exits without assuming the scheduling order of upstream threads.
            results = [await runner.agent(0, Box()), await runner.agent(1, Box())]
            return results, runner
        with tempfile.TemporaryDirectory() as d:
            results, runner = asyncio.run(scenario(d))
        self.assertEqual([r['status'] for r in results], ['error', 'final'])
        self.assertEqual(runner.store.search('parser')[0]['artifact'], 'found')

    def test_docker_arguments_and_export(self):
        commands = []
        async def fake_checked(*args, **kw):
            commands.append(args)
            return ''
        async def fake_command(*args, **kw):
            commands.append(args)
            return {'exit_code': 0, 'output': ''}
        async def scenario():
            box = Docker('test', 'image', 1, '4g')
            await box.start()
            await box.shell('echo hello')
            await box.close()
        with patch('scalemas.runtime.checked', fake_checked), patch('scalemas.runtime.run_command', fake_command):
            asyncio.run(scenario())
        self.assertIn('--network=none', commands[0])
        self.assertIn('--user=10001:10001', commands[0])
        self.assertIn('--security-opt=no-new-privileges', commands[0])
        self.assertEqual(commands[2][-1], 'echo hello')

    @needs_mini
    def test_full_runner_export_and_cleanup(self):
        events = []
        class FakeDocker:
            def __init__(self, name, *args): self.name = name
            async def start(self): events.append('start')
            async def stop(self): events.append('stop')
            async def export(self, output, task):
                events.append('export')
                (output / task).mkdir(parents=True)
                (output / task / 'submission.tar.gz').write_bytes(b'fake archive')
            async def close(self): events.append('close')
        async def fake_checked(*args, **kwargs): return ''
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d + '/run', '--agents', '2'])
            with patch.object(run, 'Docker', FakeDocker), patch.object(run, 'checked', fake_checked), contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(run.run(a, len, Client([response(), response()])))
            result = json.loads((Path(a.out) / 'result.json').read_text())
            self.assertEqual(rc, 0)
            self.assertTrue(result['complete'])
            self.assertEqual(events.count('close'), 2)
            self.assertEqual(events.count('export'), 2)

    @needs_mini
    def test_wall_stops_and_exports_all_agents(self):
        events = []
        class FakeDocker:
            def __init__(self, name, *args): self.name = name
            async def start(self): pass
            async def stop(self): pass
            async def export(self, output, task): events.append('export')
            async def close(self): events.append('close')
        class SlowClient:
            async def create(self, payload): await asyncio.Event().wait()
        async def fake_checked(*args, **kwargs): return ''
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d + '/run',
                                        '--agents', '2', '--wall', '0.01'])
            with patch.object(run, 'Docker', FakeDocker), patch.object(run, 'checked', fake_checked), contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(run.run(a, len, SlowClient()))
            result = json.loads((Path(a.out) / 'result.json').read_text())
        self.assertEqual(rc, 2)
        self.assertEqual([a['status'] for a in result['agents']], ['wall_or_signal'] * 2)
        self.assertEqual(events.count('export'), 2)
        self.assertEqual(events.count('close'), 2)

    def test_setup_failure_cleans_created_containers(self):
        events = []
        class BrokenDocker:
            def __init__(self, name, *args): self.name = name
            async def start(self): raise RuntimeError('setup failed')
            async def close(self): events.append('close')
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d + '/run'])
            with patch.object(run, 'Docker', BrokenDocker), contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(run.run(a, len, Client([])))
            result = json.loads((Path(a.out) / 'result.json').read_text())
        self.assertEqual(rc, 2)
        self.assertEqual(result['error'], 'setup failed')
        self.assertEqual(events, ['close'])


class ScoringTests(unittest.TestCase):
    def test_scorer_uses_existing_official_interface(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / 'run.json').write_text(json.dumps({'agents': 1, 'task': 'org__repo.abc'}))
            source = root / 'official/agent_0'
            (source / 'org__repo.abc').mkdir(parents=True)
            (source / 'org__repo.abc/submission.tar.gz').write_bytes(b'test')
            with patch.object(sys, 'argv', ['score.py', str(root), '--no-eval']), \
                 patch.object(score.pb_score, 'score', return_value={str(source): {'score': .5}}) as scorer, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(score.main(), 0)
            self.assertEqual(scorer.call_args.kwargs, {'workers': 1, 'docker_cpus': 1, 'run_eval': False})

    def test_incomplete_eval_cannot_be_reported_as_best_of_n(self):
        result = score.aggregate({'a': {'score': .8}, 'b': {'score': None, 'invalid': 'infra'}}, 2)
        self.assertIsNone(result['best_of_n'])
        self.assertEqual(result['best_valid_partial'], .8)
        result = score.aggregate({'a': {'score': .8}, 'b': {'score': .4}}, 2)
        self.assertEqual(result['best_of_n'], .8)
        self.assertAlmostEqual(result['mean_score'], .6)


if __name__ == '__main__':
    unittest.main()
