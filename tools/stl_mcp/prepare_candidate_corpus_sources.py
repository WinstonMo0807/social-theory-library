"""Prepare verified frozen editions through existing immutable-source services."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys

from candidate_endpoint import configuration
from candidate_run_state import write_receipt


def table_digest(query):
    count, hasher = 0, hashlib.sha256()
    for row in query.order_by('pk').values().iterator(chunk_size=200):
        hasher.update(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str).encode() + b'\n')
        count += 1
    return {'count': count, 'sha256': hasher.hexdigest()}


def verify_recovery_receipt(source, entry, event, *, current_checksum, historical_checksum, snapshot_digest, snapshot_count):
    proof = entry.get('recovery', {})
    if (entry.get('edition_id') != source['edition_id'] or entry.get('revision_id') != source['document_revision_id']
            or entry.get('asset_id') != source['reader_asset_id'] or entry.get('originals_unchanged') is not True
            or entry.get('before') != entry.get('after') or not entry.get('before')
            or event.get('id') != entry.get('audit_event_id') or event.get('request_id') != entry.get('request_id')
            or event.get('action') != 'document_revision_label_snapshot_recovered'
            or event.get('object_type') != 'DocumentRevision' or event.get('object_id') != source['document_revision_id']
            or event.get('after') != proof or proof.get('policy') != 'blank_printed_labels_full_sha256_match_v1'
            or proof.get('restored_checksum') != source['text_checksum'] or historical_checksum != source['text_checksum']
            or current_checksum != entry.get('current_page_checksum')
            or proof.get('file_sha256') != source['file_sha256'] or proof.get('file_bytes') != source['byte_size']
            or proof.get('snapshot_digest') != snapshot_digest or proof.get('snapshot_count') != snapshot_count
            or snapshot_count != source['pages'] or proof.get('revision_unchanged') is not True
            or proof.get('current_pages_unchanged') is not True):
        raise ValueError('Historical snapshot lacks an exact matching A audit, original checksum, and snapshot proof')


def prepare(audit_path, audit_sha256, recovery_path=None, recovery_sha256=None, previous_path=None, previous_sha256=None):
    audit_file = Path(audit_path).resolve()
    raw = audit_file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != audit_sha256:
        raise ValueError('Original source audit changed')
    audit = json.loads(raw)
    if (audit['work_count'] != 57 or audit['edition_count'] != 58
            or len(audit['editions']) != 58 or audit.get('source_or_permission_mutations') is not False):
        raise ValueError('Requires the complete frozen 57-work/58-edition audit')
    manifest = Path(audit['manifest']['path'])
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != audit['manifest']['sha256']:
        raise ValueError('Frozen source manifest changed')
    recovered, previous, recovery_ref, previous_ref = {}, {}, None, None
    if recovery_path:
        recovery_file, previous_file = Path(recovery_path), Path(previous_path)
        if (hashlib.sha256(recovery_file.read_bytes()).hexdigest() != recovery_sha256
                or hashlib.sha256(previous_file.read_bytes()).hexdigest() != previous_sha256):
            raise ValueError('Historical recovery or original 41-edition preparation receipt changed')
        recovery, previous_report = json.loads(recovery_file.read_text()), json.loads(previous_file.read_text())
        if (recovery.get('source_manifest_sha256') != audit['manifest']['sha256']
                or previous_report.get('manifest') != audit['manifest']
                or previous_report.get('counts', {}).get('prepared') != 41):
            raise ValueError('Recovery must continue the same complete corpus and 41 prepared editions')
        recovered = {r['edition_id']: r for r in recovery['editions']}
        expected = {r['source']['edition_id'] for r in audit['editions'] if r['source_issues'] == ['current_text_checksum_matches']}
        if len(recovered) != 16 or set(recovered) != expected:
            raise ValueError('Historical recovery must cover exactly the 16 audited checksum anomalies')
        previous = {r['edition_id']: r for r in previous_report['editions'] if r['status'] == 'prepared'}
        recovery_ref = {'path': str(recovery_file), 'sha256': recovery_sha256}
        previous_ref = {'path': str(previous_file), 'sha256': previous_sha256}
    root = Path(__file__).resolve().parents[2]
    lab = Path.home() / '.local/share/stl/mac-intelligence-20261117/lab'
    if os.environ.get('STL_CANDIDATE') != 'mac-intelligence-20261117':
        raise ValueError('Explicit candidate environment required')
    config = configuration(lab / 'mcp-config.json')
    sys.path.insert(0, str(root / 'api'))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from catalog import models as m
    from catalog.relation_source_anchor import valid_locator
    from catalog.services.document_intelligence import document_text_checksum, _document_text_checksum
    from catalog.services.knowledge_sources import snapshot_revision, current_structure, build_structure, migrate_span, locator_payload, require_revision_access, digest
    if str(settings.DATABASES['default']['NAME']) != 'stl_candidate':
        raise ValueError('Candidate database required')
    actor = get_user_model().objects.get(pk=config['actor_id'])
    results = []
    admitted = [r for r in audit['editions'] if not r['source_issues']]
    if len(admitted) != 41:
        raise ValueError('Authorized preparation set differs from the 41 audited editions')
    for index, item in enumerate(audit['editions'], 1):
        source = item['source']
        result = {'edition_id': source['edition_id'], 'work_id': source['work_id'], 'title': source['title'],
                  'document_revision_id': source['document_revision_id'], 'original_source_issues': item['source_issues']}
        if source['edition_id'] in previous:
            result = {**previous[source['edition_id']], 'previous_preparation': previous_ref}
            results.append(result)
            continue
        recovery_entry = recovered.get(source['edition_id'])
        if item['source_issues'] and not recovery_entry:
            result['status'] = 'source_issue_retained_not_prepared'
            results.append(result)
            continue
        before_receipt = None
        try:
            with transaction.atomic():
                revision = m.DocumentRevision.objects.select_for_update(of=('self',)).select_related('asset').get(pk=source['document_revision_id'])
                edition = m.Edition.objects.select_for_update(of=('self',)).select_related('active_catalog_revision').get(pk=source['edition_id'])
                publication, asset = edition.active_catalog_revision, revision.asset
                require_revision_access(revision, actor, editorial=True)
                if (str(publication.pk) != source['catalog_revision_id'] or not publication.fulltext_ready
                        or str(publication.document_revision_id) != str(revision.pk)
                        or str(publication.reader_asset_id) != str(asset.pk) or str(asset.edition_id) != str(edition.pk)
                        or not revision.is_active or not asset.is_current or asset.access_status not in {'public', 'registered'}
                        or asset.status != 'ready' or asset.validation_status != 'valid'
                        or revision.source_checksum != asset.sha256 or asset.sha256 != source['file_sha256']
                        or revision.text_checksum != source['text_checksum']):
                    raise ValueError('Current source differs from its admitted frozen revision')
                current_checksum = document_text_checksum(asset)
                if recovery_entry:
                    from ingestion.models import AuditEvent
                    event = AuditEvent.objects.filter(pk=recovery_entry['audit_event_id']).values().get()
                    event['id'] = str(event['id'])
                    history = list(revision.page_snapshots.order_by('page_number'))
                    if any(p.printed_label or digest(p.text) != p.content_hash for p in history):
                        raise ValueError('Recovered snapshot text or historical blank labels changed')
                    verify_recovery_receipt(source, recovery_entry, event, current_checksum=current_checksum,
                        historical_checksum=_document_text_checksum(asset, blank_printed_labels=True),
                        snapshot_digest=digest([[p.page_number, p.printed_label, p.content_hash] for p in history]),
                        snapshot_count=len(history))
                    result.update(source_admission='exact_historical_label_recovery', recovery_receipt=recovery_ref,
                                  recovery_audit_event_id=recovery_entry['audit_event_id'])
                elif current_checksum != revision.text_checksum:
                    raise ValueError('Current checksum mismatch without explicit verified historical recovery')
                else:
                    result['source_admission'] = 'current_checksum_matches'
                original_queries = {'revision': m.DocumentRevision.objects.filter(pk=revision.pk),
                    'asset': m.Asset.objects.filter(pk=asset.pk), 'edition': m.Edition.objects.filter(pk=edition.pk),
                    'publication': m.CatalogPublicationRevision.objects.filter(pk=publication.pk),
                    'pages': m.Page.objects.filter(asset=asset), 'passages': m.Passage.objects.filter(page__asset=asset),
                    'legacy_spans': m.EvidenceSpan.objects.filter(document_revision=revision)}
                derived_queries = {'snapshots': m.RevisionPage.objects.filter(document_revision=revision),
                    'structures': m.DocumentStructure.objects.filter(document_revision=revision),
                    'nodes': m.DocumentNode.objects.filter(document_revision=revision),
                    'node_segments': m.DocumentNodeSegment.objects.filter(node__document_revision=revision),
                    'anchors': m.EvidenceAnchor.objects.filter(document_revision=revision),
                    'anchor_segments': m.EvidenceSegment.objects.filter(anchor__document_revision=revision)}
                before = {key: table_digest(q) for key, q in original_queries.items()}
                derived_before = {key: table_digest(q) for key, q in derived_queries.items()}
                existing_ids = {key: list(q.values_list('pk', flat=True)) for key, q in derived_queries.items()}
                before_receipt = write_receipt(lab, 'corpus57-source-before', {**result,
                    'source_tables': before, 'derived_tables': derived_before, 'audit_path': str(audit_file), 'audit_sha256': audit_sha256})
                pages = snapshot_revision(revision)
                if len(pages) != source['pages'] or any(digest(p.text) != p.content_hash for p in pages):
                    raise ValueError('Verified snapshot page set or hash failed')
                structure = current_structure(revision) or build_structure(revision)
                mapped = 0
                for span in m.EvidenceSpan.objects.filter(document_revision=revision).select_related(
                        'document_revision__asset', 'page__asset').iterator(chunk_size=200):
                    if not valid_locator(span, revision.pk):
                        raise ValueError('Legacy locator changed: ' + str(span.pk))
                    mapping = migrate_span(span)
                    if not mapping.target_id or mapping.quality != 'verified_text':
                        raise ValueError('Legacy span did not map to a verified anchor: ' + str(span.pk))
                    mapped += 1
                anchor_count = 0
                for anchor in m.EvidenceAnchor.objects.filter(document_revision=revision).select_related(
                        'document_revision__asset').prefetch_related('segments__page', 'segments__node'):
                    anchor.locator_segments = list(anchor.segments.all())
                    locator_payload(anchor, editorial=True)
                    anchor_count += 1
                after = {key: table_digest(q) for key, q in original_queries.items()}
                if before != after:
                    raise ValueError('An original source table changed; roll back this edition')
                for key, query in derived_queries.items():
                    if table_digest(query.filter(pk__in=existing_ids[key])) != derived_before[key]:
                        raise ValueError('An existing immutable derived row changed; roll back this edition')
                result.update(status='prepared', before_receipt=before_receipt, original_source_hashes_unchanged=True,
                    existing_derived_hashes_unchanged=True, source_tables_after=after,
                    derived_before=derived_before, derived_after={key: table_digest(q) for key, q in derived_queries.items()},
                    structure_id=str(structure.pk), structure_input_hash=structure.input_hash,
                    structure_coverage=structure.coverage, spans_mapped=mapped, valid_anchor_count=anchor_count)
            result['receipt'] = write_receipt(lab, 'corpus57-source-prepared', result)
        except Exception as exc:
            result.update(status='preparation_failed_transaction_rolled_back', before_receipt=before_receipt,
                          error_type=type(exc).__name__, detail=str(exc)[:1000])
            result['receipt'] = write_receipt(lab, 'corpus57-source-preparation-failed', result)
        results.append(result)
        print(json.dumps({'progress': index, 'edition_id': source['edition_id'], 'title': source['title'],
            'status': result['status'], 'receipt': result.get('receipt')}, ensure_ascii=False), flush=True)
    report = {'kind': 'corpus57_verified_source_preparation', 'manifest': audit['manifest'],
        'audit': {'path': str(audit_file), 'sha256': audit_sha256}, 'work_count': 57, 'edition_count': 58,
        'editions': results, 'counts': dict(Counter(r['status'] for r in results)), 'model_called': False,
        'mcp_scope_changed': False, 'published': False, 'quality_accepted': False,
        'recovery_receipt': recovery_ref, 'previous_preparation': previous_ref}
    return write_receipt(lab, 'corpus57-source-preparation', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--audit', required=True)
    parser.add_argument('--audit-sha256', required=True)
    parser.add_argument('--label-recovery')
    parser.add_argument('--label-recovery-sha256')
    parser.add_argument('--previous-preparation')
    parser.add_argument('--previous-preparation-sha256')
    args = parser.parse_args()
    recovery_args = (args.label_recovery, args.label_recovery_sha256, args.previous_preparation, args.previous_preparation_sha256)
    if any(recovery_args) and not all(recovery_args):
        parser.error('Historical continuation requires the recovery and previous preparation paths and hashes')
    print(json.dumps({'receipt': prepare(args.audit, args.audit_sha256, *recovery_args)}, ensure_ascii=False))
