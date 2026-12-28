"""Assess word-level pointers independently. Marking a verb does not identify a real speaker."""
from collections import Counter
from pathlib import Path

from d2_ordered_controls import CASES,ADDITIONAL,DISTRACTOR,OTHER
from d2_ordered_units import key,valid,sha

# Expected fields do not enter the detector. Include explicit denials and non-speakers.
PROBES=[
    ("编者指出，手稿早于初版。","编者",None),
    ("研究者叶舟告诉我：“表中单位为户。”","叶舟",None),
    ("本文主张，这两套分类不可通用。","本文",None),
    ("We argue that the measures use different units.","We",None),
    ("如果我说双方都同意，读者会误解。",None,None),
    ("作者并没有说所有人都赞成。",None,None),
    ("附录收录叶舟的照片。",None,None),
    ("人口登记并非年度调查。",None,None),
    ("结论只适用于已登记户。",None,"只适用于"),
    ("仅限于本年度登记的企业。",None,"仅限于"),
    ("只有原始样本保存完整，才能检验。",None,"只有"),
    ("The results hold only if the census is complete.",None,"only if"),
]


def synthetic(rc):
    basic=Counter()
    for name,focus,claim,role,grade,voice in CASES+ADDITIONAL:
        words=rc.offsets(focus)
        if voice:
            basic.update(explicit=1,found_actor=int(any(t=="actor" for t,_,_ in words)))
        if role=="qualifies":
            basic.update(condition=1,found_condition=int(any(t=="condition" for t,_,_ in words)))
    basic["other_markers"]=sum(len(rc.offsets(v)) for v in (DISTRACTOR,OTHER))
    extra=Counter()
    for text,subject,condition in PROBES:
        offsets=rc.offsets(text)
        for kind,expected in (("actor",subject),("condition",condition)):
            found={text[a:b] for tag,a,b in offsets if tag==kind}
            if expected is None:
                status="false_positive" if found else "true_negative"
            elif found=={expected}:
                status="exact"
            else:
                status="wrong" if found else "missed"
            extra.update([kind+"_"+status])
    return dict(first=dict(basic),additional=dict(extra),rules=key(PROBES))


class Pointers:
    def __init__(self,rc):
        self.rc=rc
        self.counts=Counter()
        self.seen=set()
        self.uses=Counter()
        self.direct=Counter()
        self.shared=Counter()
        self.by_edition={}
        self.samples={}
        self.code=[sha(Path(module.__file__)) for module in (rc,rc.cues,rc.speech)]

    def inspect(self,book,record,original,present):
        bases=self.rc.direct_basis(record)
        distribution=self.by_edition.setdefault(book.source["edition"],Counter())
        seen_bases=set()
        for uid,basis in bases.items():
            peers=list(self.rc.also_used(bases,uid))
            same=any(x[2] for x in peers)
            distribution.update(total=1,same=int(same),shared=int(bool(peers)),distinct=int(basis not in seen_bases))
            seen_bases.add(basis)
            self.direct.update(basis)
            if uid in present:
                result=present[uid]
                selected={r["ref"]["id"] for r in result["rows"] if r["previous"]=="supports"}
                valid(selected==set(basis),"wrong_basis")
                labels=[r["role"] for r in result["rows"] if r["previous"]=="supports"]
                self.uses.update(all_support=int(len(labels)==len(result["rows"])),
                                 all_same_role=int(len(set(labels))==1),
                                 none_repeated=int("supports" not in labels),
                                 all_repeated=int(set(labels)=={"supports"}))
                self.shared.update(("shared_" if peers else "alone_")+label for label in labels)
        locations=self.rc.check_words(book,record)
        self.samples[record["id"]]=key(locations)
        self.counts.update(intervals=1,with_pointers=int(bool(locations)))
        for note in locations:
            role=note["kind"]
            uid=note["ref"]["id"]
            valid(note["origin"]==record["id"] and not any(note[k] for k in
                  ("speaker_verified","retrieval_eligible","publication_eligible")),"promotion")
            original(book,note["ref"])
            self.counts.update(["near_"+role if note["adjacent"] else "focus_"+role])
            self.counts.update(uses=1,cross=int(len(note["ref"]["segments"])>1))
            self.seen.add(uid)

    def summary(self):
        merged=sum(self.by_edition.values(),Counter())
        merged.update(self.uses)
        merged.update(assignments=sum(self.direct.values()),direct_positions=len(self.direct),
                      reused_positions=sum(n>1 for n in self.direct.values()))
        return dict(code=self.code,examples=synthetic(self.rc),counts=dict(self.counts),
                    distinct=len(self.seen),records=key(self.samples),basis=dict(merged),roles=dict(self.shared))
