"""Predeclared multi-sentence control. Same prompt and grammar, visible choices only."""
import argparse
from collections import Counter
from pathlib import Path

from d2_dense import locked
from d2_discourse_plan import MODEL, PILOT, ROOT, guarded, pilot_part
from d2_discourse import Reader
from d2_prefix import safe
from d2_unseen import key, valid, freeze, shelf, sha
from d2_work import volume

PILOT_PIN="b440881cddff2ec436d18c8d63c774f233c491165cc3b707794531a534e8afad"


def examples():
    return [
        ("我认为，技术进步未能缩小职业差异。","作者","否定"),
        ("学者周禾写道：“市镇的边界在变化。”","被引学者","肯定"),
        ("受访者赵平告诉我：“最近我参加了村里的议事会。”","受访者","肯定"),
        ("We contend that migration does not reduce dependence on kin.","作者","否定"),
        ("学者周禾写道：“市镇的边界并未变化。”","被引学者","否定"),
        ("We contend that migration reduces dependence on kin.","作者","肯定"),
        ("我认为，技术进步缩小了职业差异。","作者","肯定"),
        ("受访者赵平告诉我：“最近我没有参加村里的议事会。”","受访者","否定")]


def display(dr,section,visible):
    if not visible:
        return section
    schema=next(iter(dr.schema(section)["properties"].values()))["properties"]
    choices={k:f["enum"] if "enum" in f else f["items"]["enum"]
             for k,f in schema.items() if k!="理由"}
    return dict(可选值=choices,**section)


def request(reader,dr,section,source,scope,visible,original=None):
    body=display(dr,section,visible)
    shape=dr.schema(section)
    handle=original or key(["multi-1",MODEL,source,dr.PROMPT,body,shape])
    answer=reader.ask("multi-choices",handle,dr.PROMPT,body,shape,scope)
    valid(answer,"unfinished")
    response=dr.quarantine(section,answer)
    labels=[response["reply"][str(k)] for k,_,_ in section["focus"]]
    return [handle,key(answer)],labels


def describe(rows):
    return dict(n=len(rows),unknown_voice=sum(v["声音"]=="未明" for v in rows),
                unknown_polarity=sum(v["极性"]=="未明" for v in rows),
                functions=dict(Counter(k for r in rows for k in r["功能"])))


def synthetic(reader,dr):
    rows=examples()
    out={}
    for reverse in [False,True]:
        seq=rows[::-1] if reverse else rows
        packet=dict(before="",after="",focus=[[i,1,text] for i,(text,_,_) in enumerate(seq,1)])
        for visible in [reverse,not reverse]:
            handle,labels=request(reader,dr,packet,"control",reader.check,visible)
            flags=[]
            for row,(_,voice,polarity) in zip(labels,seq,strict=True):
                flags.append([row["声音"]==voice,row["极性"]==polarity])
            item=dict(voice=sum(a for a,b in flags),polarity=sum(b for a,b in flags),
                      joint=sum(a and b for a,b in flags),**describe(labels))
            out[str(int(visible))+str(int(reverse))]=[handle,item,labels[::-1] if reverse else labels]
    for visible in ["0","1"]:
        forward=out[visible+"0"][2]
        backward=out[visible+"1"][2]
        stable=sum(all(a[k]==b[k] for k in ("声音","极性")) for a,b in zip(forward,backward,strict=True))
        print("visible",visible,"stable",stable,[out[visible+i][1] for i in ["0","1"]])
    return out


def sample(reader,dr):
    items,access,scope=shelf(reader.check)
    saved=locked(ROOT/"pilot.json",PILOT_PIN)
    plan=locked(ROOT/"plan.json",saved["plan"])
    labels=[[],[]]
    entries=[]
    for n in PILOT:
        book,parts=volume(items[n-1],access,reader.store,reader.check,scope)
        i=next(r[1] for r in saved["receipts"] if r[0]==n)
        section=pilot_part(dr,reader.store,plan,n,book,parts,i)[0]
        handle=dr.identity(section,book,parts["parts"][i],MODEL)
        valid(reader.store.get(handle) is not None,"missing prior")
        for v in (0,1):
            entry,rows=request(reader,dr,section,handle,scope,v,None if v else handle)
            entries.append(entry)
            labels[v].extend(rows)
        scope()
    summary=[describe(rows) for rows in labels]
    print("book slots, no semantic grades",summary)
    return dict(entries=entries,summary=summary,review=None)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("--verify",action="store_true")
    args=cli.parse_args()
    def execute(check,store):
        from catalog.services.retrieval import discourse_reading as dr
        protocol=dict(study=PILOT_PIN,code=sha(Path(__file__)),source=sha(Path(dr.__file__)),
                      model=MODEL,cases=key(examples()),titles=list(PILOT))
        print("plan",freeze(ROOT/"multi-plan.json",protocol),flush=True)
        reader=Reader(check,store,0 if args.verify else 2)
        try:
            result=dict(protocol=protocol,controls=synthetic(reader,dr),sample=sample(reader,dr))
            check()
            print("multi",freeze(ROOT/"multi.json",result))
        finally:
            reader.finish()
    guarded("multi-choices",execute)


if __name__=="__main__":
    safe(main)
