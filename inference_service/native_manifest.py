"""Immutable, local-only identities for the optional macOS inference lane."""
from hashlib import sha256
import json
from pathlib import Path
import re

CONTRACT = 'stl.mac-intelligence.v1'
OMLX_REVISION = '9de79bc39a01c1f3fec1e849903aaf0dd5478d7a'
QUERY_INSTRUCTION = 'Given a social science research question, retrieve passages containing relevant arguments and evidence, preserving attribution, negation, and scope.'
RANK_INSTRUCTION = 'Judge relevance to the question using the original passage, including relevant supporting or opposing arguments. Preserve attribution, negation, and conditions.'
NORMALIZATION = 'stl-nfkc-dehyphen-preserve-script-v1'
PIPELINE = 'stl-qwen06-last-l2-yesno-v1'


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def artifact_id(role, spec, runtime):
    # Generation-only decoder additions do not change vectors or ranking.
    # Keep existing projection identities valid when their full model/runtime
    # inputs are unchanged. Legacy manifests without this key hash identically.
    role_runtime = runtime if role == 'generation' else {k:v for k,v in runtime.items() if k != 'generation_grammar'}
    return 'stl-native-' + digest({'role': role, 'model': {k:v for k,v in spec.items() if k not in {'artifact_id','path'}},
        'runtime': role_runtime, 'pipeline': PIPELINE, 'normalization': NORMALIZATION})


def file_digest(path):
    with path.open('rb') as stream:
        import hashlib
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def generation_grammar_identity():
    from importlib.metadata import version, PackageNotFoundError
    from native.structured_output import CONTRACT as GRAMMAR_CONTRACT
    try:
        installed = (version('xgrammar'), version('apache-tvm-ffi'))
    except PackageNotFoundError as exc:
        raise ValueError('generation grammar dependencies are missing') from exc
    if installed != ('0.2.8', '0.1.11'):
        raise ValueError('generation grammar dependencies differ from pinned oMLX')
    folder = Path(__file__).parent/'native'
    return {'contract': GRAMMAR_CONTRACT,
        'dependency_lock_sha256': file_digest(folder/'grammar-requirements.lock'),
        'implementation_sha256': file_digest(folder/'structured_output.py'),
        'entry_sha256': file_digest(folder/'omlx_entry.py'),
        'xgrammar_version': installed[0], 'tvm_ffi_version': installed[1]}


def load_manifest(path, *, verify_files=True):
    path = Path(path).resolve()
    value = json.loads(path.read_text())
    if value.get('contract_version') != CONTRACT or value.get('pipeline') != PIPELINE or value.get('normalization') != NORMALIZATION:
        raise ValueError('unsupported native manifest')
    runtime = value['runtime']
    if runtime.get('omlx_revision') != OMLX_REVISION or runtime.get('omlx_version') != '0.7.3' or not runtime.get('dependency_lock_sha256'):
        raise ValueError('native runtime must be pinned with a dependency lock')
    grammar = runtime.get('generation_grammar')
    if grammar and grammar != generation_grammar_identity():
        raise ValueError('generation grammar runtime differs from its manifest')
    expected = value.get('manifest_hash')
    if expected != digest({k:v for k,v in value.items() if k != 'manifest_hash'}):
        raise ValueError('native manifest hash mismatch')
    for role in ('embedding', 'reranker', 'generation'):
        spec = value['models'][role]
        if not re.fullmatch('[0-9a-f]{40}', spec['revision']) or not re.fullmatch('[0-9a-f]{40}',spec['source_revision']):
            raise ValueError('model checkpoints must be immutable')
        if not spec.get('license') or not spec.get('precision') or not spec.get('template_version'):
            raise ValueError('missing model metadata')
        if spec['artifact_id'] != artifact_id(role, spec, runtime):
            raise ValueError('native artifact mismatch')
        folder = Path(spec['path']).resolve()
        if not folder.is_dir() or folder.name != spec['backend_id']:
            raise ValueError('backend model ID must name the verified model directory')
        files = {f['path']: f for f in spec['files']}
        if not {'config.json','tokenizer.json','tokenizer_config.json'} <= files.keys() or not any(n.endswith('.safetensors') for n in files):
            raise ValueError('incomplete model bundle')
        for name, entry in files.items():
            local = (folder / name).resolve()
            if not local.is_relative_to(folder) or not re.fullmatch('[a-f0-9]{64}', entry['sha256']):
                raise ValueError('invalid model file')
            if verify_files and (local.stat().st_size != entry['bytes'] or file_digest(local) != entry['sha256']):
                raise ValueError('model file checksum mismatch')
        config=json.loads((folder/'config.json').read_text())
        if role in {'embedding','reranker'} and (config.get('hidden_size')!=1024 or config.get('quantization') or config.get('quantization_config')):
            raise ValueError('the baseline retrieval models must be unquantized 0.6B')
        if role=='generation' and config.get('quantization')!={'bits':4,'group_size':64,'mode':'affine'}:
            raise ValueError('generation quantization differs from the pinned affine q4 artifact')
        if role == 'embedding' and (spec.get('dimensions') != 1024 or spec.get('pooling') != 'last_token_l2' or spec.get('query_instruction') != QUERY_INSTRUCTION):
            raise ValueError('unsupported embedding semantics')
        if role == 'reranker' and (spec.get('scoring') != 'softmax_no_yes' or spec.get('instruction') != RANK_INSTRUCTION):
            raise ValueError('unsupported reranker semantics')
        if role == 'generation' and (spec.get('context_capacity',0) < 64000 or spec.get('model_type_override') != 'llm'):
            raise ValueError('generation requires explicit text-only mode and real 64K capacity')
    return value


def token_batches(counts, *, max_items=8, padded_tokens=4096):
    """Stable batches bounded by padded shape, not the sum of unpadded lengths."""
    batch, longest = [], 0
    for index, count in enumerate(counts):
        if type(count) is not int or count <= 0 or count > padded_tokens:
            raise ValueError('input exceeds padded token budget')
        if batch and (len(batch) >= max_items or max(longest,count)*(len(batch)+1) > padded_tokens):
            yield batch
            batch, longest = [], 0
        batch.append(index); longest = max(longest,count)
    if batch:
        yield batch
