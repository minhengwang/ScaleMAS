#!/usr/bin/env python3
"""Run one ScaleMAS episode on one ProgramBench task (Docker). --dry-run needs only Python 3.9+ and no Docker."""
import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import signal
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from scalemas.prompts import prompt_for, tools
from scalemas.runtime import Docker, Responses, Runner, checked


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.set_defaults(harness='mini-swe-agent', harness_version='2.4.6')
    p.add_argument('--task', required=True, help='ProgramBench instance id, e.g. gabotechs__dep-tree.60a95a2')
    p.add_argument('--out', required=True, help='new run directory; never overwrite or resume implicitly')
    p.add_argument('--image', help='prepared agent image (default: the tag docker/build_image.sh gives the task)')
    p.add_argument('--check-environment', action='store_true',
                   help='validate containers and export initial workspace, no API or tokenizer needed')
    p.add_argument('--arm', choices=['scalemas', 'no_weight', 'nocomm'], default='scalemas')
    p.add_argument('--model', default='gpt-6-luna', help='OpenAI Responses API model')
    p.add_argument('--effort', default='high', choices=['low', 'medium', 'high'])
    p.add_argument('--agents', type=int, default=4, help='number of agents (one container each)')
    p.add_argument('--seed', type=int, default=0, help='repeat identifier; Responses API has no seed parameter')
    p.add_argument('--wall', type=float, default=21600, help='run wall clock in seconds')
    p.add_argument('--usd', type=float, help='shared conservative API-dollar ceiling (official Luna standard tier only)')
    p.add_argument('--actions', type=int, default=300, help='tool calls per agent (not applied with --nostop)')
    p.add_argument('--steps', type=int, default=400, help='model turns per agent (not applied with --nostop)')
    p.add_argument('--max-output-tokens', type=int, default=16384, help='max_output_tokens of each request')
    p.add_argument('--total-output-tokens', type=int, default=2000000,
                   help='shared output-token budget incl reasoning, excludes input cost')
    p.add_argument('--api-concurrency', type=int, default=2,
                   help='model requests in flight per run, all agents together (FIFO gate; at most 4)')
    p.add_argument('--api-timeout', type=float, default=120, help='HTTP timeout of one model request, seconds')
    p.add_argument('--base-url', default=os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1'),
                   help='Responses API base URL (default: $OPENAI_BASE_URL or the official API)')
    p.add_argument('--cpus-per-agent', type=float, default=1, help='docker --cpus of each agent container')
    p.add_argument('--memory-per-agent', default='4g', help='docker --memory of each agent container')
    p.add_argument('--cpuset', help='docker --cpuset-cpus for every agent container, e.g. 0-9')
    p.add_argument('--dry-run', action='store_true', help='render plan and prompt, no Docker/API/files written')
    p.add_argument('--nostop', action='store_true',
                   help='tool_choice "required"; agents cannot end early, they work until the wall deadline (README)')
    p.add_argument('--shared-work', action='store_true',
                   help='one /work shared by all agents; the run submits only that one repository (README)')
    p.add_argument('--private-work', action='store_true',
                   help='with --shared-work: each agent also has its own /mywork, never submitted (README)')
    p.add_argument('--compact', action='store_true',
                   help='context compaction: a summary request at --compact-at estimated tokens (README)')
    p.add_argument('--paper-prompt', action='store_true',
                   help="the paper's Appendix C.4 datastore prompt verbatim instead of the paraphrase (README)")
    p.add_argument('--round-decay', action='store_true',
                   help='citation-weight decay 0.98 per round of all agents: 0.98**(1/agents) per action (README)')
    p.add_argument('--compact-at', type=int, default=200000,
                   help='--compact threshold: estimated history tokens')
    return p


def validate(p, a):
    if a.usd is not None:
        if not math.isfinite(a.usd) or a.usd <= 0:
            p.error('--usd must be positive and finite')
        if a.model != 'gpt-6-luna' or a.base_url.rstrip('/') != 'https://api.openai.com/v1':
            p.error('--usd requires official OpenAI gpt-6-luna pricing')
        if a.max_output_tokens > 128000:
            p.error('Luna max output is 128000 tokens')
    if not re.fullmatch(r'[A-Za-z0-9_-]+__[A-Za-z0-9_.-]+\.[A-Za-z0-9]+', a.task):
        p.error('invalid ProgramBench task identifier')
    for name in ['agents', 'actions', 'steps', 'max_output_tokens', 'total_output_tokens',
                 'api_concurrency', 'wall', 'api_timeout', 'cpus_per_agent']:
        value = getattr(a, name)
        if value <= 0 or not math.isfinite(value):
            p.error(name + ' must be positive and finite')
    if a.agents > 128 or a.api_concurrency > 4:
        p.error('agents must be <=128; API concurrency <=4 to bound network connections')
    if a.max_output_tokens < 16 or a.total_output_tokens < 16:
        p.error('output token limits must be >=16')
    url = urlsplit(a.base_url)
    if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
        p.error('base URL must be http(s), with no embedded credentials, query or fragment')
    if a.round_decay:   # the paper's gamma per group step (a round of all agents), spread over the N actions of a round
        a.decay_per_action = 0.98 ** (1 / a.agents)
    if a.compact and a.compact_at < 1000:
        p.error('--compact-at must be at least 1000 tokens')
    if a.shared_work and a.arm == 'nocomm':
        p.error('--shared-work needs a communication arm')
    if a.private_work and not a.shared_work:
        p.error('--private-work needs --shared-work')
    if a.image is None:
        a.image = 'scalemas-pb/' + a.task.lower().replace('__', '_1776_') + ':agent'


def describe(exc):
    """An exception as recorded in result.json: its message, or its type when the message is empty (TimeoutError()
    from a docker command's timeout has none), so a recorded error is never ''."""
    return str(exc) or type(exc).__name__


async def run(a, count_tokens, client):
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    a.out = str(out)
    (out / 'run.json').write_text(json.dumps(vars(a), indent=2) + '\n')
    # sha256 of every source file the run uses, relative to the repository root.
    repository = Path(__file__).resolve().parent
    sources = (sorted(repository.glob('*.py')) + sorted((repository / 'scalemas').glob('*.py'))
               + sorted((repository / 'scalemas').glob('*.txt'))
               + sorted((repository / 'scalemas' / 'agensh_programbench').glob('*.txt'))
               + [repository / 'docker' / 'Dockerfile', repository / 'docker' / 'build_image.sh',
                  repository / 'requirements.txt'])
    (out / 'fingerprint.json').write_text(json.dumps({f.relative_to(repository).as_posix():
        hashlib.sha256(f.read_bytes()).hexdigest() for f in sources}, indent=2) + '\n')
    (out / 'prompt.txt').write_text(prompt_for(a))
    runner = Runner(a, count_tokens, client)
    loop = asyncio.get_running_loop()
    signalled = []

    def on_signal():
        signalled.append(time.time())
        runner.stop.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, on_signal)
    boxes, results, cleanup_errors = [], [], []
    volume = shared_submission = shared_error = None
    private = []   # --private-work: per agent {agent, volume[, submission | export_error]}
    tag = uuid.uuid4().hex[:12]
    started = time.time()
    failure = None
    try:
        if a.shared_work:
            await checked('docker', 'volume', 'create', '--label', 'scalemas.run=' + tag, 'scalemas-%s-work' % tag)
            volume = 'scalemas-%s-work' % tag
        if a.private_work:
            # One volume per agent, filled from the image's /work exactly as the shared volume is (Docker copies an
            # image directory into an empty named volume on first mount) by a throwaway container, before any agent
            # container starts.
            for i in range(a.agents):
                if runner.stop.is_set():
                    raise RuntimeError('interrupted during setup')
                pv = 'scalemas-%s-mywork-%d' % (tag, i)
                await checked('docker', 'volume', 'create', '--label', 'scalemas.run=' + tag, pv)
                private.append(dict(agent=i, volume=pv))
                await checked('docker', 'run', '--rm', '--pull=never', '--network=none', '--cap-drop=ALL',
                              '--security-opt=no-new-privileges', '--user=10001:10001',
                              *(['--cpuset-cpus', a.cpuset] if a.cpuset else []),
                              '--mount', 'type=volume,src=%s,dst=/work' % pv, '--entrypoint=true', a.image)
        # Prepare all workspaces before the wall clock and any API call begin.
        for i in range(a.agents):
            if runner.stop.is_set():
                raise RuntimeError('interrupted during setup')
            name = 'scalemas-%s-%d' % (tag, i)
            box = Docker(name, a.image, a.cpus_per_agent, a.memory_per_agent, a.cpuset, volume,
                         *([private[i]['volume']] if private else []))
            boxes.append(box)
            await box.start()
        if a.shared_work:
            await shared_check(boxes, tag)
        if private:
            await private_check(boxes, tag)
        runner.deadline = time.monotonic() + a.wall
        started = time.time()

        async def episode(i, box):
            result = ({'agent': i, 'status': 'environment_checked', 'actions': 0, 'calls': 0}
                      if a.check_environment else await runner.agent(i, box))
            try:
                await box.stop()
            except Exception as exc:
                result['stop_error'] = describe(exc)
            return result

        jobs = [asyncio.create_task(episode(i, box)) for i, box in enumerate(boxes)]
        all_done = asyncio.gather(*jobs)
        stop = asyncio.create_task(runner.stop.wait())
        done, _ = await asyncio.wait([all_done, stop], timeout=a.wall, return_when=asyncio.FIRST_COMPLETED)
        if all_done not in done:
            runner.stop.set()
            for job in jobs:
                job.cancel()
        stop.cancel()
        # A cancellation may arrive while a finished agent is stopping its
        # container, not just inside the model loop.
        try:
            results = await all_done
        except asyncio.CancelledError:
            values = await asyncio.gather(*jobs, return_exceptions=True)
            results = [v if isinstance(v, dict) else
                       {'agent': i, 'status': 'wall_or_signal'} for i, v in enumerate(values)]
        # Frozen workspaces only; exporting never makes an API call.
        if a.shared_work:
            # ONE submission: the shared /work, packed once every agent container is stopped (an agent that
            # stopped early did not freeze it; its container was stopped, the others kept writing).
            unstopped = []
            for box in boxes:
                try:
                    await box.stop()
                except Exception as exc:
                    unstopped.append('%s: %s' % (box.name, describe(exc)))
            try:
                await boxes[0].export(out / 'official' / 'shared', a.task)
                shared_submission = 'official/shared/%s/submission.tar.gz' % a.task
            except Exception as exc:
                shared_error = describe(exc)
            if unstopped:
                shared_error = ((shared_error + '; ') if shared_error else '') + \
                    'packed although not every agent container stopped: %r' % unstopped
            # --private-work: each agent's /mywork, packed for reference only (never the submission or the score).
            # A failed pack is recorded in result.json private_work only (never cleanup_errors / complete); whatever
            # it already copied out (e.g. a package with skipped files) is moved aside so it is never scored.
            for entry, box in zip(private, boxes):
                target = out / 'official' / 'private' / ('agent_%d' % entry['agent'])
                try:
                    await box.export(target, a.task, '/mywork', '/tmp/scalemas_private')
                    entry['submission'] = 'official/private/agent_%d/%s/submission.tar.gz' % (entry['agent'], a.task)
                except Exception as exc:
                    entry['export_error'] = describe(exc)
                    if target.exists():
                        try:
                            target.rename(target.with_name(target.name + '.export_failed'))
                        except OSError:
                            shutil.rmtree(target, ignore_errors=True)
        else:
            for i, box in enumerate(boxes):
                try:
                    await box.export(out / 'official' / ('agent_%d' % i), a.task)
                    results[i]['submission'] = 'official/agent_%d/%s/submission.tar.gz' % (i, a.task)
                except Exception as exc:
                    results[i]['export_error'] = describe(exc)
    except Exception as exc:
        failure = describe(exc)
    finally:
        for box in boxes:
            try:
                await box.close()
            except Exception as exc:
                cleanup_errors.append({'container': box.name, 'error': describe(exc)})
        if volume:
            # Removed once its submission is exported, or when no agent ever started; else kept for recovery.
            if shared_submission or not runner.deadline:
                try:
                    await checked('docker', 'volume', 'rm', volume)
                except Exception as exc:
                    cleanup_errors.append({'volume': volume, 'error': describe(exc)})
            else:
                cleanup_errors.append({'volume': volume, 'error': 'kept: no shared submission was exported'})
        for entry in private:
            # Always removed (a reference only: a /mywork that was not exported is lost, by design); only a failed
            # removal is a cleanup error.
            try:
                await checked('docker', 'volume', 'rm', entry['volume'])
            except Exception as exc:
                cleanup_errors.append({'volume': entry['volume'], 'error': describe(exc)})
        # Off: the statuses and the per-agent submissions as before. --nostop: an agent's expected end is the
        # deadline (wall_or_signal, with no signal received). --shared-work: one submission, the shared /work.
        good = ('wall_or_signal', 'environment_checked') if a.nostop and not signalled else ('final', 'environment_checked')
        result = dict(agents=results, error=failure, cleanup_errors=cleanup_errors,
                      dollar_budget=runner.dollars.report() if runner.dollars else None,
                      elapsed_seconds=time.time() - started,
                      output_tokens=runner.budget.used, input_tokens=runner.budget.input_tokens,
                      uncertain_reserved_output_tokens=runner.budget.reserved,
                      substrate_steps=runner.store.step, gate=runner.gate.report(),
                      complete=(failure is None and not cleanup_errors and len(results) == a.agents
                                and all(r['status'] in good and ('submission' in r or a.shared_work)
                                        and 'stop_error' not in r for r in results)
                                and (not a.shared_work or (shared_submission and not shared_error))))
        if a.nostop:
            # Every agent that did not work until the deadline, by status (spending_cap: a provider or proxy spending
            # cap stopped it; output_budget / dollar_budget: run.py's budgets; context_window; error): such a run is
            # incomplete.
            early = [dict(agent=r.get('agent'), status=r.get('status')) for r in results
                     if r.get('status') not in ('wall_or_signal', 'environment_checked')]
            result['nostop'] = dict(tool_choice='required', signalled=bool(signalled), early_stops=early,
                                    spending_cap=any(e['status'] == 'spending_cap' for e in early))
        if a.shared_work:
            result['shared_work'] = dict(volume=volume, submission=shared_submission, export_error=shared_error)
        if a.private_work:
            result['private_work'] = dict(reference_only=True, agents=private)
        (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2))
    return 0 if result['complete'] else 2


async def shared_check(boxes, tag):
    """--shared-work, before the clock starts (no API): as the agent user, a file agent k's container writes in /work
    is what agent k+1's reads there; k+1 removes it and k no longer sees it; each container can use the one git
    repository in /work; no check file is left."""
    for k, box in enumerate(boxes):
        peer = boxes[(k + 1) % len(boxes)]
        path, token = '/work/.scalemas_share_check_%s_%d' % (tag, k), '%s-%d' % (tag, k)
        for who, command, want in [
                (box, ('sh', '-c', 'printf %s "$1" > "$2"', 'sh', token, path), None),
                (peer, ('cat', path), token),
                (peer, ('rm', path), None),
                (box, ('sh', '-c', 'test ! -e "$1"', 'sh', path), None),
                (box, ('git', '-C', '/work', 'rev-parse', '--verify', '-q', 'HEAD'), None)]:
            done = await who.exec(*command)
            if done['exit_code'] or (want is not None and done['output'] != want):
                raise RuntimeError('shared /work self-check failed: %s in %s: %s' %
                                   (' '.join(command), who.name, done['output'][:300]))
    left = await boxes[0].exec('find', '/work', '-maxdepth', '1', '-name', '.scalemas_share_check_*')
    if left['exit_code'] or left['output'].strip():
        raise RuntimeError('shared /work self-check left files: ' + left['output'][:300])


async def private_check(boxes, tag):
    """--private-work, before the clock starts (no API): as the agent user, every container's /mywork is a git
    repository it can write; a file agent k writes there is in neither /mywork nor /work of agent k+1; it is removed and
    no check file is left in any /mywork."""
    for k, box in enumerate(boxes):
        peer = boxes[(k + 1) % len(boxes)]
        name, token = '.scalemas_private_check_%s_%d' % (tag, k), '%s-p%d' % (tag, k)
        path = '/mywork/' + name
        steps = [(box, ('git', '-C', '/mywork', 'rev-parse', '--verify', '-q', 'HEAD'), None),
                 (box, ('sh', '-c', 'printf %s "$1" > "$2"', 'sh', token, path), None),
                 (box, ('cat', path), token)]
        if peer is not box:
            steps.append((peer, ('sh', '-c', 'test ! -e "$1" && test ! -e "$2"', 'sh', path, '/work/' + name), None))
        steps.append((box, ('rm', path), None))
        for who, command, want in steps:
            done = await who.exec(*command)
            if done['exit_code'] or (want is not None and done['output'] != want):
                raise RuntimeError('private /mywork self-check failed: %s in %s: %s' %
                                   (' '.join(command), who.name, done['output'][:300]))
    for box in boxes:
        left = await box.exec('find', '/mywork', '-maxdepth', '1', '-name', '.scalemas_private_check_*')
        if left['exit_code'] or left['output'].strip():
            raise RuntimeError('private /mywork self-check left files in %s: %s' % (box.name, left['output'][:300]))


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    validate(p, a)
    if a.dry_run:
        print(json.dumps({'config': vars(a), 'tools': tools(a.arm, a.shared_work),
                          'prompt': prompt_for(a)}, indent=2))
        return 0
    if a.check_environment:
        return asyncio.run(run(a, len, None))
    if sys.version_info < (3, 10):
        p.error('mini-swe-agent requires Python 3.10+; use the virtual environment from the README')
    try:
        from scalemas.mini import load_harness
        load_harness()
    except (ImportError, RuntimeError) as exc:
        p.error('mini-SWE-agent is not ready: %s; install requirements.txt' % exc)
    if not os.environ.get('OPENAI_API_KEY'):
        p.error('set OPENAI_API_KEY (or proxy placeholder key with --base-url)')
    try:
        import tiktoken
    except ImportError:
        p.error('install requirements.txt before running')
    encoding = tiktoken.get_encoding('o200k_base')
    client = Responses(a.base_url, os.environ['OPENAI_API_KEY'], a.api_timeout, a.api_concurrency)
    try:
        return asyncio.run(run(a, lambda s: len(encoding.encode(s, disallowed_special=())), client))
    finally:
        client.close()


if __name__ == '__main__':
    sys.exit(main())
