"""Actual pinned grammar matching, not synthetic model output acceptance."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from native.structured_output import (require_json_grammar, compact_json_grammar, install,
    parse_json_output_raw, install_raw_output, install_token_trace)
from native_manifest import artifact_id
from native_runtime import NativeRuntime
from runtime import InferenceError
from omlx._torch_stub import install as install_torch_shim
install_torch_shim()
import xgrammar as xgr
from omlx import server
from omlx.api.openai_models import ResponseFormat
from fastapi import HTTPException


class StructuredOutputTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiler = xgr.GrammarCompiler(xgr.TokenizerInfo([bytes([i]) for i in range(256)],
            stop_token_ids=[0]), max_threads=1)
        cls.original = server._compile_grammar_for_request
        cls.original_clean = server.clean_special_tokens
        cls.original_parse = server.parse_json_output
        install(server)

    @classmethod
    def tearDownClass(cls):
        server._compile_grammar_for_request = cls.original
        server.clean_special_tokens = cls.original_clean
        server.parse_json_output = cls.original_parse

    def test_truncated_root_never_becomes_nested_questions_array(self):
        from omlx.api.tool_calling import parse_json_output
        fmt = {'type':'json_schema','json_schema':{'name':'fixture','schema':{'type':'object'}}}
        raw = '{"questions":["question"], "entities":[{"label":"' + 'x' * 8192
        extracted, _, valid, _ = parse_json_output(raw, fmt)
        self.assertEqual(extracted, '["question"]')
        self.assertFalse(valid)
        preserved, parsed, valid, error = parse_json_output_raw(raw, fmt)
        self.assertEqual(preserved, raw)
        self.assertIsNone(parsed)
        self.assertFalse(valid)
        self.assertIn('raw text preserved', error)

    def test_whole_output_validation_does_not_strip_fences_or_accept_wrong_root(self):
        fmt = {'type':'json_schema','json_schema':{'name':'fixture','strict':True,
            'schema':{'type':'object','properties':{'status':{'const':'ready'}},
                'required':['status'],'additionalProperties':False}}}
        for raw, valid in [('  {"status":"ready"}  ', True), ('["ready"]', False),
                           ('{"status":"wrong"}', False), ('prefix {"status":"ready"}', False),
                           ('```json\n{"status":"ready"}\n```', False)]:
            with self.subTest(raw=raw):
                for value in (fmt, ResponseFormat(**fmt)):
                    result = parse_json_output_raw(raw, value)
                    self.assertEqual(result[0], raw)
                    self.assertEqual(result[2], valid)
        self.assertFalse(parse_json_output_raw('[]', {'type':'json_object'})[2])
        self.assertFalse(parse_json_output_raw('{"value":NaN}', {'type':'json_object'})[2])

    def test_private_trace_retains_precleanup_text_and_incomplete_json(self):
        backend = SimpleNamespace(clean_special_tokens=lambda text:text.replace('<eot>', ''),
            parse_json_output=lambda *args:None)
        install_raw_output(backend)
        raw = '{"questions":["one"], "unfinished":"value<eot>'
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'STL_NATIVE_TRACE_JSON':'1','STL_OMLX_CANDIDATE_ROOT':directory}):
            marker = Path(directory)/'trace-json.enabled'
            marker.touch()
            cleaned = backend.clean_special_tokens(raw)
            result = backend.parse_json_output(cleaned, {'type':'json_object'})
            record, = (Path(directory)/'generation-observations').iterdir()
            self.assertEqual((record/'server-input-text.txt').read_text(), raw)
            self.assertEqual((record/'before-json-validation.txt').read_text(), cleaned)
            self.assertEqual((record/'after-json-validation.txt').read_text(), cleaned)
            self.assertEqual(result[0], cleaned)
            self.assertFalse(result[2])
            self.assertEqual((record/'server-input-text.txt').stat().st_mode & 0o777, 0o600)
            self.assertTrue(json.loads((record/'validation.json').read_text())['raw_text_preserved'])
            marker.unlink()
            self.assertEqual(backend.clean_special_tokens(raw), cleaned)
            backend.parse_json_output(cleaned, {'type':'json_object'})
            self.assertEqual(list((Path(directory)/'generation-observations').iterdir()), [record])

    def test_gateway_keeps_length_and_raw_partial_content(self):
        runtime = NativeRuntime('unused')
        runtime.models = {'generation':{'model':'q','revision':'fixed','artifact_id':'new'}}
        runtime.prepare_chat = Mock(return_value=({}, 100))
        raw = '{"questions":["one"], "unfinished":"value'
        runtime.post = Mock(return_value={'usage':{'prompt_tokens':63016,'completion_tokens':8192},
            'choices':[{'finish_reason':'length','message':{'content':raw}}]})
        result = runtime.chat({})
        self.assertEqual(result['choices'][0]['finish_reason'], 'length')
        self.assertEqual(result['choices'][0]['message']['content'], raw)
        self.assertFalse(runtime.capacity_verified)

    def test_terminal_token_trace_observes_original_output_without_mutation(self):
        terminal = SimpleNamespace(finished=True, request_id='request', finish_reason='length',
            prompt_tokens=100, completion_tokens=3, output_token_ids=[1,2,3], output_text='partial')
        value = SimpleNamespace(outputs=[SimpleNamespace(finished=False), terminal])
        class SchedulerFixture:
            def step(self):return value
        install_token_trace(SchedulerFixture)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'STL_NATIVE_TRACE_JSON':'1','STL_OMLX_CANDIDATE_ROOT':directory}):
            (Path(directory)/'trace-json.enabled').touch()
            self.assertIs(SchedulerFixture().step(), value)
            record, = (Path(directory)/'generation-observations').iterdir()
            saved = json.loads((record/'terminal.json').read_text())
            self.assertEqual(saved['output_token_ids'], [1,2,3])
            self.assertEqual(saved['finish_reason'], 'length')
            self.assertEqual((record/'scheduler-output.txt').read_text(), 'partial')
            self.assertEqual(terminal.output_token_ids, [1,2,3])

    def test_object_grammar_rejects_fences_and_trailing_output(self):
        payload = {'response_format': {'type':'json_object'}, 'messages':[{'role':'user','content':'fixture'}]}
        original = copy.deepcopy(payload)
        prepared = require_json_grammar(payload)
        self.assertEqual(payload, original)
        compiled = server._compile_grammar_for_request(SimpleNamespace(grammar_compiler=self.compiler),
            structured_outputs=prepared['structured_outputs'], response_format=payload['response_format'])
        for raw, valid in [('{"a":[1, {"b":"space kept"}]}',True), ('```json\n{}',False),
                           ('{} commentary',False), ('{"a": 1}',False), ('{"a":True}',False), ('[1,2]',False)]:
            with self.subTest(raw=raw):
                matcher=xgr.GrammarMatcher(compiled)
                self.assertEqual(matcher.accept_string(raw),valid)

    def test_complete_schema_nested_ref_and_anyof_preserved(self):
        schema={'type':'object', '$defs':{'Entry':{'type':'object','properties':{
            'id':{'anyOf':[{'type':'integer'},{'type':'string'}]}, 'quote':{'type':'string'}},
            'required':['id','quote'],'additionalProperties':False}},
            'properties':{'items':{'type':'array','items':{'$ref':'#/$defs/Entry'}}},
            'required':['items'],'additionalProperties':False}
        raw_schema=copy.deepcopy(schema)
        prepared=require_json_grammar({'response_format':{'type':'json_schema','json_schema':{'schema':schema}}})
        self.assertEqual(prepared['structured_outputs']['json'],raw_schema)
        compiled=server._compile_grammar_for_request(SimpleNamespace(grammar_compiler=self.compiler),
            structured_outputs=prepared['structured_outputs'])
        for raw,valid in [('{"items":[{"id":1, "quote":"space kept\\nline"}]}',True),
                          ('{"items":[{"id":null, "quote":"x"}]}',False),
                          ('{"items":[], "invented":1}',False), ('{"items":"[]"}',False)]:
            self.assertEqual(xgr.GrammarMatcher(compiled).accept_string(raw),valid)
        self.assertEqual(schema,raw_schema)

    def test_additional_properties_not_silently_closed(self):
        compiled=self.compiler.compile_grammar(compact_json_grammar({'type':'object'}))
        self.assertTrue(xgr.GrammarMatcher(compiled).accept_string('{"not_predeclared":{"v":true}}'))

    def test_missing_compiler_rejects_instead_of_prompt_fallback(self):
        prepared=require_json_grammar({'response_format':{'type':'json_object'}})
        with self.assertRaises(HTTPException):
            server._compile_grammar_for_request(SimpleNamespace(grammar_compiler=None),
                structured_outputs=prepared['structured_outputs'],response_format={'type':'json_object'})

    def test_tool_requests_remain_original_typed_payload(self):
        payload={'tools':[{'type':'function','function':{'name':'prepare','parameters':{'type':'object'}}}],
                 'messages':[{'role':'assistant','content':None,'tool_calls':[{'function':{'arguments':'{"operations":[]}'}}]}]}
        self.assertIs(require_json_grammar(payload),payload)
        self.assertNotIn('structured_outputs',payload)

    def test_format_instruction_matches_previous_backend_before_count(self):
        from omlx.api.tool_calling import build_json_system_prompt
        for messages in ([{'role':'user','content':'fixture'}],
                         [{'role':'system','content':'Original safety instruction'}, {'role':'user','content':'fixture'}]):
            for response_format in ({'type':'json_object'}, {'type':'json_schema','json_schema':{
                    'name':'fixture','schema':{'type':'object','properties':{'field':{'type':'string'}}}}}):
                original={'messages':copy.deepcopy(messages),'response_format':response_format}
                snapshot=copy.deepcopy(original)
                prepared=require_json_grammar(original)
                expected=server._inject_json_instruction(copy.deepcopy(messages),build_json_system_prompt(response_format))
                self.assertEqual(prepared['messages'],expected)
                self.assertEqual(original,snapshot)

    def test_8192_is_existing_bound_and_full_context_still_applies(self):
        runtime=NativeRuntime('unused');runtime.require=Mock()
        runtime.models={'generation':{'backend_id':'model','context_capacity':65536}}
        runtime.post=Mock(return_value={'count':57344,'max_model_len':65536})
        payload={'messages':[{'role':'user','content':'all evidence'}],'max_tokens':8192,
                 'response_format':{'type':'json_object'}}
        prepared,_=runtime.prepare_chat(payload)
        self.assertEqual(prepared['max_tokens'],8192)
        self.assertEqual(prepared['messages'][-1],payload['messages'][-1])
        self.assertEqual(runtime.post.call_args.args[1]['messages'],prepared['messages'])
        self.assertIn('structured_outputs',prepared)
        self.assertNotIn('structured_outputs',runtime.post.call_args.args[1])
        for count, output in [(57345,8192),(1,8193)]:
            runtime.post.return_value={'count':count,'max_model_len':65536}
            with self.assertRaises(InferenceError):runtime.prepare_chat({**payload,'max_tokens':output})

    def test_only_generation_identity_changes_for_grammar_overlay(self):
        spec={'model':'fixture','revision':'fixed'};old={'dependency_lock_sha256':'base'}
        new={**old,'generation_grammar':{'contract':'stl-compact-json-v1','dependency_lock_sha256':'overlay'}}
        for role in ('embedding','reranker'):
            self.assertEqual(artifact_id(role,spec,old),artifact_id(role,spec,new))
        self.assertNotEqual(artifact_id('generation',spec,old),artifact_id('generation',spec,new))


if __name__=='__main__':unittest.main()
