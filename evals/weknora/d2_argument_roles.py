"""Audit sentence relations, exact role matches, and reversible private wiki projections."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from d2_ordered_units import BASE, guarded, key, safe, sha, shelf, valid
from d2_continuation_audit import reopen


def audit(check, store, args):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.retrieval import argument_roles as roles
    from catalog.services import academic_notebook, academic_links
    import chapter_lookup_desk as remote
    import ordered_units_desk as ui
    import argument_ranges_desk as ranges
    look=roles.look
    with connection.cursor() as db:
        db.execute("show transaction_read_only")
        valid(db.fetchone()[0]=="on","database")
    items,_,current=shelf(check)
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    manifest=ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    state=ui.increment(ui.current())
    language=ranges.current()
    words=ui.MentionIndex(ui.vocabulary(set()))
    head,report=remote.catalog(state,ui.last(ui.CHECKED),words)
    valid(report and head["checkpoint"]==args.lookup and language[0]["checkpoint"]==args.ranges,
          "wrong_snapshot")
    statuses,books=ui.allowed(admin,manifest,list(report["books"]))
    valid(len(items)==58 and {i["edition"] for i in items}==report["books"].keys()==
          language[1]["books"].keys() and report["books"].keys()<=books.keys(),"wrong_shelf")

    def codes():
        return [sha(Path(p.__file__)) for p in (roles,academic_notebook,academic_links,remote,ranges,ui)]+[
            sha(Path(__file__))]
    inputs=dict(lookup=args.lookup,ranges=args.ranges,code=codes(),protocol=roles.VERSION)
    def stable():
        current()
        valid(ui.last(remote.LOG)==head and ui.last(ranges.LOG)==language[0] and
              ui.last(ui.CANDIDATE)==state[0] and ui.last(ui.LOG)["checkpoint"]==state[0]["parent"],
              "changed_source")
    def load(ed):
        book=ui.authorized_volume(books[ed],statuses,check)
        data=ranges.sources(book,manifest,language)
        queue=ui.artifact(state[3]["index"][ed]["queue"])
        valid(queue["snapshot"]==book.snapshot==report["books"][ed]["snapshot"] and
              queue["atlas"]==manifest[ed]["atlas"],"changed_volume")
        return roles.Positions(book,*data),queue

    origins=[]
    pilot={}
    mixed=Counter()
    parents=set()
    reasons=Counter()
    for ed in state[2]["books"]:
        stable()
        pos,queue=load(ed)
        pilot[ed]=pos
        book=pos.book
        records,view=ui.rebuild(book,manifest[ed],state,check)
        for src in look.origins(book,pos.atlas,queue,records,view):
            origins.append(src)
            for p in src.supports.values():
                ref=p["ref"]
                parent=p["parent"]
                if parent["id"] not in parents:
                    parents.add(parent["id"])
                    r=pos.read(parent)
                    reasons.update(lines=1,with_role=int(bool(r.edges())))
                    reasons.update(r.holds)
                    if parent["id"] in pos.rows:
                        _,frames,speakers=roles.ar.resolve(book,pos.atlas,pos.voices,pos.forms,
                                                          pos.rows[parent["id"]])
                        reasons.update(frames=len(frames),turns=len(speakers))
                        reasons.update("actor_"+t["kind"] for t,_ in speakers)
                start=look.body_start(book,ref,src.title)
                if not start:
                    continue
                size=sum(map(len,book.verify(ref)))
                reopen(book,ref,reader,check)
                mixed.update(overlapping=1,body_left=int(start<size),heading_only=int(start>=size))
                if start<size:
                    body=look.narrow(book,ref,start,size)
                    reopen(book,body,reader,check)
                    mixed.update(body_chars=size-start)
    index=look.Index(origins,words.entries.values())
    valid(len(index.origins)==report["counts"]["proposals"],"missing_origin")

    def evaluate(pos,queue):
        book=pos.book
        ed=book.source["edition"]
        counts,holds,labels,locations=Counter(),Counter(),Counter(),Counter()
        retained={}
        example={}
        for i,row in enumerate(pos.rows.values()):
            if not i%32:
                check()
            ref=book.evidence(row[3])
            reading=pos.read(ref)
            counts.update(indexed=1)
            holds.update(reading.holds)
            edges=reading.edges()
            if not edges:
                continue
            retained[ref["id"]]=reading
            counts.update(with_roles=1,relations=len(edges),multiple=int(len(edges)>1),
                          cross_page=int(len(ref["segments"])>1))
            for edge in edges:
                labels.update([edge["predicate"]])
                example.setdefault((edge["predicate"],len(ref["segments"])>1),reading)
            valid(all(v["approval"]=="unreviewed" and not any(v[k] for k in
                  ("speaker_verified","retrieval_eligible","publication_eligible")) for v in reading.records),
                  "promotion")
        notebook=pos.notebook(retained.values())
        graph=notebook.graph
        valid(not graph.collection(kind="reading_lead"),"unexpected_lead")
        for i,reading in enumerate(retained.values()):
            if not i%32:
                check()
            for e in reading.edges():
                valid(e["id"] in notebook.notes and all(e in graph.backlinks(k) for k in e["parents"])
                      and all(notebook.notes[e["id"]] in graph.affected([k]) for k in e["refs"]),
                      "broken_dependency")
        samples=list({v.parent["id"]:v for v in example.values()}.values())
        for sample in samples:
            reopen(book,sample.parent,reader,check)
            counts.update(reopened=1,reopened_cross=int(len(sample.parent["segments"])>1))
            before=pos.notebook(samples)
            edge=sample.edges()[0]
            lost=before.graph.affected([edge["subject"]])
            after=pos.notebook(samples,withdrawn=[edge["subject"]])
            valid(edge["id"] in lost and before.notes[edge["id"]] in lost and
                  after.graph.nodes.keys()==before.graph.nodes.keys()-lost and
                  before.notes==pos.notebook(samples).notes,"withdrawal")
            counts.update(withdrawals=1)
        valid(not pos.notebook(samples,withdrawn=[book.source["rev"]]).graph.nodes,"revision")
        packed=ui.artifact(*report["books"][ed]["table"])
        data=packed["table"]
        ids=[]
        groups=set()
        near_groups=set()
        near_roles=set()
        near_read=False
        for i,(n,p) in enumerate(look.rebound(book,book.plan(check,780),pos.atlas,queue,index,data,check)):
            if not i%32:
                check()
            ids.append(n["id"])
            src=index.origins[n["origin"]]
            original=pilot[src.unit["edition"]]
            left=original.read(p["parent"])
            right=retained.get(p["line"]["id"])
            blocked=look.body_start(src.book,p["basis"],src.title)>0
            a=[] if blocked else left.roles(src.book,p["word"])
            b=[] if not right else right.roles(book,p["other"])
            near=roles.bound_cues(src.book,p["basis"],p["word"],src.title)
            other=roles.nearby(book,p["line"],p["other"])
            same=other.get(n["cue"])==p["signal"]
            group=(n["origin"],n["target"])
            groups.add(group)
            if a or b:
                near_roles.add(group)
            if near and same:
                near_groups.add(group)
                if not near_read:
                    for volume,evidence in ((src.book,next(iter(near.values()))),(book,p["signal"])):
                        reopen(volume,evidence,reader,check)
                        counts.update(cue_reopened=1)
                    near_read=True
            counts.update(source_cue=int(bool(near)),target_cue=int(same),both_cues=int(bool(near) and same),
                          same_cue_type=int(same and n["cue"] in near))
            counts.update(paths=1,source=int(bool(a)),target=int(bool(b)),both=int(bool(a and b)),
                          either=int(bool(a or b)),title_hold=int(blocked))
            for name,selected in (("source",a),("target",b)):
                for edge,side,*_ in selected:
                    locations.update([name+"_"+edge["predicate"]+str(side)])
        valid(key(ids)==packed["graph"] and len(ids)==packed["counts"].get("paths",0),"lost_route")
        counts.update(groups=len(groups),groups_both_cues=len(near_groups),groups_role=len(near_roles))
        return dict(counts=dict(counts),labels=dict(labels),holds=dict(holds),locations=dict(locations),
                    graph=key(sorted(graph.nodes)),notes=key(notebook.notes))

    started=monotonic()
    summary={k:Counter() for k in ("counts","labels","holds","locations")}
    receipts={}
    created=0
    for i,item in enumerate(items,1):
        stable()
        ed=item["edition"]
        pos,queue=load(ed)
        handle=key([inputs,pos.book.snapshot,ed])
        if store.get(handle) is None:
            if created>=args.batches*4:
                print("paused after",i-1,flush=True)
                return
            created+=1
        answer=store.step("argument-roles",handle,lambda:evaluate(pos,queue),stable)
        receipts[ed]=[handle,key(answer)]
        valid(answer==store.get(handle),"missing_receipt")
        for field,values in summary.items():
            values.update(answer[field])
        summary["counts"].update(books=1,with_candidates=int(bool(answer["labels"])))
        if not i%4 or i==len(items):
            print("through",i,dict(summary["labels"]),round(monotonic()-started,2),flush=True)
            sleep(.25)
    stable()
    valid(summary["counts"]["paths"]==report["counts"]["paths"] and
          summary["counts"]["indexed"]==language[1]["counts"]["indexed"] and
          ui.allowed(ui.current_operator(admin),manifest,list(receipts))==(statuses,books) and
          ranges.current()[0]==language[0] and ui.increment(ui.current())==state and
          remote.catalog(state,ui.last(ui.CHECKED),ui.MentionIndex(ui.vocabulary(set())))==(head,report)
          and codes()==inputs["code"],"incomplete")
    report=dict(state="review_only",inputs=inputs,books=receipts,mixed=dict(mixed),origins=dict(reasons),
                **{k:dict(v) for k,v in summary.items()})
    stamp=key(report)
    store.put(stamp,report)
    stable()
    valid(store.get(stamp)==report,"lost_receipt")
    print("private",stamp,created,{k:v for k,v in report.items() if k not in ("inputs","books")},flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("lookup")
    parser.add_argument("ranges")
    parser.add_argument("--batches",type=int,choices=range(1,16),default=1)
    options=parser.parse_args()
    safe(lambda:guarded("argument-roles",lambda check,store:audit(check,store,options)))
