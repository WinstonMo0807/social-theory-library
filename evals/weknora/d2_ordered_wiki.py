"""Replay live D2 second readings into private Wiki worksheets, never public knowledge."""
from collections import Counter, defaultdict
from pathlib import Path

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_work import shelf, SHA

VERSION = "ordered-wiki-2"


def sources(check):
    """Restore signed-off *inputs* only. None of these units has academic approval."""
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog import models as m
    import chapter_thread_desk as ui
    from catalog.services.retrieval import correction_history
    from catalog.services.academic_reading import digest

    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","not_readonly")
    items, access, scope = shelf(check)
    head, data = ui.current()
    valid(data,"no_preview")
    initial = ui.ui.current()
    stages = [initial, ui.ui.increment(initial), data[1]]
    manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    users = get_user_model().objects.filter(is_active=True)
    actor = users.get(username="stl-test-admin")
    def fresh():
        scope()
        statuses, active = ui.allowed(ui.current_operator(actor),manifest,[v["edition"] for v in items])
        valid(all(i["access"] in statuses and all(i[k]==v for k,v in active[i["edition"]].items())
                  for i in items) and ui.last(ui.LOG)==head and users.filter(pk=actor.pk).exists(),
              "shelf_changed")
    fresh()
    valid(all(stage[2]["shelf"] == ui.SHELF and
              stage[3]["index"].keys()=={item["edition"] for item in items} for stage in stages),
          "different_shelf")
    available = {item["asset"]:item for item in items}
    events, withdrawn = [], set()
    edits = m.PageTextRevision.objects.filter(applied_asset_id__in=available, confirmed=True,
        review_only=False,applied_at__isnull=False).select_related("document_revision").order_by("pk")
    for row in edits:
        check()
        book = ui.authorized_volume(available[str(row.applied_asset_id)],access,check,raw_only=True)
        event = correction_history.adopted(row,book,actor,check)
        withdrawn.update([str(row.asset_id),str(row.document_revision_id)])
        events.append(digest([row.publication_event_id,event["old_witness"],event["current_witness"]]))
    fresh()
    return items,access,manifest,stages,head["checkpoint"],events,withdrawn,fresh


def reopen(item,access,manifest,stages,check):
    import chapter_thread_desk as ui
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.retrieval import ordered_wiki as wiki
    from catalog.services.academic_reading import digest

    ed = item["edition"]
    final = stages[-1]
    book = ui.authorized_volume(item,access,check)
    records,_ = ui.ui.rebuild(book,manifest[ed],final,check)
    queue = ui.artifact(final[3]["index"][ed]["queue"])
    def entries(stage):
        slot = stage[2]["books"][ed]
        wanted = [v[-1] for v in slot["bindings"]]
        keys = set(wanted)
        group = [r for r in records if r["id"] in keys]
        valid([r["id"] for r in group]==wanted and slot["snapshot"]==book.snapshot and
              digest(wiki.oc.project(book,group).dependency_map())==slot["graph"],"old_graph_mismatch")
        return group
    if item["access"]!="public":
        try:
            list(wiki.pages(book,records,queue,"",check))
        except ValueError as error:
            valid(str(error)=="wrong_scope","unexpected_refusal")
        else:
            raise ValueError("registered_projection")
        return records, []
    published = source_queryset("edition",["public"]).filter(pk=ed,work_id=item["work"],
        active_catalog_revision__document_revision_id=item["rev"],
        active_catalog_revision__reader_asset_id=item["asset"]).values_list(
            "active_catalog_revision__snapshot",flat=True).get()
    title=published["work"]["title"]
    valid(title and title.strip(),"missing_published_title")
    return records,[list(wiki.pages(book,entries(stage),queue,title,check)) for stage in stages]


def check_blocks(page, records, check, stats):
    # Expected uses are computed directly from saved clause roles, independently
    # of the reverse links. A complete sentence can also supply input context.
    direct,contexts=defaultdict(set),defaultdict(set)
    excerpts=defaultdict(set)
    from catalog.services.academic_reading import digest
    for row in records:
        for entry in row["entries"]:
            uid = entry["unit"]["id"]
            if uid not in page.blocks:
                continue
            for p in entry["selected"]:
                direct[p["ref"]["id"]].add(uid)
                # Derive the identifier from the original binding, never from Wiki dependencies.
                ref=p["ref"]
                excerpt=dict(kind="引据",state="machine_candidate",edition=ref["edition"],
                    evidence=[dict(role="source",ref=ref)],statement="原文片段",review_flags=["check_use"],
                    approval="unreviewed",voice="未明",speaker_verified=False,retrieval_eligible=False,
                    publication_eligible=False)
                excerpts[digest(excerpt)].add(uid)
                stats["whole_sentence"]+=int(ref==p["parent"])
                stats["public_"+p["role"]]+=1
                stats["source_locations"]+=len(p["ref"]["segments"])
            for ref in row["context"]:
                contexts[ref["id"]].add(uid)
    full=page.render()
    for index,ref in enumerate(sorted(direct.keys() | contexts.keys())):
        if not index%16:
            check()
        targets=direct[ref] | contexts[ref]
        valid(page.graph.affected([ref])==targets,"over_or_under_withdrawal")
        remaining={uid for uid in page.blocks if uid not in targets}
        result=page.render([ref])
        valid([row for row in full["draft"]["dependencies"] if row[0] in remaining]
              ==result["draft"]["dependencies"],"wrong_held_set")
        valid(all((body in result["draft"]["content"])==(uid in remaining)
                  for uid,body in page.blocks.items()),"changed_unrelated_block")
        stats["single_holds"]+=1
        stats["context_only_holds"]+=int(not direct[ref])
        stats["shared_inputs"]+=int(len(targets)>1)
        stats["retained_blocks"]+=len(remaining)
    for i,(subject,users) in enumerate(excerpts.items()):
        if not i%16:
            check()
        valid(page.graph.affected([subject])==users,"wrong_excerpt_dependencies")
        held=page.render([subject])["draft"]
        valid([r for r in full["draft"]["dependencies"] if r[0] not in users]==held["dependencies"]
              and all((body in held["content"])==(uid not in users) for uid,body in page.blocks.items()),
              "wrong_excerpt_removal")
        stats["excerpt_holds"]+=1
        stats["excerpt_uses"]+=len(users)
    valid(page.render()==full,"failed_to_restore")


def audit(check,store):
    from catalog.services.retrieval import ordered_wiki as wiki, wiki_updates, wiki_delivery, correction_history
    from catalog.services import academic_notebook, academic_links
    from d2_ordered_delivery import exercise

    items,access,manifest,stages,preview,events,withdrawn,fresh = sources(check)
    stats = Counter(editions=len(items),adopted=len(events))
    incremental = []
    for n,item in enumerate(items,1):
        check()
        if item["edition"] not in stages[-1][2]["books"]:
            continue
        fresh()
        records,history = reopen(item,access,manifest,stages,check)
        units = {e["unit"]["id"] for r in records for e in r["entries"]}
        stats["all_proposals"]+=len(units)
        if not history:
            stats["refused_editions"]+=1
            stats["local_only"]+=len(units)
            continue
        stats["public_editions"]+=1
        stats["public_proposals"]+=len(units)
        valid({uid for p in history[-1] for uid in p.blocks}==units,"missing_note")
        for page in history[-1]:
            check()
            check_blocks(page,records,check,stats)
            series = [p for group in history for p in group if p.spec==page.spec]
            changed = page.graph.affected(withdrawn)
            stats["adoption_hits"]+=len(changed)
            valid(not changed and page.render()==page.render(withdrawn),"unexpected_correction_overlap")
            stages_used = exercise(series,check,stats)
            if len(stages_used)>1:
                incremental.append(dict(index=n,projection=page.spec["page_metadata"]["projection"],
                                     stages=stages_used))
        print("verified",n,len(units),len(history[-1]),flush=True)
    valid(stats["editions"]==58 and stats["all_proposals"]==stages[-1][2]["counts"]["proposals"]
          and stats["local_only"] and stats["public_proposals"] and events and incremental,"incomplete")
    fresh()
    modules=[wiki,wiki.oc,wiki_updates,wiki_delivery,academic_notebook,academic_links,correction_history]
    files=[Path(m.__file__) for m in modules]+[Path(__file__),Path(__file__).with_name("d2_ordered_delivery.py")]
    report=dict(protocol=VERSION,shelf=SHA,preview=preview,events=events,counts=dict(stats),
        code={p.name:sha(p) for p in files},mode="offline_replay",series=incremental)
    stamp=key(report)
    store.put(stamp,report)
    store.event(VERSION,stamp,"readonly",counts=dict(stats))
    print(stamp,dict(stats),flush=True)


if __name__=="__main__":
    safe(lambda:guarded(VERSION,audit))
