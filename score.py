#!/usr/bin/env python3
"""Official ProgramBench listed-tests scores of a run directory written by run.py (writes <run>/score.json).

Default mode (no --shared-work): each agent's own submission (official/agent_<i>) is scored, plus their mean and the
oracle best-of-N, which is reported only when every agent has a valid evaluation.

A --shared-work run (run.json "shared_work": true) has ONE submission, the shared /work (official/shared): its score
alone is reported, and mean_score / best_of_n / best_valid_partial stay empty (never a best-of-N). With --private-work
(run.json "private_work": true) each agent's /mywork at the end (official/private/agent_<i>) is scored after it as a
REFERENCE only (private_final / private_max / private_mean / private_n_valid): never `score`, never in `complete` or
the exit status.

Scoring runs the official evaluation of programbench==1.2.5 (scalemas/pb_score.py) and needs Docker and uvx.
"""
import argparse
import json
import sys
from pathlib import Path

from scalemas import pb_score


def aggregate(rows, expected):
    valid = [r['score'] for r in rows.values() if r.get('score') is not None and not r.get('invalid')]
    complete = len(rows) == expected and len(valid) == expected
    return dict(agents=rows, expected_agents=expected, valid_agents=len(valid),
                complete=complete, best_of_n=max(valid) if complete else None,
                mean_score=sum(valid) / len(valid) if complete else None,
                best_valid_partial=max(valid) if valid else None,
                selection='oracle best listed-tests score across independently submitted agents')


def aggregate_shared(row):
    valid = row.get('score') is not None and not row.get('invalid')
    return dict(mode='shared_work', shared=row, score=row['score'] if valid else None, complete=valid,
                agents={}, expected_agents=None, valid_agents=None,
                best_of_n=None, mean_score=None, best_valid_partial=None,
                selection='one team submission: the shared /work when the run ended (no best-of-N)')


def aggregate_private(rows, expected):
    valid = [r['score'] for r in rows.values() if r.get('score') is not None and not r.get('invalid')]
    return dict(private_final=rows, private_n_valid=len(valid), private_expected=expected,
                private_max=max(valid) if valid else None, private_mean=sum(valid) / len(valid) if valid else None,
                private_note='reference only: each agent\'s /mywork at the end; not submitted, not the score')


def score_private(run, config, docker_cpus, run_eval):
    errors = {}
    try:   # run.py's per-agent export errors: such a row is invalid even if a partial package exists
        for entry in json.loads((run / 'result.json').read_text()).get('private_work', {}).get('agents', []):
            if entry.get('export_error'):
                errors[entry['agent']] = entry['export_error']
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    rows = {}
    for i in range(config['agents']):
        source = run.resolve() / 'official' / 'private' / ('agent_%d' % i)
        if i in errors:
            rows['agent_%d' % i] = {'score': None, 'invalid': 'export_error: %s' % errors[i][:300]}
            continue
        if not (source / config['task'] / 'submission.tar.gz').is_file():
            rows['agent_%d' % i] = {'score': None, 'invalid': 'missing_submission'}
            continue
        try:
            rows['agent_%d' % i] = pb_score.score([source], config['task'], workers=1, docker_cpus=docker_cpus,
                                                  run_eval=run_eval)[str(source)]
        except Exception as exc:   # a reference must never cost the run its score
            rows['agent_%d' % i] = {'score': None, 'invalid': 'scoring_error: %s' % exc}
    return aggregate_private(rows, config['agents'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path, help='the run directory (run.py --out)')
    p.add_argument('--no-eval', action='store_true', help='only re-read existing evaluations; launch none')
    p.add_argument('--docker-cpus', type=int, default=1, help='CPUs of the evaluation container (results/ used 10)')
    a = p.parse_args()
    if a.docker_cpus < 1:
        p.error('--docker-cpus must be positive')
    config = json.loads((a.run / 'run.json').read_text())
    if config.get('shared_work'):
        source = a.run.resolve() / 'official' / 'shared'
        if (source / config['task'] / 'submission.tar.gz').is_file():
            row = pb_score.score([source], config['task'], workers=1,
                                 docker_cpus=a.docker_cpus, run_eval=not a.no_eval)[str(source)]
        else:
            row = {'score': None, 'invalid': 'missing_submission'}
        result = aggregate_shared(row)
        (a.run / 'score.json').write_text(json.dumps(result, indent=2) + '\n')
        if config.get('private_work'):   # written first without them, so the score is on disk whatever happens here
            result.update(score_private(a.run, config, a.docker_cpus, not a.no_eval))
            (a.run / 'score.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2))
        return 0 if result['complete'] else 2
    rows = {}
    for i in range(config['agents']):
        source = a.run.resolve() / 'official' / ('agent_%d' % i)
        if not (source / config['task'] / 'submission.tar.gz').is_file():
            rows['agent_%d' % i] = {'score': None, 'invalid': 'missing_submission'}
            continue
        scored = pb_score.score([source], config['task'], workers=1,
                                docker_cpus=a.docker_cpus, run_eval=not a.no_eval)
        rows['agent_%d' % i] = scored[str(source)]
    result = aggregate(rows, config['agents'])
    (a.run / 'score.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return 0 if result['complete'] else 2


if __name__ == '__main__':
    sys.exit(main())
