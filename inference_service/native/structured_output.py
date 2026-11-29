"""Candidate-only JSON grammar; never repair or rewrite model output."""
import functools
import json
import os
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

CONTRACT = 'stl-compact-json-raw-v2'
_trace_record = ContextVar('stl_json_output_trace', default=None)


def parse_json_output_raw(text, response_format=None):
    """Validate the entire response without extracting or repairing any part."""
    if response_format is None:
        return text, None, True, None
    fmt = (response_format.model_dump(by_alias=True, exclude_none=True)
           if hasattr(response_format, 'model_dump') else response_format)
    kind = fmt.get('type', 'text')
    if kind not in {'json_object', 'json_schema'}:
        return text, None, True, None
    try:
        def reject_constant(value):
            raise ValueError('non-JSON numeric constant')
        parsed = json.loads(text, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        return text, None, False, 'Complete output is not valid JSON; raw text preserved'
    if kind == 'json_object':
        valid = isinstance(parsed, dict)
        return text, parsed, valid, None if valid else 'JSON object required; raw text preserved'
    from omlx.api.tool_calling import validate_json_schema
    valid, error = validate_json_schema(parsed, (fmt.get('json_schema') or {}).get('schema', {}))
    return text, parsed, valid, error


def _trace_write(record, stage, text):
    path = record / stage
    with path.open('x', encoding='utf-8') as stream:
        os.chmod(path, 0o600)
        stream.write(text)


def _trace_enabled():
    return (os.environ.get('STL_NATIVE_TRACE_JSON') == '1' and
            (Path(os.environ['STL_OMLX_CANDIDATE_ROOT']) / 'trace-json.enabled').is_file())


def install_token_trace(scheduler_type):
    """Observe terminal sampled IDs without touching scheduling or output."""
    step = scheduler_type.step

    @functools.wraps(step)
    def traced_step(scheduler, *args, **kwargs):
        result = step(scheduler, *args, **kwargs)
        if not _trace_enabled():
            return result
        for output in result.outputs:
            if not output.finished:
                continue
            root = Path(os.environ['STL_OMLX_CANDIDATE_ROOT']) / 'generation-observations'
            root.mkdir(mode=0o700, exist_ok=True)
            record = root / ('tokens-' + str(uuid4()))
            record.mkdir(mode=0o700)
            _trace_write(record, 'terminal.json', json.dumps({
                'request_id': output.request_id, 'finish_reason': output.finish_reason,
                'prompt_tokens': output.prompt_tokens, 'completion_tokens': output.completion_tokens,
                'output_token_ids': list(output.output_token_ids),
                'output_text_sha256': sha256(output.output_text.encode()).hexdigest(),
            }, ensure_ascii=False, indent=2))
            _trace_write(record, 'scheduler-output.txt', output.output_text)
        return result

    scheduler_type.step = traced_step


def install_raw_output(server):
    # Candidate-only validation replaces upstream's nested-JSON extraction.
    # Optional local traces retain output.text before special-token, reasoning,
    # tool and JSON cleanup, plus the exact input/output of JSON validation.
    clean = server.clean_special_tokens

    @functools.wraps(clean)
    def traced_clean(text):
        record = None
        if _trace_enabled():
            root = Path(os.environ['STL_OMLX_CANDIDATE_ROOT']) / 'generation-observations'
            root.mkdir(mode=0o700, exist_ok=True)
            record = root / str(uuid4())
            record.mkdir(mode=0o700)
            _trace_write(record, 'server-input-text.txt', text)
        _trace_record.set(record)
        result = clean(text)
        if record is not None:
            _trace_write(record, 'after-special-tokens.txt', result)
        return result

    def validate_raw(text, response_format=None):
        result = parse_json_output_raw(text, response_format)
        record = _trace_record.get()
        if record is not None:
            _trace_write(record, 'before-json-validation.txt', text)
            _trace_write(record, 'after-json-validation.txt', result[0])
            fmt = (response_format.model_dump(by_alias=True, exclude_none=True)
                   if hasattr(response_format, 'model_dump') else response_format)
            _trace_write(record, 'validation.json', json.dumps({
                'contract': CONTRACT, 'valid': result[2],
                'raw_text_preserved': result[0] == text,
                'input_characters': len(text), 'output_characters': len(result[0]),
                'input_sha256': sha256(text.encode()).hexdigest(),
                'schema_sha256': sha256(json.dumps(fmt, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            }, ensure_ascii=False, indent=2))
            _trace_record.set(None)
        return result

    server.clean_special_tokens = traced_clean
    server.parse_json_output = validate_raw


def require_json_grammar(payload):
    """Use oMLX's fail-closed grammar API instead of its prompt-only fallback."""
    response_format = payload.get('response_format') or {}
    if not isinstance(response_format, dict):
        raise ValueError('response_format must be an object')
    kind = response_format.get('type')
    if kind == 'json_object':
        schema = {'type': 'object'}
    elif kind == 'json_schema':
        schema = (response_format.get('json_schema') or {}).get('schema')
        if not isinstance(schema, dict):
            raise ValueError('json_schema requires its complete object schema')
    else:
        return payload
    # Keep the pinned backend's original format/schema instruction. Enabling
    # grammar suppresses its fallback injection; grammar alone does not tell
    # the model what fields mean. Apply the same instruction *before* counting
    # so tokenization and generation now see identical complete messages.
    from omlx.api.tool_calling import build_json_system_prompt
    instruction = build_json_system_prompt(response_format)
    messages = [dict(message) for message in payload.get('messages', [])]
    if messages and messages[0].get('role') == 'system':
        messages[0]['content'] = (messages[0].get('content') or '') + '\n\n' + instruction
    else:
        messages.insert(0, {'role': 'system', 'content': instruction})
    return {**payload, 'messages': messages, 'structured_outputs': {'json': schema}}


def compact_json_grammar(schema):
    # The pinned upstream's own import shim uses numpy/C++/MLX, not torch.
    from omlx._torch_stub import install
    install()
    import xgrammar as xgr
    # xgrammar 0.2.8's generic nested-container rules use comma+space even
    # when a comma-only separator is requested. Use one consistent single-line
    # format for explicit and generic values, with no indentation/newlines.
    return str(xgr.Grammar.from_json_schema(schema, any_whitespace=False,
        indent=None, separators=(', ', ':'), strict_mode=False))


def install(server):
    install_raw_output(server)
    if os.environ.get('STL_NATIVE_TRACE_JSON') == '1':
        from omlx.scheduler import Scheduler
        install_token_trace(Scheduler)
    original = server._compile_grammar_for_request

    @functools.wraps(original)
    def compile_request(engine, *, structured_outputs=None, response_format=None,
                        chat_template_kwargs=None, reasoning_parser=None):
        fmt = server._build_format_element(structured_outputs, response_format)
        if fmt and fmt['type'] == 'json_schema':
            schema = fmt['json_schema'] or {'type': 'object'}
            # Preserve the complete schema, including additionalProperties and
            # refs. Only insignificant JSON whitespace is constrained. The
            # original structural-tag compiler still handles reasoning tokens.
            structured_outputs = {'grammar': compact_json_grammar(schema)}
        return original(engine, structured_outputs=structured_outputs,
            response_format=response_format, chat_template_kwargs=chat_template_kwargs,
            reasoning_parser=reasoning_parser)

    server._compile_grammar_for_request = compile_request
