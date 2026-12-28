"""Choose a cross-work public cue pair, independently of search results and study questions."""
from collections import defaultdict

import d2_bound_packets as bp
from d2_discourse_plan import guarded
from d2_prefix import safe
from d2_unseen import key, valid


def pair(check, store):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.retrieval import argument_reading as ar, wiki_passages as pages
    from catalog.services.retrieval.weknora import approved, revalidate_public
    from catalog.services.retrieval.compiled_evidence import identity
    import context_desk as ctx
    docs, items, _, current = bp.inputs(check, store)
    guide = ctx.artifact(ctx.MANIFEST)
    works = {i["work"] for i in items}
    index = MentionIndex(vocabulary(works))
    pilot = bp.selected(items)
    ordered = sorted((i for i in items if i["access"] == "public"),
                     key=lambda i: (i != pilot, i["kw"], i["edition"]))
    left = {}
    for item in ordered:
        current()
        ed = item["edition"]
        pointer = docs["books"][ed]
        plan = store.get(pointer["key"])
        valid(identity(plan) == pointer["body"] and plan["info"] == bp.plans.snapshot(g,item), "plan")
        book = authorized_volume(item,["public"],check)
        ptr = guide["books"][ed]
        lookup = ar.ArgumentIndex(book,ctx.artifact(ptr["key"],ptr["body"]),index,check)
        by_page = defaultdict(list)
        for group in plan["groups"]:
            for doc, page, start, end, *_ in group["rows"]:
                by_page[page].append((end-start, doc, start, end))
        selected = set()
        targets = set()
        for node in ar.passage_links(lookup, check).collection(kind="passage_cue"):
            role = node["role"]
            if role not in pages.LABELS:
                continue
            target = node["target_kind"], node["target"]
            if (left and target not in left) or (*target,role) in targets:
                continue
            n, a, b = node["span"]
            windows = sorted((size,doc) for size,doc,x,y in by_page[n] if x<=a<b<=y)
            if windows:
                selected.add(windows[0][1])
                targets.add((*target,role))
        if not selected:
            continue
        sources = {}
        ids = sorted(selected)
        for j in range(0,len(ids),32):
            check()
            sources.update(approved(g,[item["scope"]],["public"],{},sample=ids[j:j+32]))
        blocks = pages.public_blocks(lookup,sources,check)
        candidates = []
        for k, block in blocks.items():
            e = block["evidence"]
            tag = (e["target_kind"], e["target"])
            if item == pilot:
                left.setdefault(tag,[]).append((k,block,{d:v for d,v in sources.items() if v[0].anchor == e["anchor"]}))
            elif tag in left:
                for origin, initial, docs_left in left[tag]:
                    a = initial["evidence"]
                    if a["work"] != e["work"]:
                        priority = (a["role"] != "definition", e["role"] not in ("condition","objection"),
                                    a["role"] == e["role"], a["page"], e["page"], origin, k)
                        candidates.append((priority,origin,initial,docs_left,k,block))
        if candidates:
            _, origin, initial, old, k, block = min(candidates,key=lambda v:v[0])
            both = {origin:initial, k:block}
            bound = {**old,**{d:v for d,v in sources.items() if v[0].anchor == block["evidence"]["anchor"]}}
            valid(len(bound)==2 and len({v[0].edition for v in bound.values()})==2,"missing_anchors")
            def live():
                current()
                revalidate_public(bound,g)
                valid(MentionIndex(vocabulary(works)).fingerprint == index.fingerprint, "vocabulary")
                check()
            live()
            print("paired",key(both),[(b["evidence"]["page"],b["evidence"]["role"])
                                     for b in both.values()],flush=True)
            return both, live, bound
    raise ValueError("no_pair")


if __name__=="__main__":
    safe(lambda:guarded("circulation-pair",pair))
