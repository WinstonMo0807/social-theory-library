"""Frozen long-context recall fixtures, separate from scholarly quality scores."""
import hashlib
import json
from pathlib import Path
import re


def load_capacity_fixture(path, generation, *, near_capacity=True):
    path = Path(path)
    fixture = json.loads(path.read_text())
    if fixture.get('kind') != 'stl-long-context-random-marker-recall-v1':
        raise ValueError('unrecognized capacity fixture')
    request = fixture['request']
    if set(request) != {'model', 'expected_artifact', 'messages', 'max_tokens', 'temperature'}:
        raise ValueError('capacity request must not constrain or prefill its answer')
    if (request['model'] != generation['backend_id']
            or request['expected_artifact'] != generation['artifact_id']
            or request['max_tokens'] != 32 or request['temperature'] != 0):
        raise ValueError('capacity identity or sampling changed')
    messages = request['messages']
    if len(messages) != 1 or set(messages[0]) != {'role', 'content'} or messages[0]['role'] != 'user':
        raise ValueError('capacity fixture requires one unprefilled user message')
    text = messages[0]['content']
    markers = fixture['markers']
    if len(markers) != 4 or len({m['value'] for m in markers}) != 4:
        raise ValueError('four independent random markers required')
    question = fixture['question']
    if not text.endswith(question):
        raise ValueError('capacity question must be at the end')
    for marker in markers:
        value, record = marker['value'], marker['record']
        if (not re.fullmatch(r'[A-Z2-9]{8}', value) or text.count(value) != 1
                or value in question or text.count(record) != 1
                or text.index(record) != marker['character_offset']):
            raise ValueError('marker must occur once in the body and never in the question')
    target = next(m for m in markers if m['label'] == fixture['target_label'])
    if fixture['expected_answer'] != target['value'] or target['label'] not in question:
        raise ValueError('answer must match the designated body marker')
    tokens = fixture['prompt_tokens']
    if type(tokens) is not int or tokens + 32 > 65536 or (near_capacity and tokens < 63016):
        raise ValueError('fixture does not satisfy the near-64K input budget')
    positions = [m['prompt_token_offset'] for m in markers]
    if positions != sorted(positions) or (near_capacity and (
            positions[0] < 5000 or positions[-1] > tokens - 5000
            or min(b-a for a, b in zip(positions, positions[1:])) < 10000)):
        raise ValueError('markers must occupy widely separated interior positions')
    for key in ('final_prompt', 'final_token_ids'):
        row = fixture[key]
        if hashlib.sha256(Path(row['path']).read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('frozen prompt or tokens changed')
    ids = json.loads(Path(fixture['final_token_ids']['path']).read_text())
    if len(ids) != tokens:
        raise ValueError('frozen token count mismatch')
    return fixture


def verify_capacity_response(result, fixture, *, near_capacity=True):
    choices = result.get('choices') or []
    usage = result.get('usage') or {}
    if len(choices) != 1 or choices[0].get('finish_reason') != 'stop':
        raise AssertionError('capacity answer did not stop naturally')
    if choices[0].get('message', {}).get('content') != fixture['expected_answer']:
        raise AssertionError('capacity answer is not an exact marker match')
    tokens = usage.get('prompt_tokens')
    if (type(tokens) is not int or tokens != fixture['prompt_tokens']
            or tokens + 32 > 65536 or (near_capacity and tokens < 63016)):
        raise AssertionError('actual capacity tokens differ from the frozen input')
    if result.get('stl_identity', {}).get('artifact_id') != fixture['request']['expected_artifact']:
        raise AssertionError('capacity response artifact mismatch')
