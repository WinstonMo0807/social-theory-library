"""Six same-shelf arms. Only the sealed query file and the pre-existing notebook enter retrieval."""
from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from d2_route_questions import (ROOT, KINDS, MODEL, PROTOCOL, SHELF, desk, valid, safe, key,
                                freeze, sha, locked, load_routes)
from d2_outline_matrix import fingerprint
from d2_unseen import BASE, TrialGuard, protection, ST
import d2_compare
import d2_third as third
import d2_unseen_matrix as driver


def pin(check):
    base=Path(__file__).resolve().parent
    files=[base/(f+".py") for f in ("d2_route_questions","d2_route_matrix","d2_route_score",
                                      "d2_reading_routes","d2_excerpt_windows")]
    files.extend(ST/"api/catalog/services/retrieval"/(f+".py") for f in
                 ("route_search","route_documents","reading_routes","excerpt_windows","excerpt_readback"))
    return key([PROTOCOL, fingerprint(check), [sha(f) for f in files]])


class Unchanged(Exception):
    """No new scored seat. Reuse the original C ranking and its single model call."""


def supplement(query, data, guide, admin, generation, statuses, allowed, current):
    from catalog.services.retrieval import route_documents
    from catalog.services.retrieval.budget import RequestBudget
    from matched_shelf import ranked
    start = monotonic()
    ids,refs=data["ids"],data["refs"]
    offers,rows=route_documents.resolve(admin,guide,generation,query,current)
    changes=[]
    charged = RequestBudget.passages
    def schedule(budget,primary,leads,limit,rerank_limit):
        valid(not leads and rerank_limit==32 and not changes and
              [p["id"] for p in primary[:rerank_limit]]==ids["W_pool"],"different_base")
        result,entered=route_documents.admit(query,primary,rows,budget,charged,
                                            limit=limit,rerank_limit=rerank_limit)
        if not entered:
            raise Unchanged
        changes.extend(entered)
        return result,[]
    scopes={v["scope"] for v in allowed.values()}
    out=None
    if rows:
        try:
            # The isolated harness uses the frozen C pipeline and replaces only
            # the admission callback. No process-global patch in a service.
            with patch.object(RequestBudget,"passages",schedule):
                out=ranked(query,generation,{},statuses,scopes,allowed,refs,None,ids,current)
        except Unchanged:
            pass
    if out:
        refs.update(out["refs"])
        valid(bool(changes) and set(out["pool"])-set(ids["W_pool"])=={v["entered"] for v in changes}
              and set(ids["W_pool"])-set(out["pool"])=={v["displaced"] for v in changes if v["displaced"]}
              and out["pool"][:8]==ids["W_pool"][:8],"wrong_trade")
        data["warnings"]["D3"]=out["warnings"]
    current()
    return dict(offers=[asdict(o) for o in offers], changes=changes,
                pool=out["pool"] if out else ids["W_pool"], top=out["top"] if out else data["arms"]["C"],
                calls=int(bool(out)), wall_ms=round(1000*(monotonic()-start),2),
                rerank_path_ms=out["ms"] if out else None)


def run(args):
    folder=ROOT/args.kind
    desk.verify_directory(ROOT)
    desk.verify_directory(folder)
    with TrialGuard(folder,"route-matrix") as monitor:
        def check():
            protection(monitor.check)
        lock=locked(folder/"lock.json",args.lock)
        plan=locked(ROOT/"plan.json",lock["plan"])
        queries=locked(folder/"queries.json",lock["queries"])
        valid(plan["code"]==pin(check) and plan["scope"]==SHELF and plan["model"]==MODEL and
              plan["protocol"]==PROTOCOL and len(queries)==24,"different_experiment")
        _,generation,items,statuses,current=third.driver.context(check)
        from django.contrib.auth import get_user_model
        from catalog.services.retrieval import route_documents, route_search
        from theory_jobs import Archive
        import theory_matrix
        from catalog.services import discovery_projection as dp
        admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
        valid(set(route_documents.available(admin))==set(statuses),"different_access")
        with Archive(BASE/"artifacts") as store:
            volumes, identity, expected, access, stable = load_routes(check,store,plan["catalogue"])
            valid(items==expected and access==statuses,"scope")
            guide=route_search.ReadingGuide(volumes,identity["scope"],identity["generation"],check)
            nodes,coverage=d2_compare.candidates(items,statuses,MODEL,store,check,current)
            stable()
        data=dict(plan=lock["plan"], code=plan["code"], kind=args.kind, lock=args.lock,
                  questions=lock["queries"], generation=str(generation.pk), index=dp.verify_generation_index(generation),
                  coverage=freeze(folder/"coverage.json",coverage), catalogue=plan["catalogue"])
        seal=freeze(folder/"seal.json",data)
        print("seal",seal,"positions",len(guide.positions),"old",len(nodes),flush=True)
        original=theory_matrix.trial
        allowed={i["edition"]:i for i in items}
        def trial(query,g,books,perms,request,guard,graph,vector,reverse):
            valid(g==generation and items==books and perms==statuses,"drift")
            row=original(query,g,books,perms,request,guard,graph,vector,reverse)
            d2_compare.treatment(row,query,nodes,books)
            row["deep"]=row["arms"].pop("D2")
            row["route"]=supplement(query,row,guide,admin,g,perms,allowed,stable)
            return row
        with patch.object(theory_matrix,"trial",trial), \
                patch.multiple(driver,ROOT=folder,pin=pin,locked=lambda name,sig:locked(folder/name,sig)):
            third.retrieve(check,monitor,data,seal)
        stable()


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("kind",choices=KINDS)
    cli.add_argument("lock")
    args=cli.parse_args()
    safe(lambda:run(args))
