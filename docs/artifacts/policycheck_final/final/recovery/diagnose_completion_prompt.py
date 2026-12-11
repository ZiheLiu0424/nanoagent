"""One budget-admitted completion-instruction probe; excluded from formal experiments."""
from __future__ import annotations
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'final/experiment'))
from baseline import digest, utcnow, write_json
from openrouter_gateway import DEFAULT_KEY, OpenRouterGateway

SOURCE = ROOT / 'final/evidence/comparison/model_2-v2/model_2.pc-coverage-timeline.t0/baseline/request-00/events.jsonl'
OUTPUT = ROOT / 'final/evidence/recovery/model_2-diagnostic-02'

def public_response(value):
    if isinstance(value, dict):
        return {k: public_response(v) for k, v in value.items()
                if k not in {'reasoning', 'reasoning_content', 'reasoning_details'}}
    if isinstance(value, list):
        return [public_response(v) for v in value]
    return value

async def main():
    from openai import AsyncOpenAI
    if OUTPUT.exists():
        raise ValueError('Diagnostic output already exists; do not overwrite or implicitly retry')
    OUTPUT.mkdir(parents=True)
    events = [json.loads(line) for line in SOURCE.read_text().splitlines()]
    prior = next(row['data'] for row in events if row['event'] == 'measurement.model.started' and row['data']['index'] == 3)
    suffix = '\n\nExecution requirements: Include every required property in a tool call, including properties whose value is null. Copy the complete structured tool result into submit without omitting fields. If a tool reports an argument error, correct the arguments and call it again. After submit returns Submitted., respond with exactly Done. and make no further tool calls.'
    prior['messages'][0]['content'] += suffix
    gateway = OpenRouterGateway.from_key_file(DEFAULT_KEY, OUTPUT/'cost-ledger.json')
    write_json(OUTPUT/'protocol.json', {'purpose': 'post-submit transport diagnostic only; no formal task outcome',
        'source': str(SOURCE.relative_to(ROOT)), 'source_request_sha256': prior['request_sha256'],
        'model': gateway.model, 'settings': {'temperature': 0, 'max_tokens': 16384, 'max_retries': 0},
        'compatibility_suffix': suffix, 'planned_requests': 1, 'stream_modes': [True], 'gateway': gateway.protocol_metadata()}, gateway.redactor)
    client = AsyncOpenAI(api_key=gateway.key, base_url=gateway.base_url, max_retries=0, timeout=180)
    try:
        for streaming in (True,):
            row = {'streaming': streaming, 'started_at': utcnow(), 'dispatched': False,
                   'request_sha256': digest({'messages': prior['messages'], 'tools': prior['tools']}), 'chunks': []}
            try:
                row['admission'] = await gateway.before_call(prior['messages'], prior['tools'])
                kwargs = {'model': gateway.model, 'messages': prior['messages'], 'tools': prior['tools'],
                          'temperature': 0, 'max_tokens': 16384, 'stream': streaming}
                if streaming:
                    kwargs['stream_options'] = {'include_usage': True}
                row['dispatched'] = True
                reply = await client.chat.completions.create(**kwargs)
                if streaming:
                    async for chunk in reply:
                        row['chunks'].append(public_response(chunk.model_dump(mode='json')))
                else:
                    row['response'] = public_response(reply.model_dump(mode='json'))
                row['completed'] = True
            except Exception as error:
                row['completed'] = False
                row['error'] = {'type': type(error).__name__, 'message': str(error),
                                'status_code': getattr(error, 'status_code', None),
                                'body': public_response(getattr(error, 'body', None))}
                if not row['dispatched']:
                    write_json(OUTPUT/f'probe-{int(streaming)}.json',row,gateway.redactor)
                    raise
            row['finished_at'] = utcnow()
            write_json(OUTPUT/f'probe-{int(streaming)}.json', row, gateway.redactor)
            response = row.get('response') or {}
            print(json.dumps(gateway.redactor.clean({'streaming': streaming, 'completed': row['completed'],
                'chunks': len(row['chunks']), 'choices': len(response.get('choices',[])),
                'usage': response.get('usage'), 'error': row.get('error')})),flush=True)
    finally:
        await client.close()
        try:
            print(json.dumps(gateway.finalize()),flush=True)
        finally:
            gateway.close()

if __name__ == '__main__':
    asyncio.run(main())
