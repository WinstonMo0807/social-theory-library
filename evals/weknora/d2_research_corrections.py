"""Audit actual adopted corrections using generated locators, never private records."""
from collections import Counter
from pathlib import Path

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_work import shelf, SHA

VERSION = "research-corrections-2"


def audit(check,store):
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog import models as m
    from catalog.services.knowledge_sources import digest
    from catalog.services.retrieval import citation_changes as change
    from catalog.services.document_intelligence import document_text_checksum
    from reading import research, research_corrections as compare, research_source_review as support
    from reading import research_replay, research_views

    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","not_readonly")
    items,statuses,fresh = shelf(check)
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    user = research.citation_reader(reader)
    valid(set(research.access_for(user))==set(statuses),"scope")
    totals = Counter()
    controls,entries = [],[]
    for i,item in enumerate(items):
        check()
        ed = item["edition"]
        anchor = m.EvidenceAnchor.objects.filter(document_revision_id=item["rev"],
                validation="verified_text").order_by("pk").first()
        selected = support.anchor_reference(reader,anchor.pk,ed)["reference"]
        result = research.resolve_reference(selected,user,strict=True)
        valid(result["source_status"]=="available" and result["quote"],"not_current")
        valid(not support.attach_reviews(reader,[([selected],[result])]),"false_alert")
        identity = research.reference_identity(selected)
        cell = {"reference_ids":[identity]}
        research.preserve_comparison_sources({"selections":[selected],"comparison":{"cells":[cell]}})
        binding = cell["source_bindings"][identity]
        valid(binding and binding==research.source_binding(result),"binding_mismatch")
        changed = dict(selected,document_revision_id="00000000-0000-0000-0000-000000000000")
        valid(research.reference_identity(changed)==identity and research.source_binding(changed)!=binding,
              "binding_inherited")
        totals["current_binding_checks"] += 1
        controls.append(digest([ed,item["rev"],selected]))
        totals["current_editions"]+=1
        if (i+1)%10==0:
            fresh()
    fresh()
    rows = m.PageTextRevision.objects.filter(applied_asset_id__in=[v["asset"] for v in items],
            confirmed=True,review_only=False,applied_at__isnull=False).order_by("pk")
    for row in rows:
        check()
        current = row.applied_asset.edition.active_catalog_revision
        old = row.document_revision
        valid(old.asset_id==row.asset_id and old.text_checksum==document_text_checksum(row.asset)
              and current.document_revision.text_checksum==document_text_checksum(row.applied_asset),"text_changed")
        n = row.page_index
        ed = row.asset.edition
        raw = dict(work_id=str(ed.work_id),edition_id=str(ed.pk),asset_id=str(row.asset_id),
                   document_revision_id=str(old.pk),pdf_page=n,content_hash=digest(row.original_text))
        edits = change.changes(row.original_text,row.text)
        valid(edits and all(not v.coarse for v in edits),"fine_edit_required")
        refs = []
        for e in edits:
            a,b=e.before
            if a==b:
                a,b=max(0,a-1),min(len(row.original_text),b+1)
            refs.append(dict(raw,selection_start=a,selection_end=b))
        expected = list(refs)
        for span,a,b,_ in change.retained(old,n,row.original_text):
            obj=m.EvidenceSpan.objects.get(pk=span)
            refs.append(dict(raw,evidence_span_id=span,content_hash=obj.content_hash))
        totals["retained_passages"] += len(refs)-len(expected)
        totals["change_selections"] += len(expected)
        neighbour_number = n+1 if n<row.asset.page_count else n-1
        neighbour = m.Page.objects.get(asset=row.asset,index=neighbour_number)
        valid(neighbour.text and neighbour.text==m.Page.objects.get(
            asset=row.applied_asset,index=neighbour_number).text,"neighbour_changed")
        part = dict(raw,pdf_page=neighbour_number,selection_start=0,selection_end=min(len(neighbour.text),20),
                    content_hash=digest(neighbour.text))
        pair = [refs[0],part] if neighbour_number>n else [part,refs[0]]
        merged = dict(pair[0], anchors=pair,content_hash=digest("|".join(p["content_hash"] for p in pair)))
        refs += [part,merged]
        original_digest = digest(refs)
        changed = {}
        for start in range(0,len(refs),12):
            fresh()
            group = refs[start:start+12]
            checked = [research.resolve_reference(ref,user) for ref in group]
            valid(all(ref["source_status"]=="unavailable" and not ref.get("quote") for ref in checked),"stale_open")
            valid(support.attach_reviews(reader,[(group,checked)]),"no_current_change")
            for pos,result in enumerate(checked,start):
                check()
                packet = result.get("revision_review")
                valid(packet and not packet["implies_agreement"] and result["source_status"]=="unavailable"
                      and not result.get("quote"),"reference_changed")
                for value in packet["parts"]:
                    valid(not value["selection_verified"] and value["current_revision"]==str(current.document_revision_id)
                          and value["prior_revision"]==str(old.pk),"changed_scope")
                    if value["pdf_page"]==neighbour_number:
                        valid(value["impact"]=="page_unchanged" and "difference" not in value,"wrong_neighbour")
                        continue
                    a,b = value["prior_range"]
                    overlap = sum(e.touches(a,b) for e in edits)
                    valid(value["intersecting_changes"]==overlap,"wrong_overlap")
                    valid(value["impact"]==("selection_changed" if overlap else "context_changed"),"wrong_impact")
                    for side,text in (("before",row.original_text),("after",row.text)):
                        fragment = value["difference"][side]
                        x,y = fragment["excerpt_range"]
                        valid(text[x:y]==fragment["excerpt"] and 0<=x<=y<=len(text),"excerpt")
                    after=value["difference"]["after"]
                    x,y=after["excerpt_range"]
                    live = research.resolve_reference(dict(work_id=str(ed.work_id),edition_id=str(ed.pk),
                        asset_id=str(row.applied_asset_id),document_revision_id=str(current.document_revision_id),
                        pdf_page=n,content_hash=digest(row.text),selection_start=x,selection_end=y),user,strict=True)
                    valid(live["reader_url"]==value["reader_url"] and live["quote"]==after["excerpt"],
                          "reader_mismatch")
                    totals["reader_resolutions"]+=1
                    left,right=(tuple(value["difference"][side]["range"]) for side in ("before","after"))
                    valid(any(e.before==left and e.after==right for e in edits),"wrong_change")
                    changed[(left,right)] = True
        valid(len(changed)==len(edits),"unseen_change")
        valid(digest(refs)==original_digest,"moved_selection")
        invalid = [dict(raw,content_hash="0"*64),dict(raw,work_id=next(
            v["work"] for v in items if v["work"]!=str(ed.work_id))),
            dict(merged,anchors=[pair[0],dict(pair[1],selection_end=999999)])]
        valid(not compare.comparisons(reader,invalid),"false_comparison")
        totals.update(events=1,retained_neighbours=1,composite=1,controls_refused=3,
                      distinct_shown=len(changed),differences=len(edits),probes=len(refs))
        entries.append(digest([original_digest,current.pk,row.pk,sorted(changed)]))
        fresh()
    valid(totals["events"] and totals["current_editions"]==58,"incomplete")
    files = [Path(__file__),*[Path(m.__file__) for m in (research,compare,support,research_replay,research_views,change)]]
    receipt=dict(protocol=VERSION,shelf=SHA,code={p.name:sha(p) for p in files},
                 counts=dict(totals),samples=key([controls,entries]),inputs="synthetic_locators_actual_adoptions")
    stamp=key(receipt)
    fresh()
    store.put(stamp,receipt)
    store.event(VERSION,stamp,"readonly",counts=dict(totals))
    print(stamp,dict(totals),flush=True)


if __name__=="__main__":
    safe(lambda:guarded(VERSION,audit))
