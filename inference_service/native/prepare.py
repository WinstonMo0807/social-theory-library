"""Download fixed public bundles, verify upstream hashes; never load a model.

Run with the candidate Python after installing requirements.lock. State lives
outside the repository. A partial download is kept and resumed by huggingface_hub.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from native_manifest import (CONTRACT, OMLX_REVISION, NORMALIZATION, PIPELINE,
    QUERY_INSTRUCTION, RANK_INSTRUCTION, artifact_id, digest, file_digest, generation_grammar_identity)

SPECS = {
    'embedding': ('Qwen/Qwen3-Embedding-0.6B','97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3'),
    'reranker': ('Qwen/Qwen3-Reranker-0.6B','e61197ed45024b0ed8a2d74b80b4d909f1255473'),
    'generation': ('mlx-community/Qwen3.5-4B-4bit','0e7ffd5c629ef7719d4cbc04069232580bfa9d9c'),
}
SOURCE_GEN_REPO = 'Qwen/Qwen3.5-4B'
SOURCE_GEN = '851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a'


def metadata(repo, revision):
    with urlopen(f'https://huggingface.co/api/models/{repo}/revision/{revision}?blobs=true', timeout=45) as response:
        value = json.load(response)
    if value['sha'] != revision:
        raise ValueError('upstream revision mismatch')
    return value


def prepare(root, lock):
    from huggingface_hub import snapshot_download
    root.mkdir(parents=True, exist_ok=True)
    metadata_rows = {role: metadata(*pair) for role,pair in SPECS.items()}
    source = metadata(SOURCE_GEN_REPO, SOURCE_GEN)
    if source.get('cardData',{}).get('license') != 'apache-2.0':
        raise ValueError('generation source license requires review')
    required = sum(f.get('size',0) for d in metadata_rows.values() for f in d['siblings'])
    if shutil.disk_usage(root).free < required + 10*1024**3:
        raise ValueError('insufficient download and setup space')
    runtime = {'omlx_version':'0.7.3', 'omlx_revision':OMLX_REVISION,
        'dependency_lock_sha256':file_digest(lock), 'python':sys.version.split()[0],
        'kv_precision':'fp16', 'tool_parser':'omlx-pinned-model-parser',
        'embedding_batch':8,'embedding_padded_tokens':4096,'rerank_microbatch':4}
    runtime['generation_grammar'] = generation_grammar_identity()
    value = {'contract_version':CONTRACT,'pipeline':PIPELINE,'normalization':NORMALIZATION,
        'runtime':runtime,'models':{}}
    for role,(repo,revision) in SPECS.items():
        upstream = metadata_rows[role]
        if role != 'generation' and upstream.get('cardData',{}).get('license') != 'apache-2.0':
            raise ValueError('model license requires review')
        folder = root/'models'/repo.split('/')[-1]
        snapshot_download(repo, revision=revision, local_dir=folder, max_workers=2,
            allow_patterns=['*.json','*.safetensors','*.jinja','*.txt','*.model','*.tiktoken','README.md','LICENSE*','1_Pooling/*'])
        files = []
        for item in upstream['siblings']:
            path = folder/item['rfilename']
            if not path.is_file():
                continue
            sha = file_digest(path)
            lfs = item.get('lfs',{})
            if path.stat().st_size != item.get('size',path.stat().st_size) or (lfs.get('sha256') and sha != lfs['sha256']):
                raise ValueError('download checksum mismatch')
            if not lfs and item.get('blobId'):
                body = path.read_bytes()
                if hashlib.sha1(f'blob {len(body)}\0'.encode()+body).hexdigest() != item['blobId']:
                    raise ValueError('Git blob checksum mismatch')
            files.append({'path':item['rfilename'],'bytes':path.stat().st_size,'sha256':sha})
        spec = {'model':repo,'revision':revision,'source_repo':SOURCE_GEN_REPO if role=='generation' else repo,
            'source_revision':SOURCE_GEN if role=='generation' else revision,
            'license':'Apache-2.0','license_basis':'upstream-source-license; conversion-card-not-published' if role=='generation' else 'upstream-card',
            'source_revision_kind':'reference-snapshot; conversion-base-revision-not-published' if role=='generation' else 'actual-weight-snapshot',
            'backend_id':folder.name,'path':str(folder.resolve()),'files':files,
            'precision':'affine-4bit-group64' if role=='generation' else 'unquantized-bf16-source',
            'runtime_precision':'unverified-until-P6','template_version':'stl-qwen-v1'}
        if role=='embedding':
            spec.update(dimensions=1024,pooling='last_token_l2',query_instruction=QUERY_INSTRUCTION,max_tokens=4096)
        elif role=='reranker':
            spec.update(scoring='softmax_no_yes',instruction=RANK_INSTRUCTION,max_tokens=8192)
        else:
            spec.update(context_capacity=65536,model_type_override='llm',max_output_tokens=1024)
        spec['artifact_id'] = artifact_id(role,spec,runtime)
        value['models'][role]=spec
        (root/f'{role}-receipt.json').write_text(json.dumps(spec,ensure_ascii=False,indent=2)+'\n')
        print(role, revision, sum(f['bytes'] for f in files), 'verified', flush=True)
    value['manifest_hash']=digest(value)
    temporary = root/'manifest.json.tmp'
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    temporary.replace(root/'manifest.json')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--lock',type=Path,required=True)
    parser.add_argument('--generation-size',choices=['4','9'],default='4')
    args=parser.parse_args()
    if args.generation_size=='9':
        SPECS['generation']=('mlx-community/Qwen3.5-9B-4bit','8b2b98c00a6b4d291155e4890773ca8f769aee53')
        SOURCE_GEN_REPO='Qwen/Qwen3.5-9B'
        SOURCE_GEN='c202236235762e1c871ad0ccb60c8ee5ba337b9a'
    prepare(args.root,args.lock)
