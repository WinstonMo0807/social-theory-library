"""Additional sensitivity check on opened results. Does not change either study's denominator."""
from collections import Counter,defaultdict
import sys

from d2_hint_sample import BASE,SCORES,canonical
from d2_unseen import shelf,valid,freeze
from d2_dense import locked
from d2_discourse_plan import guarded
from d2_prefix import safe


def measure(check,store):
    from catalog.services.academic_reading import authorized_volume
    items,statuses,current=shelf(check)
    allowed={v["edition"]:v for v in items}
    for index,folder in enumerate(("titles-1","separate-cue-1")):
        d=BASE/folder
        if index==0:
            scores=locked(d/"scores.json",SCORES)
            protocol=locked(d/"seal-v2.json",locked(d/"live.json",scores["live"])["seal"])
            lock=locked(d/"questions.lock.json",protocol["lock"])
        else:
            scores=locked(d/"score.json",sys.argv[1])
            protocol=locked(d/"protocol-v2.json",locked(d/"results.json",scores["results"])["seal"])
            lock=locked(d/"questions.lock.json",protocol["receipt"])
        plan=locked(d/"plan.json",lock["plan"])
        targets=locked(d/"origins.json",plan["answers"])
        qs=locked(d/"queries.json",lock["questions"])
        pairs=locked(d/"pairs.json",lock["pairs"])
        totals=defaultdict(lambda:defaultdict(Counter))
        count=Counter()
        for uid,source in targets.items():
            current()
            it=allowed[source["line"]["edition"]]
            book=authorized_volume(it,statuses,check,raw_only=True)
            line,=book.verify(source["line"])
            target,=book.verify(source["passage"])
            q=canonical(qs[pairs[uid]["plain"]])
            copied=any(q[j:j+8] in canonical(line) for j in range(len(q)-7))
            count["overlap_8"]+=copied
            count["target"]+=target in q
            for segment,include in (("all",True),("without_target",target not in q),("short",not copied)):
                if not include:
                    continue
                count[segment]+=1
                for mode in (("plain","title") if not index else ("plain",)):
                    qid=pairs[uid][mode]
                    detail=(scores["detail"] if index else scores["details"])[qid]
                    for arm,v in detail.items():
                        totals[segment][mode+"_"+arm].update(v)
        current()
        valid(count["all"]==12,"partial")
        stamp=freeze(d/"overlap-audit.json",dict(score=sys.argv[1] if index else SCORES,counts=count,totals=totals))
        print(folder,stamp,dict(count),flush=True)
        for group in (["short"] if not index else ["short","without_target"]):
            print(group,{name:[r[k] for k in ("first","top3","top20","whole")] for name,r in totals[group].items()},
                  flush=True)


if __name__=="__main__":
    safe(lambda:guarded("overlap",measure))
