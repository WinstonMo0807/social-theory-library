"""Read-only in-memory acceptance of the Mac selection path. Never save a Markdown file."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re
from time import sleep
from unittest.mock import patch

from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid
from d2_scholar_trial import limited


def request(editions):
    return dict(op="researchDesk",discourse=True,section="continuous",view="sequence",
                mode="book_review",focus="notebook",editions=editions,query="")


def check_ranges(book,proofs,roles,parents,text):
    """Use an independent character-by-character check for each selected file."""
    expected = {}
    for rid,ref in proofs.items():
        for seg,part in zip(ref["segments"],book.verify(ref),strict=True):
            for i,ch in enumerate(part,seg["start"]):
                expected.setdefault((seg["page_number"],i),set()).add(rid)
    expected = {k:v for k,v in expected.items() if len(v)>1}
    actual = {}
    ranges = 0
    for line in text.splitlines():
        if not line.startswith("* PDF 第 "):
            continue
        match = re.fullmatch(r"\* PDF 第 (\d+) 页 · 字符 (\d+)–(\d+) · (.+)",line)
        valid(match,"bad_range")
        page,left,right = map(int,match.groups()[:3])
        members = re.findall(r"\[\[#\^([0-9a-f]{64})\|引据 (\d+)\]\]",match[4])
        ids = {rid for rid,_ in members}
        valid(len(ids)==len(members)>1 and all(list(proofs)[int(i)-1]==rid for rid,i in members)
              and 0<=left<right and book.pages[page-1].text[left:right].strip(),"bad_references")
        for i in range(left,right):
            valid((page,i) not in actual and expected.get((page,i))==ids,"wrong_overlap")
            actual[page,i]=ids
        ranges+=1
    valid(all(k in actual or book.pages[k[0]-1].text[k[1]].isspace() for k in expected),"missing_overlap")
    grouped = {}
    for rid in proofs:
        parent = parents[rid]
        book.verify(parent)
        grouped.setdefault(parent["id"],[]).append(rid)
    shared = [v for v in grouped.values() if len(v)>1]
    seen = [re.findall(r"\[\[#\^([a-f0-9]{64})\|",line)
            for line in text.splitlines() if line.startswith("* 同一原句 · ")]
    valid(seen==shared and all(pid not in text for pid in grouped if pid not in proofs),"wrong_sentence")
    different = sum(len(v)>1 for v in roles.values())
    valid(text.count("同一处引据在所选稿件中的用途不同，请分别核对。")==different,"different_roles")
    return dict(overlap_ranges=ranges,overlap_files=int(bool(ranges)),overlap_chars=len(actual),
                role_variants=different,shared_sentences=len(shared),different_selections=sum(map(len,shared)))


def exercise(check,store,batch):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.retrieval import ordered_compilation
    from catalog.services.research import reading_attribution, selected_notebook
    from catalog.services.academic_wiki import page_link
    from d2_work import shelf
    from resource_cycle import app
    import evidence_notes_desk as local
    import sequence_desk
    import research_desk as api

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on","database_not_readonly")
    admin,reader=(get_user_model().objects.get(username="stl-test-"+n,is_active=True)
                  for n in ("admin","reader"))
    watch,budget=limited(store,check)
    items,_,current=shelf(watch)
    snapshot=local.latest()
    branch,receipt=local.compilation(snapshot)
    state=local.heads()
    knowledge,layout=state
    report=local.artifact(knowledge["checkpoint"])
    local.book_review.active(branch,knowledge,report)
    visible=local.reading_alternatives.usable(report,layout,local.artifact(layout["checkpoint"]),
                                             local.scan_dependencies.VERSION,local.scan_queue.INDEX)
    manifest=local.read("discourse-1/chapter-catalog.json",local.MANIFEST)["editions"]
    statuses,books,titles=local.scope(admin,manifest,[])
    fields=("edition","work","asset","access","rev","revision","scope")
    public={item["edition"]:{k:item[k] for k in fields} for item in items if item["access"]=="public"}
    restricted={item["edition"] for item in items}-public.keys()
    valid(books==public and restricted and len(books)+len(restricted)==58,"catalogue")
    def code():
        return [sha(Path(p)) for p in (__file__,local.__file__,api.__file__,sequence_desk.__file__,
                selected_notebook.__file__,reading_attribution.__file__,selected_notebook.scope_evidence.__file__,
                ordered_compilation.__file__,
                app/"Sources/ResearchDesk.swift",app/"Sources/NotebookSelection.swift",app/"build.py")]
    signature=code()
    def stable():
        current()
        valid(signature==code() and local.heads()==state and local.latest()==snapshot
              and local.scope(admin,manifest,[])==(statuses,books,titles),"changed_inputs")
    def invoke(req):
        watch()
        result=api.serve(admin,req)
        watch()
        return result
    listed=invoke(request([]))
    valid({row["id"]:row["title"] for row in listed["shelf"]}==titles and not listed["blocks"],"listing")
    editions=sorted(ed for ed in public if local.artifact(receipt["books"][ed])["summary"]["counts"]["drafts"])
    valid(editions and {r["id"] for r in listed["shelf"] if r["pilot"]}==set(editions),"lost_editions")
    ident=key([signature,branch["checkpoint"],state,titles,editions,str(admin.pk)])
    checked=0
    totals=Counter()
    pairs=[]
    digests=[]
    def verify(ed):
        part=local.artifact(receipt["books"][ed])
        records=[]
        view=local.reopen(books[ed],statuses,part,snapshot[1]["index"][ed],visible,watch,records)
        findings=reading_attribution.assess(view.book,part,records,local.artifact,watch)
        use=reading_attribution.eligible(visible,findings)
        original=ordered_compilation.project(view.book,records)
        expected={original.notes[u]:view.entries[u] for u in use}
        valid(len(expected)==len(use),"alias")
        stats=Counter(editions=1,eligible=len(use),drafts=len(findings))
        stats.update(layout_held=len(findings)-len(view.entries),heading_held=len(view.entries)-len(use))
        req=request([ed])
        rows={}
        stamp=None
        while True:
            page=invoke(req)
            stats["pages"]+=1
            stamp=stamp or page["stamp"]
            valid(stamp==page["stamp"] and len(page["blocks"])<=6,"page_size")
            for card in page["blocks"]:
                uid=card["id"]
                valid(uid in expected and uid not in rows and card["title"]==titles[ed],"unknown_block")
                entry=expected[uid]
                warnings=findings[entry["unit"]["id"]]["reasons"]
                valid("范围核引" in card["text"] and all(reading_attribution.SIGNS[k] in card["text"]
                                                    for k in warnings),"missing_cautions")
                stats.update(voice_conflict=int(bool(reading_attribution.CAUTION.intersection(warnings))),
                             scope_empty=int(not entry["unit"]["scope"].strip()))
                for field in ("question","statement","scope","suggested_voice","stance"):
                    valid(entry["unit"][field] in card["text"],"lost_field")
                parts=[(r["page_number"],r["start"],r["end"],sentence,local.book_review.ROLES[p["role"]])
                       for p in entry["selected"] for r,sentence in zip(p["ref"]["segments"],
                                                       view.book.verify(p["ref"]),strict=True)]
                valid(parts==[(p["page"],p["start"],p["end"],p["exact"],p["role"]) for p in card["proofs"]],
                      "wrong_original")
                rows[uid]=card
            if not page["cursor"]:
                break
            nxt=page["cursor"]
            valid(page["blocks"] and nxt["edition"]==ed,"stuck")
            req["cursor"]=[nxt["ordinal"],ed,nxt["stamp"]]
        valid(rows.keys()==expected.keys(),"incomplete_cards")
        for i in range(0,len(rows),24):
            chosen=list(rows)[i:i+24]
            response=invoke(dict(request([ed]),notebook=dict(stamp=stamp,keys=chosen)))
            text=response["markdown"]
            valid(response["keys"]==chosen and response["stamp"]==stamp,"selection")
            proofs,roles,parents={},{},{}
            for uid in chosen:
                block=text.split(" ^"+uid+"\n",1)[0].rsplit("\n\n",1)[-1]
                valid("机器释义" in block and "范围核引" in block and "未核实" in block,"detached_caution")
                for p in expected[uid]["selected"]:
                    ref=p["ref"]
                    roles.setdefault(ref["id"],set()).add(p["role"])
                    valid(parents.setdefault(ref["id"],p["parent"])==p["parent"],"different_parent")
                    valid(proofs.setdefault(ref["id"],ref)==ref,"mixed_evidence")
                    valid(("[[#^"+uid+"|稿 ") in text and ("[[#^"+ref["id"]+"|引据 ") in text,"missing_edge")
                    stats["uses"]+=1
            targets=set(chosen)|proofs.keys()
            anchors=re.findall(r" \^([a-f0-9]{64})$",text,re.M)
            valid(len(anchors)==len(targets) and set(anchors)==targets==
                  set(re.findall(r"\[\[#\^([a-f0-9]{64})\|",text)),"extra_block")
            links=[]
            for r in proofs.values():
                for s in r["segments"]:
                    links.append(page_link(dict(r,segments=[s])))
                    valid(f'字符 {s["start"]}–{s["end"]}' in text,"lost_coordinates")
                stats["cross_page"]+=int(len({s["page_number"] for s in r["segments"]})>1)
            valid(Counter(links)==Counter(re.findall(r"\]\((https://[^)]+)\)",text)),"foreign_link")
            stats.update(check_ranges(view.book,proofs,roles,parents,text))
            stats.update(exports=1,proofs=len(proofs),links=len(links))
        return dict(snapshot=ident,edition=ed,counts=dict(stats),first=next(iter(rows),None))
    for n,ed in enumerate(editions,1):
        watch()
        handle=key(["selected-notebook",ident,ed])
        saved=store.get(handle)
        if saved is None:
            if checked>=batch:
                print("remaining",len(editions)-n+1,"of",len(editions),"verified",n-1,flush=True)
                stable()
                return
            saved=store.step("selected-notebook",handle,lambda:verify(ed),stable)
            checked+=1
            budget.measure(0,"notebook")
            print("edition",n,"counts",saved["counts"],flush=True)
            sleep(.3)
        valid(saved["edition"]==ed and saved["snapshot"]==ident,"wrong_replay")
        digests.append(key(saved))
        totals.update(saved["counts"])
        if saved["first"]:
            pairs.append((ed,saved["first"]))
    valid(len(pairs)>=2 and totals["eligible"]+totals["layout_held"]+totals["heading_held"]==totals["drafts"],
          "missing_cards")
    for ed in sorted(public.keys()-set(editions)):
        empty=invoke(request([ed]))
        valid(not empty["blocks"] and empty["cursor"] is None,"unexpected_cards")
        totals["without_drafts"]+=1
    chosen=[ed for ed,_ in pairs[:2]]
    keys=[k for _,k in pairs[:2]]
    req=request(chosen)
    cardset=invoke(req)
    data=dict(req,notebook=dict(stamp=cardset["stamp"],keys=keys))
    both=invoke(data)
    valid(both==invoke(data) and all(" ^"+k+"\n" in both["markdown"] for k in keys),"two_books")
    rejected=0
    def reject(user,payload):
        nonlocal rejected
        watch()
        try:
            api.serve(user,payload)
        except (PermissionError,ValueError):
            rejected+=1
            return
        raise ValueError("expected_rejection")
    reject(reader,data)
    reject(reader,request([]))
    reject(admin,request([sorted(restricted)[0]]))
    reject(admin,dict(data,editions=chosen[:1]))
    reject(admin,dict(data,notebook=dict(stamp="0"*64,keys=keys)))
    reject(admin,dict(data,notebook=dict(stamp=cardset["stamp"],keys=keys*2)))
    reject(admin,dict(data,notebook=dict(stamp=cardset["stamp"],keys=["0"*64])))
    reject(admin,dict(data,query="changed"))
    reject(admin,dict(data,focus="all"))
    reject(admin,dict(data,cursor=[1,chosen[0],"0"*64]))
    reject(admin,dict(data,notebook=dict(stamp=cardset["stamp"],keys=keys,path="x")))
    reject(admin,dict(data,save=True))
    with patch.object(local,"heads",side_effect=[state,(knowledge,{})]):
        reject(admin,data)
    with patch.object(local,"scope",side_effect=[(statuses,books,titles),(statuses,{},titles)]):
        reject(admin,data)
    stable()
    record=dict(books=len(items),public=len(books),excluded=len(restricted),stats=dict(totals),rejected=rejected,
                source=branch["checkpoint"],program=signature,control=digests,publication=False,
                acceptance=None,models=0,files_written=0)
    uid=key(record)
    store.put(uid,record)
    valid(store.get(uid)==record,"missing_receipt")
    print("notebook",uid,len(books),len(restricted),dict(totals),"rejected",rejected,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--batch",type=int,choices=range(1,5),default=2)
    args=cli.parse_args()
    safe(lambda:protected("selected-notebook",False,lambda check,store:exercise(check,store,args.batch)))
