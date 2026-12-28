"""Post-opening audit of verified lexicon coverage. No ranking, synonyms or index writes."""
from collections import Counter
from types import SimpleNamespace

from d2_dense import locked
from d2_discourse_plan import guarded
from d2_pool_trace import STUDIES
from d2_prefix import safe
from d2_unseen import BASE,shelf,key,valid,freeze


def match(index,conflicts,text,check):
    from catalog.services.retrieval.report_wiki import spelling_key
    # Reuse word-boundary rules, but do not mint source IDs for question text.
    view=SimpleNamespace(pages=[SimpleNamespace(number=1,text=text)],source={"edition":None},snapshot=None)
    hits=index.scan(view,check)["hits"]
    by_target={}
    ambiguous=False
    for k in hits:
        r=index.entries[k]
        term=spelling_key(r["term"])
        if term in conflicts:
            ambiguous=True
            continue
        by_target.setdefault((r["kind"],r["target"]),set()).add(term)
    return by_target,ambiguous


def study(check,store):
    items,access,current=shelf(check)
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.academic_links import vocabulary,MentionIndex
    from catalog.services.retrieval.report_wiki import ambiguous_forms
    allowed={i["edition"]:i for i in items}
    works={i["work"] for i in items}
    vocab=vocabulary(works)
    index=MentionIndex(vocab)
    conflicts=ambiguous_forms(index.entries)
    report={}
    seen=set()
    for folder,stamp in STUDIES.items():
        def read(name,sig):
            return locked(BASE/folder/(name+".json"),sig)
        score=read("scores",stamp)
        seal=read("seal",score["seal"])
        queries=read("queries",seal["questions"])
        origins=read("origins",read("plan",seal["plan"])["answers"])
        counts=Counter()
        for uid,pair in read("pairs",seal["pairs"]).items():
            current()
            q=queries[pair["question"]]
            valid(key(["trial-2",q])==pair["question"] and q not in seen,"query")
            seen.add(q)
            source=origins[uid]["line"]
            book=authorized_volume(allowed[source["edition"]],access,check,raw_only=True)
            sentence,=book.verify(source)
            segment,=source["segments"]
            page=book.pages[segment["page_number"]-1].text
            question,conflict=match(index,conflicts,q,check)
            row,_=match(index,conflicts,sentence,check)
            broad,_=match(index,conflicts,page,check)
            shared=question.keys()&row.keys()
            context=question.keys()&broad.keys()
            missing=not score["details"][uid]["question"]["C"]["pool"]
            counts.update(questions=1,query_object=bool(question),ambiguous_query=conflict,
                          source_object=bool(row),same_object=bool(shared),
                          same_spelling=any(question[k]&row[k] for k in shared),
                          alias_only=bool(shared) and not any(question[k]&row[k] for k in shared),
                          page_shared=bool(context),outside_pool=missing,
                          outside_pool_shared=missing and bool(shared),
                          outside_pool_page=missing and bool(context))
        report[folder]=dict(counts)
    current()
    valid(key(vocabulary(works))==key(vocab) and len(seen)==36,"changed")
    result=dict(lexicon=index.fingerprint,source=STUDIES,rows=report,
                kinds=dict(Counter(r["kind"] for r in index.entries.values())))
    print("coverage",freeze(BASE/"study-terms-1.json",result),result["kinds"],report)


if __name__=="__main__":
    safe(lambda:guarded("term-coverage",study))
