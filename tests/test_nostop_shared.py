"""--nostop, --shared-work and --private-work: off = unchanged; each sentence iff its flag; mocked runs (no Docker,
no API)."""
import asyncio
import contextlib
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
from test_scalemas import Box, Client, call, response  # noqa: E402
from scalemas import mini  # noqa: E402
from scalemas.prompts import (INDEPENDENT_SUBMISSION, NOSTOP_RULE, SHARED_FACT_SENTENCES, SHARED_SCORE,  # noqa: E402
                              SHELL_PRIVATE, SHELL_SHARED, PRIVATE_FACT_SENTENCE, PRIVATE_SUBMISSION, prompt, tools)
from scalemas import runtime  # noqa: E402
from scalemas.runtime import Runner  # noqa: E402
import run  # noqa: E402
import score  # noqa: E402
from helpers import needs_mini  # noqa: E402

# docs/prompts/<file>: (nostop, shared_work[, paper_prompt[, private_work]]) with --agents 4 --actions 300 --wall 21600.
RENDERED = {(False, False): 'default.md', (True, False): 'nostop.md',
            (False, True): 'shared_work.md', (True, True): 'nostop_shared_work.md',
            (True, True, True): 'paper_nostop_shared_work.md', (True, True, True, True): 'results_config.md'}


def rendered_block(name):
    text = (ROOT / 'docs' / 'prompts' / name).read_text()
    return text.split('```text\n', 1)[1].split('\n```', 1)[0]


def text_reply(text, status='completed'):
    return dict(status=status, usage=dict(input_tokens=10, output_tokens=5),
                output=[dict(type='reasoning', id='rs', summary=[], encrypted_content='x')] +
                       ([dict(type='message', role='assistant', content=[dict(type='output_text', text=text)])]
                        if text else []))


class PromptFlagTests(unittest.TestCase):
    def test_off_is_byte_identical(self):
        self.assertEqual(prompt('scalemas', 300, 21600), rendered_block('default.md'))
        for arm in ('scalemas', 'no_weight', 'nocomm'):
            self.assertEqual(prompt(arm, 300, 21600), prompt(arm, 300, 21600, False, False, 4))
            self.assertEqual(tools(arm), tools(arm, False))
        self.assertEqual(tools('scalemas')[0]['description'], SHELL_PRIVATE)

    def test_rendered_files_are_current(self):
        for flags, name in RENDERED.items():
            self.assertEqual(rendered_block(name), prompt('scalemas', 300, 21600, *flags[:2], 4, *flags[2:]),
                             name)

    def test_each_sentence_iff_its_flag(self):
        facts = [s.format(N=4) for s in SHARED_FACT_SENTENCES] + [SHARED_SCORE, 'one shared /work.']
        for nostop in (False, True):
            for shared in (False, True):
                text = prompt('scalemas', 300, 21600, nostop, shared, 4)
                self.assertEqual(NOSTOP_RULE.format(N='360') in text, nostop)
                self.assertEqual('Your action limit is 300' in text, not nostop)
                self.assertEqual('consumes an action' in text, not nostop)
                self.assertEqual('Finish with a plain final response' in text, not nostop)
                self.assertEqual('and finishes itself. There is no external input' in text, not nostop)
                self.assertEqual('breaks down work itself, and decides itself;' in text, nostop)
                self.assertIn('the run wall limit is 21600 seconds' if not nostop else
                              'The run wall limit is 21600 seconds.', text)
                for sentence in facts:
                    self.assertEqual(sentence in text, shared, sentence)
                self.assertEqual(INDEPENDENT_SUBMISSION in text, not shared)
                self.assertEqual('best of N' in text, not shared)
                self.assertEqual('independent workspaces' in text.replace('\n', ' '), not shared)
                self.assertEqual("You cannot read peers' code directly" in text, not shared)
                self.assertEqual('your workspace is ready for submission' in text, not nostop and not shared)
                self.assertEqual('once /work is ready for submission' in text, shared and not nostop)
                self.assertEqual(tools('scalemas', shared)[0]['description'], SHELL_SHARED if shared else SHELL_PRIVATE)
        # the substrate tools do not change
        self.assertEqual(tools('scalemas')[1:], tools('scalemas', True)[1:])
        self.assertIn(NOSTOP_RULE.format(N='5'), prompt('nocomm', 8, 300, True))
        from scalemas.prompts import NOSTOP_SUBSTITUTIONS, substitute
        with self.assertRaises(ValueError):  # the replacement is never a silent no-op
            substitute(['no such text'], NOSTOP_SUBSTITUTIONS)
        with self.assertRaises(ValueError):
            prompt('nocomm', 300, 21600, False, True, 4)

    def test_cli_validation(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for extra in (['--arm', 'nocomm'],):
                p = run.parser()
                a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x', '--shared-work', *extra])
                with self.assertRaises(SystemExit):
                    run.validate(p, a)
        p = run.parser()
        a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x'])
        self.assertFalse(a.nostop or a.shared_work)


class PaperPromptTests(unittest.TestCase):
    PARAPHRASE_ONLY = ('There are no assigned roles or coordinator', 'not through named peers', 'not\nvotes',
                       'The author and ranking weights are private', 'No notifications or automatic peer wakeups',
                       'publish reusable code in bounded messages', 'Finish with a plain final response',
                       'independent workspaces', 'one shared /work.')

    def test_verbatim_c4_text(self):
        import hashlib
        from scalemas.prompts import PAPER_LIMITS, PAPER_PROMPT_SHA256, paper_prompt_text
        c4 = paper_prompt_text()
        self.assertEqual(hashlib.sha256(c4.encode()).hexdigest(), PAPER_PROMPT_SHA256)
        self.assertEqual(len(c4.split()), 650)
        self.assertTrue(c4.startswith('You are working on a multi-step task across many sessions.'))
        self.assertTrue(c4.endswith('it is the audit trail, not the payload.'))
        for nostop in (False, True):
            for shared in (False, True):
                text = prompt('scalemas', 300, 21600, nostop, shared, 4, True)
                self.assertTrue(text.startswith(c4 + '\n\n' + PAPER_LIMITS + '\n\n'))
                for phrase in self.PARAPHRASE_ONLY:
                    self.assertNotIn(phrase, text.replace(c4, ''), phrase)
                self.assertEqual(NOSTOP_RULE.format(N='360') in text, nostop)
                self.assertEqual(SHARED_FACT_SENTENCES[0].format(N=4) in text, shared)
                self.assertEqual(INDEPENDENT_SUBMISSION in text, not shared)
                self.assertIn('Use shell for commands (60 seconds maximum each). read_file exposes a file', text)
        self.assertEqual(prompt('nocomm', 300, 21600, paper_prompt=True), prompt('nocomm', 300, 21600))
        self.assertEqual(prompt('scalemas', 300, 21600, paper_prompt=False), rendered_block('default.md'))

    def test_round_decay(self):
        from scalemas.store import Store
        for n in (1, 4, 8):
            p = run.parser()
            a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x', '--round-decay', '--agents', str(n)])
            run.validate(p, a)
            self.assertAlmostEqual(a.decay_per_action, 0.98 ** (1 / n))
            runner = Runner(a, len, None)
            self.assertAlmostEqual(runner.store.gamma, 0.98 ** (1 / n))
            runner.store.journal, runner.store.weights = None, [1.0]
            for _ in range(n):                    # one round: one action per agent
                runner.store.tick()
            self.assertAlmostEqual(runner.store.weights[0], 0.98)
        p = run.parser()
        a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x', '--agents', '4'])
        run.validate(p, a)
        self.assertFalse(hasattr(a, 'decay_per_action'))
        self.assertEqual(Runner(a, len, None).store.gamma, Store(len).gamma)
        self.assertEqual(Store(len).gamma, .98)


class Endless:
    """Scripted replies, then a reply without a call every 10 ms forever (the deadline must end the agent)."""
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    async def create(self, payload):
        self.requests.append({**payload, 'input': list(payload['input'])})
        if self.replies:
            value = self.replies.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        await asyncio.sleep(.01)
        return response()


@needs_mini
class NostopRuntimeTests(unittest.TestCase):
    def run_agent(self, client, wall=1.0, **options):
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d, '--nostop'])
            for key, value in options.items():
                setattr(a, key, value)
            async def scenario():
                runner = Runner(a, lambda s: len(s.split()), client)
                runner.deadline = time.monotonic() + wall
                return await runner.agent(0, Box()), runner
            with patch.object(mini, 'NOSTOP_BACKOFF', .01), patch.object(mini, 'NOSTOP_ERROR_WAIT', .01):
                result, runner = asyncio.run(scenario())
            log = [json.loads(s) for s in (Path(d) / 'agent_0.jsonl').read_text().splitlines()]
            return result, runner, log

    def test_no_call_response_never_ends_the_agent_deadline_does(self):
        client = Endless([response(), text_reply(''), text_reply('thinking aloud'), response(),
                          response(call('shell', command='make')), text_reply('', 'incomplete')])
        started = time.monotonic()
        result, runner, log = self.run_agent(client, wall=.6)
        self.assertGreaterEqual(time.monotonic() - started, .55)
        self.assertEqual(result['status'], 'wall_or_signal')
        self.assertEqual(result['actions'], 1)
        self.assertEqual({r['tool_choice'] for r in client.requests}, {'required'})
        self.assertGreater(result['nostop']['nocall'], 5)
        self.assertGreater(result['nostop']['backoffs'], 0)
        nocalls = [r for r in log if 'nostop_nocall' in r]
        self.assertEqual([r['nostop_nocall'] for r in nocalls[:4]], [1, 2, 3, 4])
        self.assertEqual([r['wait_s'] for r in nocalls[:4]], [0, 0, .01, .02])
        self.assertEqual(nocalls[4]['nostop_nocall'], 1)     # the shell call started the count again
        # history: a reply without a call is kept only when it completed with text
        after = client.requests[4]['input']
        texts = [p['text'] for i in after if i.get('type') == 'message' for p in i['content']]
        self.assertEqual(texts, ['done', 'thinking aloud', 'done'])   # the last: request 3's no-call reply
        self.assertEqual(len(client.requests[2]['input']), len(client.requests[1]['input']))

    def test_action_and_step_limits_do_not_bind(self):
        client = Endless([response(call('shell', command='a')), response(call('shell', command='b')),
                          response(call('shell', command='c'))])
        result, _, _ = self.run_agent(client, wall=.4, actions=1, steps=2)
        self.assertEqual(result['status'], 'wall_or_signal')
        self.assertEqual(result['actions'], 3)
        self.assertGreater(result['calls'], 3)

    def test_transient_failures_retried_until_the_deadline(self):
        http = lambda code: RuntimeError('Responses HTTP %d (request not retried): {"type": "server_error"}' % code)
        client = Endless([http(500), TimeoutError('timed out'), http(429), response(call('shell', command='x')),
                          http(502), http(503), ConnectionResetError('reset'), http(408), http(504)] +
                         [http(500)] * 200)
        result, _, log = self.run_agent(client, wall=.6)
        self.assertEqual(result['status'], 'wall_or_signal')
        self.assertEqual(result['actions'], 1)
        fails = [r['nostop_api_failure'] for r in log if 'nostop_api_failure' in r]
        self.assertEqual(fails[:8], [1, 2, 3, 1, 2, 3, 4, 5])
        self.assertGreaterEqual(len(fails), 8)          # still retrying when the deadline came
        waits = [r['wait_s'] for r in log if 'nostop_api_failure' in r]
        self.assertEqual(waits[:3], [.01, .02, .04])

    def test_deterministic_4xx_is_final(self):
        client = Endless([RuntimeError('Responses HTTP 400 (request not retried): {"type": "invalid_request_error"}')])
        result, _, log = self.run_agent(client, wall=5)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(len(client.requests), 1)

    def test_context_window_and_spending_cap_stop_without_retry(self):
        for text, status in (('{"code": "context_length_exceeded"}', 'context_window'),
                             ('{"type": "insufficient_quota"}', 'spending_cap')):
            client = Endless([RuntimeError('Responses HTTP 400: ' + text)])
            result, _, _ = self.run_agent(client, wall=5)
            self.assertEqual(result['status'], status)
            self.assertEqual(len(client.requests), 1)

    def test_off_still_ends_at_final(self):
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d])
            client = Client([response()])
            async def scenario():
                runner = Runner(a, len, client)
                runner.deadline = time.monotonic() + 30
                return await runner.agent(0, Box())
            result = asyncio.run(scenario())
        self.assertEqual(result['status'], 'final')
        self.assertEqual(client.requests[0]['tool_choice'], 'auto')
        self.assertNotIn('nostop', result)


@needs_mini
class CompactTests(unittest.TestCase):
    def run_agent(self, client, extra, wall=30, **options):
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d, *extra])
            for key, value in options.items():
                setattr(a, key, value)
            async def scenario():
                runner = Runner(a, lambda s: len(s.split()), client)
                runner.deadline = time.monotonic() + wall
                return await runner.agent(0, Box()), runner
            with patch.object(mini, 'NOSTOP_BACKOFF', .01):
                result, runner = asyncio.run(scenario())
            log = [json.loads(s) for s in (Path(d) / 'agent_0.jsonl').read_text().splitlines()]
            return result, log

    def test_off_by_default(self):
        a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', 'x'])
        self.assertFalse(a.compact)
        self.assertEqual(a.compact_at, 200000)
        self.assertEqual(mini.COMPACT_AT, 200000)
        client = Client([response(call('shell', command='x' * 30000)), response()])
        result, log = self.run_agent(client, [])
        self.assertEqual(len(client.requests), 2)
        self.assertNotIn('compaction', result)
        self.assertFalse(any('kind' in row or 'compaction' in row for row in log))

    def test_threshold_triggers_compaction_with_tool_choice_none(self):
        reasoning = {'type': 'reasoning', 'id': 'rs1', 'summary': [], 'encrypted_content': 'opaque'}
        client = Client([response(reasoning, call('shell', command='x' * 20000)), text_reply('SUMMARY A'), response()])
        result, log = self.run_agent(client, ['--compact', '--compact-at', '5000'])
        self.assertEqual(result['status'], 'final')
        self.assertEqual(result['compaction']['compactions'], 1)
        self.assertEqual(result['calls'], 2)                     # the summary request is not a model turn
        summary_request, after = client.requests[1], client.requests[2]
        self.assertEqual(summary_request['tool_choice'], 'none')
        self.assertTrue(summary_request['input'][-1]['content'].startswith(
            'Your conversation has reached its length limit.'))
        self.assertIn(mini.COMPACT_TEAM, summary_request['input'][-1]['content'])
        self.assertFalse(any(i.get('type') == 'reasoning' for i in summary_request['input']))
        self.assertEqual(after['input'][:2], client.requests[0]['input'][:2])      # system prompt + task line
        self.assertEqual(after['input'][2:], [{'role': 'user', 'content': mini.SUMMARY_PREFIX + 'SUMMARY A'}])
        self.assertEqual(after['tool_choice'], 'auto')
        row = next(r['compaction'] for r in log if 'compaction' in r)
        self.assertGreaterEqual(row['tokens_before'], 5000)
        self.assertLess(row['tokens_after'], 5000)
        self.assertEqual([r.get('kind') for r in log if 'response' in r], ['step', 'summary', 'step'])

    def test_no_summary_text_shrinks_instead(self):
        reasoning = {'type': 'reasoning', 'id': 'rs1', 'summary': [], 'encrypted_content': 'opaque'}
        second = response(call('shell', command='b' * 12000))
        second['usage'] = dict(input_tokens=9000, output_tokens=5)     # the estimate's base: this response's input
        client = Client([response(reasoning, call('shell', command='a' * 12000)), second, text_reply(''), response()])
        result, log = self.run_agent(client, ['--compact', '--compact-at', '12000'])
        self.assertEqual(result['status'], 'final')
        self.assertEqual(result['compaction']['failed'], 1)
        self.assertGreaterEqual(result['compaction']['trims'], 2)
        last = client.requests[3]['input']
        self.assertFalse(any(i.get('type') == 'reasoning' for i in last))
        outputs = [i['output'] for i in last if i.get('type') == 'function_call_output']
        self.assertEqual(outputs[0], mini.OMITTED)
        # s3's order; one older turn cannot be halved, so the last resort (the latest step's outputs) follows
        self.assertEqual([r['compaction_trim']['how'] for r in log if 'compaction_trim' in r],
                         ['reasoning', 'outputs', 'latest_outputs'])
        calls = {i['call_id'] for i in last if i.get('type') == 'function_call'}
        self.assertTrue(all(i['call_id'] in calls for i in last if i.get('type') == 'function_call_output'))

    def test_rewritten_histories_carry_no_server_ids(self):
        reasoning = {'type': 'reasoning', 'id': 'rs1', 'summary': [], 'encrypted_content': 'opaque'}
        first = response(reasoning, dict(call('shell', command='a' * 12000), id='fc_1'))
        second = response(dict(call('shell', command='b' * 12000), id='fc_2'))
        second['usage'] = dict(input_tokens=9000, output_tokens=5)
        bad = RuntimeError('Responses HTTP 400 (request not retried): {"message": "provided without its required '
                           'reasoning item"}')
        client = Client([first, second, bad, response()])
        result, log = self.run_agent(client, ['--compact', '--compact-at', '12000'])
        self.assertEqual(result['status'], 'final')                  # the refused summary request: shrink instead
        self.assertEqual(result['compaction']['failed'], 1)
        self.assertIn('refused', next(r['compaction_failed'] for r in log if 'compaction_failed' in r))
        self.assertFalse(any('id' in i for i in client.requests[2]['input'] if isinstance(i, dict)))   # the view
        self.assertFalse(any('id' in i for i in client.requests[3]['input']))                          # after shrink
        self.assertTrue(any(i.get('id') == 'fc_1' for i in client.requests[1]['input']))               # before: as is

    def test_nostop_never_ends_around_a_compaction(self):
        client = Endless([response(call('shell', command='x' * 20000)), text_reply(''),   # summary fails: shrink
                          response(call('shell', command='y' * 20000)), text_reply('SUMMARY B')])
        result, log = self.run_agent(client, ['--nostop', '--compact', '--compact-at', '5000'], wall=.8)
        self.assertEqual(result['status'], 'wall_or_signal')
        kinds = [(r['kind'], c['tool_choice']) for r, c in zip([r for r in log if 'response' in r], client.requests)]
        self.assertIn(('summary', 'none'), kinds)
        self.assertEqual({c for k, c in kinds if k == 'step'}, {'required'})
        self.assertGreaterEqual(result['compaction']['compactions'], 1)
        self.assertGreater(result['calls'], 4)

    def test_overflow_compacts_and_resends(self):
        client = Client([response(call('shell', command='x')), RuntimeError('HTTP 400 {"code": "context_length_exceeded"}'),
                         text_reply('SUMMARY C'), response()])
        result, log = self.run_agent(client, ['--compact'])
        self.assertEqual(result['status'], 'final')
        self.assertEqual(result['compaction'], {'compactions': 1, 'failed': 0, 'trims': 0, 'overflows': 1})
        self.assertEqual(client.requests[2]['tool_choice'], 'none')
        self.assertEqual(client.requests[3]['input'][2]['content'], mini.SUMMARY_PREFIX + 'SUMMARY C')


class FakeShared:
    """Docker stand-in: one dict per volume is the shared /work (None: each container its own); --private-work: one
    dict per private volume is that container's /mywork (none: /mywork does not exist)."""
    volumes, events = {}, []

    def __init__(self, name, image, cpus, memory, cpu_set=None, volume=None, private=None):
        self.name, self.volume, self.private = name, volume, private
        self.fs = FakeShared.volumes.setdefault(volume, {}) if volume else {}
        self.mine = FakeShared.volumes.setdefault(private, {}) if private else None
        FakeShared.events.append(('new', name, volume, private))

    def at(self, path):
        return (self.mine if self.mine is not None else {}) if path.startswith('/mywork') else self.fs

    async def start(self): FakeShared.events.append(('start', self.name))
    async def stop(self): FakeShared.events.append(('stop', self.name))
    async def close(self): FakeShared.events.append(('close', self.name))

    async def exec(self, *command):
        if command[:2] == ('sh', '-c') and command[2].startswith('printf'):
            if command[5].startswith('/mywork') and self.mine is None:
                return {'exit_code': 1, 'output': 'No such file or directory'}
            self.at(command[5])[command[5]] = command[4]
            return {'exit_code': 0, 'output': ''}
        if command[0] == 'cat':
            fs = self.at(command[1])
            return {'exit_code': 0 if command[1] in fs else 1, 'output': fs.get(command[1], '')}
        if command[0] == 'rm':
            return {'exit_code': 0 if self.at(command[1]).pop(command[1], None) is not None else 1, 'output': ''}
        if command[:2] == ('sh', '-c') and command[2].startswith('test ! -e'):
            return {'exit_code': 1 if any(path in self.at(path) for path in command[4:]) else 0, 'output': ''}
        if command[0] == 'git':
            return {'exit_code': 1 if command[2] == '/mywork' and self.mine is None else 0, 'output': 'abc\n'}
        if command[0] == 'find':
            return {'exit_code': 0, 'output': '\n'.join(self.at(command[1] + '/'))}
        raise AssertionError(command)

    async def shell(self, command): return {'exit_code': 0, 'output': command}

    async def export(self, output, task, workspace='/work', into='/submission'):
        FakeShared.events.append(('export', self.name, output.name, workspace))
        (output / task).mkdir(parents=True)
        (output / task / 'submission.tar.gz').write_bytes(('fake archive of %s %s' % (self.name, workspace)).encode())


class Isolated(FakeShared):
    def __init__(self, *args):
        super().__init__(*args)
        self.fs = {}


class LeakyPrivate(FakeShared):
    """A wrong setup: every container's /mywork is the same volume."""
    def __init__(self, *args):
        super().__init__(*args)
        self.mine = FakeShared.volumes.setdefault('one-for-all', {})


class SharedRunTests(unittest.TestCase):
    def setUp(self):
        FakeShared.volumes, FakeShared.events = {}, []
        self.docker_commands = []

    def run_run(self, extra, client, box=FakeShared):
        async def fake_checked(*args, **kwargs):
            self.docker_commands.append(args)
            return ''
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d + '/run', '--agents', '3', *extra])
            with patch.object(run, 'Docker', box), patch.object(run, 'checked', fake_checked), \
                    patch.object(mini, 'NOSTOP_BACKOFF', .01), contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(run.run(a, len, client))
            out = Path(a.out)
            return rc, json.loads((out / 'result.json').read_text()), sorted(
                str(p.relative_to(out)) for p in out.rglob('submission.tar.gz')), (out / 'prompt.txt').read_text()

    @needs_mini
    def test_single_export_of_the_shared_volume(self):
        rc, result, submissions, text = self.run_run(['--shared-work'], Client([response()] * 3))
        self.assertEqual(rc, 0)
        self.assertTrue(result['complete'])
        self.assertEqual(submissions, ['official/shared/org__repo.abc/submission.tar.gz'])
        self.assertEqual(result['shared_work']['submission'], 'official/shared/org__repo.abc/submission.tar.gz')
        self.assertTrue(all('submission' not in r for r in result['agents']))
        exports = [e for e in FakeShared.events if e[0] == 'export']
        self.assertEqual(len(exports), 1)
        # every agent container stopped before the one export
        first_export = FakeShared.events.index(exports[0])
        self.assertEqual({e[1] for e in FakeShared.events[:first_export] if e[0] == 'stop'},
                         {e[1] for e in FakeShared.events if e[0] == 'new'})
        volumes = {e[2] for e in FakeShared.events if e[0] == 'new'}
        self.assertEqual(len(volumes), 1)
        volume = volumes.pop()
        self.assertTrue(volume.startswith('scalemas-'))
        self.assertIn(('docker', 'volume', 'create', '--label', 'scalemas.run=' + volume[9:-5], volume),
                      self.docker_commands)
        self.assertIn(('docker', 'volume', 'rm', volume), self.docker_commands)
        self.assertEqual(FakeShared.volumes[volume], {})     # self-check files removed
        self.assertIn(SHARED_FACT_SENTENCES[0].format(N=3), text)

    def test_self_check_fails_without_a_shared_mount_before_any_api_call(self):
        client = Client([])
        rc, result, submissions, _ = self.run_run(['--shared-work'], client, Isolated)
        self.assertEqual(rc, 2)
        self.assertIn('shared /work self-check failed', result['error'])
        self.assertEqual(client.requests, [])
        self.assertEqual(submissions, [])
        self.assertFalse(result['complete'])

    @needs_mini
    def test_nostop_and_shared_work_run_to_the_deadline(self):
        rc, result, submissions, text = self.run_run(['--shared-work', '--nostop', '--wall', '.5'], Endless([]))
        self.assertEqual([r['status'] for r in result['agents']], ['wall_or_signal'] * 3)
        self.assertTrue(result['complete'], result)
        self.assertEqual(rc, 0)
        self.assertEqual(submissions, ['official/shared/org__repo.abc/submission.tar.gz'])
        self.assertGreaterEqual(result['elapsed_seconds'], .5)
        self.assertIn(NOSTOP_RULE.format(N='%g' % (.5 / 60)), text)

    @needs_mini
    def test_spending_cap_flags_the_run_incomplete(self):
        cap = RuntimeError('Responses HTTP 429 (request not retried): {"code": "insufficient_quota"}')
        rc, result, submissions, _ = self.run_run(['--shared-work', '--nostop', '--wall', '5'], Endless([cap] * 3))
        self.assertEqual(rc, 2)
        self.assertFalse(result['complete'])
        self.assertTrue(result['nostop']['spending_cap'])
        self.assertEqual([e['status'] for e in result['nostop']['early_stops']], ['spending_cap'] * 3)
        self.assertEqual(submissions, ['official/shared/org__repo.abc/submission.tar.gz'])   # still exported, scored

    @needs_mini
    def test_private_work_mounts_one_private_volume_per_agent_submission_only_shared(self):
        rc, result, submissions, text = self.run_run(['--shared-work', '--private-work'], Client([response()] * 3))
        self.assertEqual(rc, 0, result)
        self.assertTrue(result['complete'])
        news = [e for e in FakeShared.events if e[0] == 'new']
        shared = {e[2] for e in news}
        self.assertEqual(len(shared), 1)
        shared = shared.pop()
        self.assertTrue(shared.startswith('scalemas-') and shared.endswith('-work'))
        tag = shared[9:-5]
        privates = [e[3] for e in news]
        self.assertEqual(privates, ['scalemas-%s-mywork-%d' % (tag, i) for i in range(3)])   # distinct, one per agent
        self.assertFalse(any(v.endswith('-work') for v in privates))     # sm_snap.sh picks *-work only
        for v in privates:
            self.assertIn(('docker', 'volume', 'create', '--label', 'scalemas.run=' + tag, v), self.docker_commands)
            # filled from the image's /work as the shared volume is: a throwaway container mounts it at /work first
            init = [c for c in self.docker_commands if c[:2] == ('docker', 'run') and 'type=volume,src=%s,dst=/work' % v in c]
            self.assertEqual(len(init), 1)
            self.assertEqual(init[0][-2], '--entrypoint=true')           # then the agent image (a.image)
            self.assertIn('--network=none', init[0])
            self.assertIn(('docker', 'volume', 'rm', v), self.docker_commands)
            self.assertEqual(FakeShared.volumes[v], {})                  # private self-check files removed
        # the init containers run before any agent container exists (the clock has not started)
        self.assertIn(('docker', 'volume', 'rm', shared), self.docker_commands)
        # the submission: the shared volume only; each /mywork packed apart, as a reference
        self.assertEqual(result['shared_work']['submission'], 'official/shared/org__repo.abc/submission.tar.gz')
        self.assertEqual(submissions, ['official/private/agent_%d/org__repo.abc/submission.tar.gz' % i for i in range(3)]
                         + ['official/shared/org__repo.abc/submission.tar.gz'])
        exports = [e for e in FakeShared.events if e[0] == 'export']
        self.assertEqual([e[3] for e in exports], ['/work', '/mywork', '/mywork', '/mywork'])
        self.assertEqual(exports[0][2], 'shared')
        self.assertEqual([e[1] for e in exports[1:]], [e[1] for e in news])   # agent i's /mywork from its own box
        self.assertTrue(all('submission' not in r for r in result['agents']))
        self.assertEqual(result['private_work']['reference_only'], True)
        self.assertEqual([p['submission'] for p in result['private_work']['agents']],
                         ['official/private/agent_%d/org__repo.abc/submission.tar.gz' % i for i in range(3)])
        self.assertIn(PRIVATE_FACT_SENTENCE, text)
        self.assertIn(PRIVATE_SUBMISSION[1], text)

    def test_private_self_check_fails_when_mywork_is_shared_before_any_api_call(self):
        client = Client([])
        rc, result, submissions, _ = self.run_run(['--shared-work', '--private-work'], client, LeakyPrivate)
        self.assertEqual(rc, 2)
        self.assertIn('private /mywork self-check failed', result['error'])
        self.assertEqual(client.requests, [])
        self.assertEqual(submissions, [])
        # no agent started: every volume removed, nothing kept
        self.assertEqual(sum(c[:3] == ('docker', 'volume', 'rm') for c in self.docker_commands), 4)
        self.assertEqual(result['cleanup_errors'], [])

    @needs_mini
    def test_private_export_failure_is_recorded_only_and_its_partial_package_never_scored(self):
        orig = FakeShared.export
        async def export(box, output, task, workspace='/work', into='/submission'):
            if workspace == '/mywork' and box.name.endswith('-1'):
                await orig(box, output, task, workspace, into)    # docker cp already wrote a (truncated) package
                raise RuntimeError('submission packing skipped files')
            return await orig(box, output, task, workspace, into)
        with patch.object(FakeShared, 'export', export):
            rc, result, submissions, _ = self.run_run(['--shared-work', '--private-work'], Client([response()] * 3))
        self.assertEqual(rc, 0, result)                       # the shared submission is fine: the run is complete
        self.assertTrue(result['complete'])
        self.assertEqual(result['cleanup_errors'], [])
        self.assertEqual(result['shared_work']['submission'], 'official/shared/org__repo.abc/submission.tar.gz')
        self.assertIsNone(result['shared_work']['export_error'])
        failed = result['private_work']['agents'][1]
        self.assertEqual(failed['export_error'], 'submission packing skipped files')
        self.assertNotIn('submission', failed)
        self.assertIn(('docker', 'volume', 'rm', failed['volume']), self.docker_commands)   # removed as usual
        self.assertNotIn('official/private/agent_1/org__repo.abc/submission.tar.gz', submissions)
        self.assertIn('official/private/agent_1.export_failed/org__repo.abc/submission.tar.gz', submissions)
        self.assertIn('official/shared/org__repo.abc/submission.tar.gz', submissions)

    def test_empty_exception_messages_are_recorded_by_type(self):
        # TimeoutError() (a docker command's timeout) has no message: result.json records its type, never ''.
        class Hangs(Isolated):
            async def export(self, output, task, workspace='/work', into='/submission'):
                if self.name.endswith('-1'):
                    await super().export(output, task, workspace, into)   # docker cp wrote a package, then timed out
                    raise TimeoutError()
                return await super().export(output, task, workspace, into)

            async def close(self):
                raise TimeoutError()
        rc, result, submissions, _ = self.run_run(['--check-environment'], None, Hangs)
        self.assertEqual(rc, 2)
        self.assertFalse(result['complete'])
        self.assertEqual(result['agents'][1]['export_error'], 'TimeoutError')
        self.assertNotIn('submission', result['agents'][1])
        self.assertEqual([e['error'] for e in result['cleanup_errors']], ['TimeoutError'] * 3)
        self.assertEqual([e['container'] for e in result['cleanup_errors']],
                         [e[1] for e in FakeShared.events if e[0] == 'new'])
        self.assertIn('official/agent_1/org__repo.abc/submission.tar.gz', submissions)   # on disk; score.py skips it
        self.assertEqual(run.describe(RuntimeError('docker failed: x')), 'docker failed: x')   # a message: as before

    @needs_mini
    def test_shared_work_without_private_work_is_unchanged(self):
        rc, result, submissions, text = self.run_run(['--shared-work'], Client([response()] * 3))
        self.assertEqual(rc, 0)
        self.assertNotIn('private_work', result)
        self.assertEqual([e[3] for e in FakeShared.events if e[0] == 'new'], [None] * 3)
        self.assertFalse(any(c[:2] == ('docker', 'run') for c in self.docker_commands))
        self.assertFalse(any('mywork' in ' '.join(c) for c in self.docker_commands))
        self.assertEqual(submissions, ['official/shared/org__repo.abc/submission.tar.gz'])
        self.assertNotIn('/mywork', text)

    @needs_mini
    def test_off_still_exports_each_agent(self):
        rc, result, submissions, _ = self.run_run([], Client([response()] * 3))
        self.assertEqual(rc, 0)
        self.assertEqual(len(submissions), 3)
        self.assertNotIn('shared_work', result)
        self.assertFalse(any(c[:2] == ('docker', 'volume') for c in self.docker_commands))


class PrivateWorkTests(unittest.TestCase):
    RESULTS_CONFIG = dict(nostop=True, shared_work=True, agents=4, paper_prompt=True)

    def test_cli_validation(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for extra in ([], ['--nostop'], ['--arm', 'nocomm']):
                p = run.parser()
                a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x', '--private-work', *extra])
                with self.assertRaises(SystemExit):
                    run.validate(p, a)
        p = run.parser()
        a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x', '--shared-work', '--private-work'])
        run.validate(p, a)
        self.assertTrue(a.private_work)
        self.assertFalse(run.parser().parse_args(['--task', 'org__repo.abc', '--out', 'x']).private_work)
        with self.assertRaises(ValueError):
            prompt('scalemas', 300, 21600, True, False, 4, False, True)

    def test_prompt_wording_iff_flag_and_only_the_mywork_words(self):
        for nostop in (False, True):
            for paper in (False, True):
                base = dict(nostop=nostop, shared_work=True, agents=4, paper_prompt=paper)
                off = prompt('scalemas', 300, 21600, **base)
                self.assertEqual(off, prompt('scalemas', 300, 21600, **base, private_work=False))
                on = prompt('scalemas', 300, 21600, **base, private_work=True)
                self.assertNotIn('/mywork', off)
                self.assertNotIn(PRIVATE_FACT_SENTENCE, off)
                self.assertIn(PRIVATE_FACT_SENTENCE, on)
                self.assertIn(PRIVATE_SUBMISSION[1], on)
                self.assertNotIn(PRIVATE_SUBMISSION[0] + ' ', on)
                own = SHARED_FACT_SENTENCES[2]
                # exactly: the sentence after "... is its own." and the clause on the submission sentence
                self.assertEqual(on, off.replace(own + ' ' + PRIVATE_SUBMISSION[0],
                                                 own + ' ' + PRIVATE_FACT_SENTENCE + ' ' + PRIVATE_SUBMISSION[1]))
        p = run.parser()
        a = p.parse_args(['--task', 'org__repo.abc', '--out', 'x', '--shared-work', '--private-work', '--nostop',
                          '--paper-prompt'])
        run.validate(p, a)
        from scalemas.prompts import prompt_for
        self.assertEqual(prompt_for(a), prompt('scalemas', 300, 21600, **self.RESULTS_CONFIG, private_work=True))
        a.private_work = False
        self.assertEqual(prompt_for(a), rendered_block('paper_nostop_shared_work.md'))

    def commands(self, coroutine):
        got = []
        async def fake(*args, **kwargs):
            got.append(args)
            return '{"n_skipped": 0}'
        with patch.object(runtime, 'checked', fake):
            asyncio.run(coroutine)
        return got

    def test_docker_mounts(self):
        start = {}
        for private in (None, 'scalemas-t-mywork-0', 'scalemas-t-mywork-1'):
            box = runtime.Docker('n', 'img', 2.5, '6g', '2-11', 'scalemas-t-work', *([private] if private else []))
            start[private] = self.commands(box.start())
        off = start[None]
        self.assertIn('type=volume,src=scalemas-t-work,dst=/work', off[0])
        self.assertFalse(any('/mywork' in ' '.join(c) for c in off))
        for private in ('scalemas-t-mywork-0', 'scalemas-t-mywork-1'):
            on = start[private]
            i = on[0].index('type=volume,src=%s,dst=/mywork' % private)
            self.assertEqual(on[0][i - 1], '--mount')
            self.assertEqual(on[0][:i - 1] + on[0][i + 1:], off[0])        # only the /mywork mount added
            self.assertEqual(on[1][-1], off[1][-1] + ' && test -w /mywork')
            self.assertEqual(on[0].count('type=volume,src=scalemas-t-work,dst=/work'), 1)
        # no private volume: the commands exactly as before the flag existed
        self.assertEqual(self.commands(runtime.Docker('n', 'img', 2.5, '6g', '2-11', 'scalemas-t-work', None).start()), off)

    def test_export_default_unchanged_private_into_its_own_dir(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / 'a').mkdir(); (out / 'a' / 'pack.json').write_text('{"n_skipped": 0}')
            (out / 'b').mkdir(); (out / 'b' / 'pack.json').write_text('{"n_skipped": 0}')
            box = runtime.Docker('n', 'img', 2.5, '6g', None, 'v')
            default = self.commands(box.export(out / 'a', 'org__repo.abc'))
            private = self.commands(box.export(out / 'b', 'org__repo.abc', '/mywork', '/tmp/scalemas_private'))
        self.assertEqual(default, [('docker', 'stop', '-t', '2', 'n'), ('docker', 'start', 'n'),
                                   ('docker', 'exec', 'n', 'python3', '/opt/scalemas/pack_ws.py', '/work', '/submission',
                                    'org__repo.abc'), ('docker', 'cp', 'n:/submission/.', str(out / 'a'))])
        self.assertEqual(private[2], ('docker', 'exec', 'n', 'sh', '-c', 'rm -rf "$1" && mkdir "$1"', 'sh',
                                      '/tmp/scalemas_private'))
        self.assertEqual(private[3], ('docker', 'exec', 'n', 'python3', '/opt/scalemas/pack_ws.py', '/mywork',
                                      '/tmp/scalemas_private', 'org__repo.abc'))
        self.assertEqual(private[4], ('docker', 'cp', 'n:/tmp/scalemas_private/.', str(out / 'b')))


class SharedScoreTests(unittest.TestCase):
    def score(self, config, rows, result=None):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / 'run.json').write_text(json.dumps(config))
            if result is not None:
                (root / 'result.json').write_text(json.dumps(result))
            for name in rows:
                (root / 'official' / name / 'org__repo.abc').mkdir(parents=True)
                (root / 'official' / name / 'org__repo.abc/submission.tar.gz').write_bytes(b'x')
            scored = {str(root / 'official' / name): row for name, row in rows.items()}
            with patch.object(sys, 'argv', ['score.py', str(root), '--no-eval']), \
                    patch.object(score.pb_score, 'score', side_effect=lambda s, *a, **k: {str(s[0]): scored[str(s[0])]}) as f, \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = score.main()
            return rc, json.loads((root / 'score.json').read_text()), f.call_args_list

    def test_shared_run_reports_one_score_never_best_of_n(self):
        rc, result, calls = self.score({'agents': 4, 'task': 'org__repo.abc', 'shared_work': True},
                                       {'shared': {'score': .7}, 'agent_0': {'score': .99}})
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        self.assertTrue(str(calls[0].args[0][0]).endswith('official/shared'))
        self.assertEqual(result['score'], .7)
        self.assertEqual(result['mode'], 'shared_work')
        for key in ('best_of_n', 'mean_score', 'best_valid_partial'):
            self.assertIsNone(result[key])
        self.assertEqual(result['agents'], {})

    def test_private_finals_are_reference_columns_only(self):
        rows = {'shared': {'score': .7}, 'private/agent_0': {'score': .99}, 'private/agent_1': {'score': .5},
                'private/agent_2': {'score': None, 'invalid': 'no eval.json'}}
        rc, result, calls = self.score({'agents': 4, 'task': 'org__repo.abc', 'shared_work': True,
                                        'private_work': True}, rows)
        self.assertEqual(rc, 0)
        self.assertEqual(result['score'], .7)                     # the shared /work, never the private max
        self.assertTrue(result['complete'])
        for key in ('best_of_n', 'mean_score', 'best_valid_partial'):
            self.assertIsNone(result[key])
        self.assertEqual(result['private_max'], .99)
        self.assertEqual(result['private_mean'], (.99 + .5) / 2)
        self.assertEqual((result['private_n_valid'], result['private_expected']), (2, 4))
        self.assertEqual(result['private_final']['agent_3'], {'score': None, 'invalid': 'missing_submission'})
        self.assertTrue(str(calls[0].args[0][0]).endswith('official/shared'))   # scored first
        self.assertEqual(len(calls), 4)
        # without the flag in run.json: no reference columns, one evaluation
        rc, result, calls = self.score({'agents': 4, 'task': 'org__repo.abc', 'shared_work': True}, rows)
        self.assertNotIn('private_max', result)
        self.assertEqual(len(calls), 1)

    def test_private_export_error_row_is_invalid_even_with_a_package(self):
        rows = {'shared': {'score': .7}, 'private/agent_0': {'score': .4}, 'private/agent_1': {'score': .99}}
        result = {'private_work': {'reference_only': True, 'agents': [
            {'agent': 0, 'volume': 'v0', 'submission': 'x'},
            {'agent': 1, 'volume': 'v1', 'export_error': 'submission packing skipped files: {...}'}]}}
        rc, out, calls = self.score({'agents': 2, 'task': 'org__repo.abc', 'shared_work': True, 'private_work': True},
                                    rows, result)
        self.assertEqual(rc, 0)
        self.assertEqual(out['score'], .7)
        self.assertTrue(out['private_final']['agent_1']['invalid'].startswith('export_error: submission packing'))
        self.assertIsNone(out['private_final']['agent_1']['score'])
        self.assertEqual((out['private_max'], out['private_mean'], out['private_n_valid']), (.4, .4, 1))
        self.assertEqual(len(calls), 2)                    # the shared one and agent_0; agent_1 never evaluated

    def test_shared_export_error_is_invalid_even_with_a_package(self):
        result = {'shared_work': {'volume': 'v', 'submission': None,
                                  'export_error': 'submission packing skipped files: {...}'}}
        rc, out, calls = self.score({'agents': 4, 'task': 'org__repo.abc', 'shared_work': True},
                                    {'shared': {'score': .7}}, result)
        self.assertEqual(rc, 2)
        self.assertEqual(calls, [])                                  # never evaluated
        self.assertIsNone(out['score'])
        self.assertFalse(out['complete'])
        self.assertTrue(out['shared']['invalid'].startswith('export_error: submission packing'))
        # no export error recorded (export_error None, as in every results/ run): scored as before
        result['shared_work'].update(submission='official/shared/org__repo.abc/submission.tar.gz', export_error=None)
        rc, out, calls = self.score({'agents': 4, 'task': 'org__repo.abc', 'shared_work': True},
                                    {'shared': {'score': .7}}, result)
        self.assertEqual((rc, out['score'], out['complete'], len(calls)), (0, .7, True, 1))

    def test_agent_export_error_is_invalid_even_with_a_package(self):
        rows = {'agent_0': {'score': .4}, 'agent_1': {'score': .99}, 'agent_2': {'score': .5}}
        result = {'agents': [{'agent': 0, 'status': 'final', 'submission': 'x'},
                             {'agent': 1, 'status': 'final', 'export_error': 'TimeoutError'},
                             {'agent': 2, 'status': 'final', 'export_error': ''}]}   # '' (an older run.py) as well
        rc, out, calls = self.score({'agents': 3, 'task': 'org__repo.abc'}, rows, result)
        self.assertEqual(rc, 2)
        self.assertEqual(len(calls), 1)                              # agent_0 only
        self.assertTrue(str(calls[0].args[0][0]).endswith('official/agent_0'))
        self.assertEqual(out['agents']['agent_1'], {'score': None, 'invalid': 'export_error: TimeoutError'})
        self.assertEqual(out['agents']['agent_2'], {'score': None, 'invalid': 'export_error: no message'})
        self.assertFalse(out['complete'])
        self.assertEqual((out['valid_agents'], out['best_of_n'], out['mean_score'], out['best_valid_partial']),
                         (1, None, None, .4))
        # without result.json (or with no export errors): every package scored as before
        rc, out, calls = self.score({'agents': 3, 'task': 'org__repo.abc'}, rows)
        self.assertEqual((rc, out['complete'], out['best_of_n'], len(calls)), (0, True, .99, 3))

    def test_private_scoring_error_never_costs_the_score(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / 'run.json').write_text(json.dumps({'agents': 2, 'task': 'org__repo.abc', 'shared_work': True,
                                                       'private_work': True}))
            for name in ('shared', 'private/agent_0'):
                (root / 'official' / name / 'org__repo.abc').mkdir(parents=True)
                (root / 'official' / name / 'org__repo.abc/submission.tar.gz').write_bytes(b'x')
            def fake(sources, *a, **k):
                if '/official/private/' in str(sources[0]):
                    raise RuntimeError('docker gone')
                return {str(sources[0]): {'score': .6}}
            with patch.object(sys, 'argv', ['score.py', str(root), '--no-eval']), \
                    patch.object(score.pb_score, 'score', side_effect=fake), contextlib.redirect_stdout(io.StringIO()):
                rc = score.main()
            result = json.loads((root / 'score.json').read_text())
        self.assertEqual(rc, 0)
        self.assertEqual(result['score'], .6)
        self.assertIn('scoring_error', result['private_final']['agent_0']['invalid'])
        self.assertIsNone(result['private_max'])

    def test_shared_run_without_submission_is_incomplete(self):
        rc, result, _ = self.score({'agents': 4, 'task': 'org__repo.abc', 'shared_work': True}, {})
        self.assertEqual(rc, 2)
        self.assertIsNone(result['score'])
        self.assertIsNone(result['best_of_n'])


if __name__ == '__main__':
    unittest.main()
