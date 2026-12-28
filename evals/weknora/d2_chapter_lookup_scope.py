"""Real passage controls for outline and alternate-edition branches absent from the draft pilot.

These checks use the original sentences themselves. No synthetic model answers, extra
notebook nodes or inferred scholarly relations enter the catalogue.
"""
from collections import Counter,defaultdict
from pathlib import Path
from time import time_ns
from types import SimpleNamespace

from d2_chapter_lookups import BASE,SHELF,LOG,STAGING,desk,fetch,guarded,key,safe,sha,shelf,valid,volume
from d2_ordered_units import current_reading
from d2_exam import freeze


def run(check,store):
    from catalog.services.retrieval import chapter_lookups as look
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","database")
    latest=desk.last(BASE/LOG)
    report=fetch(store,latest["checkpoint"])
    valid(report["inputs"]["shelf"]==SHELF and report["inputs"]["candidate"]==desk.last(BASE/STAGING)["checkpoint"]
          and report["inputs"]["code"][0]==sha(Path(look.__file__)),"outdated")
    items,access,stable=shelf(check)
    head=desk.last(BASE/"ordered.status.jsonl")
    source,_=current_reading(store,head["checkpoint"])
    valid(len(items)==58 and {i["edition"] for i in items}==report["books"].keys(),"scope")
    copies=defaultdict(list)
    total=Counter()
    signatures=[]
    def sample(book,plan,queue,atlas,homes,r):
        rows=look.rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
        title=atlas["runs"][r]["title"]
        if title:
            book.verify(title)
            heading,=title["segments"]
        for i,row in enumerate(rows):
            text="".join(book.verify(row.proof))
            cut=0
            if title:
                first=row.proof["segments"][0]
                if first["page_id"]==heading["page_id"]:
                    cut=max(0,heading["end"]-first["start"])
            if not any(c.isalpha() for c in text[cut:]):
                continue
            # An OCR sentence can begin with the title and continue into the first paragraph.
            proof=look.narrow(book,row.proof,cut,len(text)) if cut else row.proof
            total.update(after_title_cut=int(bool(cut)))
            return SimpleNamespace(book=book,run=r,chapter=homes[r],record=dict(start=i,stop=i+1),
                                   ref=proof,number=i)
    def examine(a,b,expected):
        for left,right in ((a,b),(b,a)):
            check()
            valid(look.location(left,right.book,right.run,right.chapter,right.number)==expected,"wrong_kind")
            valid(look.location(left,left.book,left.run,left.chapter,left.number) is None,"self_match")
            valid(left.book.verify(left.ref) and right.book.verify(right.ref),"no_text")
            valid(left.ref["id"]!=right.ref["id"],"duplicate")
            if expected=="edition":
                try:
                    left.book.verify(right.ref)
                except ValueError:
                    total.update(wrong_revision_rejected=1)
                else:
                    raise ValueError("leaked_edition")
            signatures.append(key([expected,left.book.snapshot,left.ref["id"],right.book.snapshot,right.ref["id"]]))
            total[expected+"_directions"]+=1
    for i,item in enumerate(items,1):
        stable()
        ed=item["edition"]
        other=sum(x["work"]==item["work"] for x in items)>1
        queue=fetch(store,source["index"][ed]["queue"])
        atlas=fetch(store,queue["atlas"])
        homes=look.homes(atlas,queue)
        chapters=[c for r,c in homes.items() if r==c["root"] and len(c["runs"])>1]
        total.update(books=1,with_sections=len(chapters))
        if not other and not chapters:
            continue
        book,plan=volume(item,access,store,check,stable)
        valid(queue["snapshot"]==book.snapshot==report["books"][ed]["snapshot"],"changed_book")
        samples={}
        def point(r):
            if r not in samples:
                samples[r]=sample(book,plan,queue,atlas,homes,r)
            return samples[r]
        for chapter in chapters:
            valid(chapter["kind"]=="chapter","not_chapter")
            points=[v for r in chapter["runs"] if (v:=point(r)) is not None]
            total.update(runs=len(chapter["runs"]),sampled=len(points),empty=len(chapter["runs"])-len(points))
            if len(points)<2:
                total.update(no_second_text=1)
                continue
            total.update(tested_chapters=1,with_flags=int(bool(chapter["flags"])))
            for a,b in zip(points,points[1:]):
                valid(atlas["runs"][b.run]["kind"]=="section" and a.ref["segments"][-1]["page_number"]
                      <=b.ref["segments"][0]["page_number"],"order")
                examine(a,b,"section")
                total.update(skipped_empty=int(b.run-a.run>1))
        if other:
            first=next((v for r in homes if homes[r]["kind"]=="chapter" and (v:=point(r)) is not None),None)
            if first is None:
                first=next(v for r in homes if (v:=point(r)) is not None)
            copies[item["work"]].append(first)
        print("through",i,"chapters",total["tested_chapters"],flush=True)
    for pair in copies.values():
        a,b=pair
        valid(a.book.source["edition"]!=b.book.source["edition"] and
              a.book.source["work"]==b.book.source["work"],"wrong_work")
        examine(a,b,"edition")
    stable()
    valid(len(copies)==1 and len(signatures)==len(set(signatures)) and
          total["tested_chapters"]+total["no_second_text"]==total["with_sections"] and
          desk.last(BASE/LOG)==latest and desk.last(BASE/"ordered.status.jsonl")==head,"changed")
    doc=dict(lookup=latest["checkpoint"],scope=key(signatures),protocol=sha(Path(__file__)),
             status="location_controls_only",counts=dict(total),semantic_evaluation=None)
    out=BASE/f"chapter-lookup-scope-{time_ns()}.json"
    print(out.name,freeze(out,doc),dict(total))


if __name__=="__main__":
    safe(lambda:guarded("lookup-section-controls",run))
