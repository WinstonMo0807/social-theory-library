"""Checkpoint or execute fixed whole-book requests through the existing service."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

from candidate_endpoint import configuration
from candidate_run_state import PROFILE_KEY, write_receipt
from hermes_candidate import live_model

LAB = Path.home() / '.local/share/stl/mac-intelligence-20261117/lab'


def read_ref(path, sha256):
    path = Path(path).resolve()
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError('Immutable input changed: ' + path.name)
    return json.loads(raw), {'path': str(path), 'sha256': sha256}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def source_for_binding(original, bound, batch):
    lineage = bound.get('candidate_source_lineage')
    if not lineage:
        return original
    ref = lineage['ocr_completion']
    proof, _ = read_ref(ref['path'], ref['sha256'])
    candidate_ref = lineage['candidate_manifest']
    records, _ = read_ref(candidate_ref['path'], candidate_ref['sha256'])
    old, _ = read_ref(batch['manifest']['path'], batch['manifest']['sha256'])
    previous, current = ({r['edition_id']: r for r in rows} for rows in (old, records))
    candidate = bound['candidate_source']
    if (proof.get('kind') != 'candidate_ocr_completion_not_production_deployment'
            or proof.get('status') != 'succeeded' or proof.get('originals_unchanged') is not True
            or proof.get('original_fingerprints_before') != proof.get('original_fingerprints_after')
            or not proof.get('original_fingerprints_before')
            or proof.get('old_manifest_sha256') != batch['manifest']['sha256']
            or proof.get('updated_manifest_sha256') != candidate_ref['sha256']
            or set(previous) != set(current) or len(current) != 58
            or [key for key in previous if previous[key] != current[key]] != [original['edition_id']]
            or proof.get('only_changed_edition_ids') != [original['edition_id']]
            or proof.get('before_source') != original or proof.get('after_source') != candidate
            or current[original['edition_id']] != candidate or not candidate['fulltext_ready']
            or candidate['work_id'] != original['work_id']
            or proof.get('source_asset_id') != original['reader_asset_id']
            or proof.get('stage_asset_id') != candidate['reader_asset_id']
            or proof.get('stats', {}).get('knowledge_publication_event_id') != lineage['publication_event_id']
            or proof.get('job_id') != lineage['processing_job_id']):
        raise ValueError('Candidate OCR source lacks exact original manifest, completion, and publication lineage')
    return candidate


def load_inputs(batch_path, batch_sha256, bindings_path, bindings_sha256):
    batch, batch_ref = read_ref(batch_path, batch_sha256)
    bindings, bindings_ref = read_ref(bindings_path, bindings_sha256)
    if bindings['batch'] != batch_ref or bindings['manifest'] != batch['manifest']:
        raise ValueError('Source bindings must retain the original batch and manifest')
    read_ref(batch['manifest']['path'], batch['manifest']['sha256'])
    entries = {e['edition_id']: e for e in bindings['entries']}
    if (len(entries) != 58 or len(batch['entries']) != 58
            or len({e['source']['work_id'] for e in batch['entries']}) != 57
            or set(entries) != {e['source']['edition_id'] for e in batch['entries']}):
        raise ValueError('All 57 works and 58 editions must remain in the batch')
    for item in batch['entries']:
        original, bound = item['source'], entries[item['source']['edition_id']]
        source = source_for_binding(original, bound, batch)
        if (bound['work_id'] != original['work_id'] or bound['scope'] != {'mode': 'whole'}
                or bound['proposed_curation_request_id'] != item['proposed_curation_request_id']):
            raise ValueError('Original request, work, or whole-book scope changed')
        binding = bound['candidate_source_binding']
        if binding:
            if any(binding[key] != source[key] for key in (
                    'edition_id', 'document_revision_id', 'reader_asset_id', 'catalog_revision_id')):
                raise ValueError('Changed candidate source requires an explicit audited lineage')
            ref = binding['preparation_receipt']
            receipt, _ = read_ref(ref['path'], ref['sha256'])
            if (receipt['status'] != 'prepared' or receipt['edition_id'] != source['edition_id']
                    or receipt['document_revision_id'] != source['document_revision_id']
                    or receipt['structure_id'] != binding['structure_id']
                    or receipt['structure_input_hash'] != binding['structure_input_hash']
                    or not receipt['original_source_hashes_unchanged']
                    or not receipt['existing_derived_hashes_unchanged']):
                raise ValueError('Source preparation receipt does not support this binding')
    return batch, entries, {'batch': batch_ref, 'bindings': bindings_ref}


def next_action(record, source_ready, resume_reason=None):
    if not source_ready:
        return 'blocked_source'
    if record is None:
        return 'create'
    if record['status'] in {'succeeded', 'empty', 'partial'}:
        return 'inspect_terminal'
    if record['status'] in {'failed', 'waiting_resource', 'waiting_executor', 'waiting_configuration'}:
        return 'resume' if resume_reason else 'needs_explicit_resume_reason'
    return 'inspect_existing'


def require_unchanged(expected, current):
    if fingerprint(expected) != fingerprint(current):
        raise ValueError('Checkpoint changed; inspect the original request again, do not retry blindly')


def setup(config_path):
    if os.environ.get('STL_CANDIDATE') != 'mac-intelligence-20261117':
        raise ValueError('Explicit candidate environment required')
    config = configuration(config_path)
    os.environ['AI_ENDPOINT_STL_CANDIDATE'] = config['model_api_url'].removesuffix('/v1')
    os.environ['AI_CREDENTIAL_STL_CANDIDATE'] = os.environ['STL_CANDIDATE_MODEL_TOKEN']
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'api'))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from common.ai_runtime import current_profile_document
    from catalog.services.intelligence_provider import configuration as provider_configuration, identity
    if str(settings.DATABASES['default']['NAME']) != 'stl_candidate' or not settings.CELERY_TASK_ALWAYS_EAGER:
        raise ValueError('Candidate database and eager serial execution required')
    actor = get_user_model().objects.get(pk=config['actor_id'])
    if not actor.is_active or actor.token_version != config['token_version']:
        raise ValueError('Candidate actor changed')
    provider = provider_configuration(PROFILE_KEY)
    model = identity(provider)
    if (not provider.enabled or model['model'] != config['model']
            or model['reasoning'].get('model_artifact') != config['model_artifact']
            or model['reasoning'].get('evidence_mode') != 'source_span_ids_v2'
            or model['reasoning'].get('social_semantics') != 'stl.social-semantics.v1'):
        raise ValueError('Candidate model/profile identity differs from the configured native social pipeline')
    return config, actor, model, current_profile_document()


def inspect_entry(item, bound, actor):
    from catalog import models as m
    from catalog.services.knowledge_sources import require_revision_access, current_structure
    source, binding = bound.get('candidate_source', item['source']), bound['candidate_source_binding']
    source_state = {'ready': False, 'reason': 'awaiting_candidate_source_binding'}
    if binding:
        revision = m.DocumentRevision.objects.select_related('asset__edition__active_catalog_revision').get(
            pk=binding['document_revision_id'])
        require_revision_access(revision, actor, editorial=True)
        asset, edition = revision.asset, revision.asset.edition
        publication, structure = edition.active_catalog_revision, current_structure(revision)
        if bound.get('candidate_source_lineage'):
            from ingestion.models import ProcessingJob
            lineage = bound['candidate_source_lineage']
            event = m.KnowledgePublicationEvent.objects.get(pk=lineage['publication_event_id'])
            if (event.object_type != 'edition' or str(event.object_id) != source['edition_id']
                    or event.event_type != 'catalog_updated' or str(event.catalog_revision_id) != source['catalog_revision_id']
                    or event.payload.get('previous_active_revision_id') != item['source']['catalog_revision_id']
                    or not ProcessingJob.objects.filter(pk=lineage['processing_job_id'], status='succeeded',
                        asset_id=source['reader_asset_id'], edition_id=source['edition_id'], job_type='ocr').exists()):
                raise ValueError('Candidate OCR publication or processing lineage changed')
        if (not revision.is_active or not asset.is_current or str(asset.pk) != binding['reader_asset_id']
                or str(edition.pk) != binding['edition_id'] or str(edition.work_id) != source['work_id']
                or not publication or str(publication.pk) != binding['catalog_revision_id']
                or not publication.fulltext_ready or str(publication.document_revision_id) != str(revision.pk)
                or str(publication.reader_asset_id) != str(asset.pk)
                or revision.text_checksum != source['text_checksum'] or revision.source_checksum != source['source_checksum']
                or asset.sha256 != source['file_sha256'] or asset.byte_size != source['byte_size']
                or not structure or str(structure.pk) != binding['structure_id']
                or structure.input_hash != binding['structure_input_hash']):
            raise ValueError('Prepared source changed; keep the request and record candidate lineage first')
        source_state = {'ready': True, 'binding': binding}
    run = m.CurationRun.objects.filter(request_id=item['proposed_curation_request_id']).first()
    if run and (str(run.edition_id) != source['edition_id'] or str(run.work_id) != source['work_id']
            or not binding or str(run.document_revision_id) != binding['document_revision_id']
            or run.scope != item['scope'] or run.profile_key != PROFILE_KEY or run.created_by_id != actor.pk
            or run.execution_mode != 'provider'):
        raise ValueError('Fixed request already belongs to a different run; do not replace it')
    return {'edition_id': source['edition_id'], 'title': source['title'], 'source_state': source_state,
        'request_id': item['proposed_curation_request_id'],
        'run_record': m.CurationRun.objects.filter(pk=run.pk).values().get() if run else None,
        'artifacts': list(run.artifacts.order_by('stage', 'unit').values()) if run else []}


def checkpoint(batch, bindings, refs, config, actor, model, profile, edition_ids, batch_size):
    from django.db import transaction, connection
    selected = edition_ids or [e['source']['edition_id'] for e in batch['entries']]
    if len(set(selected)) != len(selected) or set(selected) - set(bindings):
        raise ValueError('Select distinct editions from the original batch')
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows = [inspect_entry(e, bindings[e['source']['edition_id']], actor)
                for e in batch['entries'] if e['source']['edition_id'] in selected]
    payload = {'kind': 'corpus57_curation_checkpoint', **refs, 'actor_id': str(actor.pk),
        'model_identity': model, 'profile_document': profile, 'entries': rows,
        'all_edition_ids': [e['source']['edition_id'] for e in batch['entries']],
        'mcp_scope_covers_all_works': set(config['allowed_work_ids']) == {e['source']['work_id'] for e in batch['entries']},
        'model_called': False, 'run_created': False, 'quality_accepted': False}
    whole = write_receipt(LAB, 'corpus57-curation-checkpoint', payload)
    groups = [write_receipt(LAB, 'corpus57-curation-checkpoint', {
        **payload, 'parent_checkpoint': whole, 'batch_ordinal': index // batch_size + 1,
        'entries': rows[index:index + batch_size]}) for index in range(0, len(rows), batch_size)]
    return write_receipt(LAB, 'corpus57-curation-checkpoint-batches', {
        'whole_checkpoint': whole, 'execution_checkpoints': groups, 'batch_size': batch_size,
        'selected_count': len(rows), 'source_ready_count': sum(r['source_state']['ready'] for r in rows),
        'model_called': False, 'run_created': False})


def execute(saved, checkpoint_ref, batch, bindings, refs, config, actor, model, profile, resume_reason):
    from django.db import transaction
    from catalog import models as m
    from catalog.services.intelligence import create_run, control_run
    from catalog.services.intelligence_evaluation import inspect_run
    from catalog.services.intelligence_provider import configuration as provider_configuration, identity
    from common.ai_runtime import current_profile_document
    from candidate_http_receipts import observe_ai_client
    if saved['kind'] != 'corpus57_curation_checkpoint' or saved['batch'] != refs['batch'] or saved['bindings'] != refs['bindings']:
        raise ValueError('Execution requires a checkpoint for this exact batch and source binding')
    require_unchanged(saved['model_identity'], model)
    require_unchanged(saved['profile_document'], profile)
    if saved['actor_id'] != str(actor.pk) or set(config['allowed_work_ids']) != {e['source']['work_id'] for e in batch['entries']}:
        raise ValueError('Explicit full-corpus candidate scope and original actor required')
    live_model(config)  # Read the existing same-artifact capacity receipt; no probe inference.
    by_id = {e['source']['edition_id']: e for e in batch['entries']}
    outcomes = []
    for expected in saved['entries']:
        require_unchanged(saved['model_identity'], identity(provider_configuration(PROFILE_KEY)))
        require_unchanged(saved['profile_document'], current_profile_document())
        item = by_id[expected['edition_id']]
        current = inspect_entry(item, bindings[expected['edition_id']], actor)
        require_unchanged(expected, current)
        action = next_action(current['run_record'], current['source_state']['ready'], resume_reason)
        if action not in {'create', 'resume'}:
            outcomes.append({'edition_id': expected['edition_id'], 'action': action, 'request_id': current['request_id']})
            continue
        before = write_receipt(LAB, 'corpus57-curation-before', current)
        print(json.dumps({'phase': action, 'edition_id': expected['edition_id'], 'before': before}), flush=True)
        lineage = {'batch': refs['batch'], 'edition_id': expected['edition_id'],
            'curation_request_id': current['request_id'], 'before': before}
        with observe_ai_client(LAB, config['model_api_url'], lineage, model) as observed_http:
            with transaction.atomic():
                if action == 'create':
                    revision = m.DocumentRevision.objects.get(pk=current['source_state']['binding']['document_revision_id'])
                    run = create_run(revision, actor, request_id=current['request_id'], scope=item['scope'], profile_key=PROFILE_KEY)
                else:
                    from django.db.models import Q
                    record = current['run_record']
                    # Match control_run's demand-before-run lock order.
                    list(m.CapabilityDemand.objects.select_for_update().filter(
                        Q(pk=record['demand_id']) | Q(payload__run_id=str(record['id']))).order_by('pk'))
                    locked = m.CurationRun.objects.select_for_update().get(pk=record['id'])
                    if locked.version != record['version'] or locked.status != record['status']:
                        raise ValueError('Original run changed before resume')
                    run = control_run(locked.pk, actor, 'resume')
                lineage.update(run_id=str(run.pk), run_version=run.version)
                submitted = write_receipt(LAB, 'corpus57-curation-submitted', {
                    'run_id': str(run.pk), 'request_id': str(run.request_id), 'version': run.version,
                    'action': action, 'before': before, 'resume_reason': resume_reason,
                    'state': 'transaction_pending_commit_and_service_dispatch'})
        # Existing on_commit dispatch executes the original task; no agent-authored output.
        after = inspect_entry(item, bindings[expected['edition_id']], actor)
        validation = inspect_run(run.pk, actor)
        result = write_receipt(LAB, 'corpus57-curation-result', {'before': before, 'submitted': submitted,
            'after': after, 'validation': validation, 'http_observation': observed_http.receipt, 'quality_accepted': False})
        outcome = {'edition_id': expected['edition_id'], 'request_id': current['request_id'],
            'run_id': str(run.pk), 'status': after['run_record']['status'], 'result': result}
        outcomes.append(outcome)
        print(json.dumps(outcome, ensure_ascii=False), flush=True)
        if outcome['status'] not in {'succeeded', 'empty'}:
            break  # Keep the failure and remaining fixed requests; never an automatic retry loop.
    return write_receipt(LAB, 'corpus57-curation-batch-result', {'batch': refs['batch'], 'bindings': refs['bindings'],
        'checkpoint': checkpoint_ref, 'outcomes': outcomes,
        'remaining_edition_ids': [e['edition_id'] for e in saved['entries'] if e['edition_id'] not in {r['edition_id'] for r in outcomes}],
        'quality_accepted': False, 'published': False})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--batch', required=True)
    parser.add_argument('--batch-sha256', required=True)
    parser.add_argument('--bindings', required=True)
    parser.add_argument('--bindings-sha256', required=True)
    parser.add_argument('--edition-id', action='append', help='Checkpoint selection; omitted means all 58 editions')
    parser.add_argument('--batch-size', type=int, default=5)
    parser.add_argument('--execute-checkpoint')
    parser.add_argument('--checkpoint-sha256')
    parser.add_argument('--resume-reason', help='Explicit reason after an identified fix; otherwise failed runs are only inspected')
    args = parser.parse_args()
    if bool(args.execute_checkpoint) != bool(args.checkpoint_sha256) or args.execute_checkpoint and args.edition_id:
        parser.error('Execution requires an immutable checkpoint and hash; selection comes from that checkpoint')
    if not 1 <= args.batch_size <= 58:
        parser.error('--batch-size must be between 1 and 58')
    batch, bindings, refs = load_inputs(args.batch, args.batch_sha256, args.bindings, args.bindings_sha256)
    config, actor, model, profile = setup(args.config)
    if args.execute_checkpoint:
        saved, checkpoint_ref = read_ref(args.execute_checkpoint, args.checkpoint_sha256)
        with (LAB / 'corpus57-curation.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = execute(saved, checkpoint_ref, batch, bindings, refs, config, actor, model, profile, args.resume_reason)
    else:
        result = checkpoint(batch, bindings, refs, config, actor, model, profile, args.edition_id, args.batch_size)
    print(json.dumps({'receipt': result}, ensure_ascii=False))
