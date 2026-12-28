"""Small regressions for the append-only second-pass manifest. No database or model."""
from copy import deepcopy
import unittest
from unittest.mock import Mock
from d2_chapter_budget import ChapterBudget

from d2_ordered_units import anticipate, key, record_candidate, split_plan


class Store(dict):
    def put(self,k,v):
        assert k not in self
        self[k]=v


class BudgetContract(unittest.TestCase):
    def test_growth_is_measured_from_first_request_and_stays_latched(self):
        readings=[dict(pressure="normal",swap=4096*2**20),
                  dict(pressure="warning",swap=4999*2**20),
                  dict(pressure="warning",swap=5120*2**20)]
        store=Mock()
        sample=Mock(side_effect=readings)
        guard=ChapterBudget(store,sample)
        guard.before_request(0)
        guard.before_request(1)
        with self.assertRaises(InterruptedError):
            guard.before_request(2)
        self.assertEqual(store.event.call_args.kwargs["delta"],1024*2**20)
        self.assertEqual(store.event.call_args.kwargs["reason"],"swap_growth")
        with self.assertRaises(InterruptedError):
            guard.before_request(3)
        self.assertEqual(sample.call_count,3)

    def test_no_inference_from_missing_measurements(self):
        for point in ({},dict(pressure="critical",swap=0),dict(pressure="unknown",swap=0),
                      dict(pressure="normal",swap=None),dict(pressure="normal",swap=False),OSError()):
            budget=ChapterBudget(Mock(),Mock(side_effect=[point]))
            with self.assertRaises(InterruptedError):
                budget.before_request(0)
            self.assertTrue(budget.stopped)


class StreamBudget(unittest.TestCase):
    def respond(self,frames,readings):
        from contextlib import contextmanager
        import json
        from theory_local import Local,NAME
        @contextmanager
        def stream(method,path,**kw):
            self.assertEqual((method,path),("POST","/api/chat"))
            reply=Mock()
            reply.iter_lines.return_value=iter(json.dumps(dict(model=NAME,message={"content":s},
                    done=done,done_reason="stop",prompt_eval_count=2,eval_count=1)) for s,done in frames)
            try:
                yield reply
            finally:
                self.closed=True
        self.closed=False
        self.events=Mock()
        self.guard=ChapterBudget(self.events,Mock(side_effect=readings))
        self.guard.before_request(0)
        self.guard.next_sample=0
        local=Local.__new__(Local)
        local.digest="test"
        local.check=Mock()
        self.stats=Mock()
        local.observe=self.stats
        local.http=self.guard.monitor(Mock(stream=stream),1,local.check)
        return local.generate("test",{}, {},10)

    def test_growth_interrupts_stream_before_next_piece(self):
        with self.assertRaisesRegex(InterruptedError,"swap_growth"):
            self.respond([("{",False),("}",True)],[dict(swap=0,pressure="normal"),
                        dict(swap=1024*2**20,pressure="normal")])
        self.assertTrue(self.closed and self.guard.stopped)
        self.assertFalse(self.stats.call_args.args[0]["complete"])
        self.assertEqual(self.events.event.call_args.kwargs["stage"],"stream")

    def test_finished_response_saved_before_final_sample(self):
        self.assertEqual(self.respond([("{}",True)],[dict(swap=1,pressure="normal"),None]),{})
        self.assertTrue(self.closed and self.stats.call_args.args[0]["complete"])
        with self.assertRaisesRegex(InterruptedError,"unavailable"):
            self.guard.after_receipt(1)
        self.assertEqual(self.events.event.call_args.kwargs["stage"],"saved")

    def test_resumed_receipt_cannot_be_lost_or_double_charged(self):
        from d2_ordered_units import make
        from collections import Counter
        oc=Mock()
        oc.request.return_value=("handle","prompt",{},{},100)
        oc.bind.return_value={"id":"draft"}
        for truncated in (False,True):
            reader=Mock(store=Store(),calls=0)
            reader.chapter_budget.after_receipt.side_effect=InterruptedError("swap_growth")
            def ask(*args):
                if reader.store.get("handle"):
                    return reader.store["handle"]
                reader.calls+=1
                if truncated:
                    raise ValueError("incomplete generation")
                reader.store.put("handle",{"valid":True})
                return reader.store["handle"]
            reader.ask=ask
            def request(limit):
                return list(make(reader,oc,None,None,None,0,3,Mock(),Counter(),limit))
            with self.assertRaisesRegex(InterruptedError,"swap_growth"):
                request(1)
            self.assertEqual(reader.calls,1)
            if truncated:
                self.assertIn(key(["ordered-truncation","handle"]),reader.store)
            else:
                self.assertEqual(request(0),[{"id":"draft"}])
                self.assertEqual(reader.calls,1)
                reader.chapter_budget.before_request.assert_called_once()


class Predivision(unittest.TestCase):
    def setUp(self):
        self.store=Store()
        self.history=[key(i) for i in range(3)]
        for uid in self.history:
            self.store[key(["ordered-truncation",uid])]=dict(request=uid,issue="incomplete")
        self.uid=key("unseen")

    def test_two_recent_long_attempts_required(self):
        for length,history,permit in [(6,self.history,True),(7,self.history[:1],True),(9,self.history,False)]:
            anticipate(self.store,self.uid,0,length,history,permit)
            self.assertIsNone(split_plan(self.store,self.uid,0,length))
        anticipate(self.store,self.uid,0,9,self.history,True)
        marker=split_plan(self.store,self.uid,0,9)
        self.assertEqual(marker["previous"],self.history[-2:])
        self.assertNotIn(key(["ordered-truncation",self.uid]),self.store)
        anticipate(self.store,self.uid,0,9,self.history,False)
        with self.assertRaisesRegex(ValueError,"other_section"):
            anticipate(self.store,self.uid,0,9,[],False)
        with self.assertRaisesRegex(ValueError,"invalid_size_plan"):
            split_plan(self.store,self.uid,1,9)
        self.store[self.history[-1]]=dict(content="incompatible")
        with self.assertRaisesRegex(ValueError,"missing_truncation"):
            split_plan(self.store,self.uid,0,9)

    def test_preexisting_outcomes_are_never_repartitioned(self):
        self.store[self.uid]=dict(content="prior")
        before=deepcopy(self.store)
        for uid in [self.uid,self.history[0]]:
            anticipate(self.store,uid,0,7,self.history[1:],True)
            self.assertIsNone(split_plan(self.store,uid,0,7))
        self.assertEqual(self.store,before)


class CandidateContract(unittest.TestCase):
    def setUp(self):
        self.original=dict(state="review_only",shelf="s",code=["c"],model="m",reading="first",
                           books={"one":dict(snapshot="rev",bindings=[["a","1"],["b","2"]])},
                           counts={"covered":2})
        self.head=dict(checkpoint=key(self.original))
        self.report=deepcopy(self.original)
        self.report["books"]["one"]["bindings"].append(["c","3"])
        self.report.update(reading="next",counts={"covered":3})

    def build(self,stamp=None):
        return record_candidate(self.head,self.head,stamp or key(self.report),self.report,
                                {self.head["checkpoint"]:self.original}.__getitem__)

    def test_resume(self):
        expected=dict(state="review_only",checkpoint=key(self.report),parent=self.head["checkpoint"],
                      reading="next",counts={"covered":3})
        self.assertEqual(self.build(),expected)
        self.assertEqual(record_candidate(self.head,expected,expected["checkpoint"],self.report,
                        {expected["checkpoint"]:self.report,self.head["checkpoint"]:self.original}.__getitem__),expected)
        self.assertEqual(key(self.original),self.head["checkpoint"])

    def test_changed_predecessor(self):
        self.original["counts"]["covered"]=1
        with self.assertRaisesRegex(ValueError,"changed_predecessor"):
            self.build()

    def test_wrong_parent(self):
        manifest=self.build()
        with self.assertRaisesRegex(ValueError,"stale_parent"):
            record_candidate({"checkpoint":"switched"},manifest,key(self.report),self.report,
                             lambda pin:self.fail("should refuse before reading any replies"))

    def test_first_increment_keeps_active(self):
        self.report["books"]={}
        with self.assertRaisesRegex(ValueError,"lost_candidate"):
            record_candidate(self.head,{},key(self.report),self.report,lambda pin:self.original)

    def test_wrong_digest(self):
        with self.assertRaisesRegex(ValueError,"invalid_candidate"):
            self.build(self.head["checkpoint"])

    def test_unreviewable(self):
        self.report["state"]="published"
        with self.assertRaisesRegex(ValueError,"invalid_candidate"):
            self.build()

    def test_different_protocol(self):
        for name in ("code","model","shelf"):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,"candidate_protocol"):
                self.report[name]="other"
                self.build()
            self.report[name]=self.original[name]

    def test_changed_edition(self):
        self.report["books"]["one"]["snapshot"]="rev2"
        with self.assertRaisesRegex(ValueError,"lost_candidate"):
            self.build()

    def test_missing_book(self):
        self.report["books"]={}
        with self.assertRaisesRegex(ValueError,"lost_candidate"):
            self.build()

    def test_lost_or_rebound_input(self):
        for bindings in ([["b","2"],["c","3"]],[["a","x"],["b","2"],["c","3"]]):
            with self.subTest(bindings=bindings),self.assertRaisesRegex(ValueError,"lost_candidate"):
                self.report["books"]["one"]["bindings"]=bindings
                self.build()


if __name__=="__main__":
    unittest.main()
