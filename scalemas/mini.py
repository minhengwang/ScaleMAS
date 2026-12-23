"""mini-SWE-agent DefaultAgent with ScaleMAS Model/Environment adapters.

The upstream synchronous run/step/query/execute loop runs in one explicit thread
per agent. API calls, budgets, datastore mutations and container processes stay
on the shared asyncio loop. Cancellation drains that thread before export.
"""
import asyncio
import concurrent.futures
import functools
import http.client
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from .prompts import prompt_for, task_line, tools

MINI_VERSION = '2.4.6'
# --nostop (opt-in; README "Opt-in flags"), following s3's no-stop rule (arXiv 2611.08615): every step request carries
# tool_choice NOSTOP_CHOICE; a response without a function call never ends the agent: the next request goes on the same
# history (the response's items kept only when it completed with text), immediately for the first
# NOSTOP_NOCALL_LIMIT - 1 in a row, then after NOSTOP_BACKOFF s doubled each time up to NOSTOP_BACKOFF_MAX (30, 60,
# 120, 120 ... s). A transient model-request failure (HTTP 408 / 409 / 429 without insufficient_quota / 5xx, a timeout,
# a dropped connection, an unreadable body) is sent again on the same history until the deadline, after
# NOSTOP_ERROR_WAIT s doubled each time up to NOSTOP_ERROR_WAIT_MAX (15, 30, 60, 120, 120 ... s; a successful response
# starts again at 15). Only the deadline bounds these retries (s3 instead retries in its transport, then resumes a
# failed turn at most 3 times in a row). Final: a spending cap (insufficient_quota, e.g. from a metering proxy's dollar
# cap), a context-window overflow that --compact did not cure, any other 4xx (deterministic) and our own failures.
# Action and step limits are not applied. So an agent ends at the wall deadline, the shared output-token or dollar
# budget, a spending cap, a final API error, or (without --compact) the context window.
NOSTOP_CHOICE = 'required'
NOSTOP_NOCALL_LIMIT = 3
NOSTOP_BACKOFF, NOSTOP_BACKOFF_MAX = 30.0, 120.0
NOSTOP_ERROR_WAIT, NOSTOP_ERROR_WAIT_MAX = 15.0, 120.0
TRANSIENT_HTTP = re.compile(r'Responses HTTP (408|409|429|5\d\d)\b')


def nostop_wait(nocall):
    """Seconds before the request that follows the ``nocall``-th response in a row without a function call."""
    if nocall < NOSTOP_NOCALL_LIMIT:
        return 0.0
    return float(min(NOSTOP_BACKOFF_MAX, NOSTOP_BACKOFF * 2 ** min(nocall - NOSTOP_NOCALL_LIMIT, 16)))


# --compact (opt-in; README "Opt-in flags"), following s3's context compaction (arXiv 2611.08615): the history's size
# is estimated as the last step response's input tokens + the characters added since / CHARS_PER_TOKEN (after a
# rewrite: every item's characters / CHARS_PER_TOKEN + the encrypted reasoning's characters / 4); at or over
# --compact-at before a step's request, one more request (the summary request, tool_choice "none" -- also under
# --nostop) asks the agent for a summary on a view of the history that fits VIEW_FACTOR x --compact-at (no reasoning
# items; the oldest tool outputs omitted while it does not fit); the history then becomes the first two messages (the
# system prompt with the task, the task line) + SUMMARY_PREFIX + the summary. No summary text (or the summary request
# too long): the history is shrunk instead (older steps' reasoning items removed, else the oldest half of the tool
# outputs not yet omitted, the latest step's excepted). The texts are s3's, verbatim; the agent's first message says
# nothing about compaction (neither does s3's).
CHARS_PER_TOKEN = 3
COMPACT_AT = 200000
VIEW_FACTOR = 1.2
COMPACT_REQUEST = (
    "Your conversation has reached its length limit. It will be replaced by the first message above (the task) "
    "and a summary that you write now. Write that summary: the state of your work, what you have done and found "
    "out, the files you changed, %swhat is unfinished. Reply with the summary only; do not call any tool.")
COMPACT_TEAM = "what you know of your teammates' work (their messages included), "
SUMMARY_PREFIX = ("Your earlier conversation reached its length limit and was replaced by this summary, which you "
                  "wrote just before:\n\n")
OMITTED = "[output omitted to fit the context]"
DROPPED = "[%d earlier messages of this conversation were removed to fit the context]"
DROPPED_RE = re.compile(re.escape(DROPPED).replace("%d", r"(\d+)"))


def text_of(item):
    """The text an item carries for the model (never the encrypted reasoning)."""
    kind = item.get('type', 'message')
    if kind == 'function_call':
        return '%s %s' % (item.get('name') or '', item.get('arguments') or '')
    if kind == 'function_call_output':
        return str(item.get('output') or '')
    if kind == 'reasoning':
        return ' '.join(str(x.get('text') or '') for x in item.get('summary') or [] if isinstance(x, dict))
    content = item.get('content')
    if isinstance(content, str):
        return content
    return ''.join(str(x.get('text') or x.get('refusal') or '') for x in content or [] if isinstance(x, dict))


def chars(item):
    return 8 + len(text_of(item))


def without_id(item):
    """An input item without its server id (store is false), as s3 sends every item: an id-carrying item
    whose reasoning item was removed by a rewrite may otherwise be refused (only rewritten histories, --compact)."""
    return {k: v for k, v in item.items() if k != 'id'}


def history_of(messages):
    """The Responses input items of mini's messages (raw response items kept, encrypted reasoning included)."""
    history = []
    for message in messages:
        items = message.get('extra', {}).get('responses_items')
        if items is not None:
            history.extend(items)
        else:
            history.append({'role': message['role'], 'content': message['content']})
    return history


def nostop_error_wait(failures):
    """Seconds before resending after the ``failures``-th transient failure in a row (15, 30, 60, 120, 120 ...)."""
    return float(min(NOSTOP_ERROR_WAIT_MAX, NOSTOP_ERROR_WAIT * 2 ** min(failures - 1, 16)))


def terminal_api_error(exc):
    """A failed request that sending again cannot fix (nostop only): the agent's status, or 'error' (raised as it is),
    or None when the failure is transient (sent again)."""
    text = str(exc)
    if 'insufficient_quota' in text:
        return 'spending_cap'
    if 'context_length_exceeded' in text:
        return 'context_window'
    if TRANSIENT_HTTP.search(text):
        return None
    if text.startswith('Responses HTTP'):
        return 'error'                  # another 4xx: the same request would fail again
    if isinstance(exc, (OSError, TimeoutError, ValueError, http.client.HTTPException, concurrent.futures.TimeoutError)):
        return None                     # timeouts, URLError, resets, a truncated or unreadable body
    return 'error'


@functools.lru_cache(maxsize=1)
def load_harness():
    # Do not implicitly read mini's user-wide .env or create config under home.
    keys = ('MSWEA_GLOBAL_CONFIG_DIR', 'MSWEA_SILENT_STARTUP')
    previous = {k: os.environ.get(k) for k in keys}
    try:
        with tempfile.TemporaryDirectory(prefix='scalemas-mini-config-') as directory:
            os.environ.update(MSWEA_GLOBAL_CONFIG_DIR=directory, MSWEA_SILENT_STARTUP='1')
            import minisweagent
            from minisweagent.agents.default import DefaultAgent
            from minisweagent.exceptions import InterruptAgentFlow
            if minisweagent.__version__ != MINI_VERSION:
                raise RuntimeError('install mini-swe-agent==' + MINI_VERSION)
            return DefaultAgent, InterruptAgentFlow
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class Bridge:
    def __init__(self, loop):
        self.loop = loop
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.pending = set()
        self.running = set()

    def call(self, coroutine):
        with self.lock:
            if self.closed.is_set():
                coroutine.close()
                raise concurrent.futures.CancelledError()
            async def guarded():
                task = asyncio.current_task()
                self.running.add(task)
                try:
                    if self.closed.is_set():
                        raise asyncio.CancelledError()
                    return await coroutine
                finally:
                    coroutine.close()
                    self.running.discard(task)
            future = asyncio.run_coroutine_threadsafe(guarded(), self.loop)
            self.pending.add(future)
        try:
            return future.result()
        finally:
            with self.lock:
                self.pending.discard(future)

    def cancel(self):
        with self.lock:
            self.closed.set()
            def stop_tasks():
                for task in self.running:
                    task.cancel()
            self.loop.call_soon_threadsafe(stop_tasks)

    async def drain(self):
        if self.running:
            await asyncio.gather(*list(self.running), return_exceptions=True)


class Session:
    def __init__(self, runner, index, box, bridge, interrupt):
        self.runner, self.box, self.bridge, self.interrupt = runner, box, bridge, interrupt
        self.index = index                  # the gate's log rows (runtime.Gate)
        self.actions = self.calls = 0
        self.final_turn = False
        self.nocall = self.failures = 0     # nostop: responses without a call / failed requests, in a row
        self.nostop = {'nocall': 0, 'backoffs': 0, 'backoff_s': 0.0, 'api_retries': 0}
        self.base, self.base_len = 0, 0     # --compact: the last step response's input tokens, the items it was sent
        self.estimate_cache = 0             # --compact: the estimate before the latest request (logged)
        self.compaction = {'compactions': 0, 'failed': 0, 'trims': 0, 'overflows': 0}
        self.log_path = Path(runner.args.out) / ('agent_%d.jsonl' % index)

    def log(self, row):
        with self.log_path.open('a') as f:
            f.write(json.dumps(row) + '\n')

    def finish(self, status, submission=''):
        raise self.interrupt({'role': 'exit', 'content': status,
                              'extra': {'exit_status': status, 'submission': submission}})

    async def query(self, messages):
        r, a = self.runner, self.runner.args
        if not a.nostop:
            return await self.send(messages)
        while True:
            wait = nostop_wait(self.nocall) if self.nocall else (nostop_error_wait(self.failures) if self.failures else 0.0)
            if wait:
                left = r.deadline - time.monotonic()
                if self.nocall:
                    self.nostop['backoffs'] += 1
                    self.nostop['backoff_s'] += max(0.0, min(wait, left))
                await asyncio.sleep(max(0.0, min(wait, left)))
            try:
                message = await self.send(messages)
            except self.interrupt:
                raise
            except Exception as exc:
                status = terminal_api_error(exc)
                if status:
                    self.log({'turn': self.calls, 'nostop_stop': status,
                              'error': (type(exc).__name__ + ': ' + str(exc))[:400]})
                    if status == 'error':
                        raise
                    self.finish(status)
                self.failures += 1
                self.log({'turn': self.calls, 'nostop_api_failure': self.failures, 'wait_s': nostop_error_wait(self.failures),
                          'error': (type(exc).__name__ + ': ' + str(exc))[:400]})
                self.nostop['api_retries'] += 1
                continue
            self.failures = 0
            if message['extra']['actions']:
                self.nocall = 0
            else:
                self.nocall += 1
                self.nostop['nocall'] += 1
                items = message['extra']['responses_items']
                self.log({'turn': self.calls - 1, 'nostop_nocall': self.nocall, 'wait_s': nostop_wait(self.nocall),
                          'response_status': message['extra']['response_status'],
                          'text_chars': len(message['content']), 'types': [str(i.get('type')) for i in items]})
                # As s3: a response without a call stays in the history only when it completed with text; otherwise
                # the next request is sent on the unchanged history.
                if not (message['extra']['response_status'] == 'completed' and message['content']):
                    message['extra']['responses_items'] = []
            return message

    async def send(self, messages):
        """A step's request; --compact: the history compacted first when its estimate reaches --compact-at, and once
        more (then the request sent again) when the API says it is too long."""
        a = self.runner.args
        if not a.compact:
            return await self.request(messages)
        self.estimate_cache = self.estimate(messages)
        if self.estimate_cache >= a.compact_at:
            await self.compact(messages)
            self.estimate_cache = self.estimate(messages)
        try:
            return await self.request(messages)
        except self.interrupt:
            raise
        except Exception as exc:
            if 'context_length_exceeded' not in str(exc):
                raise
            self.compaction['overflows'] += 1
            self.log({'turn': self.calls, 'compaction_overflow': str(exc)[:300]})
            await self.compact(messages)
            return await self.request(messages)

    def estimate(self, messages):
        """The size estimate (as in s3): the last step response's input tokens + the characters added since /
        CHARS_PER_TOKEN."""
        history = history_of(messages)
        return self.base + sum(chars(i) for i in history[self.base_len:]) // CHARS_PER_TOKEN

    def restart(self, messages):
        """After a rewrite: every item's characters / CHARS_PER_TOKEN + the encrypted reasoning's characters / 4."""
        history = history_of(messages)
        self.base_len = 0
        self.base = sum(len(str(i.get('encrypted_content') or '')) for i in history if i.get('type') == 'reasoning') // 4

    async def compact(self, messages):
        """Compaction (as in s3): the summary request on a view that fits; the history (mini's message list, rewritten in
        place) becomes the first two messages + SUMMARY_PREFIX + the summary. No summary: shrink instead."""
        a = self.runner.args
        before = self.estimate(messages)
        request = COMPACT_REQUEST % (COMPACT_TEAM if a.arm != 'nocomm' else '')
        summary, why = '', ''
        try:
            response = await self.exchange(self.summary_view(messages) + [{'role': 'user', 'content': request}],
                                           'none', 'summary')
            summary = '\n'.join(part.get('text', '') for item in response.get('output', [])
                                if item.get('type') == 'message' for part in item.get('content', [])
                                if part.get('type') == 'output_text').strip()
            why = '' if summary else 'no summary text'
        except self.interrupt:
            raise
        except Exception as exc:
            text = str(exc)
            if 'context_length_exceeded' in text:
                why = 'the summary request was too long: %s' % text[:300]
            elif text.startswith('Responses HTTP 400'):
                why = 'the summary request was refused: %s' % text[:300]     # shrink instead (s3 repairs once)
            else:
                raise                       # the history intact; the caller's failure rule applies
        if not summary:
            self.compaction['failed'] += 1
            self.log({'turn': self.calls, 'compaction_failed': why, 'tokens_before': before})
            shrunk = False
            while self.estimate(messages) >= a.compact_at and self.shrink(messages):
                shrunk = True
            if not shrunk and self.estimate(messages) >= a.compact_at:
                self.finish('context_window')
            return
        messages[:] = messages[:2] + [{'role': 'user', 'content': SUMMARY_PREFIX + summary}]
        self.restart(messages)
        self.compaction['compactions'] += 1
        self.log({'turn': self.calls, 'compaction': {'tokens_before': before, 'tokens_after': self.estimate(messages),
                                                     'summary_chars': len(summary)}})

    def summary_view(self, messages):
        """The view the summary request is sent on (as in s3): the history without reasoning items, under
        VIEW_FACTOR x --compact-at (characters / CHARS_PER_TOKEN): the oldest tool outputs (the latest step's
        excepted) omitted one at a time while it does not fit; still too long: the latest step's outputs too."""
        limit = int(self.runner.args.compact_at * VIEW_FACTOR)
        view = [without_id(i) for i in history_of(messages) if i.get('type') != 'reasoning']
        size = sum(chars(i) for i in view) // CHARS_PER_TOKEN
        last = max((n for n, i in enumerate(view) if i.get('type') == 'function_call'), default=len(view))
        for every in (False, True):
            for item in view if every else view[:last]:
                if size < limit:
                    return view
                if item.get('type') == 'function_call_output' and item.get('output') != OMITTED:
                    size -= (chars(item) - chars(dict(item, output=OMITTED))) // CHARS_PER_TOKEN
                    item['output'] = OMITTED
        return view

    def shrink(self, messages):
        """Shrink the history when there is no summary, in s3's order: older steps' reasoning items removed; else
        the oldest half of the tool outputs not yet omitted (the latest step's excepted) become OMITTED; else the
        oldest half of the turns after the task (and a summary) dropped, as whole turns, one DROPPED note in their
        place; else, the last resort, the latest step's outputs become OMITTED too. False when nothing is left to
        remove."""
        last = max((n for n, m in enumerate(messages) if m.get('role') == 'assistant'), default=len(messages))
        stripped = 0
        for n, m in enumerate(messages[:last]):
            items = m.get('extra', {}).get('responses_items')
            if items and any(i.get('type') == 'reasoning' for i in items):
                kept = [i for i in items if i.get('type') != 'reasoning']
                stripped += len(items) - len(kept)
                messages[n] = dict(m, extra=dict(m['extra'], responses_items=kept))
        how = 'reasoning'
        if not stripped:
            how = 'outputs'
            if not self.omit(messages, last, half=True):
                how = 'drop'
                if not self.drop_oldest(messages, last):
                    how = 'latest_outputs'
                    if not self.omit(messages, len(messages), half=False):
                        return False
        for n, m in enumerate(messages):    # a rewritten history: no server ids (as s3)
            items = m.get('extra', {}).get('responses_items')
            if items and any('id' in i for i in items):
                messages[n] = dict(m, extra=dict(m['extra'], responses_items=[without_id(i) for i in items]))
        self.restart(messages)
        self.compaction['trims'] += 1
        self.log({'turn': self.calls, 'compaction_trim': {'how': how, 'reasoning_stripped': stripped,
                                                          'tokens_after': self.estimate(messages)}})
        return True

    @staticmethod
    def omit(messages, end, half):
        """The (oldest half of the) tool outputs before ``end`` not yet omitted become OMITTED; how many."""
        outputs = [n for n, m in enumerate(messages[:end]) if m.get('role') == 'tool'
                   and any(i.get('output') != OMITTED for i in m['extra']['responses_items'])]
        for n in outputs[:max(1, len(outputs) // 2)] if half else outputs:
            m = messages[n]
            messages[n] = dict(m, content=OMITTED, extra=dict(m['extra'], responses_items=[
                dict(i, output=OMITTED) for i in m['extra']['responses_items']]))
        return len(outputs)

    @staticmethod
    def drop_oldest(messages, last):
        """The oldest half of the turns between the kept head (the first two messages, a summary)
        and the latest step dropped as whole turns (an assistant message with its tool outputs), one DROPPED note in
        their place (an earlier note counted on and replaced). False when nothing can go."""
        head = 2 + (len(messages) > 2 and messages[2].get('role') == 'user'
                    and str(messages[2].get('content', '')).startswith(SUMMARY_PREFIX))
        before = 0
        note = DROPPED_RE.fullmatch(str(messages[head].get('content', ''))) if head < last and \
            messages[head].get('role') == 'user' else None
        start = head + 1 if note else head
        if note:
            before = int(note.group(1))
        rest = messages[start:last]
        cut = len(rest) // 2
        while 0 < cut < len(rest) and rest[cut].get('role') != 'assistant':
            cut += 1
        if cut <= 0 or cut >= len(rest):
            return False
        messages[head:last] = [{'role': 'user', 'content': DROPPED % (before + cut)}] + rest[cut:]
        return True

    async def exchange(self, history, tool_choice, kind):
        """One model call on ``history``, under the run's gate (runtime.Gate), output-token and dollar budgets."""
        r, a = self.runner, self.runner.args
        async with r.gate.slot(self.index, kind):
            if r.stop.is_set() or time.monotonic() >= r.deadline:
                self.finish('wall_or_signal')
            allowance = r.budget.reserve(a.max_output_tokens)
            if not allowance:
                self.finish('output_budget')
            dollar_reservation = r.dollars.reserve(allowance) if r.dollars else None
            if r.dollars and not dollar_reservation:
                r.budget.reserved -= allowance
                self.finish('dollar_budget')
            payload = dict(model=a.model, input=history, tools=tools(a.arm, a.shared_work), tool_choice=tool_choice,
                           parallel_tool_calls=False, reasoning={'effort': a.effort}, max_output_tokens=allowance,
                           store=False, include=['reasoning.encrypted_content'])
            if r.dollars:
                payload['service_tier'] = 'default'
            response = await r.client.create(payload)
            if kind == 'step':          # summary requests are not model turns (--steps, mini's n_calls)
                self.calls += 1
            self.log({'turn': self.calls - (kind == 'step'), 'kind': kind, 't': round(time.time(), 3),
                      'estimate_before': self.estimate_cache, 'response': response})
            if r.dollars:
                r.dollars.settle(dollar_reservation, response.get('usage'))
            r.budget.settle(allowance, response.get('usage'))
        return response

    async def request(self, messages):
        r, a = self.runner, self.runner.args
        if a.compact:   # the same request as below, through exchange(), with the size estimate restarted
            history = history_of(messages)
            sent = len(history)
            self.final_turn = not a.nostop and (self.actions >= a.actions or self.calls >= a.steps - 1)
            if self.final_turn:
                history.append({'role': 'user', 'content':
                    'The action/step limit has been reached. Submit your best final response now; no more tools.'})
            response = await self.exchange(
                history, NOSTOP_CHOICE if a.nostop else 'none' if self.final_turn else 'auto', 'step')
            usage = response.get('usage') or {}
            if isinstance(usage.get('input_tokens'), int):
                self.base, self.base_len = usage['input_tokens'], sent
            return self.message(response)
        async with r.gate.slot(self.index, 'step'):
            if r.stop.is_set() or time.monotonic() >= r.deadline:
                self.finish('wall_or_signal')
            allowance = r.budget.reserve(a.max_output_tokens)
            if not allowance:
                self.finish('output_budget')
            dollar_reservation = r.dollars.reserve(allowance) if r.dollars else None
            if r.dollars and not dollar_reservation:
                r.budget.reserved -= allowance
                self.finish('dollar_budget')
            history = []
            for message in messages:
                items = message.get('extra', {}).get('responses_items')
                if items is not None:
                    history.extend(items)
                else:
                    history.append({'role': message['role'], 'content': message['content']})
            self.final_turn = not a.nostop and (self.actions >= a.actions or self.calls >= a.steps - 1)
            if self.final_turn:
                history.append({'role': 'user', 'content':
                    'The action/step limit has been reached. Submit your best final response now; no more tools.'})
            payload = dict(model=a.model, input=history, tools=tools(a.arm, a.shared_work),
                           tool_choice=NOSTOP_CHOICE if a.nostop else 'none' if self.final_turn else 'auto',
                           parallel_tool_calls=False,
                           reasoning={'effort': a.effort}, max_output_tokens=allowance,
                           store=False, include=['reasoning.encrypted_content'])
            if r.dollars:
                payload['service_tier'] = 'default'
            response = await r.client.create(payload)
            self.calls += 1
            self.log({'turn': self.calls - 1, 'response': response})
            if r.dollars:
                r.dollars.settle(dollar_reservation, response.get('usage'))
            r.budget.settle(allowance, response.get('usage'))
        return self.message(response)

    def message(self, response):
        output = response.get('output', [])
        actions = [item for item in output if item.get('type') == 'function_call']
        if self.final_turn and actions:
            raise RuntimeError('model returned tool calls when tools were disabled')
        content = '\n'.join(part.get('text', '') for item in output if item.get('type') == 'message'
                            for part in item.get('content', []) if part.get('type') == 'output_text')
        return {'role': 'assistant', 'content': content,
                'extra': {'actions': actions, 'responses_items': output,
                          'response_status': response.get('status'), 'cost': 0.0}}

    async def execute(self, action):
        r, a = self.runner, self.runner.args
        if (not a.nostop and self.actions >= a.actions) or r.stop.is_set() or time.monotonic() >= r.deadline:
            answer = {'error': 'action or wall limit reached; tool not executed'}
        else:
            self.actions += 1
            r.store.tick()
            try:
                answer = await r.dispatch(self.box, action['name'], json.loads(action['arguments']))
            except (ValueError, TypeError, RuntimeError, asyncio.TimeoutError) as exc:
                answer = {'error': str(exc) or type(exc).__name__}
        self.log({'turn': self.calls - 1, 'tool': action['name'], 'result': answer})
        return answer


class ResponsesModel:
    """mini's Model protocol; keep raw Responses items including reasoning."""
    def __init__(self, session):
        self.session = session

    def query(self, messages, **kwargs):
        return self.session.bridge.call(self.session.query(messages))

    def format_message(self, **kwargs):
        return kwargs

    def format_observation_messages(self, message, outputs, template_vars=None):
        actions = message['extra']['actions']
        if not actions and self.session.runner.args.nostop:
            return []                   # nostop: never the end of the agent (Session.query sends the next request)
        if not actions:
            status = 'final' if message['extra']['response_status'] == 'completed' else 'incomplete_response'
            self.session.finish(status, message['content'])
        return [{'role': 'tool', 'content': json.dumps(output), 'extra': {'responses_items': [
            {'type': 'function_call_output', 'call_id': action['call_id'], 'output': json.dumps(output)}]}}
            for action, output in zip(actions, outputs)]

    def get_template_vars(self, **kwargs):
        return kwargs

    def serialize(self):
        a = self.session.runner.args
        return {'info': {'model': {'model_name': a.model, 'reasoning_effort': a.effort,
                                  'adapter': 'scalemas.ResponsesModel',
                                  'cost_tracking': 'shared output-token budget; dollar cost not computed'}}}


class Environment:
    def __init__(self, session):
        self.session = session

    def execute(self, action, cwd=''):
        return self.session.bridge.call(self.session.execute(action))

    def get_template_vars(self, **kwargs):
        return kwargs

    def serialize(self):
        return {'info': {'environment': {'backend': 'docker', 'adapter': 'scalemas.Environment'}}}


async def run_agent(runner, index, box):
    DefaultAgent, interrupt = load_harness()
    loop = asyncio.get_running_loop()
    bridge = Bridge(loop)
    session = Session(runner, index, box, bridge, interrupt)
    a = runner.args
    agent = DefaultAgent(ResponsesModel(session), Environment(session),
                         system_template='{{ protocol }}', instance_template='{{ task }}',
                         step_limit=0 if a.nostop else a.steps, cost_limit=0, wall_time_limit_seconds=0,
                         output_path=Path(a.out) / ('agent_%d.mini.json' % index))
    done = loop.create_future()

    def worker():
        result = {'agent': index, 'harness': 'mini-swe-agent', 'harness_version': MINI_VERSION}
        try:
            exit_info = agent.run(task=task_line(a),
                                 protocol=prompt_for(a))
            result.update(status={'LimitsExceeded': 'step_limit'}.get(exit_info.get('exit_status'),
                                 exit_info.get('exit_status', 'error')),
                          final=exit_info.get('submission', ''))
        except Exception as exc:
            result.update(status='error', error=type(exc).__name__ + ': ' + str(exc)[:400])
        if bridge.closed.is_set():
            result['status'] = 'wall_or_signal'
            result.pop('error', None)
        result.update(actions=session.actions, calls=session.calls)
        if a.nostop:
            result['nostop'] = dict(session.nostop, backoff_s=round(session.nostop['backoff_s'], 1))
        if a.compact:
            result['compaction'] = dict(session.compaction)
        loop.call_soon_threadsafe(done.set_result, result)

    thread = threading.Thread(target=worker, name='mini-agent-%d' % index)
    thread.start()
    try:
        return await asyncio.shield(done)
    except asyncio.CancelledError:
        bridge.cancel()
        # Never export while the upstream harness can still dispatch an action.
        result = await asyncio.shield(done)
        await bridge.drain()
        return result
