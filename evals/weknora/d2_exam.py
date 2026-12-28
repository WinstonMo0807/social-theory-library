"""Freeze new questions before scoring. Human judgments never derive from the expected title."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from deep_read import BASE, ROOT, SHA, SHELF
from pressure_guard import TrialGuard

HISTORY=ROOT/"theory-wiki-20261224"
MIX=dict(理论原话=8,概念辨析=6,理论限定=6,全书论证=6,学术对话=4,学术史=4,研究方法=2,经验描述=2,缺证核查=2)


def canonical(s):
    return re.sub(r"[\W_]","",s).casefold()


def fingerprint(v):
    return sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def freeze(path,content):
    raw=json.dumps(content,ensure_ascii=False,sort_keys=True).encode()
    if not path.exists():
        with path.open("xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
    if path.is_symlink() or path.read_bytes()!=raw:
        raise RuntimeError("sealed study differs")
    return sha256(raw).hexdigest()


def prepare(text,prior,items):
    counts=Counter()
    queries,review={},{}
    existing={canonical(q) for q in prior}
    for row in text.splitlines():
        category,targets,q=row.split("\t")
        key=fingerprint(["academic-v1",q])
        if len(canonical(q))<10 or canonical(q) in existing:
            raise ValueError("duplicate or short prompt")
        existing.add(canonical(q))
        counts[category]+=1
        indices=[] if targets=="-" else [int(i)-1 for i in targets.split(",")]
        if ((category=="缺证核查")!= (not indices) or len(indices)>2 or len(indices)!=len(set(indices))
            or any(i<0 or i>=len(items) for i in indices)):
            raise ValueError("bad target")
        queries[key]=q
        review[key]=dict(category=category,catalogue_hypotheses=[items[i]["work"] for i in indices],
            status="unjudged",human_grades=None)
    if counts!=MIX:
        raise ValueError("unexpected distribution")
    return queries,review


def build(guard):
    from readonly import g
    from research_tasks import check_scope
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.academic_reading import authorized_volume, ensure
    from theory_jobs import Archive
    raw=SHELF.read_bytes()
    shelf=json.loads(raw)
    ensure(sha256(raw).hexdigest()==SHA and str(g.pk)==shelf["generation"],"scope_changed")
    items=shelf["items"]
    statuses=viewer_access_statuses(authenticated=True)
    check_scope(g,statuses,items)
    prior=[]
    for name in ("exam","origin-exam","reader-exam"):
        prior.extend(json.loads((HISTORY/(name+".json")).read_bytes()).values())
    ensure(len(prior)==91,"history_size")
    queries,review=prepare((BASE/"academic-v1.tsv").read_text(),prior,items)
    observed=[canonical(q) for q in [*prior,*queries.values()]]
    controls,answers={},{}
    with Archive(BASE/"artifacts") as store:
        for i,item in enumerate(items):
            guard()
            book=authorized_volume(item,statuses,guard)
            # Exact location controls are separate from the theory track. Do not select
            # via a retrieval winner, lexical expansion, existing D2 lead or model grade.
            options=[]
            for page in book.pages:
                if page.number<max(4,len(book.pages)//8):
                    continue
                for hit in re.finditer(r"[\u3400-\u9fff]{16,}",page.text):
                    pos=hit.start()+(len(hit[0])-16)//2
                    question=page.text[pos:pos+16]
                    if len(set(question))<9:
                        continue
                    weight=fingerprint(["d2-location-v1",item["edition"],page.number,pos])
                    options.append((weight,page.number,pos,question))
            for key,n,a,q in sorted(options):
                if any(q in t for t in observed) or q in controls.values():
                    continue
                controls[key]=q
                answers[key]=book.evidence([(n,a,a+16)])
                break
            ensure(len(controls)==i+1,"no_new_literal")
            if (i+1)%5==0:
                check_scope(g,statuses,items)
        check_scope(g,statuses,items)
        seal=dict(scope=SHA,development="author_composed",prior=len(prior),mix=MIX,
            questions=freeze(BASE/"questions-v1.json",queries),review=freeze(BASE/"review-v1.json",review),
            location=freeze(BASE/"location-v1.json",controls),references=freeze(BASE/"location-key-v1.json",answers))
        print(dict(seal=freeze(BASE/"study-v1.json",seal),academic=len(queries),location=len(controls),
                   proposals_only=True,human_judged=0))


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"d2-exam") as guard:
        build(guard.check)
