"""Read complete contiguous windows on the local machine. No live knowledge writes."""
import argparse
from collections import Counter
from pathlib import Path

from d2_choice_run import BriefLocal, Serial, cooldown, resident
from d2_dense import locked
from d2_discourse_plan import MODEL, PILOT, ROOT, guarded, pilot_part
from d2_prefix import safe
from d2_unseen import key, sha, valid, freeze, shelf
from d2_work import volume


def controls():
    # Independent, invented minimal pairs. No expected field in requests.
    return [("我主张，职业声望取决于教育程度。","作者","肯定"),
            ("我主张，职业声望不取决于教育程度。","作者","否定"),
            ("学者林禾指出，地租能够解释迁移。","被引学者","肯定"),
            ("学者林禾指出，地租不能解释迁移。","被引学者","否定"),
            ("受访者答道：“每次会议我都参加。”","受访者","肯定"),
            ("受访者答道：“我从未参加过会议。”","受访者","否定"),
            ("I argue that status determines the choice of a partner.","作者","肯定"),
            ("I argue that status does not determine the choice of a partner.","作者","否定")]


class Reader(Serial):
    def __init__(self,check,store,batches):
        if batches:
            super().__init__(check,store,batches)
            valid(self.identity==MODEL,"changed model")
        else:
            self.model=None
            self.identity=MODEL
            self.store,self.check,self.maximum,self.calls,self.usage=store,check,0,0,Counter()

    def ask(self,job,handle,prompt,body,schema,scope,limit=850):
        from deep_jobs import start_model
        from resource_cycle import inactive
        scope()
        record=self.store.get(handle)
        signature=key([MODEL,prompt,body,schema,limit])
        if record is None:
            if self.calls>=self.maximum:
                return None
            if not self.calls%4:
                self.close()
                cooldown(self.check,lambda:not resident(self.check))
                valid(inactive(),"concurrent service")
                self.model=start_model(self.check,self.store,ROOT)
                valid(self.model.digest==MODEL and not resident(self.check),"changed runtime")
            def inference():
                scope()
                valid(inactive(),"concurrent service")
                local=BriefLocal(self.model)
                budget=getattr(self,"chapter_budget",None)
                if budget is not None:
                    local.http=budget.monitor(local.http,self.calls,self.check)
                raw=local.generate(prompt,body,schema,limit)
                return dict(model=MODEL,input=handle,request=signature,reply=raw)
            self.calls+=1
            record=self.store.step(job,handle,inference,scope)
            print("calls",self.calls,flush=True)
        valid(record["model"]==MODEL and record["input"]==handle and
              record["request"]==signature,"stale answer")
        scope()
        return record

    def finish(self):
        had_model=self.model is not None
        self.close()
        print("usage",dict(self.usage),flush=True)
        if had_model:
            cooldown(self.check,lambda:not resident(self.check))


def control(reader):
    from catalog.services.retrieval import discourse_reading as dr
    result=[]
    for rows in (controls(),controls()[::-1]):
        body=dict(before="",after="",focus=[[i,1,s] for i,(s,_,_) in enumerate(rows,1)])
        handle=key(["contrast",MODEL,dr.PROMPT,body,dr.schema(body)])
        answer=reader.ask("discourse-control",handle,dr.PROMPT,body,dr.schema(body),reader.check)
        valid(answer,"missing control")
        labels=dr.validate(body,answer["reply"])
        stats=Counter()
        for i,(_,voice,polarity) in enumerate(rows,1):
            a=labels[str(i)]["声音"]==voice
            b=labels[str(i)]["极性"]==polarity
            stats.update(voice=a,polarity=b,joint=a and b)
        result.append(dict(handle=handle,digest=key(answer),stats=dict(stats)))
    print("controls", [row["stats"] for row in result],freeze(ROOT/"controls.json",result),flush=True)


def names(entries):
    from catalog.services.retrieval.report_wiki import spelling_key,ambiguous_forms
    conflicts=ambiguous_forms({r["key"]:r for r in entries})
    return sorted({r["term"] for r in entries if r["kind"]=="person" and
                   spelling_key(r["term"]) not in conflicts})


def validate_graph(dr,book,readings,check):
    graph=dr.project(book,readings)
    valid(len(graph.nodes)==2*sum(len(r["records"]) for r in readings),"lost links")
    units=graph.collection(kind="discourse")
    edges=graph.collection(kind="relation")
    stats=Counter(sentences=len(units),relations=len(edges),wiki_blocks=len(graph.collection(kind="wiki_block")),
                  flagged=sum(bool(r["review_flags"]) for r in units),
                  unresolved=sum(len(r["unresolved"]) for r in readings))
    for i,r in enumerate(units+edges):
        if i%8==0:
            check()
        source=r["proof"] if r["kind"]=="discourse" else r["id"]
        affected=graph.affected([source])
        rebuilt=dr.project(book,readings,withdrawn=[source])
        valid(r["id"] in affected and rebuilt.nodes.keys()==graph.nodes.keys()-affected and
              not rebuilt.backlinks(source),"stale block")
        stats["withdrawals"]+=1
    valid(dr.project(book,readings).nodes==graph.nodes,"restore")
    return stats


def pilot(reader,report,pin,*,verify):
    from catalog.services.retrieval import discourse_reading as dr
    from catalog.services.academic_links import vocabulary
    store=reader.store
    check=reader.check
    items,access,scope=shelf(check)
    works={item["work"] for item in items}
    vocab=vocabulary(works)
    people=names(vocab["entries"])
    profile=key([sha(Path(dr.__file__)),sha(Path(__file__)),MODEL,pin,key(vocab)])
    stats=Counter()
    signals=Counter()
    functions=Counter()
    receipts=[]
    for n in PILOT:
        item=items[n-1]
        book,plan=volume(item,access,store,check,scope)
        indices,=[v[1] for v in report["pilot"] if v[0]==n]
        valid(len(indices)==2 and indices[1]==indices[0]+1,"no pair")
        readings=[]
        for i in indices:
            blocks=pilot_part(dr,store,report,n,book,plan,i)
            part=plan["parts"][i]
            replies=[]
            for block in blocks:
                handle=dr.identity(block,book,part,MODEL)
                answer=reader.ask("discourse-read",handle,dr.PROMPT,block,dr.schema(block),scope)
                if answer is None:
                    valid(not verify,"unfinished")
                    print("partial",n,i,len(replies),len(blocks),flush=True)
                    return
                try:
                    answer=dr.quarantine(block,answer)
                except ValueError as exc:
                    store.event("discourse-read",handle,"held",reason=str(exc))
                    raise
                if answer.get("held"):
                    stats["quarantined"]+=len(answer["held"])
                    if not verify:
                        store.event("discourse-read",handle,"quarantined",count=len(answer["held"]))
                replies.append(answer)
            text="".join(r[2] for b in blocks for r in b["focus"])
            row=dr.read(book,plan,i,MODEL,replies,[p for p in people if p in text])
            only=[r for r in row["records"] if r["kind"]=="discourse"]
            for node in only:
                signals.update(node["review_flags"])
                functions.update(node["functions"])
            k=key([profile,book.snapshot,part["proof"],key(replies)])
            scope()
            if not verify:
                store.put(k,row)
            valid(row==store.get(k),"changed reading")
            receipts.append([n,i,k,key(row)])
            readings.append(row)
            stats.update(requests=len(replies),windows=1,characters=len("".join(text.split())))
        counts=validate_graph(dr,book,readings,check)
        stats.update(counts)
        print("rebound",n,dict(counts),flush=True)
    valid(key(vocabulary(works))==key(vocab),"lexicon changed")
    scope()
    out=dict(profile=profile,plan=pin,receipts=receipts,stats=dict(stats),flags=dict(signals),
             functions=dict(functions),model=MODEL,lexicon=key(vocab),human_review=None)
    valid(not verify or (ROOT/"pilot.json").exists(),"not sealed")
    print("verified" if verify else "sealed",freeze(ROOT/"pilot.json",out),dict(stats),dict(signals),
          dict(functions),flush=True)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("action",choices=("control","read","verify"))
    cli.add_argument("--plan",required=True)
    cli.add_argument("--batches",type=int,choices=range(9),default=0)
    args=cli.parse_args()
    def run(check,store):
        report=locked(ROOT/"plan.json",args.plan)
        valid(args.action!="verify" or args.batches==0,"offline verification only")
        reader=Reader(check,store,args.batches)
        try:
            control(reader)
            if args.action!="control":
                pilot(reader,report,args.plan,verify=args.action=="verify")
        finally:
            reader.finish()
    guarded("discourse-"+args.action,run)


if __name__=="__main__":
    safe(main)
