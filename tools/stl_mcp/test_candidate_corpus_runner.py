"""Fixed request and resume guards; no DB, transport, model, or scholarly labels."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from prepare_candidate_corpus_batch import prepare, file_ref
from run_candidate_corpus import load_inputs, next_action, require_unchanged, source_for_binding
import test_candidate_corpus_batch as batch_tests


class CorpusRunner(unittest.TestCase):
    def fixture(self, root):
        args = batch_tests.CorpusBatch().fixture(root)
        batch_ref = prepare(*args)
        batch = json.loads(Path(batch_ref['path']).read_text())
        bound = {'batch': batch_ref, 'manifest': batch['manifest'], 'entries': [
            {'edition_id': e['source']['edition_id'], 'work_id': e['source']['work_id'],
             'scope': e['scope'], 'proposed_curation_request_id': e['proposed_curation_request_id'],
             'candidate_source_binding': None} for e in batch['entries']]}
        path = root / 'bindings.json'
        path.write_text(json.dumps(bound))
        return batch_ref, path, bound

    def test_pending_source_keeps_all_requests_and_blocks_creation(self):
        with TemporaryDirectory() as temporary:
            ref, path, _ = self.fixture(Path(temporary))
            batch, entries, _ = load_inputs(ref['path'], ref['sha256'], path, file_ref(path)['sha256'])
            self.assertEqual(len(entries), 58)
            self.assertEqual(len({e['proposed_curation_request_id'] for e in batch['entries']}), 58)
            self.assertEqual(next_action(None, False), 'blocked_source')
            self.assertEqual(next_action(None, True), 'create')

    def test_replaced_request_or_unproven_revision_is_rejected(self):
        for change in ('request', 'revision', 'drop'):
            with self.subTest(change=change), TemporaryDirectory() as temporary:
                ref, path, bound = self.fixture(Path(temporary))
                entry = bound['entries'][0]
                if change == 'request':
                    entry['proposed_curation_request_id'] = 'replacement'
                elif change == 'revision':
                    entry['candidate_source_binding'] = {'edition_id': entry['edition_id'],
                        'document_revision_id': 'replacement'}
                else:
                    bound['entries'].pop()
                path.write_text(json.dumps(bound))
                with self.assertRaises(ValueError):
                    load_inputs(ref['path'], ref['sha256'], path, file_ref(path)['sha256'])

    def test_failure_needs_explicit_reason_and_stale_checkpoint_cannot_replay(self):
        record = {'id': 'fixed-run', 'version': 1, 'status': 'failed'}
        self.assertEqual(next_action(record, True), 'needs_explicit_resume_reason')
        self.assertEqual(next_action(record, True, 'identified fixture issue corrected'), 'resume')
        require_unchanged(record, dict(record))
        with self.assertRaises(ValueError):
            require_unchanged(record, dict(record, version=2))
        with self.assertRaises(ValueError):
            require_unchanged(None, record)
        self.assertEqual(next_action(dict(record, status='running'), True, 'reason'), 'inspect_existing')

    def test_explicit_ocr_lineage_accepts_one_changed_source_and_rejects_extra_changes(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            old=[{'edition_id':str(i),'work_id':str(i % 57),'reader_asset_id':'old-'+str(i),
                  'fulltext_ready':False} for i in range(58)]
            new=[dict(r) for r in old]
            new[0].update(reader_asset_id='new-0',fulltext_ready=True)
            def save(name,value):
                path=root/name;path.write_text(json.dumps(value));return file_ref(path)
            original_ref=save('original.json',old)
            candidate_ref=save('candidate.json',new)
            proof={'kind':'candidate_ocr_completion_not_production_deployment','status':'succeeded',
                'originals_unchanged':True,'original_fingerprints_before':{'pages':'same'},
                'original_fingerprints_after':{'pages':'same'},'old_manifest_sha256':original_ref['sha256'],
                'updated_manifest_sha256':candidate_ref['sha256'],'only_changed_edition_ids':['0'],
                'before_source':old[0],'after_source':new[0],'source_asset_id':'old-0','stage_asset_id':'new-0',
                'stats':{'knowledge_publication_event_id':'event'},'job_id':'job'}
            lineage={'ocr_completion':save('proof.json',proof),'candidate_manifest':candidate_ref,
                'publication_event_id':'event','processing_job_id':'job'}
            bound={'candidate_source':new[0],'candidate_source_lineage':lineage}
            self.assertEqual(source_for_binding(old[0],bound,{'manifest':original_ref}),new[0])
            new[1]['reader_asset_id']='unexplained-replacement'
            lineage['candidate_manifest']=save('changed.json',new)
            proof['updated_manifest_sha256']=lineage['candidate_manifest']['sha256']
            lineage['ocr_completion']=save('changed-proof.json',proof)
            with self.assertRaises(ValueError):
                source_for_binding(old[0],bound,{'manifest':original_ref})


if __name__ == '__main__':
    unittest.main()
