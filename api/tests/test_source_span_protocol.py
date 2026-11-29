"""Source IDs retain complete windows and cannot escape their source packet."""
import pytest
from rest_framework.exceptions import ValidationError
from catalog.services.intelligence import ANALYSIS_SCHEMA, validate_analysis
from catalog.services import intelligence_source_spans as protocol


def packet():
    text="甲乙\n丙丁。甲乙，另一个条件。\n\nLast sentence."
    data={"revision":"example","ranges":[{"kind":"paragraph","page_number":2,"start":20,
        "end":20+len(text),"text":text}]}
    return data,protocol.prepare(data,ANALYSIS_SCHEMA)[0]


def test_every_character_is_preserved_and_offsets_come_from_source():
    data,p=packet();spans=p['source_spans']
    assert ''.join(s['text'] for s in spans)==data['ranges'][0]['text']
    assert all(a['end']==b['start'] for a,b in zip(spans,spans[1:]))
    output={'assertions':[{'text':'甲乙与丙丁的并列表述','predicate':'并列','evidence':[{'span_ids':['s1'],'stance':'supports'}]}]}
    result=protocol.resolve(output,p)
    validate_analysis(result,data['ranges'])
    assert result['assertions'][0]['evidence'][0]['start']==20
    assert result['assertions'][0]['evidence'][0]['exact']==spans[0]['text']
    assert 'exact' not in output['assertions'][0]['evidence'][0]


@pytest.mark.parametrize('ids',[[],['s999'],['s1','s999'],[{'id':'s1'}]])
def test_unknown_or_ambiguous_model_ids_fail_closed(ids):
    _,p=packet()
    with pytest.raises(ValidationError):protocol.resolve({'assertions':[{'evidence':[{'span_ids':ids,'stance':'supports'}]}]},p)


def test_repeated_reference_preserves_source_coordinates_order_and_receipt():
    _, source = packet()
    row = {"span_ids": ["s2", "s1", "s2"], "stance": "qualifies"}
    result = protocol.resolve({"assertions": [{"evidence": [row]}]}, source)
    resolved = result["assertions"][0]["evidence"]
    assert [item["source_span_id"] for item in resolved] == ["s2", "s1"]
    for item, original in zip(resolved, reversed(source["source_spans"][:2])):
        assert (item["page_number"], item["start"], item["end"], item["exact"], item["stance"]) == (
            original["page_number"], original["start"], original["end"], original["text"], "qualifies"
        )
    assert result["source_span_resolution"]["duplicate_span_ids_removed"] == 1
    assert row["span_ids"] == ["s2", "s1", "s2"]


def test_duplicate_ids_in_source_packet_fail_closed_even_for_one_reference():
    _, source = packet()
    source["source_spans"][1]["id"] = "s1"
    with pytest.raises(ValidationError):
        protocol.resolve({"assertions": [{"evidence": [{"span_ids": ["s1"], "stance": "supports"}]}]}, source)


def test_long_source_has_no_truncation_or_generated_offsets():
    text='甲'*2600;data={'ranges':[{'page_number':1,'start':7,'end':2607,'text':text}]}
    p,schema=protocol.prepare(data,ANALYSIS_SCHEMA)
    assert ''.join(s['text'] for s in p['source_spans'])==text
    assert p['source_spans'][-1]['end']==2607
    assert schema['properties']['assertions']['items']['properties']['evidence']['items']['required']==['span_ids','stance']


@pytest.mark.parametrize('entity_references', [False, True])
def test_window_ids_are_constrained_before_generation_and_empty_sources_fail(entity_references):
    from ingestion.services.ai_client import _validate_schema, AIInvalidOutput
    data, _ = packet()
    p, schema = protocol.prepare(data, ANALYSIS_SCHEMA, entity_references=entity_references)
    field = schema['properties']['assertions']['items']['properties']['evidence']['items']['properties']['span_ids']
    assert field['items']['enum'] == [span['id'] for span in p['source_spans']]
    assert p['source_id_constraints'] == protocol.CONSTRAINT_VERSION
    _validate_schema([p['source_spans'][-1]['id']], field)
    with pytest.raises(AIInvalidOutput):
        _validate_schema(['s'+str(len(p['source_spans'])+1)], field)
    with pytest.raises(ValidationError):
        protocol.prepare({'ranges': []}, ANALYSIS_SCHEMA, entity_references=entity_references)


def reference_packet():
    data,_=packet()
    return protocol.prepare(data,ANALYSIS_SCHEMA,entity_references=True)


def reference_output():
    return {'entities':[{'ref':'e1','label':'测试身份','kind':'person','definition':'','context':''}],
        'assertions':[{'text':'协议测试','claimant_ref':'e1','subject_ref':'','object_ref':'',
            'participants':[{'role':'quoted','entity_ref':'e1'}],
            'evidence':[{'span_ids':['s1'],'stance':'qualifies'}]}]}


def test_entity_reference_resolves_declared_identity_without_fuzzy_matching():
    p,schema=reference_packet();output=reference_output()
    result=protocol.resolve(output,p)
    assert result['assertions'][0]['claimant']=='测试身份'
    assert result['assertions'][0]['subject']==''
    assert result['assertions'][0]['participants']==[{'role':'quoted','label':'测试身份'}]
    assert 'ref' not in result['entities'][0]
    assert output['entities'][0]['ref']=='e1'
    assert 'claimant_ref' in schema['properties']['assertions']['items']['required']


@pytest.mark.parametrize('reference',['e2','测试身份',None,1])
def test_unknown_entity_reference_is_not_guessed_or_silently_dropped(reference):
    p,_=reference_packet();output=reference_output()
    output['assertions'][0]['claimant_ref']=reference
    with pytest.raises(ValidationError):protocol.resolve(output,p)


def test_duplicate_entity_reference_does_not_bind_to_last_identity():
    p,_=reference_packet();output=reference_output()
    output['entities'].append({**output['entities'][0],'label':'另一身份'})
    with pytest.raises(ValidationError):protocol.resolve(output,p)


def test_wiki_short_ids_preserve_exact_claim_identity_and_coverage_order():
    from catalog.services.knowledge_compilation_plan import wiki_schema,validate_wiki_batch
    data={'assertions':[{'id':'hash-one','text':'测试甲'},{'id':'hash-two','text':'测试乙'}],'existing_blocks':[]}
    packet,schema,refs=protocol.prepare_wiki(data,wiki_schema())
    assert [r['id'] for r in packet['assertions']]==['a1','a2']
    assert [r['text'] for r in packet['assertions']]==['测试甲','测试乙']
    output={'patches':[{'operation':'add','text':'测试合并','reason':'fixture','assertion_ids':['a2']}],
        'covered_assertion_ids':['a1','a2']}
    resolved=protocol.resolve_wiki(output,refs)
    validate_wiki_batch(resolved,data)
    assert resolved['patches'][0]['assertion_ids']==['hash-two']
    output['covered_assertion_ids']=['a2','a1']
    with pytest.raises(ValidationError):validate_wiki_batch(protocol.resolve_wiki(output,refs),data)
    output['covered_assertion_ids']=['a999']
    with pytest.raises(ValidationError):protocol.resolve_wiki(output,refs)


def test_exact_duplicate_entity_is_losslessly_coalesced_and_recorded():
    from copy import deepcopy
    p,_=reference_packet();output=reference_output()
    output['entities'].append(deepcopy(output['entities'][0]))
    result=protocol.resolve(output,p)
    assert len(result['entities'])==1
    assert result['exact_duplicate_entity_refs']==['e1']
    assert result['assertions'][0]['claimant']=='测试身份'
    assert len(output['entities'])==2 and output['entities'][0]['ref']=='e1'


def test_same_identity_label_with_different_context_is_still_ambiguous():
    p,_=reference_packet();output=reference_output()
    output['entities'].append({**output['entities'][0],'context':'另一个语境'})
    with pytest.raises(ValidationError):protocol.resolve(output,p)
