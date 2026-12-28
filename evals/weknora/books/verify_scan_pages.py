"""Read the actual Mac researchDesk handler. Persist counts and hashes only, never page contents."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from d2_desk_decode import decode
from d2_four import summary
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from scholar.edition_trial import BASE, StrictProbe, desk, key, session, sha, valid


def verify(check,store,checkpoint):
    import book_review_desk as book_ui
    import scan_page_desk as pages, scan_preview as pending
    import sequence_desk
    import research_desk as app
    from catalog.models import RevisionPage
    from catalog.services.academic_wiki import page_link
    from catalog.services.research import book_review, scan_worklist, source_use_impact, worksheet_sources
    from django.db import connection
    from django.contrib.auth import get_user_model

    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","read_only_required")
    watch,budget = limited(store,check)
    items,_,_,_,_,_,_,fresh = sources(watch)
    head = pages.heads()
    valid(head[-1]["checkpoint"]==checkpoint and len(items)==58,"wrong_list")
    work = pages.artifact(checkpoint)
    location = pages.artifact(work["positions"])
    preview = desk.last(BASE/pending.STATUS)
    supplement,manual = {},set()
    if preview.get("worklist")==checkpoint:
        marker = pages.artifact(preview["checkpoint"])
        extra = pages.artifact(marker["receipt"])
        plan = pages.artifact(marker["inventory"])
        valid(marker["final"]==checkpoint==plan["worklist"] and not marker["action"]["link"]
              and marker["action"]["missing"]>0 and not work.get("supplement"),"linked_as_preview")
        supplement = extra["pointers"]
        manual = {p for p,t in plan["targets"].items() if not t["tag"]}
    elif work.get("supplement"):
        report = pages.artifact(work["supplement"])
        plan = pages.artifact(report["plan"])
        manual = {p for p,t in plan["targets"].items() if t["tag"] is None}
        valid(manual=={r["page"] for r in work["pages"] if r["witness"] is None},"unexplained_pages")
    observed_blocks = Counter()
    by_revision = {i["rev"]:i["edition"] for i in items}
    books = {i["edition"]:i for i in items}
    table = defaultdict(list)
    for row in work["pages"]:
        table[by_revision[row["revision"]]].append(row)
    folder = Path(app.__file__).parent
    def code():
        files = [Path(m.__file__) for m in (app,pages,pending,book_ui,sequence_desk,scan_worklist,
                                             source_use_impact,worksheet_sources)]
        return [sha(f) for f in [*files,Path(__file__),folder/"build.py",folder/"Sources/ResearchDesk.swift"]]
    sig = code()
    accounts = get_user_model().objects.filter(is_active=True)
    admin,reader = (accounts.get(username=name) for name in ("stl-test-admin","stl-test-reader"))
    base = dict(op="researchDesk",discourse=True,section="continuous",view="sequence",mode="book_review",
                query="",focus="scan_pages")
    times,seen,uses,cache = [],set(),set(),{}
    stats = Counter()
    real = book_ui.authorized_volume

    def request(which,who=admin,**kwargs):
        watch()
        observed = []
        def authorized(item,statuses,guard):
            valid(item["edition"] in which and item["edition"] not in observed,"escaped_selection")
            observed.append(item["edition"])
            def checked():
                watch()
                guard()
            return real(item,statuses,checked)
        with patch.object(book_ui,"authorized_volume",side_effect=authorized):
            start = monotonic()
            value = app.serve(who,dict(base,editions=which,**kwargs))
            elapsed = round((monotonic()-start)*1000,2)
        valid(all(p["edition"] in which for block in value["blocks"] for p in block["proofs"]),"wrong_scope")
        watch()
        decode(value)
        times.append(elapsed)
        return value

    def reject(which,**kwargs):
        try:
            request(which,**kwargs)
        except PermissionError:
            valid(kwargs.get("who")==reader,"wrong_access")
        except ValueError as exc:
            valid(str(exc) in {"request","stale_cursor","unavailable_source","unknown_filter"},"other_error")
        else:
            raise ValueError("unexpected_permission")
        stats["rejected"]+=1

    def provisional(block,row):
        pid = row["page"]
        if pid in manual:
            hint = pending.REASONS[plan["targets"][pid]["reason"]]
            valid(block["text"].startswith(pending.MANUAL+"（"+hint+"）") and row["witness"] is None,
                  "missing_manual")
            stats["manual"]+=1
            return
        if pid not in supplement:
            valid(not block["text"].startswith((pending.MANUAL,pending.LABEL)),"leaked_preview")
            return
        note,registered=block["text"].split("\n\n当前登记记录\n",1)
        valid(row["witness"] is None and note.startswith(pending.LABEL) and registered
              and block["kind"].endswith("补查暂存"),"missing_preview")
        tag,signature=supplement[pid]
        data=pages.artifact(tag,signature)["result"]
        actual={}
        for line in note.splitlines()[1:]:
            label,usage,numbers=line.split(" · ")
            valid(numbers.startswith("第") and numbers.endswith("块"),"bad_preview_numbers")
            for token in numbers[1:-1].split("、"):
                valid(int(token) not in actual,"duplicate_block")
                actual[int(token)]=(label,usage)
        order=RevisionPage.objects.get(pk=pid,document_revision_id=row["revision"]).blocks
        expected={}
        for i,b in enumerate(order,1):
            bid=b["id"]
            if bid in row["blocks"]:
                cell=row["blocks"][bid]
                state=data["states"][bid]
                valid(cell["observation"]=="unchecked","updated_registration")
                expected[i]=(pages.OBSERVATIONS[state],"有引据" if cell["uses"] else "仅作语境")
                if cell["uses"]:
                    observed_blocks.update([state])
        valid(actual==expected and tag==plan["targets"][pid]["tag"],"different_block")
        stats.update(provisional_pages=1,provisional_blocks=len(expected))

    def inspect(block,ed,row):
        watch()
        item = books[ed]
        n = row["number"]
        provisional(block,row)
        top,*rest = block["proofs"]
        valid((top["edition"],top["page"],top["exact"])==(ed,n,"") and top["url"]==page_link(
            dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=n)])),"wrong_page")
        origins = {r["id"]:r for r in block["origins"]}
        direct = {tuple(u) for cell in row["blocks"].values() for u in cell["uses"]}
        same = separate = 0
        for cell in row["blocks"].values():
            pairs = [(left,right) for left in cell["uses"] for right in cell["uses"] if left[1]!=right[1]]
            same += int(any(a[2]==b[2] for a,b in pairs))
            separate += int(any(a[2]!=b[2] for a,b in pairs))
        valid(block["text"].count("同一选段有不同用途")==same and
              block["text"].count("不同选段的用途有别")==separate, "wrong_role_markers")
        stats.update(shared_role_changes=same,other_role_changes=separate)
        valid(len(origins)==len(block["origins"])==row["drafts"] and origins.keys()=={u[0] for u in direct},
              "lost_origin")
        if not origins:
            stats["context_only"]+=1
        actual = {p["key"]:p for p in rest}
        required = set()
        for uid,origin in origins.items():
            selected = location["uses"][uid]
            valid(len(origin["paths"])==len(selected) and origin["scope"],"lost_path")
            for (rid,role),path in zip(selected,origin["paths"],strict=True):
                refs = [actual[p] for p in path["proofKeys"]]
                required.update(path["proofKeys"])
                signature = [item["rev"],[(cache[ed,p["page"]][0],p["start"],p["end"],
                             sha256(p["exact"].encode("utf-8")).hexdigest()) for p in refs]]
                valid(refs and key(signature)==rid and book_review.ROLES[role] in path["label"],"different_excerpt")
                selected_here = any(p["page"]==n for p in refs)
                valid(selected_here==path["label"].startswith("本页第"),"different_page")
                if selected_here:
                    use = (uid,role,rid,location["evidence"][rid][0])
                    valid(use in direct,"undocumented_use")
                    uses.add(use)
                stats["cross_page_paths"]+=int(len({p["page"] for p in refs})>1)
        valid(required==actual.keys(),"orphan_proof")
        for proof in rest:
            i = proof["page"]
            text = cache[ed,i][1]
            valid(text[proof["start"]:proof["end"]]==proof["exact"] and proof["url"]==page_link(
                dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=i)])), "different_source")
        valid((ed,n) not in seen,"duplicate_page")
        seen.add((ed,n))
        stats.update(pages=1,segments=len(rest),origins=len(origins),blocks=len(row["blocks"]))

    opening = request([])
    valid(not opening["blocks"] and {b["id"] for b in opening["shelf"]}==books.keys() and
          {b["id"] for b in opening["shelf"] if b["pilot"]}==table.keys(),"missing_edition")
    pilot = sorted(table,key=lambda ed:-len(table[ed]))
    reject(pilot[:1],who=reader)
    reject(pilot[:1]*2)
    reject(pilot[:3])
    reject(["unlisted"])
    reject(pilot[:1],query="#invalid")
    reject(pilot[:1],decision={})
    first = None
    for idx,ed in enumerate(books,1):
        cursor,offset = {},0
        while True:
            response = request([ed],**cursor)
            group = response["blocks"]
            targets = {p["page"] for block in group for p in block["proofs"]}
            if targets:
                pageset = RevisionPage.objects.filter(document_revision_id=books[ed]["rev"],page_number__in=targets)
                for pid,n,text in pageset.values_list("pk","page_number","text"):
                    cache[ed,n]=str(pid),text
            for block in group:
                inspect(block,ed,table[ed][offset])
                offset+=1
            if not response["cursor"]:
                break
            nextrow = response["cursor"]
            valid(group and nextrow["ordinal"]==offset-1 and nextrow["edition"]==ed,"stuck_cursor")
            cursor = dict(cursor=[nextrow["ordinal"],ed,nextrow["stamp"]])
            if not first:
                first = ed,cursor
        valid(offset==len(table.get(ed,())),"missing_page")
        cache.clear()
        stats["single_editions"]+=1
        if idx%4==0:
            fresh()
            valid(head==pages.heads(),"moved")
            budget.measure(idx,"scan-desk")
            print("checked",idx,flush=True)
    valid(first and len(uses)==work["counts"]["uses"] and len(seen)==len(work["pages"]),"missing_uses")
    owner,cursor = first
    other = next(ed for ed in pilot if ed!=owner)
    reject([owner],query="#未比对",**cursor)
    reject([other],**cursor)
    reject([owner,other],**cursor)
    pair = sorted(pilot[-2:])
    both = request(pair)
    valid({b["proofs"][0]["edition"] for b in both["blocks"]}==set(pair),"missing_pair")
    stats["pair_pages"]=len(both["blocks"])
    tags = {"文字差异":lambda r:any(v["observation"]=="different" for v in r["blocks"].values()),
            "未比对":lambda r:r["witness"] is None,"仅作语境":lambda r:r["drafts"]==0,
            "多稿共用":lambda r:any(len({u[0] for u in b["uses"]})>1 for b in r["blocks"].values()),
            "用途不同":lambda r:any(len({u[1] for u in b["uses"]})>1 for b in r["blocks"].values()),
            "同段异用":lambda r:any(a[2]==b[2] and a[1]!=b[1] for c in r["blocks"].values()
                                  for a in c["uses"] for b in c["uses"])}
    for tag,match in tags.items():
        row = next(r for r in work["pages"] if match(r))
        ed = by_revision[row["revision"]]
        payload = request([ed],query=f"#{tag} {row['number']}")
        block, = payload["blocks"]
        valid(block["proofs"][0]["page"]==row["number"] and not payload["cursor"],"wrong_filter")
        stats["filters"]+=1
    watch()
    fresh()
    valid(head==pages.heads() and sig==code() and desk.last(BASE/pending.STATUS)==preview,"changed")
    valid(stats["provisional_pages"]==len(supplement) and stats["manual"]==len(manual) and
          (not supplement or dict(observed_blocks)==extra["cited"]),"wrong_preview_count")
    stats.update(uses=len(uses),calls=len(times))
    data = dict(source=checkpoint,code=sig,counts=dict(stats),academic_acceptance=None,publication=False,
                preview=preview["checkpoint"] if supplement else None,cited=dict(observed_blocks))
    stamp = key(data)
    store.put(stamp,data)
    valid(pages.artifact(stamp)==data,"missing_receipt")
    print("desk",stamp,dict(stats),"handler_ms",summary(times),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("checkpoint")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("scan-pages-desk",False,
                     lambda check,store:verify(check,store,args.checkpoint)))
