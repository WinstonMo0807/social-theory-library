"""No model, PDF, framework setup or local credentials needed for the comparison rules."""
import unittest
from copy import deepcopy

from catalog.services.research import argument_history as history


def sample():
    row = dict(window="w",run=0,first=5,anchor=0,originals=["source","other","third"],
               origins=["draft"],links=[dict(index=1,predicate="supports",links=["first","second"])])
    newer = dict(row,decisions=[[[1,"依据","无直接联系","作用有分歧"],[2,"待核",None,"待核"]],
                                [[1,"依据","依据","机器提议"],[2,"待核",None,"待核"]]],
                 links=[dict(index=1,predicate="supports",links=["one"])])
    return row,newer


class History(unittest.TestCase):
    def test_only_the_same_pair_at_the_same_place_counts(self):
        old,row = sample()
        self.assertEqual(history.comparison(row,old),(1,{(1,"supports")}))
        row["links"][0]["links"].append("two")
        self.assertEqual(history.comparison(row,old),(1,set()))
        for change in (dict(index=2),dict(predicate="qualifies")):
            other = deepcopy(row)
            other["links"][0].update(change)
            self.assertEqual(history.comparison(other,old),(1,{(1,"supports")}))

    def test_withheld_does_not_mean_absent(self):
        old,row = sample()
        self.assertEqual(history.comparison(row,None),(1,None))
        self.assertEqual(history.comparison(row,dict(old,links=[])),(1,set()))
        self.assertFalse(history.match("#旧线索",set(),"#旧线索",[],None))

    def test_last_character_and_uncertain_speakers_are_reviewed_per_sentence(self):
        prior,row = sample()
        row["steps"] = [[("first",""),("a","")],[("second",""),("b","")]]
        prior["answers"] = [("c",""),("d","")]
        values = {"a":{"12":{"发言":"作者","理由":"句"*79+" "}},
                  "b":{"80":{"发言":"作者","理由":"句"*80},"79":{"发言":"作者","理由":"句"*79}},
                  "c":{"联系":[{"句":"12","发言":"未明"}]},
                  "d":{"联系":[{"句":"79","发言":"作者"}]}}
        def fetch(h,s):
            return {"reply":values[h]}
        flags,notes,marks = history.field_review(row,prior,fetch)
        self.assertEqual(flags,{"#理由待核","#发言待核"})
        self.assertEqual(marks,{1:["初次和复读理由写满","发言待核"]})
        self.assertIn("2 次写满 80 字，涉及 1 句",notes[0])
        self.assertIn("第 7 句",notes[1])
        self.assertIn("未明",notes[1])
        self.assertEqual(history.field_review(row,None,fetch)[0],{"#理由待核"})
        self.assertFalse(history.match("#发言待核",{"#理由待核"},"#发言待核",[],None))

    def test_opposition_and_revision_are_independent_even_if_a_pass_retracts_one(self):
        old, row = sample()
        row["decisions"][0][0] = [1, "反证", "无直接联系", "作用有分歧"]
        old["links"][0].update(predicate="revises", links=["first"])
        row["decisions"][1][1] = [2, "限定", "修正", "作用有分歧"]
        untouched = deepcopy((old, row))
        notes, marks = history.challenge_review(row, old)
        self.assertEqual(marks, {1:"反证与修正待辨", 2:"修正待辨"})
        self.assertIn("第 7 句", notes[1])
        self.assertIn("第 8 句", notes[2])
        self.assertIn("原作者", notes[0])
        self.assertEqual((old, row), untouched)
        self.assertEqual(history.challenge_review(row, None)[1], {1:"反证待辨", 2:"修正待辨"})
        self.assertFalse(history.match("#反证与修正", set(), "#反证与修正", [], None))
        self.assertTrue(history.match("#反证与修正 原作者", {"#反证与修正"}, notes[0], [], None))

    def test_disallow_cross_window_self_and_out_of_range_challenge(self):
        old, row = sample()
        self.assertEqual(history.challenge_review(row, old), ([], {}))
        for pos in (0, 3, -1):
            old["links"][0].update(index=pos, predicate="opposes")
            with self.assertRaises(ValueError):
                history.challenge_review(row, old)
        old["links"][0]["index"] = 1
        with self.assertRaises(ValueError):
            history.challenge_review(row, dict(old, window="different"))

    def test_never_substitute_evidence(self):
        old,row = sample()
        for field in ("window","run","first","anchor","originals","origins"):
            with self.assertRaisesRegex(ValueError,"different_argument_history"):
                history.comparison(row,dict(old,**{field:None}))

    def test_prior_labels_recover_same_index_without_merging_explanations(self):
        def fetch(h,s):
            return dict(reply=dict(问题="问",释义="判断",发言="未明",范围="",待查="",
                        联系=[dict(句=h,作用="依据",原意="原意",发言="未明",理由=s)]))
        old,row = sample()
        lines,marks = history.prior_lines(dict(old,answers=[("12","甲"),("80","乙")]),
                                          history.comparison(row,old)[1],fetch,{"依据":"supports"})
        self.assertEqual(marks,{1:["整段初次依据","整段复读依据"]})
        self.assertEqual(sum("第 7 句建议作依据 · 旧线索待核" in line for line in lines),2)
        self.assertTrue(all(history.match("#旧线索 "+r,{"#旧线索"},"".join(lines),[],None) for r in ("甲","乙")))
        self.assertFalse(history.match("#曾截断",{"#旧线索"},"".join(lines),[],None))


if __name__=="__main__":
    unittest.main()
