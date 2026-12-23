#!/usr/bin/env python3
"""Integration check on a Docker host: real mini-swe-agent, real agent container, scripted model responses, no API
calls. Needs the task's agent image (docker/build_image.sh) and requirements.txt installed. Not part of the unit tests:

    .venv/bin/python tests/integration_docker.py --out runs/integration [--task gabotechs__dep-tree.60a95a2]
"""
import argparse
import asyncio
import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run


def action(name, **arguments):
    return {'type': 'function_call', 'call_id': 'call_' + name, 'name': name,
            'arguments': json.dumps(arguments)}


class ScriptedClient:
    def __init__(self):
        self.actions = [
            action('shell', command="printf '#include <stdio.h>\\nint main(void){puts(\"mini-ok\");}\\n' > mini_smoke.c; cc mini_smoke.c -o /tmp/mini-smoke && /tmp/mini-smoke"),
            action('read_file', path='mini_smoke.c', offset=0),
            action('publish_message', sub_task='checked C compiler', artifact='mini-ok', rationale='compiled and ran C', refs=[]),
            action('search_datastore', query='compiler'),
            action('visit_messages', message_ids=['Message0']),
            None,
        ]
        self.calls = 0

    async def create(self, payload):
        assert payload['model'] == 'gpt-6-luna' and payload['reasoning']['effort'] == 'high'
        self.calls += 1
        item = self.actions.pop(0)
        output = [item] if item else [{'type': 'message', 'role': 'assistant',
                                      'content': [{'type': 'output_text', 'text': 'Smoke completed.'}]}]
        return {'status': 'completed', 'output': output,
                'usage': {'input_tokens': 0, 'output_tokens': 0}}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--task', default='gabotechs__dep-tree.60a95a2')
    p.add_argument('--out', required=True)
    options = p.parse_args()
    parser = run.parser()
    args = parser.parse_args(['--agents', '1', '--wall', '90', '--task', options.task, '--out', options.out])
    run.validate(parser, args)
    client = ScriptedClient()
    assert asyncio.run(run.run(args, len, client)) == 0
    out = Path(args.out)
    rows = [json.loads(line) for line in (out / 'agent_0.jsonl').read_text().splitlines()]
    outcomes = [row for row in rows if 'result' in row]
    assert outcomes[0]['result']['exit_code'] == 0 and 'mini-ok' in outcomes[0]['result']['output']
    assert outcomes[1]['result']['resource'].startswith('File:')
    assert outcomes[3]['result'][0]['id'] == 'Message0'
    assert outcomes[4]['result'][0]['id'] == 'Message0'
    trajectory = json.loads((out / 'agent_0.mini.json').read_text())
    assert trajectory['info']['config']['agent_type'] == 'minisweagent.agents.default.DefaultAgent'
    with tarfile.open(out / 'official/agent_0' / args.task / 'submission.tar.gz') as tar:
        assert tar.getmember('mini_smoke.c').size > 0
    (out / 'integration.json').write_text(json.dumps({'complete': True, 'api_calls': 0,
        'scripted_model_calls': client.calls, 'harness': trajectory['info']['config']['agent_type'],
        'mini_version': trajectory['info']['mini_version']}, indent=2) + '\n')
