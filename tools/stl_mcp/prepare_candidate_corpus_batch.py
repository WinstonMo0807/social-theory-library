"""Prepare all frozen editions and recovery pointers offline; no DB/model writes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from uuid import UUID, uuid5

from candidate_endpoint import configuration
from candidate_run_state import RUN_ID, REQUEST_ID, write_receipt


def file_ref(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def create_json(path, value):
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode()
    if path.exists():
        if path.read_bytes() != body:
            raise ValueError('Existing batch artifact differs; preserve original: ' + str(path))
    else:
        with path.open('xb') as stream:
            stream.write(body)
        path.chmod(0o400)
    return file_ref(path)


def prepare(manifest_path, audit_path, config_path, parent_report, destination):
    manifest_ref, audit_ref = file_ref(manifest_path), file_ref(audit_path)
    records = json.loads(Path(manifest_path).read_text())
    audit = json.loads(Path(audit_path).read_text())
    works = sorted({r['work_id'] for r in records})
    if len(works) != 57 or len({r['edition_id'] for r in records}) != len(records):
        raise ValueError('Keep all 57 works and every distinct edition')
    if audit['manifest']['sha256'] != manifest_ref['sha256']:
        raise ValueError('Audit does not belong to the frozen manifest')
    audited = {r['source']['edition_id']: r for r in audit['editions']}
    if set(audited) != {r['edition_id'] for r in records}:
        raise ValueError('Every edition requires a reported audit row; no silent exclusion')
    for r in records:
        if audited[r['edition_id']]['source'] != r:
            raise ValueError('Audit source changed')
    config = configuration(config_path)
    parent = json.loads(Path(parent_report).read_text())
    if not parent.get('run_id') or not parent.get('observed_session_ids'):
        raise ValueError('Preserve the actual earlier Hermes session report')
    batch_id = uuid5(UUID(RUN_ID), 'corpus57-whole-v1:' + manifest_ref['sha256'])
    folder = Path(destination).resolve() / str(batch_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    next_config = dict(config, allowed_work_ids=works)
    proposed_config = create_json(folder / 'proposed-mcp-config.json', next_config)
    entries = []
    for source in records:
        edition_id = source['edition_id']
        request_id = str(uuid5(batch_id, 'curation-whole:' + edition_id + ':' + str(source['document_revision_id'])))
        task = ('本任务属于57作品全部正式版本的统一验收。此文件只是待执行输入，不是已完成回执。\n'
            '先核对本版本的当前授权/来源绑定和原回执；来源有异常须保留本版本并报告，不换成别本或同书其他版本。\n'
            '仅使用独立候选九工具，先查看真实schema，参数按schema填写；不要猜node/control类型。\n'
            '读取阶段：stl_search_catalog核对题名；stl_get_curation_context读取该work及knowledge_source（id=document_revision_id）；'
            'stl_read_sources以本edition和固定revision分批读实际正文，记录页范围与覆盖缺口；stl_resolve_entities只核对已读原文中的人物/术语。\n'
            '全书编纂覆盖由本版本whole run的原始窗口和产物回执核验，读几页不算完成全书。\n'
            '保存全部策展清单：' + ', '.join(config['required_sections']) + '。未知项pending。\n'
            '机器只能提出待审候选，不能发布、合并、确认、改变锁或覆盖人工条目；新social字段无可见人审凭据时仍pending。\n'
            '本轮只读取并报告真实回执，尚未分配concept控制对象，不能自造对象ID或prepare/save。'
            '后续草稿/保存/重放/断线恢复/冲突测试须接续实际session和plan_id，不把request_id当plan_id。\n'
            '固定当前正式版本：' + json.dumps(source, ensure_ascii=False) + '\n'
            '待审计解决事项：' + json.dumps({'source_issues': audited[edition_id]['source_issues'],
                'preparation_gaps': audited[edition_id]['preparation_gaps']}, ensure_ascii=False) + '\n')
        task_path = folder / (edition_id + '.read.txt')
        if task_path.exists():
            if task_path.read_text() != task:
                raise ValueError('Original per-edition task changed; preserve it')
        else:
            with task_path.open('x') as stream:
                stream.write(task)
            task_path.chmod(0o400)
        entries.append({'source': source, 'proposed_curation_request_id': request_id,
            'scope': {'mode': 'whole'}, 'actual_run_id': None, 'candidate_source_binding': None,
            'source_issues': audited[edition_id]['source_issues'], 'preparation_gaps': audited[edition_id]['preparation_gaps'],
            'hermes_read_task': file_ref(task_path), 'actual_session_id': None, 'actual_plan_ids': [],
            'execution_state': 'not_started', 'quality_accepted': False})
    plan = {'kind': 'corpus57_offline_batch_plan', 'batch_id': str(batch_id), 'manifest': manifest_ref, 'audit': audit_ref,
        'work_count': len(works), 'edition_count': len(records), 'entries': entries,
        'previous_curation': {'run_id': RUN_ID, 'request_id': REQUEST_ID, 'scope': {'mode': 'pages', 'start': 50, 'end': 50}},
        'parent_hermes_report': file_ref(parent_report), 'parent_session_ids': parent['observed_session_ids'],
        'current_mcp_config': file_ref(config_path), 'proposed_mcp_config': proposed_config,
        'scope_transition_applied': False, 'run_created': False, 'model_called': False,
        'resume_contract': 'Resolve actual CurationRun by proposed request_id; inspect original status/version before control_run. Resolve Hermes session from actual report and plan_id from original journal. Never retry by replacing identity.',
        'start_requirements': ['A source reconciliation bindings for all editions including anomalies',
            'explicit audited MCP scope transition with old/new hashes', 'A/B serial model window',
            'candidate original run/artifact snapshots before each execution; no whole-book coverage claim from a page sample']}
    return create_json(folder / 'batch.json', plan)


def inspect(batch_path, expected_sha256):
    reference = file_ref(batch_path)
    if reference['sha256'] != expected_sha256:
        raise ValueError('Original batch changed; do not replace its requests')
    plan = json.loads(Path(batch_path).read_text())
    for key in ('manifest', 'audit', 'parent_hermes_report', 'proposed_mcp_config'):
        if file_ref(plan[key]['path'])['sha256'] != plan[key]['sha256']:
            raise ValueError('Original batch dependency changed: ' + key)
    if os.environ.get('STL_CANDIDATE') != 'mac-intelligence-20261117':
        raise ValueError('Explicit candidate environment required')
    root = Path(__file__).resolve().parents[2]
    lab = Path.home() / '.local/share/stl/mac-intelligence-20261117/lab'
    sys.path.insert(0, str(root / 'api'))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()
    from django.conf import settings
    from django.db import connection, transaction
    from catalog.models import CurationRun
    if str(settings.DATABASES['default']['NAME']) != 'stl_candidate':
        raise ValueError('Candidate DB required')
    results = []
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for entry in plan['entries']:
            run = CurationRun.objects.filter(request_id=entry['proposed_curation_request_id']).first()
            if run and (str(run.edition_id) != entry['source']['edition_id'] or run.scope != entry['scope']):
                raise ValueError('Original batch request is bound to different work; do not retry')
            results.append({'edition_id': entry['source']['edition_id'], 'request_id': entry['proposed_curation_request_id'],
                'run_record': CurationRun.objects.filter(pk=run.pk).values().get() if run else None,
                'artifacts': list(run.artifacts.order_by('stage', 'unit').values()) if run else [],
                'next_step': 'inspect_original_run_before_explicit_resume' if run else 'not_created_await_source_binding'})
        original = CurationRun.objects.filter(pk=RUN_ID).values().get()
    journal = lab / 'mcp-journal/journal.sqlite3'
    with sqlite3.connect(journal.as_uri() + '?mode=ro', uri=True) as db:
        plans = [{'plan_id': r[0], 'plan_digest': r[1]} for r in db.execute('SELECT id,fingerprint FROM plans ORDER BY created')]
    return write_receipt(lab, 'corpus57-batch-inspection', {'batch': reference, 'editions': results,
        'previous_run_record': original, 'original_journal_plans': plans, 'model_called': False, 'database_changed': False})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest')
    parser.add_argument('--audit')
    parser.add_argument('--config')
    parser.add_argument('--parent-report')
    parser.add_argument('--destination')
    parser.add_argument('--inspect-batch')
    parser.add_argument('--batch-sha256')
    args = parser.parse_args()
    if args.inspect_batch:
        if not args.batch_sha256:
            parser.error('--inspect-batch requires the original --batch-sha256')
        result = inspect(args.inspect_batch, args.batch_sha256)
    else:
        if not all((args.manifest, args.audit, args.config, args.parent_report, args.destination)):
            parser.error('Preparation requires manifest/audit/config/parent-report/destination')
        result = prepare(args.manifest, args.audit, args.config, args.parent_report, args.destination)
    print(json.dumps(result, ensure_ascii=False))
