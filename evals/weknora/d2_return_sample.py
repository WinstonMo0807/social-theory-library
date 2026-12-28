"""Sealed two-location study. No ranking inputs, previous scores, or model-written answers."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import time

from d2_hint_sample import history, previous, FOLDER as SIX
from d2_discourse_plan import guarded, MODEL
from d2_prefix import safe
from d2_dense import locked
from d2_unseen import BASE, ST, SHA, STUDY, canonical, read_locked, key, sha, shelf, freeze, valid, desk

FOLDER = BASE/"return-study-1"
SIXTH = "416cf0ad879cae8b9007e499a3c0ffdf6cfa90d1c8c362e59cf454fc190539ef"
TERM = re.compile(r"[“‘「『]([一-鿿]{3,7})[”’」』]")
OPEN = re.compile(r"是指|意味着|称为|称之|所谓|定义|意指|认为|理解|概念|区分|解释|理论|不同|关系|意义|来说|问题|原因|可以|主张")
CHANGE = re.compile(r"然而|不过|但是|并不|未必|不能|不一定|相反|只有|除非|条件|前提|局限|批评|质疑|反对|忽略|如果|尽管|仍然|一方面")
LIMIT = 24


def prior():
    import blind_review
    _, qs = history()
    sixth = locked(SIX/"questions.lock.json",SIXTH)
    qs.extend(canonical(q) for q in locked(SIX/"queries.json",sixth["questions"]).values())
    valid(len(qs)==275,"history_changed")
    old = {(r["edition"], n) for _,r in blind_review.load_queue() for n,_,_ in r["segments"]}
    for path,meta in [*previous(),(SIX,sixth)]:
        origins = locked(path/"origins.json",locked(path/"plan.json",meta["plan"])["answers"])
        for r in origins.values():
            old.update((r["line"]["edition"],s["page_number"]) for s in r["line"]["segments"])
    study = read_locked("study-v1.json", STUDY)
    for ref in read_locked("location-key-v1.json",study["references"]).values():
        old.update((ref["edition"],s["page_number"]) for s in ref["segments"])
    return qs,{(ed,i) for ed,n in old for i in (n-1,n,n+1)}


def candidates(book, avoid, check):
    from catalog.services.intelligence_sentence_reading import sentence_rows
    primary, related = defaultdict(list), []
    for p in book.pages:
        if p.number%16==1:
            check()
        if ((book.source["edition"],p.number) in avoid or p.number<6 or
                p.number*10>9*len(book.pages)):
            continue
        for s in sentence_rows([(p.number,p.text)],max_chars=480):
            txt = s.text.strip()
            if not 38<=len(txt)<=210 or not txt.endswith(("。","。’","。”","？")):
                continue
            start = s.start+len(s.text)-len(s.text.lstrip())
            record = p.number,start,txt
            if OPEN.search(txt):
                for name in set(TERM.findall(txt)):
                    primary[name].append(record)
            if CHANGE.search(txt):
                related.append(record)
    # Match raw, unnormalized forms. No vocabulary, cue index or retrieved candidates.
    if not primary:
        return
    found = defaultdict(list)
    terms = re.compile("(?=("+"|".join(sorted(primary,key=lambda k:(-len(k),k)))+"))")
    for record in related:
        for name in {m[1] for m in terms.finditer(record[2])}:
            found[name].append(record)
    for name in sorted(found):
        options = []
        for a in primary[name]:
            for b in found[name]:
                if abs(a[0]-b[0])>=10 and a[2]!=b[2]:
                    options.append((key(["two-place",book.snapshot,name,a[0],a[1],b[0],b[1]]),a,b))
        if options:
            uid,a,b = min(options)
            def refs(rec):
                n,offset,text = rec
                start = offset+text.index(name)
                return dict(line=book.evidence([(n,offset,offset+len(text))]),
                            passage=book.evidence([(n,start,start+len(name))]))
            yield uid,dict(term=name,primary=refs(a),related=refs(b))


def select(check,store):
    from catalog.services.academic_reading import authorized_volume
    items,statuses,current = shelf(check)
    qs, avoid = prior()
    avoid.update((items[34]["edition"],n) for n in range(35,47))
    pool = {}
    for n,item in enumerate(items,1):
        current()
        book = authorized_volume(item,statuses,check,raw_only=True)
        pool.update(candidates(book,avoid,check))
        del book
        if not n%10:
            print("books",n,"options",len(pool),flush=True)
            time.sleep(.3)
    selected = {}
    counts = Counter()
    pages,terms = set(),set()
    work = lambda r:r["primary"]["line"]["work"]
    print("eligible",len(pool),len({work(r) for r in pool.values()}),flush=True)
    for cap in (1,2):
        for uid,record in sorted(pool.items()):
            used = {record[k]["line"]["segments"][0]["page_id"] for k in ("primary","related")}
            if (counts[work(record)]>=cap or record["term"] in terms or pages & used or
                    len(selected)>=LIMIT):
                continue
            pages.update(used)
            counts[work(record)]+=1
            terms.add(record["term"])
            selected[uid] = record
    valid(len(selected)==LIMIT and len(pages)==2*LIMIT,"too_few_sources")
    current()
    public = {k:dict(term=v["term"],primary=v["primary"]) for k,v in selected.items()}
    plan = dict(code=sha(Path(__file__)),scope=SHA,prior=key(sorted(qs)),avoid=key(sorted(avoid)),
                first=freeze(FOLDER/"first.json",public),answers=freeze(FOLDER/"answers.json",selected),
                model=MODEL,works=len(counts),human=False,exclusions_after_retrieval=0,
                target="exact offsets of repeated form, also whole sentence, no semantic gold")
    print("plan",freeze(FOLDER/"plan.json",plan),"works",len(counts),flush=True)


if __name__=="__main__":
    FOLDER.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(FOLDER)
    safe(lambda:guarded("return-select",select))
