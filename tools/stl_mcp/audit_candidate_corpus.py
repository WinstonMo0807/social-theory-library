"""Read every edition in A's frozen public manifest; never repair source data."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys

from candidate_endpoint import configuration
from candidate_run_state import write_receipt


def audit(manifest_path, expected_sha256):
    path = Path(manifest_path).resolve()
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Frozen manifest hash differs; do not silently change corpus")
    records = json.loads(raw)
    if (not isinstance(records, list) or len({r['work_id'] for r in records}) != 57
            or len({r['edition_id'] for r in records}) != len(records)):
        raise ValueError("Requires all 57 works and each distinct published edition")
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
    from django.db import connection, transaction
    from catalog import models as m
    from catalog.services.document_intelligence import document_text_checksum
    from catalog.services.knowledge_sources import digest, require_revision_access, locator_payload
    from catalog.relation_source_anchor import valid_locator
    if str(settings.DATABASES['default']['NAME']) != 'stl_candidate':
        raise ValueError('Candidate database required')
    output = []
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        actor = get_user_model().objects.get(pk=config['actor_id'])
        for index, record in enumerate(records, 1):
            row = {'source': record, 'source_issues': [], 'preparation_gaps': [],
                   'mcp_scope_currently_includes_work': record['work_id'] in config['allowed_work_ids']}
            issues, gaps = row['source_issues'], row['preparation_gaps']
            try:
                edition = m.Edition.objects.select_related('active_catalog_revision').get(pk=record['edition_id'])
                publication = edition.active_catalog_revision
                revision = m.DocumentRevision.objects.select_related('asset').get(pk=record['document_revision_id'])
                asset = revision.asset
                checks = {
                    'work_identity': str(edition.work_id) == record['work_id'],
                    'catalog_identity': str(publication.pk) == record['catalog_revision_id'],
                    'published_revision_identity': str(publication.document_revision_id) == str(revision.pk),
                    'published_asset_identity': str(publication.reader_asset_id) == str(asset.pk) == record['reader_asset_id'],
                    'edition_identity': str(asset.edition_id) == str(edition.pk),
                    'fulltext_ready': publication.fulltext_ready is True,
                    'asset_current': asset.is_current, 'revision_active': revision.is_active,
                    'file_ready': asset.status == 'ready' and asset.validation_status == 'valid',
                    'reader_access_selected': asset.access_status in {'public', 'registered'},
                    'file_checksum_metadata': revision.source_checksum == asset.sha256 == record['file_sha256'],
                    'revision_checksum_identity': revision.text_checksum == record['text_checksum'],
                }
                require_revision_access(revision, actor, editorial=True)
                checks['candidate_editorial_access'] = True
                current_hash = document_text_checksum(asset)
                checks['current_text_checksum_matches'] = current_hash == revision.text_checksum
                row.update(checks=checks, current_text_checksum=current_hash)
                issues.extend(key for key, value in checks.items() if not value)
                pages = dict(m.Page.objects.filter(asset=asset).values_list('index', 'text'))
                row['page_count'] = len(pages)
                row['passage_count'] = m.Passage.objects.filter(page__asset=asset).count()
                if len(pages) != record['pages'] or row['passage_count'] != record['passages']:
                    issues.append('manifest_page_or_passage_count_changed')
                snapshots = list(revision.page_snapshots.values('id', 'page_number', 'text', 'content_hash'))
                row['snapshots'] = {'count': len(snapshots),
                    'bad_hash_ids': [str(p['id']) for p in snapshots if digest(p['text']) != p['content_hash']],
                    'different_current_page_numbers': [p['page_number'] for p in snapshots if pages.get(p['page_number']) != p['text']],
                    'missing_page_numbers': sorted(set(pages) - {p['page_number'] for p in snapshots}),
                    'extra_page_numbers': sorted({p['page_number'] for p in snapshots} - set(pages))}
                if not snapshots:
                    gaps.append('snapshots_missing')
                elif (row['snapshots']['bad_hash_ids'] or row['snapshots']['missing_page_numbers']
                      or row['snapshots']['extra_page_numbers']):
                    issues.append('snapshot_integrity_or_coverage')
                if row['snapshots']['different_current_page_numbers']:
                    issues.append('snapshot_differs_from_current_page')
                spans = {'count': 0, 'valid': 0, 'invalid_ids': [], 'stale_ids': []}
                for span in m.EvidenceSpan.objects.filter(document_revision=revision).select_related(
                        'document_revision__asset', 'page__asset').iterator(chunk_size=200):
                    spans['count'] += 1
                    if valid_locator(span, revision.pk):
                        spans['valid'] += 1
                    else:
                        spans['invalid_ids'].append(str(span.pk))
                    if span.is_stale:
                        spans['stale_ids'].append(str(span.pk))
                row['legacy_spans'] = spans
                if spans['invalid_ids']:
                    issues.append('invalid_legacy_span_locators')
                if not spans['valid']:
                    issues.append('no_valid_legacy_span')
                anchors = {'count': 0, 'valid': 0, 'invalid': []}
                for anchor in m.EvidenceAnchor.objects.filter(document_revision=revision).select_related(
                        'document_revision__asset').prefetch_related('segments__page', 'segments__node'):
                    anchors['count'] += 1
                    anchor.locator_segments = list(anchor.segments.all())
                    try:
                        locator_payload(anchor, editorial=True)
                        anchors['valid'] += 1
                    except Exception as exc:
                        anchors['invalid'].append({'id': str(anchor.pk), 'error_type': type(exc).__name__, 'detail': str(exc)[:400]})
                row['knowledge_anchors'] = anchors
                if anchors['invalid']:
                    issues.append('invalid_knowledge_anchor')
                if not anchors['count']:
                    gaps.append('knowledge_anchors_not_prepared')
                row['snapshot_creation_supported'] = bool(not snapshots and checks['current_text_checksum_matches'] and revision.is_active)
            except Exception as exc:
                issues.append('audit_error')
                row['audit_error'] = {'type': type(exc).__name__, 'detail': str(exc)[:600]}
            output.append(row)
            print(json.dumps({'progress': index, 'editions': len(records), 'edition_id': record['edition_id'],
                              'title': record['title'], 'source_issues': issues, 'preparation_gaps': gaps}, ensure_ascii=False), flush=True)
    report = {'kind': 'full_frozen_corpus_read_only_audit', 'manifest': {'path': str(path), 'sha256': expected_sha256},
        'work_count': len({r['work_id'] for r in records}), 'edition_count': len(records), 'editions': output,
        'source_issue_counts': dict(Counter(v for r in output for v in r['source_issues'])),
        'preparation_gap_counts': dict(Counter(v for r in output for v in r['preparation_gaps'])),
        'file_bytes_verified': False, 'file_verification_owner': 'A', 'source_or_permission_mutations': False,
        'scope_config_changed': False, 'model_called': False, 'original_run_preserved': True}
    return write_receipt(lab, 'corpus57-source-audit', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--manifest-sha256', required=True)
    args = parser.parse_args()
    print(json.dumps({'receipt': audit(args.manifest, args.manifest_sha256)}, ensure_ascii=False))
