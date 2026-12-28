"""Verify the signed candidate's review bridge. No GUI or editorial decisions."""
import traceback
import os
from pathlib import Path
from time import monotonic

from pressure_guard import TrialGuard


def verify(root, base, monitor):
    from readonly import g
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure, digest
    from catalog.services.academic_wiki import page_link
    from django.db import connection
    from django.contrib.auth import get_user_model
    import compilation_status as panel
    import discourse_desk as view
    import research_desk as desk
    import edition_desk
    from context_desk import artifact

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,view,panel,view.notes,view.notes.dr,edition_desk)), "package")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","read_only")
    def check():
        monitor.check()
        if panel.request(base)!="release":
            raise InterruptedError("operator")
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    times = []
    def fetch(user, **updates):
        request = dict(op="researchDesk",discourse=True,section="voices",query="",editions=[])
        request.update(updates)
        check()
        t = monotonic()
        data = desk.serve(user,request)
        times.append(round(1000*(monotonic()-t)))
        ensure(data["stamp"]==view.WORDS and len(data["shelf"])==4,"unexpected_response")
        check()
        return data["blocks"]
    state = panel.status(base)
    summary = state["reports"]["coverage"]
    report = artifact("7632a1edfa68aaa3575e5229f3ac13d12172103a1fbdad17b8299d0f5de536ad")
    ensure(summary["state"]=="snapshot" and summary["counts"]==report["totals"],"outdated_report")
    rows = fetch(admin)
    data = view.read("discourse-review-1.json",view.REVIEW)
    summaries = view.read("discourse-1/voice-sources-answers-1.json",view.VOICE_RESULTS)
    expected = {x["source"]:x for _,stamp in summaries["receipts"] for x in artifact(stamp)["slots"]}
    words = view.read("discourse-1/words-replies-1.json",view.WORDS)
    direct = {i:[a,b] for i,a,b in words["observations"]}
    refs = {k:v for b in data["blocks"] for r in b["readings"] for k,v in r["proofs"].items()}
    editions = list(dict.fromkeys(r["proofs"][0]["edition"] for r in rows))
    ensure(len(editions)==4 and len(rows)==len(expected)==31,"sample_drift")
    for r in rows:
        check()
        p, = r["proofs"]
        slot = expected.pop(p["key"])
        ref = refs[p["key"]]
        seg, = ref["segments"]
        page = RevisionPage.objects.get(document_revision_id=ref["rev"],page_number=seg["page_number"])
        ensure(page.content_hash==digest(page.text) and page.text[seg["start"]:seg["end"]]==p["exact"]
               and digest(p["exact"])==seg["content_hash"] and page_link(ref)==p["url"]
               and p["edition"]==ref["edition"],"source")
        a,b=direct[p["key"]]
        ensure([line.split("　",1)[1] for line in r["text"].splitlines()]==
               [" · ".join(pair) for pair in [a,b]+slot["prior"]+slot["options"]]
               and (r["kind"]=="中文选项换序后有分歧")==(a!=b), "wrong_label")
    for n in (1,2):
        sub = fetch(admin,editions=editions[:n])
        ensure(sub==[r for r in rows if r["proofs"][0]["edition"] in editions[:n]],"wrong_subset")
    q = rows[0]["proofs"][0]["exact"].strip()[:6]
    ensure(q and fetch(admin,query=q)==[r for r in rows if q in r["proofs"][0]["exact"]],"literal")
    rejected = 0
    for user,params in [(reader,{}),(admin,dict(editions=["foreign"])),(admin,dict(editions=editions)),
                        (admin,dict(publish=True))]:
        try:
            fetch(user,**params)
        except (ValueError,PermissionError):
            rejected+=1
    ensure(rejected==4, "unexpected_grant")
    from weknora_control import ROOT
    import json
    ref = json.loads((base/"edition-standard-1/circulation-1798162536477535000/wiki-versions.json").read_bytes())
    kb = json.loads((ROOT/"wiki.json").read_bytes())["kb"]
    ensure(edition_desk.comparison_route(admin)==dict(kb=kb,slug=ref["slug"]),"native_route")
    try:
        edition_desk.comparison_route(reader)
    except PermissionError:
        rejected+=1
    ensure(rejected==5,"reader_route")
    check()
    print("signed-package", len(rows), "rows", len(editions), "editions",rejected,
          "denials", times, "ms", state["usage"], "coverage verified",flush=True)


if __name__=="__main__":
    def main():
        base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-readings") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    try:
        main()
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
