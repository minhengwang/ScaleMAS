"""Host-side Responses loop; API credentials never enter agent containers."""
import asyncio
import collections
import contextlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import signal
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .store import Store


async def run_command(*args, timeout=120, limit=32000, env=None):
    # Spool output instead of accumulating arbitrary shell output in host RAM.
    with tempfile.TemporaryFile() as output:
        process = await asyncio.create_subprocess_exec(*map(str, args), stdout=output, stderr=output,
                                                       env=env, start_new_session=True)
        try:
            await asyncio.wait_for(process.wait(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            await process.wait()
            raise
        output.seek(0)
        data = output.read(limit + 1)
        text = data[:limit].decode('utf-8', 'replace')
        if len(data) > limit:
            text += '\n[output truncated]'
        return {'exit_code': process.returncode, 'output': text}


async def checked(*args, **kwargs):
    result = await run_command(*args, **kwargs)
    if result['exit_code']:
        raise RuntimeError('%s failed: %s' % (args[0], result['output']))
    return result['output']


READ_FILE = """import hashlib,json,pathlib,sys
p=pathlib.Path(sys.argv[1])
p=(pathlib.Path('/work')/p).resolve()
if not str(p).startswith('/work/') or not p.is_file():
    raise ValueError('only regular files inside /work can be read')
if p.stat().st_size > 2**20: raise ValueError('file exceeds 1 MiB; use shell to inspect it')
b=p.read_bytes(); text=b.decode('utf-8','replace'); off=int(sys.argv[2])
print(json.dumps(dict(resource='File:'+hashlib.sha256(b).hexdigest(),
    path=str(p),offset=off,content=text[off:off+16000],total_chars=len(text))))
"""


class Docker:
    def __init__(self, name, image, cpus, memory, cpu_set=None, volume=None, private=None):
        self.name, self.image = name, image
        self.cpus, self.memory, self.cpu_set = cpus, memory, cpu_set
        # --shared-work: a named Docker volume mounted read-write as /work in every agent's container. Docker fills
        # an empty named volume from the image's /work (files, .git, owner 10001) when the first container mounts it.
        self.volume = volume
        # --private-work: THIS agent's own named volume, mounted read-write as /mywork in this container only
        # (run.py fills it from the image's /work beforehand, as the shared one).
        self.private = private

    async def start(self):
        args = ['docker', 'run', '-d', '--init', '--pull=never', '--name', self.name,
                '--network=none', '--cap-drop=ALL', '--security-opt=no-new-privileges',
                '--pids-limit=256', '--cpus', str(self.cpus), '--memory', self.memory,
                '--memory-swap', self.memory, '--user=10001:10001', '--workdir=/work',
                '--env=OMP_NUM_THREADS=1', '--env=OPENBLAS_NUM_THREADS=1',
                '--env=MKL_NUM_THREADS=1', '--env=MAKEFLAGS=-j1', '--env=CARGO_BUILD_JOBS=1']
        if self.cpu_set:
            args += ['--cpuset-cpus', self.cpu_set]
        if self.volume:
            args += ['--mount', 'type=volume,src=%s,dst=/work' % self.volume]
        if self.private:
            args += ['--mount', 'type=volume,src=%s,dst=/mywork' % self.private]
        await checked(*args, '--entrypoint=sleep', self.image, 'infinity')
        await checked('docker', 'exec', self.name, 'sh', '-c',
                      'test ! -r /reference/executable && test -x /reference/executable && test -w /work'
                      + (' && test -w /mywork' if self.private else ''))

    async def shell(self, command):
        # timeout owns the command process group; the host deadline is a backstop.
        return await run_command('docker', 'exec', self.name, 'timeout', '-k', '5', '60',
                                 'bash', '-lc', command, timeout=75)

    async def read_file(self, path, offset):
        if not isinstance(path, str) or not isinstance(offset, int) or offset < 0:
            raise ValueError('path must be text and offset must be nonnegative')
        data = await checked('docker', 'exec', self.name, 'python3', '-c', READ_FILE,
                             path, str(offset), limit=120000)
        return json.loads(data)

    async def export(self, output, task, workspace='/work', into='/submission'):
        # Kill ALL background processes, then restart only the image's sleep PID1
        # to pack the now-frozen workspace. No agent turn runs after this point.
        # --private-work packs /mywork (reference only) into a fresh directory of its own (`into`).
        await checked('docker', 'stop', '-t', '2', self.name)
        await checked('docker', 'start', self.name)
        if into != '/submission':
            await checked('docker', 'exec', self.name, 'sh', '-c', 'rm -rf "$1" && mkdir "$1"', 'sh', into)
        await checked('docker', 'exec', self.name, 'python3', '/opt/scalemas/pack_ws.py',
                      workspace, into, task, timeout=600)
        output.mkdir(parents=True, exist_ok=True)
        await checked('docker', 'cp', self.name + ':' + into + '/.', str(output), timeout=600)
        meta = json.loads((output / 'pack.json').read_text())
        if meta['n_skipped']:
            raise RuntimeError('submission packing skipped files: %r' % meta)

    async def stop(self):
        await checked('docker', 'stop', '-t', '2', self.name)

    async def exec(self, *command):
        """A no-API helper command inside the container as the agent user (the shared-work self-check)."""
        return await run_command('docker', 'exec', self.name, *command, timeout=60)

    async def close(self):
        await checked('docker', 'rm', '-f', self.name)


class Responses:
    def __init__(self, base_url, key, timeout, concurrency=2):
        self.url = base_url.rstrip('/') + '/responses'
        self.key, self.timeout = key, timeout
        # As many HTTP threads as the run's model-call gate has permits (--api-concurrency).
        self.executor = ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix='responses-http')

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)

    def error_details(self, exc):
        # Only selected API diagnostic fields; never log headers or request data.
        try:
            error = json.loads(exc.read(16384)).get('error', {})
            details = {k: error[k] for k in ('type', 'code', 'param', 'message')
                       if isinstance(error.get(k), str)}
            text = json.dumps(details, ensure_ascii=False)
            if self.key:
                text = text.replace(self.key, '[REDACTED]')
            text = re.sub(r'sk-[A-Za-z0-9_-]+', '[REDACTED]', text)
            return text[:2000]
        except (ValueError, TypeError, AttributeError, OSError):
            return 'error details unavailable'

    async def create(self, payload):
        def request():
            req = urllib.request.Request(self.url, data=json.dumps(payload).encode(),
                headers={'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json'})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                raise RuntimeError('Responses HTTP %d (request not retried): %s' %
                                   (exc.code, self.error_details(exc))) from None
        # No automatic retries: ambiguous failures may already have been billed.
        return await asyncio.get_running_loop().run_in_executor(self.executor, request)


class DollarBudget:
    """Conservative Luna standard-tier ceiling, in integer nanodollars.

    Official rates checked on 20 November 2026, including long-context, cache-write
    and regional premiums: $0.275/M input and $0.825/M output. Reserve the entire 1.05M
    context before dispatch, so encrypted reasoning needs no local estimate.
    Settlement remains an upper bound, not an invoice or cached-token estimate.
    Ambiguous requests retain their full reservation; never retry them.
    """
    def __init__(self, usd):
        from decimal import Decimal
        self.limit = int(Decimal(str(usd)) * 1_000_000_000)
        self.used = self.reserved = 0

    def reserve(self, output):
        amount = 1_050_000 * 275 + output * 825
        if self.used + self.reserved + amount > self.limit:
            return 0
        self.reserved += amount
        return amount

    def settle(self, reservation, usage):
        if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0
                for k in ('input_tokens', 'output_tokens')):
            raise RuntimeError('Missing dollar usage: retaining full reservation')
        amount = usage['input_tokens'] * 275 + usage['output_tokens'] * 825
        if amount > reservation:
            raise RuntimeError('Usage exceeds reserved model bound; stop and audit')
        self.reserved -= reservation
        self.used += amount

    def report(self):
        return dict(limit_usd=self.limit / 1e9, accounted_upper_bound_usd=self.used / 1e9,
                    uncertain_reserved_usd=self.reserved / 1e9,
                    total_upper_bound_usd=(self.used + self.reserved) / 1e9)


class Gate:
    """The run's model-call gate: at most ``n`` model requests (step and compaction-summary requests alike) of all
    the run's agents in flight at once (--api-concurrency), the waiters granted strictly first come, first served.

    A request holds its permit from its grant until its response is in (or its failure is raised: the permit goes
    back, and a resend waits outside the gate and queues again); waiting just waits (no error, no retry). With
    n >= --agents nobody ever waits (as in the runs in results/: --api-concurrency = --agents = 4); with 8 agents and
    4 permits at most 4 requests are in flight and the others queue. Every request is one
    row of <run>/gate.jsonl (agent, kind, wait_s, hold_s, in-flight count at its grant including itself, requests
    queued ahead of it on arrival, outcome); ``report()`` is result.json's "gate". Event-loop only (no locking): every
    model request runs on the run's asyncio loop."""

    def __init__(self, n, log_path=None, clock=time.monotonic):
        if int(n) < 1:
            raise ValueError('gate needs n >= 1')
        self.n, self.log_path, self.clock = int(n), (Path(log_path) if log_path else None), clock
        self.held = 0                       # permits granted and not yet given back
        self.queue = collections.deque()    # waiters' futures, oldest first
        self.requests = self.waited = self.gave_up = 0
        self.max_inflight = self.max_queued = 0
        self.wait_s = self.hold_s = self.max_wait_s = 0.0
        self.wait_by_agent = {}

    async def acquire(self):
        """A permit, after every earlier waiter (FIFO). Cancelled while waiting: no permit is held afterwards."""
        if self.held < self.n and not self.queue:
            self.held += 1
            return
        future = asyncio.get_running_loop().create_future()
        self.queue.append(future)
        self.max_queued = max(self.max_queued, len(self.queue))
        try:
            await future
        except asyncio.CancelledError:
            if future.done() and not future.cancelled():
                self.release()              # granted just as it was cancelled: hand the permit on
            else:
                try:
                    self.queue.remove(future)
                except ValueError:
                    pass
            self.gave_up += 1
            raise

    def release(self):
        """The permit back: straight to the oldest live waiter (the in-flight count unchanged), else freed."""
        while self.queue:
            future = self.queue.popleft()
            if not future.done():
                future.set_result(None)
                return
        self.held -= 1

    @contextlib.asynccontextmanager
    async def slot(self, agent=None, kind='step'):
        """``async with gate.slot(agent, kind):`` around one model request (the permit held for the whole body)."""
        arrived, ahead = self.clock(), len(self.queue)
        await self.acquire()
        granted = self.clock()
        inflight = self.held
        self.max_inflight = max(self.max_inflight, inflight)
        wait = granted - arrived
        self.requests += 1
        self.wait_s += wait
        self.max_wait_s = max(self.max_wait_s, wait)
        self.waited += wait > 0.001
        self.wait_by_agent[agent] = self.wait_by_agent.get(agent, 0.0) + wait
        outcome = 'ok'
        try:
            yield
        except BaseException as exc:
            outcome = type(exc).__name__
            raise
        finally:
            self.release()
            hold = self.clock() - granted
            self.hold_s += hold
            if self.log_path is not None:
                with self.log_path.open('a') as f:
                    f.write(json.dumps({'t': round(time.time(), 3), 'agent': agent, 'kind': kind,
                                        'wait_s': round(wait, 3), 'hold_s': round(hold, 3), 'inflight': inflight,
                                        'queued_ahead': ahead, 'outcome': outcome}) + '\n')

    def report(self):
        return dict(permits=self.n, requests=self.requests, max_inflight=self.max_inflight,
                    max_queued=self.max_queued, waited_requests=self.waited,
                    gate_wait_minutes=round(self.wait_s / 60, 2), max_wait_s=round(self.max_wait_s, 1),
                    mean_wait_s=round(self.wait_s / self.requests, 2) if self.requests else None,
                    busy_permit_minutes=round(self.hold_s / 60, 2), gave_up_waiting=self.gave_up,
                    wait_minutes_by_agent={str(k): round(v / 60, 2) for k, v in sorted(
                        self.wait_by_agent.items(), key=lambda kv: str(kv[0]))})


class Budget:
    """Reserve maximum output before each call, including concurrent calls.

    Failed/ambiguous calls retain their reservation. Input tokens are metered but
    not capped here: use a metering proxy for a hard dollar ceiling.
    """
    def __init__(self, limit):
        self.limit, self.used, self.reserved, self.input_tokens = limit, 0, 0, 0

    def reserve(self, maximum):
        n = min(maximum, self.limit - self.used - self.reserved)
        if n < 16:
            return 0
        self.reserved += n
        return n

    def settle(self, reserved, usage):
        if not isinstance(usage, dict) or not isinstance(usage.get('output_tokens'), int):
            raise RuntimeError('Missing usage: retaining reservation and stopping this agent')
        self.reserved -= reserved
        self.used += usage['output_tokens']
        self.input_tokens += usage.get('input_tokens', 0)


class Runner:
    def __init__(self, args, count_tokens, client):
        self.args, self.client = args, client
        self.out = Path(args.out)
        self.store = Store(count_tokens, citation_weight=args.arm != 'no_weight',
                           journal=self.out / 'datastore.jsonl',
                           **({'gamma': args.decay_per_action} if getattr(args, 'round_decay', False) else {}))
        self.budget = Budget(args.total_output_tokens)
        self.dollars = DollarBudget(args.usd) if getattr(args, 'usd', None) is not None else None
        self.gate = Gate(args.api_concurrency, self.out / 'gate.jsonl')   # every model request of the run
        self.stop = asyncio.Event()
        self.resources = set()
        self.deadline = 0

    async def dispatch(self, box, name, arguments):
        if name == 'shell':
            return await box.shell(**arguments)
        if name == 'read_file':
            result = await box.read_file(**arguments)
            self.resources.add(result['resource'])
            # Save exposed source text for auditing immutable resource references.
            with (self.out / 'resources.jsonl').open('a') as f:
                f.write(json.dumps(result) + '\n')
            return result
        if self.args.arm == 'nocomm':
            raise ValueError('communication disabled')
        if name == 'publish_message':
            return self.store.publish(**arguments, resources=self.resources)
        if name == 'search_datastore':
            return self.store.search(**arguments)
        if name == 'visit_messages':
            return self.store.visit(**arguments)
        raise ValueError('unknown tool: ' + name)

    async def agent(self, index, box):
        from .mini import run_agent
        return await run_agent(self, index, box)
