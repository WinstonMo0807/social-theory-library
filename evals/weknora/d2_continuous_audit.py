"""Verify the two independent passes, adversarial withdrawal, and distant reading permissions."""
from pathlib import Path
from collections import Counter, defaultdict
import sys
from time import sleep

from d2_continuous import CATALOG, MODEL, FOLDER, guarded, safe, freeze, locked, valid, sha, key, selections, sources
from d2_continuous_notes import SEAL, annotate
from d2_discourse import Reader
from d2_work import desk, BASE

LEDGER = "d19b40bea3d44c51c544ecd6208e123ac815fec761d616a91cbeb5ad438ccc90"


def run(check,store,focus_seal):
    from catalog.services.retrieval import continuous_review as rv, continuous_focus as focus
    from catalog.services.retrieval import continuous_links as links, quotation_scope as quotes
    from catalog.services.academic_reading import digest
    from django.contrib.auth import get_user_model
    from reading.academic_reference import research_reference
    from reading import research
    ledger = locked(FOLDER/"ledger.json",LEDGER)
    spec = locked(FOLDER/"plan.json",SEAL)
    tagged = locked(FOLDER/"roles.json",ledger["replies"])
    data = locked(FOLDER/"focus.json",focus_seal)
    valid(data["roles"] == ledger["replies"] and ledger["plan"] == tagged["plan"] == SEAL
          and data["model"] == MODEL and data["job"] == "continuous-focus" and data["state"] == "unreviewed"
          and data["protocol"] == sha(Path(focus.__file__)) and data["bind"] == sha(Path(rv.cn.__file__))
          and data["books"].keys() == spec["books"].keys(), "focus_inputs")
    user = get_user_model().objects.get(username="stl-test-reader", is_active=True, is_staff=False)
    counts, risks, holds, links_seen, cross = (Counter() for _ in range(5))
    origins, probes, registry = [], [], {}
    def fetch(k,expected):
        check()
        v = store.get(k)
        valid(v and key(v) == expected, "receipt")
        return v
    for n,book,plan,run,rows,groups,_,current,cr in selections(check,store,SEAL):
        current()
        ed = book.source["edition"]
        user.refresh_from_db()
        valid(user.is_active and not user.is_staff, "viewer")
        atlas = store.get(spec["books"][str(n)]["atlas"])
        saved = spec["books"][str(n)]
        original, roles = rv.assignments(book,plan,atlas,saved,MODEL,
                            lambda k:fetch(k,tagged["replies"][k]),check)
        valid(original == rows and key(roles) == ledger["editions"][ed]["tags"], "changed_role")
        receipt = data["books"][str(n)]
        records, notebook = rv.replay(book,rows,roles,MODEL,saved,receipt,fetch,check,compiler=focus)
        origins.append(notebook)
        valid(len(notebook.notes)==sum(len(r["nodes"]) for r in records), "notes_lost")
        counts.update(books=1,packet=len(records),candidates=len(notebook.notes),proofs=len(notebook.proofs),
                      sentences=len(rows),empty=sum(int(r["empty"]) for r in records))
        probes.extend(links.probes(book,notebook,run))
        holds.update(code for r in records for _,code in r["holds"])
        individual = Counter()
        for r in records:
            for node in r["nodes"]:
                valid(node["outline_only"] and not node["publication_eligible"] and
                      node["voice"]=="未明" and not node["retrieval_eligible"], "promotion")
                risks.update(node["review_flags"])
                individual.update(mentions=len(node["mentions"]), frames=len(node["frames"]),
                                  has_term=int(bool(node["term"])), proposed_voice=int(node["suggested_voice"]!="未明"),
                                  has_frame=int(bool(node["frames"])),revisit=len(node["revisit"]))
                individual.update("evidence_"+e["role"] for e in node["evidence"])
        counts.update(individual)
        for j,p in enumerate(notebook.proofs):
            if not j%12:
                check()
            renewed = rv.cn.project(book,records,[p])
            valid(set(renewed.graph.nodes) == set(notebook.graph.nodes)-notebook.graph.affected([p]),"withdrawal")
        valid(rv.cn.project(book,records).dependency_map()==notebook.dependency_map(),"restoration")
        for r in rows:
            if "physical_join" not in r.flags:
                continue
            check()
            try:
                ref = research_reference(user,book,r.proof)
                reread = research.resolve_reference(ref["reference"],research.citation_reader(user),strict=True)
                valid(reread["quote"]=="\n".join(book.verify(r.proof)),"cross_page_changed")
                cross["opened"]+=1
            except ValueError as e:
                if str(e) not in ("selection_changed","address_changed"):
                    raise
                cross[str(e)]+=1
        current()
        extra = []
        # Reuse any saved answers from the free-extraction experiment. No new model calls.
        if n == 2:
            reader = Reader(check,store,0)
            for a,b in groups:
                through = a
                for entry,r in annotate(reader,rv.cn,book,run,rows,roles,a,b,current):
                    valid(through==entry[0] and entry[1]<=b,"partial_sequence")
                    through = entry[1]
                    extra.append(list(entry))
                    counts.update(detailed_candidates=len(r["nodes"]),detailed_lines=entry[1]-entry[0],
                                  detailed_holds=len(r["holds"]))
                    rv.cn.project(book,[r])
                if through<b:
                    break
        registry[ed]=dict(n=n,extra=extra,notes=len(notebook.notes),proofs=len(notebook.proofs))
        print("replayed",n,len(notebook.notes),dict(individual),flush=True)
    valid(counts["candidates"]==data["counts"]["candidates"] and counts["sentences"]==538 and
          sum(cross.values()) == ledger["continuous"]["cross"], "coverage")
    # One authorized volume at a time. The combined graph is confined to the current review process.
    all_quotes, targets = Counter(), {}
    targets_by_note = defaultdict(set)
    for n,book,plan,atlas,previous,current,cr in sources(check,store,all_books=True):
        local = Counter()
        stamps = []
        for i,run in enumerate(atlas["runs"]):
            check()
            item = quotes.audit(book,plan,run,check)
            stamps.append(item["id"])
            local.update(item["counts"])
            if str(n) in spec["books"] and run == spec["books"][str(n)]["run"]:
                registry[book.source["edition"]].update(quote_id=item["id"],marks=item["counts"])
                for marker in item["records"]:
                    quotes.markers(book,marker)
        all_quotes.update(local)
        candidates,stats = links.scan(book,probes,check)
        graph = links.graph(origins,candidates)
        visible = graph.collection(kind="reading_comparison")
        valid(len(visible)==len(candidates) and not graph.collection(kind="reading_lead"),"missing_link")
        if visible:
            for target in (visible[0]["target"], visible[-1]["parents"][0]):
                check()
                hidden = links.graph(origins,candidates,withdrawn=[target])
                valid(set(hidden.nodes)==set(graph.nodes)-graph.affected([target]), "stale_remote")
                links_seen["withdrawals"] += 1
            links_seen["target_editions"]+=1
        for row in visible:
            targets_by_note[row["origin"]].add(row["direction"])
            links_seen["cue_"+row["cue"]]+=1
        current()
        ed = book.source["edition"]
        targets[ed] = dict(summary=stats,marks=dict(local),traces=key(stamps),links=key(candidates))
        links_seen.update(stats)
        if n%4 == 0:
            print("targets",n,flush=True)
            sleep(.38)
    current()
    valid(len(targets)==58 and len(registry)==4, "missing_books")
    for direction in ("within","across","edition"):
        links_seen["notes_"+direction] = sum(direction in v for v in targets_by_note.values())
    result = dict(ledger=LEDGER, focus=focus_seal, prior=CATALOG, candidates=registry,
                  counts=dict(counts), risks=dict(risks), holds=dict(holds), cross=dict(cross),
                  targets=targets, probes=len(probes), words=len({p.word for p in probes}),
                  punctuation=dict(all_quotes), links=dict(links_seen),
                  code=[sha(Path(m.__file__)) for m in (quotes,links,rv,focus)], status="private_review")
    print("audit",freeze(FOLDER/"audit.json",result),flush=True)
    current()
    fields = ("books","windows","visited","unread","touched","blocked","blank","eligible")
    totals = {k:ledger["total"][k] for k in fields}
    path = BASE / "continuity.status.jsonl"
    if not path.exists() and not path.is_symlink():
        desk.record(BASE,"continuity","snapshot",totals)
    valid(desk.last(path)["counts"]==totals,"different_status")
    for k in ("counts","risks","holds","cross","probes","words","punctuation","links"):
        print(k,result[k],flush=True)


if __name__=="__main__":
    safe(lambda:guarded("continuous-audit",lambda check,store:run(check,store,sys.argv[1])))
