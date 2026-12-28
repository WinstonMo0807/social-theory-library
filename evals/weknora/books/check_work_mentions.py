"""Check all visible original positions through the read-only Mac handler, without storing text."""
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from scholar.edition_trial import session, StrictProbe, sha, key, valid


def run(check,store):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.research import work_mentions as wm
    from d2_scholar_trial import limited
    from d2_work import shelf
    from d2_four import summary
    from resource_cycle import app
    import book_review_desk as ui
    import research_desk as api
    import context_desk as cd
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","not_readonly")
    def code():
        return [sha(Path(p)) for p in (__file__,cd.__file__,api.__file__,wm.__file__,
                                        app/"Sources/ResearchDesk.swift",app/"build.py")]
    before=code()
    watch,budget=limited(store,check)
    items,access,current=shelf(watch)
    admin,reader=(get_user_model().objects.get(username="stl-test-"+x,is_active=True)
                  for x in ("admin","reader"))
    manifest,guide,index=ui.term_guide()
    catalog=ui.artifact(cd.WORK_MENTIONS)
    valid(catalog["manifest"]==manifest==cd.MANIFEST and catalog["lexicon"]==index.fingerprint,
          "wrong_guide")
    by_work=defaultdict(list)
    source={item["edition"]:item for item in items}
    for item in items:
        by_work[item["work"]].append(item["edition"])
    ids={}
    for target,books in catalog["links"].items():
        for ed,rows in books.items():
            for row in rows:
                ids[row[-1]]=(ed,target,row)
    valid(len(ids)==catalog["counts"]["total"] and len(by_work)==57 and len(source)==58,"lost_id")
    stats=Counter()
    timings=[]
    def request(mode,selected=(),query="",expand=False,**extra):
        return dict(op="researchDesk",context=True,role=mode,query=query,editions=list(selected),
                    expand=expand,**extra)
    def read(req):
        watch()
        begin=monotonic()
        result=api.serve(admin,req)
        timings.append(round((monotonic()-begin)*1000,2))
        watch()
        stats["calls"]+=1
        if stats["calls"]%4==0:
            current()
            budget.measure(stats["calls"],"work-desk")
            print("checked",stats["calls"],flush=True)
            sleep(.25)
        return result
    def reject(user,req,error):
        try:
            api.serve(user,req)
        except error:
            stats["rejected"]+=1
        else:
            raise ValueError("accepted_invalid")
    def verify_hit(hit):
        ed,target,row=ids[hit["id"]]
        n,pid,checksum,bounds,k,a,b,marks,_=row
        item=source[ed]
        sel=hit["selection"]
        valid(hit["edition"]==ed and target!=item["work"] and index.entries[k]["target"]==target and
              (sel["edition"],sel["page"],sel["revision"],sel["stamp"],sel["checksum"])==
              (ed,n,item["rev"],item["revision"],checksum),"wrong_result")
        page=RevisionPage.objects.get(pk=pid,document_revision_id=item["rev"],page_number=n)
        text=page.text
        valid(wm.digest(text)==page.content_hash==checksum and
              hit["info"]==text[sel["start"]:sel["end"]] and text[a:b] in hit["cue"] and
              all(sel["start"]<=i<j<=sel["end"] for i,j in [[a,b],*marks.values()]),
              "incomplete_quote")
        if hit["pageTarget"]:
            valid(hit["pageTarget"]==dict(asset=item["asset"],revision=item["rev"],page=n),"fallback")
            stats["page_only"]+=1
        else:
            valid(hit["url"],"no_return")
            stats["anchor"]+=1

    def walk(req,expected,*,all_rows=False):
        found=set()
        page=None
        head=read(req)
        directory=Counter(index.entries[ids[u][-1][4]]["term"] for u in expected)
        valid(sum(r["total"] for r in head["workDirectory"])==len(expected)
              and {r["name"]:r["total"] for r in head["workDirectory"]}==dict(directory),
              "wrong_directory")
        page=head
        while True:
            valid(page["stamp"]==head["stamp"] and page["workDirectory"]==head["workDirectory"],
                  "different_page")
            for hit in page["hits"]:
                watch()
                uid=hit["id"]
                valid(uid in expected and uid not in found,"leak_or_duplicate")
                found.add(uid)
                if all_rows:
                    verify_hit(hit)
            cursor=page["cursor"]
            if not cursor:
                break
            valid(page["hits"] and len(found)<len(expected),"bad_cursor")
            page=read(dict(req,stamp=head["stamp"],cursor=[cursor["ordinal"],cursor["edition"]]))
        valid(found==expected,"missing_hit")
        return head

    role=wm.MODES[0]
    first=walk(request(role),set(ids),all_rows=True)
    for mode in wm.MODES[1:]:
        walk(request(mode),{uid for uid,(_,_,row) in ids.items() if mode.removeprefix("work_") in row[7]})
    uid=max(ids,key=lambda u:len(ids[u][-1][7]))
    ed,target,row=ids[uid]
    selected=[ed,by_work[target][0]]
    title=index.entries[row[4]]["term"]
    both={u for u,(e,w,r) in ids.items() if e==ed and w==target}
    expected={u for u in both if ids[u][-1][4]==row[4]}
    single=walk(request(role,selected,"《"+title+"》"),expected)
    walk(request(role,selected,title,True),both)
    walk(request(role,[ed]),set())
    walk(request(role,next(group for group in by_work.values() if len(group)>1)),set())
    excluded=next(k for k,i in source.items() if i["work"] not in {target,source[ed]["work"]})
    walk(request(role,[ed,excluded],title),set())
    cursor=first["cursor"]
    reject(admin,request(role,selected,stamp=first["stamp"],cursor=[cursor["ordinal"],cursor["edition"]]),ValueError)
    reject(admin,request(role,[ed,ed]),ValueError)
    reject(reader,request(role),PermissionError)
    seed=single["hits"][0]["selection"]
    query=dict(op="researchDesk",supplement=seed,word="",cue="any")
    around=api.serve(admin,query)
    valid(around["local"] and not around["masked"] and
          "".join(s["text"] for s in around["local"] if s["kind"]=="focus")==single["hits"][0]["info"],
          "context_mismatch")
    reject(reader,query,PermissionError)
    reject(admin,dict(query,supplement=dict(seed,checksum="0"*64)),ValueError)
    current()
    valid(code()==before and stats["anchor"]+stats["page_only"]==len(ids),"unstable_build")
    result=dict(index=cd.WORK_MENTIONS,checked=len(ids),code=before,counts=dict(stats),milliseconds=summary(timings),
                models=0,publication=False,claim_verification=None)
    proof=key(result)
    store.put(proof,result)
    valid(store.get(proof)==result,"missing_result")
    print("work-desk",proof,dict(stats),result["milliseconds"],flush=True)


if __name__=="__main__":
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("work-mentions-desk",False,run))
