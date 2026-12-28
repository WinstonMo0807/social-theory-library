"""Run all four sealed arms once. The extra, literal route reuses C without another inference."""
from pathlib import Path
import time
from unittest.mock import patch

from d2_terms_sample import FOLDER, fingerprint
from d2_dense import locked
from d2_unseen import ST, SHA, TrialGuard, protection, sha, key, freeze, valid, desk
import d2_third as third
import d2_unseen_matrix as matrix
from d2_prefix import safe

LOCK="edb6df6874e6705ddbb2a240d236a17bd9b037060fb9cb88df6b6a4a907fef2c"
NAMING="6ad31f2dcd2d0b0509dd590f6dfba879ee38d3011fcf00763e73a64725eb2237"


def pin(check):
    base=ST/"api/catalog/services/retrieval"
    return key([third.pin(check),sha(Path(__file__)),fingerprint(),NAMING,
                sha(base/"term_navigation.py"),sha(base/"context_names.py")])


def route(query,generation,items,statuses,guard,record):
    from catalog.models import RevisionPage
    from catalog.services.retrieval import term_navigation as nav
    from matched_shelf import verified
    from research_tasks import documents
    import context_desk
    start=time.monotonic()
    allowed={v["edition"]:v for v in items}
    valid(all(v["access"] in statuses for v in items),"scope")
    manifest=context_desk.artifact(NAMING)
    valid(manifest["scope"]==SHA and manifest["code"]==sha(Path(nav.context_names.__file__)),"old catalog")
    def read(ed):
        p=manifest["books"][ed]
        return context_desk.artifact(p["key"],p["body"])
    leads={}
    missing=0
    for frame in nav.frames(query,allowed,read,guard):
        item,number,uid,checksum,hit,_=frame
        guard()
        page=RevisionPage.objects.get(pk=uid,document_revision_id=item["rev"],page_number=number)
        phrase=nav.bind(frame,page)
        ids=documents(generation,item).filter(vector_ready=True,text__contains=phrase).values_list("pk",flat=True)
        matches=verified(generation,list(map(str,ids)),statuses,{item["edition"]:item},guard)
        doc=nav.covering(frame,matches)
        if doc is None:
            missing+=1
            continue
        valid(record["refs"].setdefault(doc,matches[doc])==matches[doc],"changed location")
        leads.setdefault(doc,hit[5])
        if len(leads)==4:
            break
    return dict(**nav.supplement(record["arms"]["C"],list(leads)),proofs=leads,missing=missing,
                ms=round((time.monotonic()-start)*1000,2))


def run():
    desk.verify_directory(FOLDER)
    with TrialGuard(FOLDER,"term-matrix") as monitor:
        def check():
            protection(monitor.check)
        lock=locked(FOLDER/"questions.lock.json",LOCK)
        data=dict(code=pin(check),lock=LOCK,questions=lock["questions"],plan=lock["plan"],pairs=lock["pairs"])
        seal=freeze(FOLDER/"seal-v2.json",data)
        print("matrix",seal,flush=True)
        third.driver.context(check)
        import theory_matrix
        original=theory_matrix.trial
        def trial(query,generation,items,statuses,request,guard,graph,vector,reverse):
            row=original(query,generation,items,statuses,request,guard,graph,vector,reverse)
            row["extra"]=route(query,generation,items,statuses,guard,row)
            return row
        with patch.multiple(matrix,ROOT=FOLDER,pin=pin,locked=lambda name,sig:locked(FOLDER/name,sig)), \
                patch.object(theory_matrix,"trial",trial):
            third.retrieve(check,monitor,data,seal)


if __name__=="__main__":
    safe(run)
