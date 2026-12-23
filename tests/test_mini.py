import asyncio
import contextlib
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import needs_mini
from test_scalemas import Box, Client, call, response
from scalemas.mini import MINI_VERSION, load_harness
from scalemas.runtime import Runner
import run


@needs_mini
class MiniTests(unittest.TestCase):
    """The real upstream DefaultAgent loop with scripted model responses (no Docker, no API)."""
    def test_real_upstream_loop_and_reasoning_roundtrip(self):
        DefaultAgent, _ = load_harness()
        self.assertEqual(DefaultAgent.__module__, 'minisweagent.agents.default')
        reasoning = {'type': 'reasoning', 'id': 'rs_test', 'summary': [], 'encrypted_content': 'opaque'}
        first = response(reasoning, call('shell', command='hello'))
        with tempfile.TemporaryDirectory() as tmp:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', tmp])
            client = Client([first, response()])
            async def scenario():
                runner = Runner(a, len, client)
                runner.deadline = time.monotonic() + 30
                return await runner.agent(0, Box())
            result = asyncio.run(scenario())
            trajectory = json.loads((Path(tmp) / 'agent_0.mini.json').read_text())
        self.assertEqual(result['status'], 'final')
        self.assertEqual(trajectory['info']['mini_version'], MINI_VERSION)
        self.assertEqual(trajectory['info']['config']['agent_type'], 'minisweagent.agents.default.DefaultAgent')
        self.assertEqual(trajectory['info']['model_stats']['api_calls'], 2)
        self.assertIn(reasoning, client.requests[1]['input'])
        self.assertEqual(client.requests[0]['reasoning'], {'effort': 'high'})
        self.assertEqual(client.requests[0]['model'], 'gpt-6-luna')

    def test_cancel_waits_for_tool_cleanup_before_export(self):
        events = []
        class SlowBox:
            def __init__(self, name, *args): self.name = name
            async def start(self): pass
            async def stop(self): pass
            async def close(self): events.append('close')
            async def shell(self, command):
                events.append('tool_started')
                try:
                    await asyncio.Event().wait()
                finally:
                    await asyncio.sleep(.02)
                    events.append('tool_cleaned')
            async def export(self, output, task):
                assert 'tool_cleaned' in events, events
                events.append('export')
        load_harness()
        with tempfile.TemporaryDirectory() as tmp:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', tmp + '/run',
                                         '--agents', '1', '--wall', '.2'])
            with patch.object(run, 'Docker', SlowBox), contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(run.run(a, len, Client([response(call('shell', command='wait'))])))
            result = json.loads((Path(a.out) / 'result.json').read_text())
        self.assertEqual(rc, 2)
        self.assertEqual(result['agents'][0]['status'], 'wall_or_signal')
        self.assertEqual(events, ['tool_started', 'tool_cleaned', 'export', 'close'])


if __name__ == '__main__':
    unittest.main()
