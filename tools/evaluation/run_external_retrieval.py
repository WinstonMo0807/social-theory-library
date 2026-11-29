"""Read-only model diagnostic on E's public fixed dev corpus, never sealed/gold.

Uses the real production inference client and records dense versus dense+rerank.
It does not evaluate the complete Meili/Django search pipeline or human quality.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_inputs(root):
    root = root.resolve()
    corpus_path, input_path = root / 'dev/corpus.jsonl', root / 'dev/runner_inputs.jsonl'
    documents = [json.loads(line) for line in corpus_path.read_text().splitlines() if line]
    queries = [json.loads(line) for line in input_path.read_text().splitlines() if line]
    queries = [row for row in queries if row['track'] == 'fixed']
    if len(documents) != 34 or len(queries) != 20:
        raise ValueError('This diagnostic requires the original 34-document/20-question development release')
    for row in documents:
        if row['access'] != 'public' or hashlib.sha256(row['text'].encode()).hexdigest() != row['sha256']:
            raise ValueError('Public source identity check failed')
    # No questions.jsonl, qrels, explanations, or sealed files are loaded.
    if len({d['doc_id'] for d in documents}) != len(documents) or len({q['id'] for q in queries}) != len(queries):
        raise ValueError('Duplicate evaluation IDs')
    return documents, queries, {str(p): digest(p) for p in (corpus_path, input_path)}


def run(args):
    if os.environ.get('STL_CANDIDATE') != 'mac-intelligence-20261117':
        raise ValueError('Explicit isolated candidate configuration required')
    documents, queries, inputs = load_inputs(args.evaluation_root)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'api'))
    import django
    from django.db.backends.base.base import BaseDatabaseWrapper
    from unittest.mock import patch

    def no_db(*_, **__):
        raise RuntimeError('Model diagnostic must never connect to a database')

    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'inputs': inputs,
        'embedding_artifact': args.embedding_artifact, 'reranker_artifact': args.reranker_artifact,
        'dimensions': args.dimensions, 'documents': len(documents), 'queries': len(queries),
        'source_code_sha256': digest(Path(__file__)), 'completed': [], 'status': 'running',
        'scope': 'fixed development corpus; dense and dense+rerank model diagnostic only',
        'limitations': ['27 synthetic and 7 short primary-source documents',
            'No labels read or used for rankings; existing qrels require human review',
            'Not full library retrieval, Meilisearch, end-to-end latency, or semantic acceptance'],
        'human_quality_passed': False,
        'inference_endpoint_role': args.endpoint_role,
        'production_touched': args.endpoint_role == 'production_model_only',
        'production_business_data_touched': False, 'sealed_accessed': False}

    def save_report():
        temporary = args.output / 'report.pending.json'
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        temporary.chmod(0o600)
        temporary.replace(args.output / 'report.json')

    def rankings(name, row):
        with (args.output / name).open('a') as out:
            out.write(json.dumps(row, ensure_ascii=False) + '\n')

    try:
        with patch.object(BaseDatabaseWrapper, 'ensure_connection', no_db):
            django.setup()
            from catalog.services.discovery_inference import embed_texts, rerank, inference_health
            report['health_before'] = inference_health()
            vectors = []
            began = time.monotonic()
            for offset in range(0, len(documents), 8):
                batch = documents[offset:offset + 8]
                response = embed_texts([r['text'] for r in batch], kind='passage',
                    expected_artifact=args.embedding_artifact, expected_dimensions=args.dimensions,
                    background=True)
                vectors.extend(response['vectors'])
            report['corpus_embedding_seconds'] = time.monotonic() - began
            save_report()
            for query in queries:
                started = time.monotonic()
                response = embed_texts([query['question']], kind='query',
                    expected_artifact=args.embedding_artifact, expected_dimensions=args.dimensions)
                vector = response['vectors'][0]
                dense = sorted(range(len(documents)), key=lambda i: (
                    -sum(a * b for a, b in zip(vector, vectors[i])), documents[i]['doc_id']))
                dense_seconds = time.monotonic() - started
                rankings('dense.jsonl', {'id': query['id'], 'ranked_doc_ids': [documents[i]['doc_id'] for i in dense]})
                # Equal candidate budget to ordinary new retrieval; short docs
                # require one window each. The other two stay in their dense order.
                pool = dense[:32]
                rerank_started = time.monotonic()
                legacy = args.endpoint_role == 'production_model_only'
                ranked = rerank(query['question'], [documents[i]['text'] for i in pool],
                    top_n=len(pool), expected_artifact=args.reranker_artifact,
                    window_budget=None if legacy else 32)
                # The old model reports the executed windows per document only.
                if legacy and (ranked.get('query_truncated') is not False or any(
                        row.get('truncated') is not False or type(row.get('windows')) is not int
                        or row['windows'] != 1 for row in ranked['results'])):
                    raise ValueError('Legacy comparison requires one complete window per document')
                windows = sum(row['windows'] for row in ranked['results']) if legacy else ranked['windows_executed']
                if len(ranked['results']) != len(pool) or windows != len(pool):
                    raise ValueError('Incomplete rerank coverage; do not silently count a partial query')
                order = [pool[row['index']] for row in ranked['results']] + dense[32:]
                rankings('dense_rerank.jsonl', {'id': query['id'], 'ranked_doc_ids': [documents[i]['doc_id'] for i in order]})
                item = {'id': query['id'], 'dense_seconds': dense_seconds,
                    'rerank_seconds': time.monotonic() - rerank_started,
                    'total_seconds': time.monotonic() - started,
                    'rerank_windows': windows}
                report['completed'].append(item)
                save_report()
                print(json.dumps(item), flush=True)
            report['health_after'] = inference_health()
            report['status'] = 'completed'
    except Exception as exc:
        report['status'] = 'failed'
        report['error'] = {'type': type(exc).__name__, 'code': getattr(exc, 'code', None)}
        raise
    finally:
        report['ended_at'] = datetime.now(timezone.utc).isoformat()
        save_report()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evaluation-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--embedding-artifact', required=True)
    parser.add_argument('--reranker-artifact', required=True)
    parser.add_argument('--dimensions', required=True, type=int)
    parser.add_argument('--endpoint-role', choices=['candidate', 'production_model_only'],
        default='candidate', help='Record use of the original inference service separately from business data')
    run(parser.parse_args())
