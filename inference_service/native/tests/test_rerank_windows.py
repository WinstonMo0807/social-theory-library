"""Long first passages must not consume the other candidates' reserved seats."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from native_runtime import NativeRuntime
from admission import Admission,AdmissionError,Resources,GIB


class WindowTest(unittest.TestCase):
    def test_health_refreshes_elapsed_background_recovery(self):
        now=[10.0];pressure=[2]
        runtime=NativeRuntime('unused')
        runtime.admission=Admission(lambda:Resources(24*GIB,8*GIB,pressure[0],0,GIB),
            baseline_bytes=10*GIB,clock=lambda:now[0])
        with self.assertRaises(AdmissionError):runtime.admission.resources(True)
        self.assertTrue(runtime.admission.last_observation['background_paused'])
        now[0]+=61;pressure[0]=1
        client=Mock();client.get.return_value.status_code=200
        client.get.return_value.json.return_value={'status':'ok'}
        with patch('native_runtime.httpx.Client') as constructor:
            constructor.return_value.__enter__.return_value=client
            self.assertFalse(runtime.health()['resources']['background_paused'])

    def test_first_pass_covers_every_reserved_candidate(self):
        runtime=NativeRuntime.__new__(NativeRuntime)
        runtime.models={'reranker':{'instruction':'test','max_tokens':128,'backend_id':'test'}}
        runtime.seconds=120;runtime.completed_roles=set()
        runtime.require=lambda *args:None
        runtime.identity=lambda *args:{}
        runtime._rerank_affixes=lambda:(SimpleNamespace(encode=lambda text,**kw:list(text)),0)
        batches=[]
        def post(path,payload,deadline):
            batches.append(payload['documents'])
            return {'results':[{'index':i,'relevance_score':.5} for i in range(len(payload['documents']))]}
        runtime.post=post
        result=runtime.rerank('q',['A'*10000]+[f'short {i}' for i in range(31)],32,'',window_budget=32)
        self.assertEqual({r['index'] for r in result['results']},set(range(32)))
        self.assertEqual(result['windows_executed'],32)
        self.assertTrue(all(len(batch)<=4 for batch in batches))
        self.assertTrue(result['results'][0]['truncated'])


if __name__=='__main__': unittest.main()
