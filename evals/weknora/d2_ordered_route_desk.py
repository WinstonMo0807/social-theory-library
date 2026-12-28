"""Local source-word checks, not blind ranking or semantic judgments."""
from collections import Counter
from pathlib import Path
from d2_ordered_wiki import sources, guarded, safe, key, sha, valid


def audit(check,store):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import ordered_routes as ext, ordered_wiki, reading_dependencies as rd
    import chapter_thread_desk as ui
    import route_desk as desk
    import sequence_desk
    items,access,_,_,preview,_,_,fresh=sources(check)
    report=ui.artifact(desk.CATALOGUE)
    files=[Path(__file__).with_name("d2_ordered_routes.py"),Path(ext.__file__),
           Path(ordered_wiki.__file__),Path(rd.__file__)]
    valid(report["code"]=={p.name:sha(p) for p in files} and report["preview"]==preview,"wrong_map")
    old=ui.artifact(report["baseline"])
    staff=get_user_model().objects.filter(is_active=True)
    admin=staff.get(username="stl-test-admin")
    reader=staff.get(username="stl-test-reader")
    stats=Counter()
    def query(eds,text,mode="route_search",user=admin,**more):
        check()
        request=dict(discourse=True,view="sequence",section="continuous",mode=mode,
                     editions=eds,query=text,**more)
        return sequence_desk.open_sequence(user,request)
    probes=[]
    books={}
    fresh()
    for item in items:
        ed=item["edition"]
        if report["entries"][ed]==old["entries"][ed]:
            continue
        prior=ui.artifact(*old["entries"][ed])
        after=ui.artifact(*report["entries"][ed])
        new=after["positions"].keys()-prior["positions"].keys()
        if not new:
            continue
        book=ui.authorized_volume(item,access,check)
        books[ed]=book
        for pid in sorted(new):
            ref=after["positions"][pid]["proof"]
            text="".join(book.verify(ref)).strip()
            if 18<=len(text)<=60 and text[0] not in '"“‘' and len(ext.routes.tokens(text))>=2:
                probes.append((ed,text,ref))
                break
    valid(len(probes)==2,"missing_probes")
    eds=list(books)
    for ed,text,ref in probes:
        for scope,mode in (([ed],"route_search"),(eds,"route_impact"),([],"route_search"),
                           ([v for v in eds if v!=ed],"route_search")):
            fresh()
            result=query(scope,text,mode)
            active=set(scope or report["identity"]["scope"])
            blocks=result["blocks"]
            valid(len(blocks)<=6 and all(p["edition"] in active for b in blocks for p in b["proofs"]),
                  "leak")
            if mode=="route_impact":
                valid(all("直接选用" in b["text"] and "检索窗口" in b["text"] for b in blocks),"no_impact")
            expected=[(ed,s["page_number"],s["start"],s["end"]) for s in ref["segments"]]
            hits=[]
            for rank,b in enumerate(blocks,1):
                positions=[(p["edition"],p["page"],p["start"],p["end"])
                           for p in b["proofs"] if p["role"]=="问题匹配原文"]
                if positions==expected:
                    hits.append(rank)
                for p in b["proofs"]:
                    if p["edition"] in books:
                        page=books[p["edition"]].pages[p["page"]-1]
                        valid(page.text[p["start"]:p["end"]]==p["exact"],"text_drift")
                        stats["segments"]+=1
            if ed in active:
                stats["requested"]+=1
                stats["found"]+=int(bool(hits))
                stats["first"]+=int(1 in hits)
            else:
                valid(not hits,"excluded")
                stats["excluded"]+=1
            print("scope",len(active),"blocks",len(blocks),"matches",hits,flush=True)
    for request,expected in ((dict(user=reader),PermissionError),(dict(decision={}),ValueError),
                             (dict(cursor=[1,2,3]),ValueError)):
        try:
            query(eds,probes[0][1],**request)
        except expected:
            stats["denied"]+=1
        else:
            raise ValueError("missing_denial")
    fresh()
    result=dict(map=desk.CATALOGUE,counts=dict(stats),code={p.name:sha(p) for p in
                (Path(__file__),Path(desk.__file__),Path(sequence_desk.__file__))},expert_judgment=None)
    stamp=key(result)
    if store.get(stamp) is None:
        store.put(stamp,result)
    valid(ui.artifact(stamp)==result,"write_failed")
    print(stamp,dict(stats),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("ordered-route-desk",audit))
