"""Run in P6: python -m unittest discover -s inference_service/native/tests."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from native_manifest import token_batches
from admission import Admission, AdmissionError, Resources, GIB


class ContractTest(unittest.TestCase):
    def test_padding_budget_not_unpadded_sum(self):
        counts=[4000,10,10,1000,1000,1000,1000,1000]
        batches=list(token_batches(counts))
        self.assertEqual(batches[0],[0])
        self.assertEqual([i for batch in batches for i in batch],list(range(len(counts))))
        self.assertTrue(all(len(b)<=8 and max(counts[i] for i in b)*len(b)<=4096 for b in batches))

    def test_pressure_and_recovery_delay(self):
        now=[10.0];current=[Resources(24*GIB,8*GIB,2,0,3*GIB)]
        gate=Admission(lambda:current[0],baseline_bytes=10*GIB,clock=lambda:now[0])
        with self.assertRaises(AdmissionError):
            with gate.slot(background=True): pass
        current[0]=Resources(24*GIB,8*GIB,1,0,3*GIB)
        with self.assertRaises(AdmissionError):
            with gate.slot(background=True): pass
        with gate.slot(): pass
        now[0]+=61
        with gate.slot(background=True): pass
        self.assertFalse(gate.running)
        self.assertEqual((gate.online,gate.background),(0,0))

    def test_unmeasured_baseline_fails_closed(self):
        gate=Admission(lambda:Resources(24*GIB,8*GIB,1,0,3*GIB),baseline_bytes=0)
        with self.assertRaises(AdmissionError):
            with gate.slot(): pass
        self.assertEqual(gate.online,0)

    def test_swap_growth_and_footprint_budget(self):
        now=[10.0];swap=[0]
        gate=Admission(lambda:Resources(24*GIB,8*GIB,1,swap[0],3*GIB),baseline_bytes=10*GIB,clock=lambda:now[0])
        with gate.slot(): pass
        for _ in range(2):
            now[0]+=6;swap[0]+=GIB
            with gate.slot(): pass
        now[0]+=6;swap[0]+=GIB
        with self.assertRaises(AdmissionError):
            with gate.slot(background=True): pass

    def test_capacity_requires_completed_generation(self):
        from native_runtime import NativeRuntime
        from unittest.mock import Mock
        for reason in ('length','error',None,'stop'):
            runtime=NativeRuntime.__new__(NativeRuntime)
            runtime.prepare_chat=Mock(return_value=({},0))
            runtime.post=Mock(return_value={'usage':{'prompt_tokens':63016,'completion_tokens':2},
                'choices':[{'finish_reason':reason}]})
            runtime.identity=Mock(return_value={})
            runtime.completed_roles=set()
            runtime.capacity_verified=False
            runtime.max_completed_prompt_tokens=0
            runtime.chat({})
            self.assertEqual(runtime.capacity_verified,reason=='stop')
            self.assertEqual(runtime.max_completed_prompt_tokens,63016 if reason=='stop' else 0)


if __name__=='__main__': unittest.main()
