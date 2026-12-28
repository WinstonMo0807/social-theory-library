"""Rebind literal scope hints to signed reply fields, original page characters and draft roles."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path

from books import knowledge,shelf_step
from contexts.session import protected,safe
from d2_discourse_plan import BASE,desk,key,sha,valid
from d2_scholar_trial import limited


def points(ref):
    return {(s["page_id"],i) for s in ref["segments"] for i in range(s["start"],s["end"])}


def verify(book, node, pointers, record, entry, answer):
    raw = answer["reply"]["判断"][entry["unit"]["position"]]
    unit = entry["unit"]
    valid(unit["scope"]==raw["范围"] and unit["statement"]==raw["释义"]
          and node["target"]==unit["id"] and node["record"]==record["id"]
          and (not raw["范围"].strip())==("blank" in node["tags"])==(node["group"]=="empty")
          and bool(raw["限定"])==("qualifies" in node["tags"])
          and not node["publication_eligible"] and not node["retrieval_eligible"]
          and node["approval"]=="unreviewed", "altered_draft")
    valid(len(set(node["refs"]))==len(node["refs"]), "duplicate_link")
    clauses = [(points(e["ref"]),e["role"]) for e in entry["selected"]]
    evidence = set().union(*(v for v,_ in clauses))
    body = {r["id"]:r for r in record["context"] if r["id"] in {p["id"] for p in record["coverage"]}}
    quoted = node["occurrence"]
    checks = node["hits"] + ([dict(id=quoted,where=node["group"],roles=node["roles"])] if quoted else [])
    for part in node["fields"]:
        text = raw["范围"][part["start"]:part["stop"]]
        if part["id"]:
            valid(part["field"] and text and part["where"] in ("selected","partial","elsewhere"),"bad_field")
            checks.append(part)
        else:
            valid(part["where"] not in ("selected","partial","elsewhere"),"lost_field")
    for row in checks:
        proof = pointers[row["id"]]
        exact = "".join(book.verify(proof))
        chosen = points(proof)
        valid(chosen and proof["id"] in node["refs"] and
              any(chosen <= points(ref) for ref in body.values()),"outside_source")
        if "parent" in row:
            valid(chosen <= points(body[row["parent"]]) and row["repeated"]==(exact in raw["释义"]),
                  "wrong_parent")
        else:
            text = raw["范围"] if "field" not in row else raw["范围"][row["start"]:row["stop"]]
            valid(exact==text and sum("".join(book.verify(x)).count(exact)
                  for x in body.values())==1,"non_literal")
        expected = "selected" if chosen<=evidence else "partial" if chosen & evidence else "elsewhere"
        valid(row["where"]==expected and set(row["roles"])=={r for v,r in clauses if chosen & v},
              "wrong_use")
    return raw


def measure(node):
    tags=set(node["tags"])
    hits=node["hits"]
    flags = Counter(drafts=1)
    flags.update([node["group"]])
    flags.update(tags)
    if "blank" in tags:
        flags.update(blank_with_role=int("qualifies" in tags),blank_with_cues=int(bool(hits)),
                     blank_inside=int("inside" in tags),blank_outside=int("outside" in tags),
                     blank_echo=int("in_statement" in tags),
                     blank_no_hint=int(not hits and "qualifies" not in tags),
                     blank_inside_no_echo=int("inside" in tags and "in_statement" not in tags))
    fields=node["fields"]
    if fields:
        flags.update(drafts_occurrence=int(any(f["id"] for f in fields)),
                     drafts_in_support=int(any(f["where"]=="selected" and "supports" in f["roles"] for f in fields)),
                     drafts_no_match=int(not any(f["id"] for f in fields)),
                     complete_literal=int(all(f["where"]=="selected" for f in fields)),
                     full_unfinished=int("full" in tags and fields[-1]["where"] in ("unparsed","unfinished")))
        for f in fields:
            flags.update(["field_"+f["where"]])
    if node["group"]=="selected":
        flags.update(literal_support=int("supports" in node["roles"]),
                     literal_example_only=int(node["roles"]==["illustrates"]))
    if "qualifies" in tags:
        flags.update(role_without_cue=int(not hits))
    for hit in hits:
        flags.update(["hint_"+hit["kind"]])
    return flags


def unselected_check(view,records,policy,watch,counts):
    from catalog.services.research import reading_gaps as gaps,scope_evidence as se
    expected = []
    before = Counter()
    for r in records:
        watch()
        declined = any(e["unit"]["id"] not in view.entries for e in r["entries"])
        touched = any(ref["id"] in policy["contexts"] for ref in r["context"])
        scope = {v["id"] for v in r["coverage"]}
        excluded = declined or touched
        before.update(sentences=len(scope),deferred=len(scope) if excluded else 0)
        for p in r["context"]:
            if p["id"] not in scope:
                continue
            selections = []
            for e in r["entries"]:
                selected = [points(q["ref"]) for q in e["selected"] if q["parent"]==p]
                if selected:
                    selections.append(set.union(*selected))
            coords = [(s["page_id"],i) for s in p["segments"] for i in range(s["start"],s["end"])]
            text = "".join(view.book.verify(p))
            valid(len(coords)==len(text),"wrong_length")
            for kind,a,b,_ in se.wording(text):
                where = set(coords[a:b])
                if excluded:
                    before.update(excluded=1)
                elif any(where<=chosen for chosen in selections):
                    before.update(covered=1)
                else:
                    mode = ("empty_batch" if not r["entries"] else "unused" if not selections else
                            "partial" if any(where & s for s in selections) else "elsewhere")
                    before.update([kind,mode])
                    expected.append((where,text[a:b],p,mode))
    rows = []
    for card,(coords,word,parent,mode) in zip(gaps.unselected(view,records,"",policy["contexts"],watch),
                                            expected,strict=True):
        cue = card["evidence"][0][0]
        valid(points(cue)==coords and word=="".join(view.book.verify(cue)) and
              card["evidence"][-1][0]==parent,"different_phrase")
        valid(not any(s in card["text"] for s in ("机器建议为","已确认")),"asserted_meaning")
        rows.append(dict(id=card["id"],mode=mode,keys=[key([ref["id"],i,label])
             for ref,label in card["evidence"] for i in range(len(ref["segments"]))]))
    valid(len({c["id"] for c in rows})==len(rows),"duplicate_phrase")
    before.update(cards=len(rows))
    counts.update(before)
    return rows


def run(check,store,args):
    from catalog.services.research import book_review,reading_alternatives as alt,scope_evidence as se
    from catalog.services.research import compilation_receipts,scan_dependencies,scan_queue
    import book_review_desk as ui
    watch,budget = limited(store,check)
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    status = desk.last(BASE/scan_dependencies.STATUS)
    policy = ui.artifact(plan["layout"])
    report = ui.artifact(plan["knowledge"])
    active = report["result"]["units"]
    allowed = alt.usable(report,status,policy,scan_dependencies.VERSION,scan_queue.INDEX)
    earlier = ui.artifact(args.before)
    point = ui.artifact(args.middle)
    valid(earlier["result"]["units"].items() <= point["result"]["units"].items() <= active.items()
          and earlier["state"]==point["state"]==report["state"]=="private_only", "not_additive")
    older = earlier["result"]["units"].keys()
    prior = point["result"]["units"].keys()
    pilot = prior-older
    total,raw_counts,buckets = Counter(),Counter(),defaultdict(Counter)
    entries,checked,books = set(),set(),{}
    overlooked,coverage = {},Counter()
    blocks = defaultdict(list)
    dimensions = defaultdict(Counter)
    for item in items:
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        if not part["summary"]["counts"]["second"]:
            continue
        current()
        book,records,_,_ = knowledge.reopen(item,access,part,watch)
        fetch = compilation_receipts.bound(ui.artifact,ui.artifact(part["entry"]["ledger"]),part["entry"])
        view = book_review.EditionReview(book,records,allowed,watch)
        mapping = {}
        for record in records:
            watch()
            src = record["source"]
            raw = fetch(src["input"],src["response"])
            valid(raw["model"]==src["model"], "different_model")
            rows = record["entries"]
            gaps = 0
            for entry in rows:
                u = entry["unit"]
                uid = u["id"]
                valid(uid not in entries and u["scope"]==raw["reply"]["判断"][u["position"]]["范围"],
                      "changed_scope")
                entries.add(uid)
                mapping[uid] = record,raw
                gaps+=int(not u["scope"].strip())
                raw_counts.update(drafts=1,limit=int(bool(raw["reply"]["判断"][u["position"]]["限定"])))
            if rows:
                blocks[(ed,src["initial"])].append((len(rows)-gaps,gaps))
                raw_counts.update(packets=1,blank=gaps,solid_blank=int(gaps==len(rows)),
                                  mixed=int(0<gaps<len(rows)),filled=int(not gaps))
        overlooked[ed] = unselected_check(view,records,policy,watch,coverage)
        audit = se.project(view,records,watch)
        saved = []
        for nodes,c in zip(audit.batches,se.cards(view,audit,"",watch),strict=True):
            watch()
            valid(len(set(ref["id"] for ref,_ in c["evidence"]))==len(c["evidence"]), "duplicate_anchor")
            keys = []
            for n in nodes:
                uid = n["target"]
                valid(uid not in checked and n in audit.graph.backlinks(uid), "duplicate")
                checked.add(uid)
                record,answer = mapping[uid]
                entry = view.entries[uid]
                row = verify(book,n,audit.proofs,record,entry,answer)
                valid(n in audit.graph.backlinks(record["source"]["response"]), "detached")
                for f in n["fields"]:
                    dimensions[f["field"] or "unparsed"][f["where"]]+=1
                counts = measure(n)
                total.update(counts)
                group = "prior_batch" if uid in pilot else "new" if uid not in prior else "earlier"
                buckets[group].update(counts)
                if uid in pilot:
                    buckets["prior_batch_kinds"][row["类别"]]+=1
                keys.append([uid,n["id"],n["group"],n["tags"]])
            saved.append(dict(id=c["id"],members=keys,source=nodes[0]["record"],
                              proofs=[r["id"] for r,_ in c["evidence"]]))
        if audit.batches:
            # Revoke the input for each packet, ensuring that no rendered sibling survives by other paths.
            for batch in audit.batches:
                watch()
                origin = mapping[batch[0]["target"]][0]["source"]["response"]
                affected = audit.graph.affected([origin])
                valid(affected=={n["id"] for n in batch},"bad_dependency")
                total.update(dependency_checks=1)
            sample = audit.batches[0]
            source = mapping[sample[0]["target"]][0]["source"]["response"]
            changed = se.project(view,records,watch,withdrawn=[source])
            valid(audit.batches[1:]==changed.batches and not changed.graph.backlinks(source)
                  and se.project(view,records,watch).batches==audit.batches, "hold_failed")
            total.update(hold_restore=1)
        books[ed]=saved
        budget.measure(0,"scope_readback")
        print("book",part["ordinal"],len(view.entries),len(saved),flush=True)
        del view,book,audit,records,mapping
    current()
    valid(entries==active.keys() and checked==allowed and raw_counts["blank"]==report["counts"]["no_scope"]
          and raw_counts["drafts"]==len(active), "lost_scope")
    total.update(editions=len(items),withheld=len(entries)-len(checked),groups=sum(map(len,books.values())))
    # Compare output behaviour within the same initial reading. Count unlabelled pairs
    # only where the same parent has both within-reply and across-reply pairs.
    pairs = Counter()
    for bucket in blocks.values():
        within = sum((a+b)*(a+b-1)//2 for a,b in bucket)
        if len(bucket)<2 or not within:
            continue
        diff = sum(a*b for a,b in bucket)
        x,y = map(sum,zip(*bucket))
        pairs.update(parents=1,within=within,within_different=diff,
                     across=(x+y)*(x+y-1)//2-within,across_different=x*y-diff)
    print("same_parent",dict(pairs),flush=True)
    for field,d in dimensions.items():
        print("dimension",field,dict(d),flush=True)
    valid(coverage["sentences"]==receipt["counts"]["second"],"lost_lines")
    print("overlooked",dict(coverage),flush=True)
    result = dict(source=args.after,knowledge=plan["knowledge"],layout=plan["layout"],
                  overlooked=overlooked,coverage=dict(coverage),
                  bounds=[args.before,args.middle],books=books,counts=dict(total),raw=dict(raw_counts),
                  pairs=dict(pairs),dimensions={k:dict(v) for k,v in dimensions.items()},
                  groups={k:dict(v) for k,v in buckets.items()},version=se.VERSION,publication=False,
                  academic_acceptance=None,program=[sha(Path(m.__file__)) for m in
                  (ui,se,se.ar,se.argument_roles,se.marks,se.marks.origin,alt,ui.reading_gaps)],audit=sha(Path(__file__)))
    stamp = key(result)
    store.put(stamp,result)
    current()
    valid(ui.artifact(stamp)==result,"lost_proof")
    print("raw",result["raw"],flush=True)
    for k in ("prior_batch","prior_batch_kinds","new"):
        print(k,result["groups"].get(k,{}),flush=True)
    print("verified",stamp,result["counts"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    for k in ("after","before","middle"):
        cli.add_argument("--"+k,required=True)
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    safe(lambda:protected("scope-evidence",False,lambda check,store:run(check,store,args)))
