"""Build local annotations only. No Wiki login or update. Reuse the current 58-edition ledger."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
import re
from unittest.mock import patch

from books import knowledge,shelf_step,verify_scope_evidence as prior
from d2_discourse_plan import BASE,desk,key,sha,valid
from d2_scholar_trial import limited
from resource_cycle import inactive
from scholar.edition_trial import StrictProbe,session

READER=re.compile(r"\[第 (\d+) 页，字符 (\d+)–(\d+)\]\(https://books\.winstonmo\.com/reader/([0-9a-f-]+)\?page=(\d+)&revision=([0-9a-f-]+)\)")


def inspect(book, records, sheet, findings, visible, fetch, check):
    from catalog.services.research import book_review,scope_evidence as scope,worksheet_evidence as ev
    from catalog.services.research import worksheet_review as warning
    def project(off=()):
        return ev.project(book,records,sheet,findings,visible,check,withdrawn=off)
    result=project()
    ids={u for u in sheet.blocks if u in visible and not findings[u]["hold"]}
    page=result.page
    draft=page["draft"]
    text=draft["content"]
    valid(ids==result.scope.keys()==dict(draft["dependencies"]).keys() and page["spec"]==sheet.spec
          and draft["status"]=="draft" and not draft["publication_eligible"] and not draft["retrieval_eligible"]
          and draft["revision"]==key([text,draft["dependencies"]]),"bad_revision")
    view=book_review.EditionReview(book,records,ids,check)
    audit=scope.project(view,records,check)
    uses=defaultdict(list)
    places=Counter()
    summary=Counter(pages=1,available=int(bool(ids)),drafts=len(ids),blocked=len(sheet.blocks)-len(ids))
    def capture(ref):
        book.verify(ref)
        for s in ref["segments"]:
            places[s["page_number"],s["start"],s["end"]]+=1
    for record in records:
        check()
        if not view.packets.get(record["id"]):
            continue
        src=record["source"]
        answer=fetch(src["input"],src["response"])
        valid(answer["model"]==src["model"],"wrong_model")
        for e in record["entries"]:
            u=e["unit"]["id"]
            if u not in ids:
                continue
            node=result.scope[u]
            prior.verify(book,node,audit.proofs,record,e,answer)
            summary.update(node["tags"])
            summary.update(voice=int(bool(ev.attribution.CAUTION.intersection(findings[u]["reasons"]))))
            for p in e["selected"]:
                uses[p["ref"]["id"]].append((u,p["role"],p["ref"]))
                capture(p["ref"])
            extra={n["id"] for n in node["hits"]+node["fields"] if n["id"]}
            if node["occurrence"]:
                extra.add(node["occurrence"])
            for pid in extra:
                capture(audit.proofs[pid])
                summary.update(scope_ranges=1)
    groups=result.graph.collection(kind="shared_excerpt")
    valid({g["refs"][0] for g in groups}=={pid for pid,rows in uses.items() if len(rows)>1}
          and text.count(ev.NOTICE)==int(bool(groups)) and text.count(warning.NOTICE)==summary["voice"],
          "lost_group")
    for group in groups:
        pid,=group["refs"]
        rows=uses[pid]
        valid(group["roles"]==[[u,r] for u,r,_ in rows] and
              all(group in result.graph.backlinks(u) and sheet.blocks[u].split("核读编号 ")[-1] in
                  text.split(ev.NOTICE)[-1] for u,_,_ in rows),"wrong_backlink")
        capture(rows[0][-1])
        summary.update(groups=1,different_roles=int(len({r for _,r,_ in rows})>1))
    actual=Counter()
    for n,a,b,asset,m,rev in READER.findall(text):
        valid(n==m and asset==book.source["asset"] and rev==book.source["rev"],"wrong_url")
        actual[int(n),int(a),int(b)]+=1
    valid(places==actual and text.count("https://")==sum(places.values()),"wrong_positions")
    summary.update(links=sum(actual.values()),body_bytes=len(text.encode()))
    if groups:
        row=max(groups,key=lambda g:len(g["roles"]))
        uid=row["parents"][0]
        trimmed=project({uid})
        expected=[u for u in ids if u!=uid]
        valid(trimmed.scope.keys()==set(expected) and uid not in trimmed.graph.nodes
              and not trimmed.graph.backlinks(uid) and sheet.blocks[uid].split("核读编号 ")[-1]
              not in trimmed.page["draft"]["content"],"hidden_reading")
        pid=row["refs"][0]
        related=[node for node in trimmed.graph.backlinks(pid) if node["kind"]=="shared_excerpt"]
        valid([v["roles"] for v in related]==([row["roles"][1:]] if len(row["roles"])>2 else []),
              "hidden_role")
        suppressed=project({pid})
        valid(not set(row["parents"]) & suppressed.scope.keys() and not suppressed.graph.backlinks(pid)
              and not suppressed.graph.backlinks(row["id"]),"hidden_citation")
        summary.update(retired_units=len(ids)-len(suppressed.scope),drills=1)
    valid(project().page==page and not project({book.source["rev"]}).graph.nodes,"restore")
    return result,summary


def inventory(check,store,args):
    from catalog.services.research import reading_attribution as voice,reading_alternatives as alt
    from catalog.services.research import worksheet_evidence as ev,compilation_receipts,scan_dependencies,scan_queue
    from catalog.services.retrieval import ordered_wiki
    from books import worksheet_cycle as cycle
    import book_review_desk as ui
    watch,budget=limited(store,check)
    plan,items,access,receipt,current=shelf_step.prepare(watch,store,args)
    report=ui.artifact(plan["knowledge"])
    policy=ui.artifact(plan["layout"])
    visible=alt.usable(report,desk.last(BASE/scan_dependencies.STATUS),policy,scan_dependencies.VERSION,scan_queue.INDEX)
    original=ui.artifact(cycle.vue.AUDIT)["series"][0]
    valid(inactive(),"pilot")
    counts=Counter()
    projections={}
    for i,item in enumerate(items,1):
        watch()
        part=ui.artifact(receipt["books"][item["edition"]])
        size=part["summary"]["counts"]["drafts"]
        counts.update(editions=1,all_drafts=size)
        if item["access"]!="public":
            counts.update(excluded_by_access=size)
            continue
        if not size:
            continue
        current()
        book,records,queue,title=knowledge.reopen(item,access,part,watch)
        fetch=compilation_receipts.bound(ui.artifact,ui.artifact(part["entry"]["ledger"]),part["entry"])
        findings=voice.assess(book,part,records,ui.artifact,watch)
        for sheet in ordered_wiki.pages(book,records,queue,title,watch):
            group=sheet.spec["page_metadata"]["projection"]
            result,summary=inspect(book,records,sheet,findings,visible,fetch,watch)
            valid(group not in projections,"duplicate_page")
            projections[group]=key(result.page)
            counts.update(summary)
            print("edition",i,"drafts",summary["drafts"],"shared",summary["groups"],"url",summary["links"],flush=True)
        budget.measure(i,"annotations")
        del book,records
    current()
    valid(original["projection"] in projections and len(items)==counts["editions"]==58 and
          counts["all_drafts"]==receipt["counts"]["drafts"]==counts["drafts"]+counts["blocked"]+
          counts["excluded_by_access"] and inactive(),"missing_page")
    report=dict(version=ev.VERSION,source=plan["source"],knowledge=plan["knowledge"],layout=plan["layout"],
                projections=projections,counts=dict(counts),models=0,publication=False,delivered=False,
                code=[sha(Path(f)) for f in (__file__,ev.__file__,ev.scope.__file__,voice.__file__,
                                            prior.__file__,ordered_wiki.__file__)])
    seal=key(report)
    store.put(seal,report)
    valid(store.get(seal)==report,"lost_inventory")
    print("inventory",seal,dict(counts),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--after",required=True)
    parser.set_defaults(resume=None)
    args=parser.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("worksheet-evidence",False,lambda g,s:inventory(g,s,args)))
