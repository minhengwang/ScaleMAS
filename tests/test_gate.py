"""runtime.Gate (the run's model-call gate, --api-concurrency): the cap under concurrency, FIFO grants, release on
error and on cancellation, the log rows and report; Session's real request path (8 agents, 4 permits) through it.
No Docker, no API, no mini-swe-agent."""
import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scalemas import mini  # noqa: E402
from scalemas.runtime import Gate, Runner  # noqa: E402
import run  # noqa: E402


class GateTests(unittest.TestCase):
    def test_cap_respected_and_fifo_under_concurrency(self):
        with tempfile.TemporaryDirectory() as d:
            gate = Gate(4, Path(d) / 'gate.jsonl')
            state = {'now': 0, 'max': 0}
            order = []

            async def request(i):
                async with gate.slot(i, 'step'):
                    order.append(i)
                    state['now'] += 1
                    state['max'] = max(state['max'], state['now'])
                    await asyncio.sleep(0.01 * (1 + i % 3))
                    state['now'] -= 1

            async def scenario():
                tasks = []
                for i in range(16):
                    tasks.append(asyncio.create_task(request(i)))
                    await asyncio.sleep(0)          # arrival order = i
                await asyncio.gather(*tasks)
            asyncio.run(scenario())
            rows = [json.loads(s) for s in (Path(d) / 'gate.jsonl').read_text().splitlines()]
        self.assertEqual(state['max'], 4)
        self.assertEqual(order, list(range(16)))     # granted first come, first served
        self.assertEqual(gate.held, 0)
        r = gate.report()
        self.assertEqual((r['permits'], r['requests'], r['max_inflight'], r['waited_requests']), (4, 16, 4, 12))
        self.assertGreater(r['gate_wait_minutes'], 0)
        self.assertEqual(len(rows), 16)
        self.assertTrue(all(1 <= row['inflight'] <= 4 and row['outcome'] == 'ok' for row in rows))
        self.assertEqual(max(row['queued_ahead'] for row in rows), 11)

    def test_released_on_error(self):
        gate = Gate(2)

        async def failing(i):
            async with gate.slot(i):
                await asyncio.sleep(0.005)
                raise RuntimeError('Responses HTTP 500')

        async def fine(i):
            async with gate.slot(i):
                await asyncio.sleep(0.005)
                return i

        async def scenario():
            results = await asyncio.gather(*[failing(i) for i in range(5)], *[fine(i) for i in range(5, 8)],
                                           return_exceptions=True)
            return results
        results = asyncio.run(scenario())
        self.assertEqual(sum(isinstance(x, RuntimeError) for x in results), 5)
        self.assertEqual(results[5:], [5, 6, 7])
        self.assertEqual(gate.held, 0)
        self.assertEqual(len(gate.queue), 0)
        self.assertEqual(gate.report()['max_inflight'], 2)

    def test_cancelled_waiter_holds_nothing(self):
        gate = Gate(1)

        async def scenario():
            await gate.acquire()                    # the one permit, held
            waiter = asyncio.create_task(gate.acquire())
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertEqual(len(gate.queue), 0)
            gate.release()
            self.assertEqual(gate.held, 0)
            # granted and cancelled before it ran: the permit passes on to the next waiter
            await gate.acquire()
            first = asyncio.create_task(gate.acquire())
            second = asyncio.create_task(gate.acquire())
            await asyncio.sleep(0)
            gate.release()                          # handed to `first` ...
            first.cancel()                          # ... cancelled before it resumes
            with self.assertRaises(asyncio.CancelledError):
                await first
            await asyncio.wait_for(second, 1)       # `second` got the permit
            self.assertEqual(gate.held, 1)
            gate.release()
            self.assertEqual(gate.held, 0)
        asyncio.run(scenario())

    def test_no_wait_when_permits_cover_agents(self):
        gate = Gate(4)

        async def scenario():
            async def one(i):
                async with gate.slot(i):
                    await asyncio.sleep(0.01)
            await asyncio.gather(*[one(i) for i in range(4)])
        asyncio.run(scenario())
        self.assertEqual(gate.report()['waited_requests'], 0)


class SlowClient:
    """A Responses stand-in that counts the requests in flight."""
    def __init__(self):
        self.now = self.max = self.n = 0

    async def create(self, payload):
        self.now += 1
        self.n += 1
        self.max = max(self.max, self.now)
        try:
            await asyncio.sleep(0.02)
            if self.n % 5 == 0:
                raise RuntimeError('Responses HTTP 503 (request not retried): x')
            return {'output': [], 'status': 'completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}
        finally:
            self.now -= 1


class SessionThroughGateTests(unittest.TestCase):
    def test_eight_agents_four_permits(self):
        class Interrupt(Exception):
            pass
        with tempfile.TemporaryDirectory() as d:
            a = run.parser().parse_args(['--task', 'org__repo.abc', '--out', d, '--agents', '8',
                                         '--api-concurrency', '4', '--compact'])
            client = SlowClient()

            async def scenario():
                runner = Runner(a, len, client)
                runner.deadline = time.monotonic() + 60
                sessions = [mini.Session(runner, i, None, None, Interrupt) for i in range(8)]

                async def agent(s):
                    for choice, kind in [('auto', 'step')] * 3 + [('none', 'summary')]:
                        try:
                            await s.exchange([{'role': 'user', 'content': 'x'}], choice, kind)
                        except RuntimeError:            # a failed request: its permit given back
                            pass
                await asyncio.gather(*[agent(s) for s in sessions])
                return runner
            runner = asyncio.run(scenario())
            rows = [json.loads(s) for s in (Path(d) / 'gate.jsonl').read_text().splitlines()]
        self.assertEqual(client.max, 4)
        self.assertEqual(runner.gate.held, 0)
        r = runner.gate.report()
        self.assertEqual((r['requests'], r['max_inflight']), (32, 4))
        self.assertEqual(sorted({row['agent'] for row in rows}), list(range(8)))
        self.assertEqual(sum(row['kind'] == 'summary' for row in rows), 8)
        self.assertTrue(any(row['outcome'] == 'RuntimeError' for row in rows))
        self.assertEqual(runner.budget.reserved, sum(a.max_output_tokens for row in rows
                                                     if row['outcome'] == 'RuntimeError'))


if __name__ == '__main__':
    unittest.main()
