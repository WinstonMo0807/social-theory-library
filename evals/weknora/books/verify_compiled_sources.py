"""Reopen private source groups from the reading ledger. No labels or blind prompts."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from contexts.session import protected, safe
from d2_desk_decode import decode
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_four import summary
from d2_scholar_trial import limited
from d2_work import shelf


def verify(check,store,checkpoint,batch):
    import compiled_sources_desk as ui
    import book_review_desk as review
    import sequence_desk, research_desk, route_desk
    from catalog.services.academic_wiki import page_link
    from catalog.services.research import reading_terms
    from catalog.services.retrieval.argument_reading import verify_reading
    from django.contrib.auth import get_user_model
    from django.db import connection
    from reading.academic_reference import research_reference

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on","not_readonly")
    watch,budget = limited(store,check)
    admin,reader = (get_user_model().objects.get(username="stl-test-"+n,is_active=True)
                    for n in ("admin","reader"))
    items,_,fresh = shelf(watch)
    manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    access,books = ui.allowed(admin,manifest,[])
    snapshot = ui.latest()
    state = ui.heads()
    branch,receipt = ui.compilation(snapshot)
    visible = ui.eligible(state)
    active = ui.artifact(state[1]["checkpoint"])["result"]["units"].keys()
    policy = ui.artifact(state[-1]["checkpoint"])
    pointer = desk.last(BASE/ui.STATUS)
    data = ui.artifact(checkpoint)
    ui.validate(data,state,ui.active_generation(),ui.signature())
    valid(pointer["checkpoint"]==checkpoint and branch==state[0] and len(books)==58 and
          books.keys()=={i["edition"] for i in items}==data["volumes"].keys(),"wrong_scope")
    old = ui.artifact(route_desk.CATALOGUE)
    base = dict(op="researchDesk",discourse=True,section="continuous",view="sequence",mode="book_sources")
    stats = Counter()
    times,positive,empty = [],[],[]
    root = Path(ui.__file__).parent
    def signature():
        return [sha(Path(f)) for f in (__file__,review.__file__,sequence_desk.__file__,
                research_desk.__file__,root/"Sources/ResearchDesk.swift",root/"build.py")]+[ui.signature()]
    code = signature()
    def current():
        watch()
        fresh()
        valid(state==ui.heads() and pointer==desk.last(BASE/ui.STATUS) and
              ui.allowed(ui.current_operator(admin),manifest,[])==(access,books),"moved")
    def request(ids,q,**extra):
        allowed = set(ids or books)
        opened = set()
        def read(item,statuses,numbers,guard):
            ed = item["edition"]
            valid(ed in allowed and numbers,"wrong_book_loaded")
            opened.update((ed,n) for n in numbers)
            return actual(item,statuses,numbers,guard)
        watch()
        actual = ui.selection_readings._read_pages
        with patch.object(ui.selection_readings,"_read_pages",side_effect=read):
            start = monotonic()
            value = research_desk.serve(admin,dict(base,editions=ids,query=q,**extra))
            elapsed = round(1000*(monotonic()-start),2)
        watch()
        decode(value)
        valid({b["id"] for b in value["shelf"]}==books.keys() and
              {(p["edition"],p["page"]) for b in value["blocks"] for p in b["proofs"]}<=opened,
              "different_editions")
        times.append(elapsed)
        return value

    def verify_cards(value,query):
        literal=ui.literal(query)
        hits=set()
        for card in value["blocks"]:
            watch()
            ed = card["proofs"][0]["edition"]
            group = ui.artifact(data["volumes"][ed]["handle"])
            roles = dict(group["groups"][card["id"]]["evidence"])
            book = review.authorized_volume(books[ed],access,watch,raw_only=True)
            resolved = {}
            for pid,role in roles.items():
                ref = group["positions"][pid]["proof"]
                samples = verify_reading(book,ref,lambda r:research_reference(admin,book,r),watch)
                for seg,literal in zip(ref["segments"],samples,strict=True):
                    point = (seg["page_number"],seg["start"],seg["end"])
                    valid(point not in resolved,"repeated_point")
                    resolved[point] = (ed,literal,ui.book_review.ROLES[role],page_link(dict(ref,segments=[seg])),pid)
                stats["shown_uses"] += 1
                stats["shown_cross"] += int(len(samples)>1)
            for proof in card["proofs"]:
                point = (proof["page"],proof["start"],proof["end"])
                edition,literal,label,url,pid = resolved.pop(point)
                prefix,sep,suffix = proof["role"].partition(" · ")
                valid(sep and prefix in ("匹配原文","同稿补读") and
                      (proof["edition"],proof["exact"],suffix,proof["url"])==(edition,literal,label,url),
                      "wrong_quote")
                if prefix=="匹配原文":
                    hits.add(pid)
                    if literal is None:
                        valid(len(set(group["positions"][pid]["words"])&ui.route_search.tokens(query))>=2,
                              "no_source_match")
                    else:
                        ref = group["positions"][pid]["proof"]
                        lines = book.verify(ref)
                        # A span split by a missing header cannot supply a continuous phrase.
                        parts=[]
                        for j,(s,line) in enumerate(zip(ref["segments"],lines,strict=True)):
                            prev=ref["segments"][j-1]
                            if (not j or s["start"] or prev["page_number"]+1!=s["page_number"] or
                                prev["end"]!=len(book.pages[prev["page_number"]-1].text)):
                                parts.append("")
                            parts[-1]+=line
                        valid(any(literal in part for part in parts),"not_literal")
                stats["reader_links"] += 1
            valid(not resolved and card["proofs"][0]["role"].startswith("匹配原文"),"omitted_evidence")
            stats["cards"] += 1
            del book
        return hits

    def inspect(ed):
        item=books[ed]
        slot=data["volumes"][ed]
        part=ui.artifact(slot["handle"])
        row=ui.artifact(receipt["books"][ed])
        prev=ui.artifact(*old["entries"][ed])
        prior={p["end"] for p in prev["paths"] if p["edge"] is None}
        valid(part["revision"]==item["revision"] and ed==part["edition"]==row["edition"] and
              slot["count"]==len(part["groups"]),"different_book")
        probes,verbatim=[],[]
        wanted={}
        if row["summary"]["counts"]["drafts"]:
            records=[]
            view=review.reopen(item,access,row,snapshot[1]["index"][ed],visible,watch,records,nominate=True)
            spans=reading_terms.Intervals(view.book,records,reading_terms.disputed_for(policy,ed,records),watch)
            for uid,entry in view.entries.items():
                watch()
                if all(spans.allows(e["ref"]) for e in entry["selected"]):
                    wanted[uid]=[[p["ref"]["id"],p["role"]] for p in entry["selected"]]
            for pid,point in part["positions"].items():
                text="".join(view.book.verify(point["proof"]))
                words=ui.route_search.tokens(text)
                valid(set(point["words"])==words and point["proof"]["id"]==pid,"not_original_terms")
                if text.strip() and len(text)<=490 and reading_terms.consecutive(point["proof"],view.book):
                    verbatim.append((len(words)>1,len(point["proof"]["segments"])==1,-len(text),pid,text))
                if 4<=len(text)<=490 and len(words)>=2 and not text.lstrip().startswith(('"','“','「')):
                    probes.append((pid in prior,len(point["proof"]["segments"])==1,-len(words),pid,text))
            for pid in prior-part["positions"].keys():
                previous={p["unit"] for p in prev["paths"] if p["edge"] is None and p["end"]==pid}
                state_name=("inactive" if not (previous & active) else "layout" if not (previous & visible) else "voice" if
                            not (previous & view.entries.keys()) else "interval")
                valid(not previous & wanted.keys(),"lost_current_source")
                stats["early_missing_"+state_name]+=1
        else:
            valid(not prior,"missing_early_edition")
        valid(wanted=={uid:g["evidence"] for uid,g in part["groups"].items()} and
              {pid for refs in wanted.values() for pid,_ in refs}==part["positions"].keys(),"incomplete_draft")
        stats.update(editions=1,groups=len(wanted),positions=len(part["positions"]),
                     absent_early=len(part["positions"].keys()-prior),
                     shared_early=len(part["positions"].keys()&prior),prior_direct=len(prior))
        if verbatim:
            regular,_,_,pid,text=min(verbatim)
            q='“'+text+'”'
            result=request([ed],q)
            hits=verify_cards(result,q)
            valid(pid in hits,"literal_missing")
            stats.update(literal_controls=1,low_terms=int(not regular))
        if probes:
            _,_,_,pid,text=min(probes)
            positive.append((ed,pid,text))
            stats["new_probe"]+=int(pid not in prior)
            return text,pid
        if not wanted:
            empty.append(ed)
        return "理论与方法",None

    current()
    for n,item in enumerate(items,1):
        ed=item["edition"]
        q,pid=inspect(ed)
        result=request([ed],q)
        hits=verify_cards(result,q)
        if pid:
            stats["probe_returned"]+=int(pid in hits)
        else:
            valid(not result["blocks"],"invented_reading")
        if n%batch==0 or n==len(items):
            current()
            budget.measure(0,"verify-book-sources")
            print("editions",n,flush=True)
            sleep(.2)
    valid(positive and empty,"need_both_groups")
    ed,pid,q = positive[0]
    for ids in ([ed,positive[-1][0]],[],[empty[0]]):
        result=request(ids,q)
        valid(bool(result["blocks"])==(ids!=[empty[0]]),"invalid_selection")
        verify_cards(result,q)
        if result["cursor"]:
            token=result["cursor"]
            nxt=request(ids,q,cursor=[token[k] for k in ("ordinal","edition","stamp")])
            valid(nxt["blocks"] and not {b["id"] for b in result["blocks"]}&
                  {b["id"] for b in nxt["blocks"]},"duplicate_page")
            verify_cards(nxt,q)
            stats["next_page"]+=1
    quoted='"'+q+'"'
    valid(pid in verify_cards(request([],quoted),quoted),"all_literal_missing")
    valid(not request([empty[0]],quoted)["blocks"],"quoted_scope")
    for actor,ids,extra,why in ((reader,[ed],{},None),(admin,[ed,ed],{},"request"),
                                (admin,["invalid"],{},"unavailable_source"),
                                (admin,[ed],{"cursor":[0,ed,"invalid"]},"stale_cursor")):
        try:
            research_desk.serve(actor,dict(base,editions=ids,query=q,**extra))
        except PermissionError:
            valid(why is None,"unexpected_denial")
        except ValueError as exc:
            valid(why and str(exc)==why,"wrong_failure")
        else:
            raise ValueError("unsafe_read")
        stats["rejected"]+=1
    current()
    valid(code==signature(),"changed_program")
    stats.update(probes=len(positive),no_group=len(empty))
    report=dict(index=checkpoint,code=code,counts=dict(stats),ms=summary(times),budget=budget.key,
                model_calls=0,academic_acceptance=None,publication=False)
    stamp=key(report)
    store.put(stamp,report)
    current()
    valid(ui.artifact(stamp)==report,"lost_receipt")
    print("verified-sources",stamp,dict(stats),report["ms"],flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("checkpoint")
    cli.add_argument("--batch",type=int,choices=range(1,5),default=2)
    args=cli.parse_args()
    safe(lambda:protected("verify-compiled-sources",False,lambda c,s:verify(c,s,args.checkpoint,args.batch)))
