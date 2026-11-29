"""Lossless source IDs on the model wire, durable IDs in receipts and support checks."""
from copy import deepcopy
from importlib import import_module
import json

import pytest

from catalog.services.retrieval.budget import RequestBudget

engine = import_module('catalog.services.retrieval.answer')
EVIDENCE = [
    {'id': 'a'*64, 'exact': '条件：仅限此地区。\n反例仍须保留。', 'locator': {'anchor_id': 'first', 'document_revision_id': 'revision'}},
    {'id': 'b'*64, 'exact': '另一项相反观察。', 'locator': {'anchor_id': 'second', 'document_revision_id': 'revision'}},
]


def response(output):
    return {'stl_identity': {'model': 'q', 'revision': 'r', 'artifact_id': 'gen'},
            'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(output, ensure_ascii=False)}}]}


def test_actual_payload_and_saved_stage_use_respective_id_domains(monkeypatch):
    original = deepcopy(EVIDENCE)
    calls, saved = [], {}
    context = {'generation_artifact': 'gen', 'load_stage': saved.get,
               'save_stage': lambda stage, value: saved.update({stage: value})}
    budget = RequestBudget(context, complex_query=True)

    def call(path, payload, **kwargs):
        calls.append(payload)
        wire = json.loads(payload['messages'][1]['content'])['source_evidence']
        assert wire == [{**original[0], 'id': 's1'}, {**original[1], 'id': 's2'}]
        schema = payload['response_format']['json_schema']['schema']
        assert schema['properties']['claims']['items']['properties']['evidence_ids']['items']['enum'] == ['s1', 's2']
        assert schema['properties']['claims']['maxItems'] == 20
        assert payload['max_tokens'] == 1024 and kwargs['timeout_seconds'] <= 60
        return response({'claims': [{'text': '有条件的对照。', 'evidence_ids': ['s2', 's1']}], 'unresolved': []})

    monkeypatch.setattr(engine, '_call', call)
    result = engine._model('answer', 'question', EVIDENCE, context, budget)
    assert result['claims'][0]['evidence_ids'] == ['b'*64, 'a'*64]
    assert saved['answer']['output'] == result
    assert EVIDENCE == original
    assert engine._model('answer', 'question', EVIDENCE, context, budget) == result
    assert len(calls) == 1
    changed = [{**EVIDENCE[0], 'id': 'c'*64}, EVIDENCE[1]]
    with pytest.raises(engine.DiscoveryInferenceError) as caught:
        engine._model('answer', 'question', changed, context, budget)
    assert caught.value.code == 'sources_changed'


@pytest.mark.parametrize('bad', ['s0', 's3', 'a'*64, None, {'id': 's1'}])
def test_undeclared_wire_reference_never_saved(monkeypatch, bad):
    saved = []
    context = {'generation_artifact': 'gen', 'save_stage': lambda *args: saved.append(args)}
    monkeypatch.setattr(engine, '_call', lambda *args, **kwargs:
        response({'claims': [{'text': 'Claim', 'evidence_ids': [bad]}], 'unresolved': []}))
    with pytest.raises(engine.DiscoveryInferenceError):
        engine._model('answer', 'question', EVIDENCE, context, RequestBudget(context, complex_query=True))
    assert not saved


def test_support_check_maps_claims_and_sources_together_without_losing_fields():
    original = {'claims': [{'text': '有限结论', 'evidence_ids': ['b'*64, 'a'*64]},
                           {'text': '不能泛化的反例', 'evidence_ids': ['a'*64]}],
                'evidence': deepcopy(EVIDENCE)}
    before = deepcopy(original)
    wire, reverse = engine._wire_evidence('support_check', original)
    assert wire['claims'][0]['evidence_ids'] == ['s2', 's1']
    assert [row['index'] for row in wire['claims']] == [0, 1]
    assert [{k: v for k, v in row.items() if k not in {'index', 'evidence_ids'}}
            for row in wire['claims']] == [{'text': '有限结论'}, {'text': '不能泛化的反例'}]
    assert [{**row, 'id': reverse[row['id']]} for row in wire['evidence']] == EVIDENCE
    assert original == before
    original['claims'][0]['evidence_ids'].append('revoked')
    with pytest.raises(engine.DiscoveryInferenceError):
        engine._wire_evidence('support_check', original)


def test_duplicate_source_ids_cannot_collapse_distinct_evidence():
    with pytest.raises(engine.DiscoveryInferenceError):
        engine._wire_evidence('answer', [EVIDENCE[0], {**EVIDENCE[1], 'id': 'a'*64}])


def test_repeated_complete_claims_are_rejected_without_dedup_or_support_call(monkeypatch):
    monkeypatch.setattr(engine, 'retrieve_channel', lambda *args, **kwargs: {'rows': [], 'warnings': []})
    monkeypatch.setattr(engine, '_current', lambda rows, *args: rows)
    monkeypatch.setattr(engine, '_pack', lambda *args: deepcopy(EVIDENCE))
    proposed = {'claims': [
        {'text': 'Same supported statement.', 'evidence_ids': ['a'*64, 'b'*64]},
        {'text': ' Same supported statement. ', 'evidence_ids': ['b'*64, 'a'*64]},
    ], 'unresolved': []}
    original = deepcopy(proposed)
    called = []

    def generate(stage, *args):
        called.append(stage)
        if stage == 'gap_plan':
            return {'queries': []}
        assert stage == 'answer', 'Repeated statements must not be certified by another model call'
        return proposed

    result = engine.answer('question', filters={}, access_statuses=['public'], request_context={}, generate=generate)
    assert result['status'] == 'insufficient_evidence' and result['claims'] == []
    assert result['warnings'][-1]['cause_code'] == 'duplicate_claims'
    assert called == ['gap_plan', 'answer'] and proposed == original


@pytest.mark.parametrize('checks', [
    [{'index': 0, 'supported': True, 'reason': 's1支持'}],
    [{'index': 1, 'supported': True, 'reason': 's2支持'},
     {'index': 0, 'supported': True, 'reason': 's1支持'}],
    [{'index': 0, 'supported': True, 'reason': 'x'*65},
     {'index': 1, 'supported': True, 'reason': 's2支持'}],
])
def test_incomplete_misordered_or_overlong_support_never_accepts_partial_claims(monkeypatch, checks):
    monkeypatch.setattr(engine, 'retrieve_channel', lambda *args, **kwargs: {'rows': [], 'warnings': []})
    monkeypatch.setattr(engine, '_current', lambda rows, *args: rows)
    monkeypatch.setattr(engine, '_pack', lambda *args: deepcopy(EVIDENCE))
    outputs = {'gap_plan': {'queries': []}, 'answer': {'claims': [
        {'text': '有限结论', 'evidence_ids': ['a'*64]},
        {'text': '相反观察', 'evidence_ids': ['b'*64]},
    ], 'unresolved': []}, 'support_check': {'checks': checks}}
    result = engine.answer('question', filters={}, access_statuses=['public'], request_context={},
                           generate=lambda stage, *args: deepcopy(outputs[stage]))
    assert result['status'] == 'insufficient_evidence' and result['claims'] == []
    assert result['warnings'][-1]['stage'] == 'support_check'
    assert result['warnings'][-1]['cause_code'] == 'invalid_response'


def test_source_specific_support_requires_correct_attribution_and_comparison_scope(monkeypatch):
    rows = [{"id":"body","source_revision":"v1","title":"某书序言"}]
    source_id = engine.evidence_key(rows[0])
    packet = [{"id":source_id,"exact":"甲转述乙对特定一类交换的判断。","source_work":"某书"}]
    monkeypatch.setattr(engine, "retrieve_channel", lambda *args, **kwargs: {"rows":rows,"warnings":[]})
    monkeypatch.setattr(engine, "_current", lambda rows, *args: rows)
    monkeypatch.setattr(engine, "_pack", lambda *args: packet)
    verdict = {"index":0, "supported":True, "attribution_supported":True, "scope_supported":False, "answers_question":True, "names":[],
               "reason":"命题把一类交换扩大到了全部交换。", "witnesses":[{"id":source_id,"quote":"特定一类交换"}]}
    outputs = {"gap_plan":{"queries":[]}, "answer":{"claims":[{"text":"所有交换均如此。","evidence_ids":[source_id]}],"unresolved":[]},
               "support_check":{"checks":[verdict],"complete_answer":False}}
    run = lambda: engine.answer("核对原作者及适用范围",filters={},access_statuses=["public"],request_context={},
                                generate=lambda stage,*args:deepcopy(outputs[stage]))
    result = run()
    assert not result["claims"] and engine.INCOMPLETE_MESSAGE in result["unresolved"]
    verdict.update(scope_supported=True,attribution_supported=False)
    assert not run()["claims"]
    verdict["attribution_supported"] = True
    partial = run()
    assert len(partial["claims"]) == 1 and engine.INCOMPLETE_MESSAGE in partial["unresolved"]

def test_named_attribution_must_be_grounded_in_the_claims_own_citations():
    sources = {"a":{"exact":"丙在序言中批评乙的判断。","source_work":"序言集"},
               "b":{"exact":"甲指出这种说法限于另一特定群体。","source_work":"札记"}}
    claim = {"text":"甲批评乙的判断。", "evidence_ids":["a"]}
    assert not engine._attribution_witnesses(claim, ["甲","乙"], sources)
    assert not engine._attribution_witnesses(claim, ["丙"], sources)
    assert engine._attribution_witnesses({**claim,"text":"丙批评乙的判断。"},["丙","乙"],sources)


def test_dated_byline_adds_only_a_witness_from_the_same_checked_section():
    section = {"heading":"序", "first_page":1, "last_page":4}
    locator = {"document_revision_id":"doc-a"}
    byline = "J.G.甲乙"
    assert engine._dated_signature("报告。\n\nJ.G.甲乙\n于伦敦\n1922年3月7日") == byline
    assert not engine._dated_signature("有人认为甲乙很重要。\n1922年3月7日")
    body = {"id":"a", "source_section":section, "locator":locator}
    signature = {**body, "id":"b", "source_signature":byline}
    claim = {"text":"甲乙在序中转述一项观察。","evidence_ids":["a"]}
    for other in ({**signature, "locator":{"document_revision_id":"doc-b"}},
                  {**signature, "source_section":{**section, "last_page":8}}):
        assert engine._with_signature_evidence([claim], [body,other]) == [claim]
    assert engine._with_signature_evidence([claim], [body,signature])[0]["evidence_ids"] == ["a","b"]
    assert claim["evidence_ids"] == ["a"]


def test_literal_witness_for_each_cited_source_cannot_be_synthesized_or_moved():
    sources = {"a":{"exact":"书中仅提到了甲这个人。"},"b":{"exact":"作者指出，仅在这一地区。"}}
    claim = {"evidence_ids":["a","b"]}
    ok = [{"id":"a","quote":"提到了甲"},{"id":"b","quote":"仅在这一地区"}]
    assert engine._literal_witnesses(claim, ok, sources)
    assert not engine._literal_witnesses(claim, [{"id":"a","quote":"仅在这一地区"},{"id":"b","quote":"提到了甲"}], sources)
    assert not engine._literal_witnesses(claim, [ok[0]], sources)
    assert not engine._literal_witnesses(claim, [ok[0], {"id":"b","quote":"甲赞成传播论"}], sources)


def test_explicit_speaker_and_foreign_name_still_need_a_source_when_checker_omits_names():
    source = {"a":{"exact":"社会群体的消费制度。","source_work":"城市生活"}}
    assert not engine._attribution_witnesses({"text":"在韦伯看来，消费是这样组织的。","evidence_ids":["a"]},[],source)
    assert not engine._attribution_witnesses({"text":"作者甲（Jane Stein）对此提出异议。","evidence_ids":["a"]},[],source)
    assert engine._attribution_witnesses({"text":"弗雷泽批评这种定义。","evidence_ids":["a"]},["J.G.弗雷泽"],
                                        {"a":{"exact":"J.G.弗雷泽"}})

def test_tagged_checker_can_only_select_literal_slices_from_its_claims_sources():
    rows = [{**row, "source_work":"原文书目"} for row in EVIDENCE]
    packet = {"claims":[{"text":"原文里的判断。","evidence_ids":[rows[1]["id"]]}],"evidence":rows}
    wire, _ = engine._wire_evidence("support_check",packet)
    choices = wire["evidence"][1]["parts"]
    assert "".join(choices.values()) == rows[1]["exact"]
    schema = engine._response_format("support_check",wire)["json_schema"]["schema"]
    clause = schema["properties"]["checks"]["prefixItems"][0]
    assert set(clause["properties"]["witnesses"]["items"]["enum"]) == set(choices)
    assert "answers_question" in clause["required"]


@pytest.mark.django_db
def test_explicit_account_requires_a_link_to_the_requested_author():
    from catalog.models import Contribution, Person
    from catalog.services.retrieval.author_scope import requested_author_sources
    from .test_claim_pipeline_viewpoint_v300 import _source
    from .v304_helpers import activate_catalog_revision

    _, edition, asset, revision, _ = _source(title="城市社会", pages=1)
    person = Person.objects.create(preferred_name="马克斯·韦伯", original_name="Max Weber", authority_status="verified")
    Contribution.objects.create(edition=edition, person=person, role="author", approved=True)
    activate_catalog_revision(edition, reader_asset=asset, document_revision=revision)
    source = {"id":"s", "source_work":"城市社会", "exact":"居民的收入来源。", "locator":{"document_revision_id":str(revision.pk)}}
    assert requested_author_sources("Answer from Weber’s account.", [source]) == {"s"}
    assert requested_author_sources("Answer from Veblen’s account.", [source]) == set()
    assert requested_author_sources("Answer from Weber’s account.", [{**source,"section_role":"foreword"}]) == set()
    assert requested_author_sources("Answer from Weber’s account.", [{**source,"exact":"Weberian thought.","section_role":"foreword"}]) == set()
    assert requested_author_sources("Answer from Weber’s account.", [{**source,"exact":"Weber discusses this.","section_role":"foreword"}]) == {"s"}
    assert requested_author_sources("请说明收入的来源。", [source]) is None


def test_scoped_source_reading_keeps_both_ends_and_every_other_retrieved_item():
    fact = {"document_revision_id":"authorized","role":"foreword","page":2,"last_page":5}
    def located(n, revision="authorized"):
        return {"observed_section":fact,"locator":{"segments":[{"document_revision_id":revision,"page_number":n,"start":0}]}}
    body, byline, opening, other = {}, located(5), located(2), located(3,"other")
    ranked = [body,byline,opening,other]
    assert engine._prioritize_requested_section(ranked, {"foreword"}) == [opening,byline,body,other]
    assert engine._prioritize_requested_section(ranked, {"afterword"}) == ranked


def test_only_the_foreword_excludes_other_books_and_ambiguous_forewords(monkeypatch):
    roles = ["foreword"]
    assert engine._asks_only_one_section("只依据甲的序言，比较两种交换。", roles)
    assert not engine._asks_only_one_section("只依据正文和序言，比较两种交换。", roles)
    assert not engine._asks_only_one_section("比较序言和正文中的两种交换。", roles)
    assert engine._asks_only_one_section("Baker 在序言中怎样解释这个例外？", roles)
    assert engine._asks_only_one_section("序言认为这个解释可靠吗？", roles)
    assert not engine._asks_only_one_section("Baker 在序言中和正文中怎样评价机构？", roles)
    monkeypatch.setattr(engine, "_call", lambda path, data: {"artifact_id":"model", "token_counts":[4]*len(data["texts"])})
    def row(revision, signed):
        return {"title":"文献","pdf_page":2, "locator":{"document_revision_id":revision,"anchor_id":revision,
            "exact":"可核原文", "segments":[{"document_revision_id":revision,"page_number":2,"start":0,"end":4}]},
            "observed_section":{"document_revision_id":revision,"page":2,"last_page":3,"exact":"序","role":"foreword"} if signed else {}}
    context = {"generation_artifact":"model","exclusive_section":True,"requested_section_roles":roles}
    assert [x["locator"]["document_revision_id"] for x in engine._pack([row("a",True),row("b",False)],context)] == ["a"]
    assert not engine._pack([row("a",True),row("b",True)],context)

    context["section_question"] = "Baker 在序言中如何界定问题？"
    proof = {"signature": "A.贝克", "signed_page": 3, "credit_page": 6}
    monkeypatch.setattr(engine, "named_foreword_sections", lambda *args: {("a", 2, 3):proof})
    packet = engine._pack([row("a", True), row("a", True), row("b", True)], context)
    assert len(packet) == 2
    assert all(item["source_section"]["verified_author"]["requested_name"] == "Baker" for item in packet)
    assert packet[-1]["source_section"]["verified_author"]["printed_signature"] == "A.贝克"


def test_foreword_credit_requires_the_signed_name_and_an_explicit_same_work_credit():
    from catalog.services.retrieval.author_scope import _credited_signature
    credit = "谨谢安娜·贝克（AnnaBaker）教授为本书作序。"
    proof = _credited_signature("Baker","A.贝克",credit)
    assert len(proof) == 1 and "AnnaBaker" in credit[slice(*proof[0])]
    assert not _credited_signature("Baker","A.史密斯",credit)
    assert not _credited_signature("Bake","A.贝克",credit)
    assert not _credited_signature("Baker","A.贝克",credit.replace("为本书作序", "曾在此任教"))


def test_verified_foreword_spelling_requires_the_actual_cited_signature():
    from catalog.services.retrieval import answer as engine
    section = {'heading':'序','first_page':3,'last_page':7,'verified_author':{
        'requested_name':'Baker','printed_signature':'A.贝克','signed_page':7,'credit_page':9}}
    body = {'id':'a','exact':'有关用途的判断。','source_section':section,
            'locator':{'document_revision_id':'r','last_page':4}}
    sign = {'id':'b','exact':'A.贝克\n1922年3月7日','source_signature':'A.贝克','source_section':section,
            'locator':{'document_revision_id':'r','last_page':7}}
    claim = {'text':'Baker 谈及用途。','evidence_ids':['a']}
    provided = {'a':body,'b':sign}
    assert not engine._attribution_witnesses(claim,['Baker'],provided)
    bound, = engine._with_signature_evidence([claim], [body,sign])
    assert bound['evidence_ids'] == ['a','b'] and engine._attribution_witnesses(bound,['Baker'],provided)
    assert not engine._attribution_witnesses({**bound,'text':'Bakers 谈及用途。'},['Baker'],provided)
    assert engine._with_signature_evidence([claim],[body,{**sign,'locator':{'document_revision_id':'other','last_page':7}}]) == [claim]


def test_question_parts_are_original_clauses_without_model_rephrasing():
    parts = engine._question_parts('定义是什么？给出原文中的例外和用途。')
    assert parts == {'q1':'定义是什么？','q2':'给出原文中的例外和用途。'}
    packet = {'claims':[{'text':'书中保留一个例外。','evidence_ids':['s1']}],
              'evidence':[{'id':'s1','source_work':'书','parts':{'s1.1':'原文'}}], 'question_parts':parts}
    schema = engine._response_format('support_check',packet)['json_schema']['schema']
    check = schema['properties']['checks']['prefixItems'][0]
    assert check['properties']['answered_part']['enum'] == ['q1','q2','unrelated']
    assert 'answered_part' in check['required'] and 'scope_supported' in check['required']


def test_source_check_rejects_a_verbatim_deletion_of_epistemic_scope():
    rows={'a':{'exact':'它只是一种想象中能\n够控制自然力的力量。'}}
    assert engine._drops_source_qualification({'text':'它只是一种控制自然力的力量。','evidence_ids':['a']},rows)
    assert not engine._drops_source_qualification({'text':'它只是一种想象中能控制自然力的力量。','evidence_ids':['a']},rows)
    assert not engine._drops_source_qualification({'text':'该段涉及自然力。','evidence_ids':['a']},rows)


def test_named_book_preface_claim_excludes_unidentified_introductions():
    assert engine._asks_only_one_section('《田野纪行》序言谈当地人的经济判断，该段由谁执笔？',['foreword'])
    assert not engine._asks_only_one_section('比较《田野纪行》序言与正文的说法。',['foreword'])


def test_added_signature_witness_cannot_substitute_for_a_substantive_source():
    section = {'heading':'序','first_page':1,'last_page':7,'verified_author':{
        'requested_name':'Baker','printed_signature':'A.贝克','signed_page':7,'credit_page':9}}
    sources = {'body':{'exact':'交换出于多种目的。','source_section':section,'locator':{'document_revision_id':'r'}},
               'sig':{'source_signature':'A.贝克','exact':'A.贝克\n1922年3月7日','source_section':section,
                      'locator':{'document_revision_id':'r','last_page':7}}}
    claim={'text':'Baker 描述交换的用途。','evidence_ids':['body','sig']}
    assert engine._attribution_witnesses(claim,['Baker','A.贝克'],sources)
    assert not engine._attribution_witnesses(claim,['Baker','另一作者'],sources)
    assert engine._literal_witnesses(claim,[{'id':'body','quote':'交换出于多种目的。'}],sources,signature_id='sig')
    assert not engine._literal_witnesses(claim,[],sources,signature_id='sig')
    assert not engine._literal_witnesses(claim,[{'id':'sig','quote':'A.贝克'}],sources,signature_id='sig')


def test_named_book_section_uses_edition_title_or_attested_variant():
    from catalog.services.retrieval.author_scope import titled_section_sources
    requested = '《湖区的渔民》序言谈交换。'
    row = {'source_work':'湖区上的渔民','locator':{'document_revision_id':'r'},'source_section':{'first_page':7}}
    other = {**row,'source_work':'交换研究'}
    assert not titled_section_sources(requested,[row,other],{('r',7,'湖区的渔民'):None})
    witness = {'page':2,'exact':'《湖区的渔民》'}
    matched, = titled_section_sources(requested,[row,other],{('r',7,'湖区的渔民'):witness})
    assert matched['source_section']['title_attestation'] == witness
    exact = {**row,'source_work':'湖区的渔民'}
    assert titled_section_sources(requested,[row,exact,other],{}) == [exact]


def test_coordinated_roles_are_separate_but_ordinary_noun_lists_stay_whole():
    assert engine._question_parts("根据前言，执笔者、被评述作者和批评对象分别是谁？") == {
        "q1": "执笔者", "q2": "被评述作者", "q3": "批评对象"}
    question = "作者和译者提出的意见分别是什么？"
    assert engine._question_parts(question) == {"q1": question}


def test_source_reason_and_witness_precede_claim_verdict():
    evidence = {"claims": [{"text": "该方法只在一定条件下有效。", "evidence_ids": ["s1"]}],
                "evidence": [{"id": "s1", "source_work": "资料", "parts": {"s1.1": "限定原文"}}],
                "question_parts": {"q1": "是否总是有效？"}}
    schema = engine._response_format("support_check", evidence)["json_schema"]["schema"]
    fields = list(schema["properties"]["checks"]["prefixItems"][0]["properties"])
    assert fields.index("reason") < fields.index("supported")
    assert fields.index("witnesses") < fields.index("supported")
