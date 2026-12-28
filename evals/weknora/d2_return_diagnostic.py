"""Post-opening source audit. Never changes the goal, ranking or paired score."""
from collections import defaultdict, Counter
from statistics import median
import re
import time

from d2_return_context import inputs, combined
from d2_return_sample import (guarded, safe, FOLDER, locked, shelf, key, valid, freeze,
                              prior, OPEN, CHANGE, TERM)
from d2_return_score import rank
from d2_unseen_score import contains

SCORE = "e84b9973c205478b0ab3f7bdc91ba6f3d4e5b912fe7924409db547f9c8cc25a6"


def choices(book, target, avoid, check):
    """Recreate the sampler's possible second sentences given its first sentence and name."""
    from catalog.services.intelligence_sentence_reading import sentence_rows
    ed = book.source["edition"]
    first = target["primary"]["line"]
    raw, = book.verify(first)
    n = first["segments"][0]["page_number"]
    name = target["term"]
    candidates, words = [], set()
    for p in book.pages:
        if p.number%16==1:
            check()
        if (ed,p.number) in avoid or p.number<6 or p.number*10>9*len(book.pages):
            continue
        for s in sentence_rows([(p.number,p.text)],max_chars=480):
            txt = s.text.strip()
            if not 38<=len(txt)<=210 or not txt.endswith(("。","。’","。”","？")):
                continue
            if OPEN.search(txt):
                words.update(TERM.findall(txt))
            if name in txt and abs(n-p.number)>=10 and raw!=txt and CHANGE.search(txt):
                candidates.append((p.number,s.start+len(s.text)-len(s.text.lstrip()),txt))
    pattern = re.compile("(?=("+"|".join(sorted(words,key=lambda k:(-len(k),k)))+"))")
    options = []
    for pg,off,line in candidates:
        if name in {m[1] for m in pattern.finditer(line)}:
            a = off+line.index(name)
            options.append(book.evidence([(pg,a,a+len(name))]))
    valid(target["related"]["passage"] in options,"sampler_drift")
    return options


def ready(book, target, check, generation, allowed, statuses):
    """Require an actually rebound, keyword- and vector-ready discovery window."""
    from research_tasks import documents
    from matched_shelf import verified
    proof = target["passage"]
    text, = book.verify(proof)
    seg, = proof["segments"]
    page = book.pages[seg["page_number"]-1]
    wider = page.text[max(0,seg["start"]-10):seg["end"]+10]
    qs = documents(generation,allowed[proof["edition"]]).filter(vector_ready=True)
    for phrase in dict.fromkeys([wider,text]):
        check()
        ids = qs.filter(text__contains=phrase).order_by("pk").values_list("pk",flat=True)
        for start in range(0,ids.count(),32):
            refs = verified(generation,[str(i) for i in ids[start:start+32]],statuses,allowed,check)
            if any(contains(r,proof) for r in refs.values()):
                return True
    return False


def compare(rows, extra, target, options):
    result = Counter()
    left,right = rows[:6],rows[:3]+extra
    for part,source in (("p",target["primary"]["passage"]),("line",target["primary"]["line"]),
                        ("r",target["related"]["passage"]),("rline",target["related"]["line"])):
        before,after = bool(rank(left,source)),bool(rank(right,source))
        result.update({part+"6":before,part+"plus":after,part+"gain":after and not before,
                       part+"loss":before and not after})
    for suffix,group in (("6",left),("plus",right),("20",rows)):
        any_other = any(rank(group,p) for p in options)
        result.update({"option"+suffix:any_other,
                       "anypair"+suffix:any_other and bool(rank(group,target["primary"]["passage"]))})
    return result


def run(check,store):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval import argument_return as ar
    score = locked(FOLDER/"scores.json",SCORE)
    supplement = locked(FOLDER/"supplement.json",score["input"])
    data,http,entries,queries = inputs(check,supplement["online"])
    plan = locked(FOLDER/"plan.json",data["plan"])
    pairs = locked(FOLDER/"pairs.json",data["pairs"])
    origins = locked(FOLDER/"answers.json",plan["answers"])
    items,statuses,current = shelf(check)
    allowed = {v["edition"]:v for v in items}
    _,avoid = prior()
    avoid.update((items[34]["edition"],n) for n in range(35,47))
    valid(key(sorted(avoid))==plan["avoid"],"changed_exclusions")
    stats = {name:defaultdict(Counter) for name in ("all","no8")}
    flags,counts,trace = Counter(),[],{}
    for i,(uid,qid) in enumerate(pairs.items(),1):
        current()
        target = origins[uid]
        ed = target["primary"]["line"]["edition"]
        item = allowed[ed]
        book = authorized_volume(item,statuses,check,raw_only=True)
        options = choices(book,target,avoid,check)
        counts.append(len(options))
        marks = {}
        for part in ("primary","related"):
            proof = target[part]["passage"]
            seg, = proof["segments"]
            pg = book.pages[seg["page_number"]-1]
            found = [r for r in ar.scan((pg.number,pg.key,pg.text,pg.checksum),item,[target["term"]],set())
                     if r["start"]<=seg["start"] and r["end"]>=seg["end"]]
            marks.update({part+"_ready":ready(book,target[part],check,g,allowed,statuses),
                          part+"_scan":bool(found),part+"_cue":any(ar.cues.ROLES[j] in ar.ROLES["limits"]
                          for r in found for j,_,_ in r["marks"])})
        flags.update(marks)
        row,_ = combined(store,qid,http,entries)
        handle,stamp = supplement["entries"][qid]
        v = store.get(handle)
        valid(key(v)==stamp and v["query"]==qid and v["seal"]==supplement["seal"],"extra")
        copy = score["trace"][qid]["copy"]
        trace[qid] = dict(options=len(options),flags=marks)
        for arm,order in row["arms"].items():
            rows = [row["refs"][d] for d in order]
            extra = []
            for r in v["extra"][arm]:
                line = r["line"]
                extra.append(dict(edition=line["edition"],revision=line["rev"],asset=line["asset"],
                                  segments=line["segments"]))
            result = compare(rows,extra,target,options)
            known = score["trace"][qid]["arms"][arm]
            valid(all(result[k]==known[k] for k in ("p6","pplus","r6","rplus")),"score_drift")
            for part in ("p","r"):
                if part+"raw" in known:
                    steps = [known[part+stage] for stage in ("raw","pool","20","6")]
                    result[part+"route_"+"".join(map(str,steps))]+=1
            stats["all"][arm].update(result)
            if not copy:
                stats["no8"][arm].update(result)
        del book
        if not i%4:
            print("checked",i,flush=True)
            time.sleep(.4)
    current()
    summary = dict(min=min(counts),med=median(counts),max=max(counts),multi=sum(c>1 for c in counts))
    report = dict(exploratory=True,scores=SCORE,stats=stats,flags=flags,options=summary,trace=trace)
    print("diagnostic",freeze(FOLDER/"diagnostic.json",report),dict(flags),summary,flush=True)


if __name__=="__main__":
    safe(lambda:guarded("return-diagnostic",run))
