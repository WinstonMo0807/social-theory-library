"""Synthetic identity/recovery checks; no source texts, model, or gold labels."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from prepare_candidate_corpus_batch import prepare, file_ref


class CorpusBatch(unittest.TestCase):
    def fixture(self, root):
        rows = [{'work_id': f'synthetic-work-{i % 57}', 'edition_id': f'synthetic-edition-{i}',
                 'document_revision_id': f'synthetic-revision-{i}', 'title': f'Synthetic fixture {i}'} for i in range(58)]
        manifest = root / 'manifest.json'
        manifest.write_text(json.dumps(rows))
        audit = root / 'audit.json'
        audit.write_text(json.dumps({'manifest': file_ref(manifest), 'editions': [
            {'source': r, 'source_issues': ['checksum_mismatch'] if i == 1 else [],
             'preparation_gaps': ['snapshots_missing']} for i, r in enumerate(rows)]}))
        config = root / 'config.json'
        config.write_text(json.dumps({'contract_version': 'stl.mac-intelligence.v1',
            'mcp_url': 'http://127.0.0.1:18932/mcp', 'allowed_work_ids': ['synthetic-work-0'],
            'required_sections': ['knowledge', 'evidence'], 'model': 'synthetic-model', 'model_artifact': 'synthetic-artifact'}))
        parent = root / 'parent.json'
        parent.write_text(json.dumps({'run_id': 'synthetic-prior-run', 'observed_session_ids': ['synthetic-prior-session']}))
        return manifest, audit, config, parent, root / 'batches'

    def test_duplicate_work_editions_and_blocked_source_are_kept_with_stable_requests(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = self.fixture(root)
            original = args[2].read_bytes()
            first = prepare(*args)
            second = prepare(*args)
            self.assertEqual(first, second)
            self.assertEqual(args[2].read_bytes(), original)
            plan = json.loads(Path(first['path']).read_text())
            self.assertEqual((plan['work_count'], plan['edition_count']), (57, 58))
            self.assertEqual(len({r['proposed_curation_request_id'] for r in plan['entries']}), 58)
            self.assertEqual(sum(r['source']['work_id'] == 'synthetic-work-0' for r in plan['entries']), 2)
            self.assertEqual(plan['entries'][1]['source_issues'], ['checksum_mismatch'])
            self.assertFalse(plan['scope_transition_applied'])
            self.assertTrue(all(r['actual_run_id'] is None for r in plan['entries']))
            proposed = json.loads(Path(plan['proposed_mcp_config']['path']).read_text())
            self.assertEqual(len(proposed['allowed_work_ids']), 57)

    def test_missing_audit_row_does_not_silently_drop_an_edition(self):
        with TemporaryDirectory() as temporary:
            args = self.fixture(Path(temporary))
            audit = json.loads(args[1].read_text())
            audit['editions'].pop()
            args[1].write_text(json.dumps(audit))
            with self.assertRaisesRegex(ValueError, 'Every edition'):
                prepare(*args)

    def test_changed_frozen_manifest_is_not_a_replay(self):
        with TemporaryDirectory() as temporary:
            args = self.fixture(Path(temporary))
            rows = json.loads(args[0].read_text())
            rows[0]['document_revision_id'] = 'synthetic-replacement'
            args[0].write_text(json.dumps(rows))
            with self.assertRaisesRegex(ValueError, 'Audit does not belong'):
                prepare(*args)


if __name__ == '__main__':
    unittest.main()
