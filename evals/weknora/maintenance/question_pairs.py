"""Live isolated reviewer IPC, anonymous fourth-study positions, no reading or writing votes.

Only simulate the visibility state that enables a comparison. Neither the
content of the questions nor human receipts are part of the observations.
"""
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic
from unittest.mock import patch

from contexts import preflight, session
from d2_discourse_plan import key, sha, valid
from d2_four import summary
from scholar.verify_desk import packaged

APP = Path(__file__).resolve().parents[3]/"apps/stl-operations-macos"


def decoder(check, folder):
    # Use the actual native Decodable declarations, with no answer or page texts on disk.
    path = APP/"Sources/BlindReview.swift"
    structs, divider, _ = path.read_text().partition("private struct Assessment {")
    valid(divider and "private struct ReviewExcerpt: Decodable" in structs, "swift_review_types")
    src = folder/"main.swift"
    src.write_text(structs + """
private func verify() -> Bool {
  let bytes = FileHandle.standardInput.readDataToEndOfFile()
  guard let r = try? JSONDecoder().decode(ReviewExcerpt.self, from: bytes),
        let other = r.peer, let progress = r.questionProgress,
        r.id != other.id, r.previouslyRead == true, r.saved == false,
        !r.exact.isEmpty, !other.exact.isEmpty, !r.pages.isEmpty, !other.pages.isEmpty,
        progress.mine != nil, progress.completed == 2, progress.total >= progress.completed,
        progress.peers.count == 1, progress.peers.first?.id == other.id,
        progress.peers.first?.index != r.index else { return false }
  return true
}
exit(verify() ? 0 : 1)
""")
    exe = folder/"decode"
    with (folder/"types.log").open("xb") as log:
        proc = subprocess.Popen(["xcrun","swiftc","-j","1",str(src),"-o",str(exe)],stdout=log,stderr=log)
        try:
            while proc.poll() is None:
                check()
                try:
                    proc.wait(timeout=.3)
                except subprocess.TimeoutExpired:
                    pass
            valid(proc.returncode==0,"swift_decoder")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
    return exe,path


def pairs(queue, groups):
    by_question = defaultdict(list)
    def crosses(i):
        return len({a for a,_,_ in queue[i][1]["segments"]})>1
    for i,(_,candidate) in enumerate(queue):
        by_question[groups[candidate["id"]]].append(i)
    for options in by_question.values():
        valid(len(options)>1,"no_peer")
        left = max(options,key=crosses)
        # Prefer a different edition and a cross-page excerpt. No rank or judgments.
        right = max((i for i in options if i!=left),key=lambda i: (
            queue[i][1]["edition"]!=queue[left][1]["edition"],crosses(i)))
        yield left,right,len(options)


def live(check,store,study,folder):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    import os
    root = Path(os.environ.get("QUALIFIER_PACKAGE", APP)).resolve()
    sys.path.insert(0,str(root))
    import blind_review as panel
    import research_desk as ui
    from books.shelf_session import scheduled_pause

    valid(all(Path(m.__file__).resolve().parent==root for m in (panel,ui)),"different_app")
    if root!=APP:
        valid(root.name=="Resources" and root.parent.parent.suffix==".app" and
              all((root/f).read_bytes()==(APP/f).read_bytes()
                  for f in ("blind_review.py","research_desk.py")),"different_adapter")
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","wrong_database")
    def watch():
        check()
        if scheduled_pause() or not preflight.continuity():
            raise InterruptedError("foreground")
    watch()
    admin, reader=(get_user_model().objects.get(username="stl-test-"+role,is_active=True)
                   for role in ("admin","reader"))
    groups={}
    stamp,queue,scope=panel.select_queue(study,panel.access_for(panel.citation_reader(admin)),groups=groups)
    valid(study=="scholar_theory" and stamp==panel.SCHOLAR_THEORY and len(scope)==58 and
          len(queue)==len(groups)==2111 and len(set(groups.values()))==48,"different_study")
    selected=list(pairs(queue,groups))
    valid(len(selected)==48,"question_count")
    exe,source=decoder(check,folder)
    counts,latency=Counter(),[]
    available=set()

    def simulated(path,review,ids,*,latest):
        valid(review==stamp and set(ids)==groups.keys(),"wrong_queue")
        for uid in available:
            latest[uid]=dict(role="context",**dict.fromkeys(panel.CHECKS,False))
        return set(available)

    def original(item,out):
        parts = []
        for number,start,end in item["segments"]:
            watch()
            text=RevisionPage.objects.values_list("text",flat=True).get(
                document_revision_id=item["revision"],page_number=number)
            valid(0<=start<end<=len(text),"range")
            parts.append(text[start:end])
        pages=list(dict.fromkeys(s[0] for s in item["segments"]))
        valid(out["pages"]==pages and out["exact"]=="\n".join(parts) and out["id"]==item["id"]
              and out["title"] and out["url"],"stale_pair")
        counts.update(excerpts=1,segments=len(parts),cross_page=int(len(pages)>1))

    def denied(actor,data,error):
        try:
            ui.serve(actor,data)
        except error:
            counts["denied"]+=1
            return
        raise ValueError("should_refuse")

    with patch.object(panel,"progress",simulated),patch.object(panel,"last",return_value={}),\
            patch.object(panel,"append",side_effect=AssertionError("no_writes")):
        for n,(i,j,total) in enumerate(selected):
            watch()
            q,a=queue[i]
            q2,b=queue[j]
            valid(q==q2 and groups[a["id"]]==groups[b["id"]],"crossed_question")
            data=dict(op="researchDesk",blind=True,study=study,index=i,byQuestion=True)
            pick=dict(base=a["id"],id=b["id"],index=j)
            req=dict(data,peer=pick)
            available.clear()
            if n==0:
                denied(reader,req,PermissionError)
                denied(admin,req,ValueError)
                available.add(a["id"])
                denied(admin,req,ValueError)
                wrong=selected[-1][1]
                token=queue[wrong][1]["id"]
                available.add(token)
                denied(admin,dict(data,peer=dict(pick,index=wrong,id=token)),ValueError)
                available.clear()
            available.update([a["id"],b["id"]])
            before=monotonic()
            reply=ui.serve(admin,req)
            latency.append(round((monotonic()-before)*1000,2))
            stats=reply["questionProgress"]
            valid(reply["question"]==q and set(reply)=={"id","title","question","exact","pages","url",
                  "index","total","completed","previouslyRead","saved","questionProgress","peer"}
                  and stats["total"]==total and stats["completed"]==2 and reply["completed"]==2
                  and len(stats["peers"])==1 and stats["peers"][0]["index"]==j
                  and set(reply["peer"])=={"id","title","exact","pages","url"},"unexpected_reply")
            if total>2:
                other=queue[stats["pending"]][1]["id"]
                valid(other not in available and groups[other]==groups[a["id"]],"wrong_pending")
            original(a,reply)
            original(b,reply["peer"])
            watch()
            subprocess.run([str(exe)],input=json.dumps(reply,ensure_ascii=False).encode(),
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=4,check=True)
            counts.update(questions=1, swift=1, two_editions=int(a["edition"]!=b["edition"]))
            if not (n+1)%4:
                print("checked",n+1,flush=True)
    watch()
    valid(counts["excerpts"]==96 and counts["denied"]==4,"incomplete")
    result=dict(study=stamp,editions=len(scope),counts=dict(counts),desk_ms=summary(latency),
                program=[sha(Path(f)) for f in (__file__,panel.__file__,ui.__file__,source)],
                simulated_progress=True,decisions=None,package=root!=APP)
    print("observations",key(result),result["desk_ms"])
    return result


if __name__=="__main__":
    preflight.main(False)
    session.safe(lambda:packaged("scholar_theory",exercise=live))
