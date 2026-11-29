"""P6 checks: budgets survive retries; duplicate branches never gain votes."""
import copy
from catalog.services.retrieval.budget import RequestBudget, BudgetExhausted, evidence_key
from catalog.services.retrieval.ranking import family, fuse, seats, unique
import pytest


def row(index,revision='rev'):
    return {'id':str(index),'source_revision':'s','document_revision_id':revision,
        'text':'same quotation','locator':{'document_revision_id':revision,
        'segments':[{'page_number':1,'start':index*10,'end':index*10+8,'content_hash':'a'*64}]}}


def test_duplicates_and_other_editions_remain_distinct():
    first=row(1);same=copy.deepcopy(first);same['id']='projection-copy'
    assert len(unique([first,same,row(1,'translation'),row(2)]))==3
    changed=copy.deepcopy(first);changed['locator']['segments'][0]['content_hash']='b'*64
    assert evidence_key(changed)!=evidence_key(first)


def test_duplicate_query_and_rank_list_invariance():
    original=[row(1),row(2)];exploration=[row(3),row(2)]
    expected=family(original,[('translated query',exploration)])
    assert family(original,[('translated query',exploration),(' translated  QUERY ',exploration)])==expected
    assert family(original,[('translated query',exploration),('alias',exploration)])==expected
    assert family(original,[('copy',original)])==original
    assert all(set(r['family_ranks'])<={'lexical','dense'} for r in fuse(expected,original))


def test_auxiliary_seats_do_not_depend_on_graph_score():
    base=[row(i) for i in range(40)]
    aux=[{**row(100+i),'score':-10000,'paths':[{'kind':'wiki'}]} for i in range(12)]
    ordered,count=seats(base,aux)
    assert count==32
    assert sum(int(r['id'])>=100 for r in ordered[:32])==8
    assert [r['id'] for r in ordered[:24]]==[r['id'] for r in base[:24]]


def test_request_counters_persist_before_dispatch_and_survive_retry():
    persisted=[];context={'persist_budget':lambda state:persisted.append(copy.deepcopy(state))}
    budget=RequestBudget(context,complex_query=True,clock=lambda:10)
    assert len(budget.admit([row(i) for i in range(100)],new_limit=80))==80
    assert len(budget.admit([row(i) for i in range(100,140)],auxiliary=True,new_limit=20))==20
    assert len(budget.admit([row(i) for i in range(200,240)],new_limit=20))==20
    assert not budget.admit([row(500)])
    assert budget.reserve_windows(32)==32
    resumed=RequestBudget({'request_budget':copy.deepcopy(persisted[-1])},clock=lambda:20)
    assert resumed.reserve_windows(8)==8
    assert resumed.reserve_windows(8)==8
    assert resumed.reserve_windows(8)==0
    for stage in ('gap_plan','answer','support_check'): resumed.generation(stage)
    with pytest.raises(BudgetExhausted): resumed.generation('answer')


def test_failed_call_consumes_reserved_upper_bound():
    context={};budget=RequestBudget(context,clock=lambda:10)
    assert budget.reserve_windows(32)==32
    retry=RequestBudget(context,clock=lambda:11)
    assert retry.reserve_windows(32)==0
    budget.settle_windows(32,12)
    assert retry.reserve_windows(32)==20


def test_complex_first_round_admits_at_most_eighty(monkeypatch, settings):
    from catalog.services import discovery_projection
    from catalog.services.retrieval import locators,knowledge_graph,search
    settings.MAC_KNOWLEDGE_AUXILIARY_ENABLED=False
    monkeypatch.setattr(discovery_projection,'discovery_candidates',lambda *a,**k:{
        'sparse':[row(i) for i in range(300)],'dense':[],'warnings':[],'version':'v'})
    monkeypatch.setattr(discovery_projection,'validate_discovery_results',lambda channel,rows,*a,**k:rows)
    monkeypatch.setattr(locators,'attach_locators',lambda rows:rows)
    monkeypatch.setattr(knowledge_graph,'enrich_paths',lambda rows,refs:rows)
    context={'complex_query':True}
    result=search.retrieve_channel('question','passages',{'_keyword_only':True},['public'],limit=80,request_context=context)
    assert len(result['rows'])==80
    assert len(context['request_budget']['evidence'])==80


def test_partial_generation_is_never_saved(monkeypatch):
    from types import SimpleNamespace
    from importlib import import_module
    engine=import_module('catalog.services.retrieval.answer')
    saved=[]
    context={'generation':SimpleNamespace(config_snapshot={'generation_artifact':'gen'}),
        'save_stage':lambda stage,value:saved.append(value)}
    budget=RequestBudget(context,complex_query=True)
    monkeypatch.setattr(engine,'_call',lambda *a,**k:{'stl_identity':{'model':'q','revision':'r','artifact_id':'gen'},
        'choices':[{'finish_reason':'length','message':{'content':'{"queries":[]}'}}]})
    with pytest.raises(engine.DiscoveryInferenceError):
        engine._model('gap_plan','question',[{'id':'one','exact':'source'}],context,budget)
    assert not saved and budget.state['generation_calls']==['gap_plan']


def test_saved_generation_must_match_current_evidence(monkeypatch):
    from types import SimpleNamespace
    from importlib import import_module
    engine=import_module('catalog.services.retrieval.answer')
    saved={}
    context={'generation':SimpleNamespace(config_snapshot={'generation_artifact':'gen'}),
        'save_stage':lambda stage,value:saved.update({stage:value}),'load_stage':saved.get}
    budget=RequestBudget(context,complex_query=True)
    monkeypatch.setattr(engine,'_call',lambda *a,**k:{'stl_identity':{'model':'q','revision':'r','artifact_id':'gen'},
        'choices':[{'finish_reason':'stop','message':{'content':'{"queries":[]}'}}]})
    evidence=[{'id':'one','exact':'original'}]
    assert engine._model('gap_plan','question',evidence,context,budget)=={'queries':[]}
    monkeypatch.setattr(engine,'_call',lambda *a,**k:pytest.fail('replayed generation'))
    assert engine._model('gap_plan','question',evidence,context,budget)=={'queries':[]}
    with pytest.raises(engine.DiscoveryInferenceError):
        engine._model('gap_plan','question',[{'id':'one','exact':'changed'}],context,budget)


@pytest.mark.parametrize('code',['resource_pressure','invalid_response','generation_incomplete'])
def test_research_failure_retains_safe_cause_and_stage(monkeypatch,code):
    from importlib import import_module
    engine=import_module('catalog.services.retrieval.answer')
    monkeypatch.setattr(engine,'retrieve_channel',lambda *a,**k:{'rows':[row(1)],'warnings':[]})
    monkeypatch.setattr(engine,'_current',lambda rows,*a:rows)
    monkeypatch.setattr(engine,'_pack',lambda *a:[{'id':'one','exact':'source'}])
    def generate(stage,*args):
        if stage=='gap_plan':return {'queries':[]}
        raise engine.DiscoveryInferenceError(code,'private upstream payload must never be returned')
    result=engine.answer('question',filters={},access_statuses=['public'],request_context={},generate=generate)
    assert result['status']=='insufficient_evidence' and result['claims']==[]
    assert result['warnings'][-1]['stage']=='answer'
    assert result['warnings'][-1]['cause_code']==code
    assert 'private upstream' not in repr(result)


def test_candidate_pack_limit_keeps_whole_evidence_and_records_budget(monkeypatch,settings):
    from importlib import import_module
    from types import SimpleNamespace
    engine=import_module('catalog.services.retrieval.answer')
    settings.MAC_RESEARCH_EVIDENCE_TOKENS=4000
    context={'generation':SimpleNamespace(config_snapshot={'generation_artifact':'gen'}),'request_budget':{}}
    rows=[{**row(i),'locator':{**row(i)['locator'],'exact':f'whole original {i}'}} for i in range(3)]
    monkeypatch.setattr(engine,'_call',lambda *a,**k:{'artifact_id':'gen','token_counts':[2100,2100,1000]})
    selected=engine._pack(rows,context)
    assert [v['exact'] for v in selected]==['whole original 0','whole original 2']
    assert context['request_budget']['evidence_pack']=={
        'token_limit':4000,'selected_count':2,'token_count':3108,'available_count':3}
    settings.MAC_RESEARCH_EVIDENCE_TOKENS=100000
    engine._pack(rows,context)
    assert context['request_budget']['evidence_pack']['token_limit']==8000


@pytest.mark.parametrize('explicit', [False, True])
def test_generation_profile_identity_shared_by_count_and_answer(monkeypatch, explicit):
    from importlib import import_module
    from types import SimpleNamespace
    engine=import_module('catalog.services.retrieval.answer')
    snapshot={'generation_artifact':'original-index-generation'}
    context={'generation':SimpleNamespace(config_snapshot=snapshot)}
    budget=RequestBudget(context,complex_query=True)
    if explicit:context['generation_artifact']='new-profile-generation'
    expected='new-profile-generation' if explicit else 'original-index-generation'
    calls=[]
    def call(path,payload,**kwargs):
        calls.append((path,payload))
        if path=='/count':return {'artifact_id':expected,'token_counts':[10]}
        return {'stl_identity':{'model':'q','revision':'r','artifact_id':expected},
            'choices':[{'finish_reason':'stop','message':{'content':'{"queries":[]}'}}]}
    monkeypatch.setattr(engine,'_call',call)
    evidence=engine._pack([row(1)],context)
    assert engine._model('gap_plan','question',evidence,context,budget)=={'queries':[]}
    assert [p for p,_ in calls]==['/count','/v1/chat/completions']
    assert all(payload['expected_artifact']==expected for _,payload in calls)
    assert snapshot=={'generation_artifact':'original-index-generation'}


def test_saved_stage_cannot_replay_under_another_generation_profile(monkeypatch):
    from importlib import import_module
    from types import SimpleNamespace
    engine=import_module('catalog.services.retrieval.answer');saved={}
    context={'generation':SimpleNamespace(config_snapshot={'generation_artifact':'old'}),
        'generation_artifact':'new','save_stage':lambda stage,result:saved.update({stage:result}), 'load_stage':saved.get}
    budget=RequestBudget(context,complex_query=True)
    monkeypatch.setattr(engine,'_call',lambda *a,**kw:{'stl_identity':{'model':'q','revision':'r','artifact_id':'new'},
        'choices':[{'finish_reason':'stop','message':{'content':'{"queries":[]}'}}]})
    engine._model('gap_plan','question',[],context,budget)
    context['generation_artifact']='another'
    monkeypatch.setattr(engine,'_call',lambda *a,**kw:pytest.fail('changed artifact cannot replay or generate'))
    with pytest.raises(engine.DiscoveryInferenceError) as caught:
        engine._model('gap_plan','question',[],context,budget)
    assert caught.value.code=='sources_changed'


def test_research_schema_binds_counts_evidence_and_complete_ordered_checks():
    from importlib import import_module
    from jsonschema import Draft202012Validator
    engine=import_module('catalog.services.retrieval.answer')
    evidence=[{'id':'source-one','exact':'original'}]
    cases=[
        ('gap_plan',evidence,{'queries':['missing evidence']},
            [{'queries':['one','two','three']},{'queries':['']},{'queries':['x'*1001]}]),
        ('answer',evidence,{'claims':[{'text':'claim','evidence_ids':['source-one']}],'unresolved':['unknown']},
            [{'claims':[{'text':'claim','evidence_ids':['invented']}],'unresolved':[]},
             {'claims':[{'text':'claim','evidence_ids':[]}],'unresolved':[]},
             {'claims':[{'text':'claim','evidence_ids':['source-one']}]*21,'unresolved':[]},
             {'claims':[],'unresolved':[{'text':'coercion forbidden'}]}]),
        ('support_check',{'claims':[{},{}],'evidence':evidence},
            {'checks':[{'index':0,'supported':True,'reason':'matches source'},
                       {'index':1,'supported':False,'reason':'not established'}]},
            [{'checks':[{'index':0,'supported':True,'reason':'one missing'}]},
             {'checks':[{'index':0,'supported':True,'reason':'first'},
                        {'index':0,'supported':False,'reason':'duplicate index'}]},
             {'checks':[{'index':0,'supported':True},
                        {'index':1,'supported':False,'reason':'missing reason'}]}])]
    for stage,source,valid,invalid in cases:
        fmt=engine._response_format(stage,source)
        assert fmt['type']=='json_schema' and fmt['json_schema']['strict']
        schema=fmt['json_schema']['schema'];Draft202012Validator.check_schema(schema)
        validator=Draft202012Validator(schema)
        validator.validate(valid)
        assert not validator.is_valid({**valid,'extra':'not allowed'})
        assert all(not validator.is_valid(value) for value in invalid)
    Draft202012Validator(engine._response_format('answer',[])['json_schema']['schema']).validate(
        {'claims':[],'unresolved':['no evidence']})
    Draft202012Validator(engine._response_format('support_check',{'claims':[]})['json_schema']['schema']).validate(
        {'checks':[]})


@pytest.mark.parametrize('changed',['legacy','protocol','schema'])
def test_research_stage_protocol_and_complete_schema_are_in_replay_digest(monkeypatch,changed):
    import hashlib,json
    from importlib import import_module
    engine=import_module('catalog.services.retrieval.answer');saved={};calls=[]
    context={'generation_artifact':'gen','save_stage':lambda stage,value:saved.update({stage:value}),
        'load_stage':saved.get}
    budget=RequestBudget(context,complex_query=True)
    def call(path,payload,**kwargs):
        calls.append((payload,kwargs))
        return {'stl_identity':{'model':'q','revision':'r','artifact_id':'gen'},
            'choices':[{'finish_reason':'stop','message':{'content':'{"queries":[]}'}}]}
    monkeypatch.setattr(engine,'_call',call)
    engine._model('gap_plan','question',[],context,budget)
    payload,kwargs=calls[0]
    assert payload['response_format']==engine._response_format('gap_plan',[])
    assert payload['max_tokens']==1024 and 0<kwargs['timeout_seconds']<=60
    assert budget.state['generation_calls']==['gap_plan']
    assert saved['gap_plan']['_stl_protocol']==engine.RESEARCH_PROTOCOL
    assert saved['gap_plan']['input_evidence_ids']==[]
    if changed=='legacy':
        saved['gap_plan']['_stl_input_digest']=hashlib.sha256(json.dumps({
            'stage':'gap_plan','question':'question','evidence':[],'artifact':'gen'},
            sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    elif changed=='protocol':
        monkeypatch.setattr(engine,'RESEARCH_PROTOCOL','a-new-protocol')
    else:
        original=engine._response_format
        def altered(stage,evidence):
            fmt=original(stage,evidence)
            fmt['json_schema']['schema']['properties']['queries']['maxItems']=1
            return fmt
        monkeypatch.setattr(engine,'_response_format',altered)
    monkeypatch.setattr(engine,'_call',lambda *a,**kw:pytest.fail('changed protocol must not regenerate'))
    with pytest.raises(engine.DiscoveryInferenceError) as caught:
        engine._model('gap_plan','question',[],context,budget)
    assert caught.value.code=='sources_changed'


def test_research_posteriors_reject_blank_queries_and_untyped_fields(monkeypatch):
    from importlib import import_module
    engine=import_module('catalog.services.retrieval.answer')
    monkeypatch.setattr(engine,'retrieve_channel',lambda *a,**k:{'rows':[row(1)],'warnings':[]})
    monkeypatch.setattr(engine,'_current',lambda rows,*a:rows)
    monkeypatch.setattr(engine,'_pack',lambda *a:[{'id':'one','exact':'source'}])
    defaults={'gap_plan':{'queries':[]},
        'answer':{'claims':[{'text':'claim','evidence_ids':['one']}],'unresolved':[]},
        'support_check':{'checks':[{'index':0,'supported':True,'reason':'matches source'}]}}
    for invalid_stage,invalid in [('gap_plan',{'queries':['   ']}),
            ('answer',{'claims':[],'unresolved':[{'coercion':'forbidden'}]}),
            ('support_check',{'checks':[{'index':0,'supported':True}]})]:
        def generate(stage,*args):return invalid if stage==invalid_stage else defaults[stage]
        result=engine.answer('question',filters={},access_statuses=['public'],request_context={},generate=generate)
        assert result['status']=='insufficient_evidence' and result['claims']==[]
        assert result['warnings'][-1]['stage']==invalid_stage
        assert result['warnings'][-1]['cause_code']=='invalid_response'
