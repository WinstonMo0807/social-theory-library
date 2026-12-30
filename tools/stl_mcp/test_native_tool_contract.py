"""Real MCP argument/schema checks; synthetic payloads never enter domain writes."""
from copy import deepcopy
import unittest
from unittest.mock import patch
from uuid import uuid4
from mcp.server.mcpserver.exceptions import ToolError
import server


class NativeToolContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        owner = self
        class FakeBridge:
            config = {'required_sections': ['bibliography', 'contributors', 'summary', 'classification', 'knowledge', 'scholars', 'relations', 'evidence', 'reading_paths', 'media', 'editorial']}
            def call(self, action, args):
                owner.calls.append((action, deepcopy(args)))
                return {'ok': True, 'synthetic_only': True}
            def prepare(self, operations, requirements):
                owner.calls.append((operations, requirements))
                return {'ok': True, 'synthetic_only': True}
        self.patch = patch.object(server, '_bridge', FakeBridge())
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def payload(self):
        return {'operations': [{'key': 'fixture', 'kind': 'knowledge_draft', 'schema_version': 2,
            'work_id': str(uuid4()), 'expected_version': 'context-version-hash',
            'data': {'document_revision_id': str(uuid4()),
                'proposals': [{'id': str(uuid4()), 'kind': 'assertion',
                    'payload': {'text': 'Synthetic fixture, never a business artifact', 'predicate': 'fixture',
                        'expression': 'paraphrase', 'category': 'fixture', 'direction': 'undirected',
                        'conditions': '', 'participants': [], 'evidence': [], 'social_context': {}},
                    'dependencies': []}],
                'provenance': {'model_artifact': 'fixture', 'prompt_version': 'fixture',
                    'codebook_version': 'fixture', 'input_hash': 'f'*64}}}],
            'requirements': [{'section': 'evidence', 'state': 'pending', 'reason': 'Synthetic fixture'}]}

    async def test_book_workspace_contract(self):
        tool = next(t for t in await server.mcp.list_tools() if t.name == 'stl_get_book_workspace')
        self.assertTrue(tool.annotations.read_only_hint)
        self.assertEqual(tool.input_schema['required'], ['work_id'])
        valid = dict(work_id=str(uuid4()), page="topic", limit=2)
        await server.mcp.call_tool(tool.name, valid)
        self.assertEqual(self.calls[-1][0], "book_workspace")
        self.assertEqual(self.calls[-1][1]['limit'], 2)
        for args in [dict(limit=True), dict(limit=31), dict(offset=-1), dict(kind="work")]:
            with self.assertRaises(ToolError):
                await server.mcp.call_tool(tool.name, {**valid, **args})
        self.assertEqual(len(self.calls), 1)

    async def test_native_schema_exposes_knowledge_structure_and_preserves_valid_arguments(self):
        schemas = await server.mcp.list_tools()
        self.assertEqual(len(schemas), 11)
        tool = next(t for t in schemas if t.name == 'stl_prepare_changes')
        self.assertEqual(tool.input_schema['$defs']['DraftOperation']['type'], 'object')
        self.assertEqual(tool.input_schema['$defs']['KnowledgeDraftOperation']['type'], 'object')
        self.assertEqual(tool.input_schema['$defs']['Requirement']['type'], 'object')
        operations_schema = tool.input_schema['properties']['operations']['anyOf']
        self.assertEqual(operations_schema[0]['items']['$ref'], '#/$defs/DraftOperation')
        self.assertEqual(operations_schema[1]['$ref'], '#/$defs/KnowledgeDraftOperation')
        self.assertEqual(tool.input_schema['properties']['requirements']['items']['$ref'], '#/$defs/Requirement')
        operation_data = tool.input_schema['$defs']['OperationData']
        self.assertTrue(operation_data['additionalProperties'])
        self.assertEqual(operation_data['properties']['proposals']['type'], 'array')
        self.assertEqual(operation_data['properties']['provenance']['type'], 'object')
        payload = self.payload(); before = deepcopy(payload)
        result = await server.mcp.call_tool('stl_prepare_changes', payload)
        self.assertTrue(result.structured_content['ok'])
        self.assertEqual(self.calls, [(before['operations'], before['requirements'])])
        self.assertEqual(payload, before)
        shorthand = self.payload()
        shorthand_operation = shorthand['operations'].pop()
        shorthand['operations'] = shorthand_operation
        await server.mcp.call_tool('stl_prepare_changes', shorthand)
        self.assertEqual(self.calls[-1], ([shorthand_operation], shorthand['requirements']))
        self.assertEqual(shorthand['operations'], shorthand_operation)
        flat = self.payload()
        flat_operation = flat['operations'][0]
        flat_args = {
            'key': flat_operation['key'], 'work_id': flat_operation['work_id'],
            'expected_version': flat_operation['expected_version'],
            'document_revision_id': flat_operation['data']['document_revision_id'],
            'proposal': flat_operation['data']['proposals'][0],
            'provenance': flat_operation['data']['provenance'],
            'requirements': flat['requirements'],
        }
        await server.mcp.call_tool('stl_prepare_knowledge_draft', flat_args)
        self.assertEqual(self.calls[-1], ([flat_operation], flat['requirements']))
        scalar = {
            'key': 'scalar-fixture', 'work_id': str(uuid4()), 'expected_version': 'context-version-hash',
            'document_revision_id': str(uuid4()), 'assertion_id': str(uuid4()),
            'assertion_text': 'Synthetic scalar fixture, never a business artifact',
            'predicate': 'fixture', 'expression': 'paraphrase', 'category': 'fixture',
            'direction': 'undirected', 'conditions': '', 'evidence_page_number': 1,
            'evidence_start': 0, 'evidence_end': 8, 'evidence_exact': 'fixture',
            'evidence_stance': 'supports', 'model_artifact': 'fixture',
            'prompt_version': 'fixture', 'codebook_version': 'fixture',
            'input_hash': 'e' * 64, 'requirement_reason': 'Synthetic scalar fixture',
        }
        await server.mcp.call_tool('stl_prepare_knowledge_draft', scalar)
        scalar_operations, scalar_requirements = self.calls[-1]
        self.assertEqual(scalar_operations[0]['data']['proposals'][0]['payload']['evidence'][0]['segments'][0]['exact'], 'fixture')
        self.assertEqual({row['section'] for row in scalar_requirements}, {'bibliography', 'contributors', 'summary', 'classification', 'knowledge', 'scholars', 'relations', 'evidence', 'reading_paths', 'media', 'editorial'})
        legacy = self.payload()
        del legacy['operations'][0]['data']['proposals'][0]['dependencies']
        await server.mcp.call_tool('stl_prepare_changes', legacy)
        self.assertEqual(self.calls[-1], (legacy['operations'], legacy['requirements']))

    async def test_observed_invalid_shapes_are_rejected_before_bridge_without_repair(self):
        cases = []
        p = self.payload(); p['operations'] = '[{"data":{"proposals":[}]]'; cases.append(p)
        p = self.payload(); p['operations'] = '{"key":"fixture"}'; cases.append(p)
        p = self.payload(); p['operations'][0]['target_id'] = None; cases.append(p)
        p = self.payload(); p['operations'][0]['data']['proposals'][0]['dependencies'] = [{'id': str(uuid4())}]; cases.append(p)
        p = self.payload(); del p['operations'][0]['data']['proposals'][0]['payload']; cases.append(p)
        p = self.payload(); p['operations'][0]['provenance'] = p['operations'][0]['data'].pop('provenance'); cases.append(p)
        for payload in cases:
            with self.subTest(payload=repr(payload)[:80]), self.assertRaises(ToolError):
                await server.mcp.call_tool('stl_prepare_changes', payload)
        self.assertEqual(self.calls, [])

    async def test_legacy_editorial_shape_still_reaches_original_bridge(self):
        payload = {'operations': [{'key': 'fixture', 'kind': 'editorial', 'work_id': str(uuid4()),
            'expected_version': 'fixture', 'data': {'summary': 'Synthetic'}, 'target_type': 'work', 'target_id': str(uuid4())}],
            'requirements': [{'section': 'summary', 'state': 'pending', 'reason': 'Synthetic'}]}
        await server.mcp.call_tool('stl_prepare_changes', payload)
        self.assertEqual(self.calls, [(payload['operations'], payload['requirements'])])

    async def test_context_contract_preserves_ids_and_rejects_r3_errors_without_repair(self):
        tools = await server.mcp.list_tools()
        schema = next(t.input_schema for t in tools if t.name == 'stl_get_curation_context')
        target = schema['$defs']['CurationTarget']
        self.assertEqual(set(target['required']), {'type', 'id'})
        self.assertIn('不能用edition_id代替id', target['properties']['id']['description'])
        valid = {'targets': [{'type': 'work', 'id': 'work-fixture', 'edition_id': 'edition-fixture'},
            {'type': 'edition', 'id': 'edition-fixture'}, {'type': 'knowledge_source', 'id': 'revision-fixture'}]}
        original = deepcopy(valid)
        await server.mcp.call_tool('stl_get_curation_context', valid)
        self.assertEqual(self.calls, [('context', {**valid, 'include_candidates': True})])
        self.assertEqual(valid, original)
        for bad in ({'type': 'knowledge_source', 'id': 'revision-fixture', 'kind': 'knowledge_source'},
                    {'type': 'edition', 'edition_id': 'edition-fixture'}, {'type': 'node', 'id': 'node-fixture'}):
            with self.subTest(bad=bad), self.assertRaises(ToolError):
                await server.mcp.call_tool('stl_get_curation_context', {'targets': [bad]})
        self.assertEqual(len(self.calls), 1)

    async def test_source_pagination_bounds_reject_instead_of_silently_clamping(self):
        valid = {'requests': [{'edition_id': 'fixture', 'pages': [1], 'offset': 0, 'limit': 1}]}
        await server.mcp.call_tool('stl_read_sources', valid)
        self.assertEqual(self.calls, [('sources', valid)])
        for change in ({'limit': 10}, {'limit': 0}, {'limit': True}, {'offset': -1}, {'offset': 10001},
                       {'pages': list(range(1, 10))}, {'pages': [0]}, {'pages': [True]}):
            with self.subTest(change=change), self.assertRaises(ToolError):
                await server.mcp.call_tool('stl_read_sources', {'requests': [{'edition_id': 'fixture', **change}]})
        self.assertEqual(len(self.calls), 1)


if __name__ == '__main__':
    unittest.main()
