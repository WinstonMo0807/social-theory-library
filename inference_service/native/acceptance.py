"""P6 only. Real gateway checks; fixture success is not a library-quality score."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.request
from capacity_fixture import load_capacity_fixture, verify_capacity_response


def run(base,manifest,output,near_capacity=False,capacity_fixture=None):
    fixture = None
    if near_capacity:
        if capacity_fixture is None:
            raise ValueError('near-capacity requires a frozen random-marker long-text fixture')
        fixture = load_capacity_fixture(capacity_fixture, manifest['models']['generation'])
    records=[]
    def call(path,payload=None,background=False):
        start=time.monotonic()
        request=urllib.request.Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,
            headers={'Content-Type':'application/json','Authorization':'Bearer '+os.environ['STL_NATIVE_API_KEY'],
                **({'X-STL-Work-Class':'background'} if background else {})})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=660 if background else 180) as response:
            value=json.load(response)
        records.append({'path':path,'elapsed_ms':round((time.monotonic()-start)*1000)})
        return value
    try:
        health=call('/health')
        assert health['manifest_hash']==manifest['manifest_hash']
        embed=manifest['models']['embedding']['artifact_id'];rank=manifest['models']['reranker']['artifact_id']
        query='How do kinship relations organize reciprocal obligations?'
        passages=['Kinship relations establish reciprocal obligations between households.',
                  '亲属关系通过互惠义务组织不同家庭之间的社会联系。',
                  'The mountain is composed of basalt and granite.']
        exact='原文𠮷字与 cafe\u0301 保持偏移。\nTrans-\nlation is evidence.'
        chunks=call('/chunk',{'text':exact,'expected_artifact':embed})['chunks']
        assert all(exact[c['start']:c['end']]==c['text'] for c in chunks)
        q=call('/embed',{'texts':[query],'kind':'query','expected_artifact':embed})
        d=call('/embed',{'texts':passages,'kind':'passage','expected_artifact':embed})
        assert q['dimensions']==1024 and d['dimensions']==1024
        assert all(len(v)==1024 and .995<sum(x*x for x in v)<1.005 for v in [*q['vectors'],*d['vectors']])
        similarity=[sum(a*b for a,b in zip(q['vectors'][0],vector)) for vector in d['vectors']]
        assert similarity[0]>similarity[2] and similarity[1]>similarity[2]
        ranked=call('/rerank',{'query':query,'documents':passages,'top_n':3,'expected_artifact':rank,'window_budget':3})
        assert ranked['windows_executed']==3 and {r['index'] for r in ranked['results']}=={0,1,2}
        assert ranked['results'][0]['index'] in {0,1}
        generation=manifest['models']['generation']
        result=call('/v1/chat/completions',{'model':generation['backend_id'],'expected_artifact':generation['artifact_id'],
            'max_tokens':64,'temperature':0,'response_format':{
                'type':'json_schema','json_schema':{
                    'name':'native_readiness','strict':True,
                    'schema':{'type':'object','properties':{'status':{'const':'ready'}},
                              'required':['status'],'additionalProperties':False},
                },
            },
            'messages':[{'role':'user','content':'Return the readiness object.'}]})
        assert json.loads(result['choices'][0]['message']['content'])=={'status':'ready'}
        assert result['stl_identity']['artifact_id']==generation['artifact_id']
        models=call('/v1/models')
        assert models['data'][0]['max_model_len']>=64000
        if near_capacity:
            result=call('/v1/chat/completions',fixture['request'],background=True)
            records.append({'near_capacity_usage':result.get('usage'),
                'fixture_sha256':hashlib.sha256(Path(capacity_fixture).read_bytes()).hexdigest(),
                'response':result,
                'finish_reasons':[choice.get('finish_reason') for choice in result.get('choices',[])]})
            verify_capacity_response(result,fixture)
        records.append({'health':call('/health'),'fixture_similarity':similarity,'status':'passed',
            'scope':'protocol-and-small-fixture-only','near_capacity':near_capacity})
    except BaseException as exc:
        records.append({'status':'failed','error_type':type(exc).__name__})
        raise
    finally:
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps({'manifest_hash':manifest['manifest_hash'],'observations':records},ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--url',default='http://127.0.0.1:8093')
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--near-capacity',action='store_true')
    parser.add_argument('--capacity-fixture',type=Path,help='Frozen long-text random-marker request and exact-answer evidence')
    args=parser.parse_args()
    run(args.url.rstrip('/'),json.loads(args.manifest.read_text()),args.output,args.near_capacity,args.capacity_fixture)
