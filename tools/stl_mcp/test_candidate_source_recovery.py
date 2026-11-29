"""Exact recovery admission tests with synthetic metadata; no database or model."""
from copy import deepcopy
import unittest

from prepare_candidate_corpus_sources import verify_recovery_receipt


class CandidateSourceRecovery(unittest.TestCase):
    def fixture(self):
        source = dict(edition_id='edition', document_revision_id='revision', reader_asset_id='asset',
                      text_checksum='historical', file_sha256='file', byte_size=123, pages=2)
        proof = dict(policy='blank_printed_labels_full_sha256_match_v1', restored_checksum='historical',
                     file_sha256='file', file_bytes=123, snapshot_digest='snapshots', snapshot_count=2,
                     revision_unchanged=True, current_pages_unchanged=True)
        entry = dict(edition_id='edition', revision_id='revision', asset_id='asset', originals_unchanged=True,
                     before={'pages': {'sha256': 'unchanged'}}, after={'pages': {'sha256': 'unchanged'}},
                     audit_event_id='audit', request_id='request', recovery=proof, current_page_checksum='current')
        event = dict(id='audit', request_id='request', action='document_revision_label_snapshot_recovered',
                     object_type='DocumentRevision', object_id='revision', after=deepcopy(proof))
        actual = dict(current_checksum='current', historical_checksum='historical',
                      snapshot_digest='snapshots', snapshot_count=2)
        return source, entry, event, actual

    def test_exact_historical_proof_accepts_different_current_label_checksum(self):
        source, entry, event, actual = self.fixture()
        self.assertNotEqual(actual['current_checksum'], source['text_checksum'])
        verify_recovery_receipt(source, entry, event, **actual)

    def test_snapshot_existence_does_not_substitute_for_audit_or_preservation(self):
        for target, key, value in [('entry', 'originals_unchanged', False), ('entry', 'after', {}),
                                   ('event', 'request_id', 'another-request'), ('event', 'object_id', 'another-revision'),
                                   ('event', 'action', 'unrelated'), ('event', 'after', {})]:
            with self.subTest(target=target, key=key):
                source, entry, event, actual = self.fixture()
                {'entry': entry, 'event': event}[target][key] = value
                with self.assertRaises(ValueError):
                    verify_recovery_receipt(source, entry, event, **actual)

    def test_changed_full_checksum_file_or_snapshot_refuses_admission(self):
        for target, key, value in [('actual', 'historical_checksum', 'wrong'), ('actual', 'current_checksum', 'new'),
                                   ('actual', 'snapshot_digest', 'wrong'), ('actual', 'snapshot_count', 1),
                                   ('source', 'file_sha256', 'wrong'), ('source', 'byte_size', 124)]:
            with self.subTest(target=target, key=key):
                source, entry, event, actual = self.fixture()
                {'source': source, 'actual': actual}[target][key] = value
                with self.assertRaises(ValueError):
                    verify_recovery_receipt(source, entry, event, **actual)


if __name__ == '__main__':
    unittest.main()
