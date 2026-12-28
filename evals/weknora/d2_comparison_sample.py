"""Two explicitly requested discussions. No retrieval results or prior answer grades at sampling."""
from collections import Counter,defaultdict
from itertools import combinations
from pathlib import Path
import time

from d2_return_sample import (BASE, ST, SHA, OPEN, CHANGE, TERM, MODEL, key, sha, prior,
                              canonical, FOLDER as SEVEN, guarded, safe, shelf, valid,
                              locked, freeze, desk)

FOLDER = BASE/"comparison-1"
SEVENTH = "ef749ed81e143a3b1576cf2ca13518df9a55c6c73bd4e3a13d2cfd382b7e08b1"


def history(items):
    qs,avoid = prior()
    seventh = locked(SEVEN/"questions.lock.json",SEVENTH)
    qs.extend(canonical(v) for v in locked(SEVEN/"queries.json",seventh["questions"]).values())
    plan = locked(SEVEN/"plan.json",seventh["plan"])
    used = set()
    for answer in locked(SEVEN/"answers.json",plan["answers"]).values():
        used.add(answer["term"])
        for part in ("primary","related"):
            line = answer[part]["line"]
            n = line["segments"][0]["page_number"]
            avoid.update((line["edition"],i) for i in (n-1,n,n+1))
    avoid.update((items[34]["edition"],n) for n in range(35,47))
    valid(len(qs)==299 and len(used)==24,"old_studies")
    return qs,avoid,used


def sources(book,avoid,used,check):
    from catalog.services.intelligence_sentence_reading import sentence_rows
    for page in book.pages:
        n = page.number
        if n%16==1:
            check()
        if n<6 or n*10>len(book.pages)*9 or (book.source["edition"],n) in avoid:
            continue
        for s in sentence_rows([(n,page.text)],max_chars=480):
            t = s.text.strip()
            if not 38<=len(t)<=190 or not t.endswith(("。","。’","。”","？")):
                continue
            if not (OPEN.search(t) or CHANGE.search(t)):
                continue
            start = s.start+len(s.text)-len(s.text.lstrip())
            for word in sorted(set(TERM.findall(t))-used):
                a = start+t.index(word)
                yield word,dict(line=book.evidence([(n,start,start+len(t))]),
                                passage=book.evidence([(n,a,a+len(word))]),text=key(canonical(t)))


def select(check,store):
    from catalog.services.academic_reading import authorized_volume
    items,statuses,current = shelf(check)
    qs,avoid,old = history(items)
    terms = defaultdict(list)
    for j,item in enumerate(items,1):
        current()
        book = authorized_volume(item,statuses,check,raw_only=True)
        for word,ref in sources(book,avoid,old,check):
            terms[word].append(ref)
        del book
        if j%10==0:
            print("books",j,flush=True)
            time.sleep(.35)
    pool = defaultdict(list)
    def seg(r):
        return r["line"]["segments"][0]
    for j,(word,refs) in enumerate(sorted(terms.items())):
        if j%32==0:
            check()
        best = {}
        for a,b in combinations(refs,2):
            if a["text"]==b["text"]:
                continue
            if a["line"]["work"]!=b["line"]["work"]:
                kind = "across"
            elif (a["line"]["edition"]==b["line"]["edition"] and
                    abs(seg(a)["page_number"]-seg(b)["page_number"])>=10):
                kind = "within"
            else:
                continue
            uid = key(["dual-origin",word,a["line"]["id"],b["line"]["id"]])
            if kind not in best or uid<best[kind][0]:
                left,right = (a,b) if int(uid[-1],16)%2 else (b,a)
                best[kind] = (uid,dict(kind=kind,term=word,primary=left,related=right))
        for k,v in best.items():
            pool[k].append(v)
    counts,works = Counter(),Counter()
    words,pages,chosen = set(),set(),{}
    print("different_terms",{k:len(v) for k,v in pool.items()},flush=True)
    for kind in sorted(("within","across"),key=lambda k:len(pool[k])):
        for cap in (1,2,3):
            for uid,r in sorted(pool[kind]):
                if counts[kind]>=12:
                    break
                names = {r[part]["line"]["work"] for part in ("primary","related")}
                ids = {seg(r[part])["page_id"] for part in ("primary","related")}
                if r["term"] in words or ids&pages or any(works[k]>=cap for k in names):
                    continue
                words.add(r["term"])
                works.update(names)
                pages.update(ids)
                counts[kind]+=1
                chosen[uid]=r
    valid(counts=={"within":12,"across":12} and len(pages)==48,"short_scope")
    current()
    plan = dict(code=sha(Path(__file__)),scope=SHA,questions=key(sorted(qs)),avoid=key(sorted(avoid)),
                answers=freeze(FOLDER/"answers.json",chosen),model=MODEL,counts=dict(counts),
                works=len(works),unique_terms=len(words),previous=SEVENTH,human=False)
    print("plan",freeze(FOLDER/"plan.json",plan),"works",len(works),dict(counts),flush=True)


if __name__=="__main__":
    FOLDER.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(FOLDER)
    safe(lambda:guarded("comparison-sample",select))
