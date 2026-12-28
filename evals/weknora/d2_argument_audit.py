"""Resumable source check, not a relevance test. No questions, labels or model calls."""
from collections import Counter, defaultdict
from hashlib import sha256
import os
from pathlib import Path
import time

from d2_work import BASE, SHA, desk, TrialGuard, shelf, volume
from d2_voice_control import protection


def neighborhood(book, proof, stats, ar, ensure):
    rows, gaps = ar.surroundings(book, proof)
    actual = []
    for kind, ref in rows:
        texts = book.verify(ref)
        if kind == "focus":
            ensure(ref == proof, "moved_selection")
        for s, text in zip(ref["segments"], texts, strict=True):
            actual.append((kind, s["page_number"], s["start"], s["end"], text))
    first, last = proof["segments"][0], proof["segments"][-1]
    lo, hi = first["page_number"], last["page_number"]
    a, b = first["start"], last["end"]
    expected, blank = [], []
    for n in range(max(1,lo-1), min(hi+1,len(book.pages))+1):
        text = book.pages[n-1].text
        if n < lo and a >= ar.WIDTH or n > hi and len(book.pages[hi-1].text)-b >= ar.WIDTH:
            continue
        if not text.strip():
            blank.append(n)
            continue
        if n <= lo:
            end = a if n == lo else len(text)
            start = max(0,end-ar.WIDTH)
            if text[start:end].strip():
                expected.append(("before", n, start, end, text[start:end]))
        for s in proof["segments"]:
            if s["page_number"] == n:
                x,y = s["start"],s["end"]
                expected.append(("focus",n,x,y,text[x:y]))
        if n >= hi:
            start = b if n == hi else 0
            end = min(len(text),start+ar.WIDTH)
            if text[start:end].strip():
                expected.append(("after",n,start,end,text[start:end]))
    ensure(actual == expected and gaps == blank, "wrong_margin")
    stats["margin_pieces"] += sum(k != "focus" for k,*_ in actual)
    stats["blank_stops"] += len(gaps)


def sources(book, candidates, access, check):
    from catalog.services.academic_reading import ensure
    from catalog.services.retrieval.locators import current_source_locators
    keys = sorted({c["anchor"] for c in candidates})
    locations = {}
    for i in range(0,len(keys),32):
        check()
        locations.update(current_source_locators([dict(anchor_id=k) for k in keys[i:i+32]], access))
    ensure(sorted(locations) == keys, "missing_anchor")
    for c in candidates:
        loc = locations[c["anchor"]]
        for source, field, attr in (("asset","asset","asset_id"), ("rev","revision","document_revision_id"),
                                    ("edition","edition","edition_id")):
            ensure(book.source[source] == c[field] == loc[attr], "changed_anchor")
        proof = book.evidence(c["segments"])
        ensure(book.source["revision"] == c["source_revision"] and loc["content_hash"] == c["checksum"]
               and c["segments"] == [[s["page_number"],s["start"],s["end"]] for s in loc["segments"]]
               and c["segment_hashes"] == [s["content_hash"] for s in loc["segments"]]
               and book.verify(proof) == [s["exact"] for s in loc["segments"]], "anchor_text")
    return len(keys)


def inspect(book, plan, index, candidates, check, actor):
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import argument_reading as ar, scholarly_context as ctx
    stats = Counter(editions=1, pages=len(book.pages), windows=len(plan["parts"]),
                    headings=len(book.headings), candidates=0)
    stats.update("heading_"+h["kind"] for h in book.headings)
    for left,right in zip(book.pages,book.pages[1:]):
        stats["boundaries"] += 1
        if not (left.text.strip() and right.text.strip()):
            stats["blank_edge"] += 1
            continue
        stats["text_edge"] += 1
        stats["last_numeric"] += left.text.strip().splitlines()[-1].strip().isdigit()
        stats["first_numeric"] += right.text.strip().splitlines()[0].strip().isdigit()
    for j, part in enumerate(plan["parts"]):
        if j % 32 == 0:
            check()
        ref = book.evidence(part["ranges"])
        ensure(ref["id"] == part["proof"], "changed_window")
        for span in part["ranges"]:
            ensure(index.outline.locate(*span)[0] == part["group"], "wrong_chapter")
        stats["multisegment"] += len(part["ranges"]) > 1
        stats["segments"] += len(part["ranges"])
        if len(part["ranges"]) > 20:
            from reading.academic_reference import research_reference
            texts = ar.verify_reading(book,ref,lambda p:research_reference(actor,book,p),check)
            ensure(texts == book.verify(ref), "long_reader")
            stats["long_windows"] += 1
            stats["long_segments"] += len(texts)
        stats["unassigned_windows"] += part["group"] is None
        neighborhood(book, ref, stats, ar, ensure)

    graph = ar.passage_links(index, check)
    nodes = graph.collection(kind="passage_cue")
    stats["cue_blocks"] = len(nodes)
    stats["cue_sentences"] = len({r["refs"][0] for r in nodes})
    stats["mentions"] = len(graph.nodes)-len(nodes)
    # Independent trigger, sentence and term pins. Verify reverse addresses and partial withdrawal.
    spans = defaultdict(set)
    objects = defaultdict(lambda:defaultdict(set))
    for i,row in enumerate(nodes):
        if i % 128 == 0:
            check()
        source, cue = row["refs"]
        parent, = row["parents"]
        mention = graph.nodes[parent]
        n,a,b = row["span"]
        x,y = row["trigger"]
        ensure(book.evidence([(n,x,y)])["id"] == cue and book.evidence([(n,a,b)])["id"] == source
               and book.evidence([mention["span"]])["id"] == mention["refs"][0]
               and all(row in graph.backlinks(k) for k in (cue,source,parent))
               and not row["publication_eligible"] and not row["retrieval_eligible"], "broken_link")
        spans[(n,a,b)].add((row["term"], *mention["span"][1:]))
        objects[row["target_kind"],row["target"]][row["role"]].add((n,a,b))
    stats["object_files"] = len(objects)
    for roles in objects.values():
        limits = set().union(*(roles[role] for role in ("condition","revision","objection")))
        definitions = roles["definition"]
        if definitions and limits:
            gap = max(max(definitions)[0]-min(limits)[0], max(limits)[0]-min(definitions)[0])
            stats["definition_limit_different_pages"] += gap > 0
            stats["definition_limit_10pp"] += gap >= 10
    if nodes:
        row = nodes[len(nodes)//2]
        mention = graph.nodes[row["parents"][0]]
        for source in (*row["refs"],*row["parents"],*mention["refs"]):
            check()
            left = ar.passage_links(index, check, withdrawn=[source])
            ensure(graph.nodes.keys()-graph.affected([source]) == left.nodes.keys()
                   and not left.backlinks(source), "withdrawal_drift")
            stats["omissions"] += 1
        ensure(ar.passage_links(index,check).nodes == graph.nodes, "restore_drift")
        stats["restores"] += 1

    for i,c in enumerate(candidates):
        if i % 16 == 0:
            check()
        ref = book.evidence(c["segments"])
        neighborhood(book, ref, stats, ar, ensure)
        stats["candidates"] += 1
        ensure(len(c["segments"]) == 1, "new_pool")
        n,a,b = c["segments"][0]
        text = book.pages[n-1].text
        stats["near_edge"] += (n > 1 and a <= 120 or n < len(book.pages) and len(text)-b <= 120)
        known = {ctx.ROLES[k] for k,_,_ in ctx.signals(text[a:b],0)}
        tail = text[b:b+ar.WIDTH]
        # Never synthesize a trigger by joining half-words across a physical margin.
        parts = [tail]
        if len(tail) < ar.WIDTH and n < len(book.pages):
            parts.append(book.pages[n].text[:ar.WIDTH-len(tail)])
        extra = {ctx.ROLES[k] for p in parts for k,_,_ in ctx.signals(p,0)} - known
        for role in ("condition","objection","revision","note"):
            stats[role+"_after_only"] += role in extra
        entries = list(index.destinations(ref, check))
        stats["matched_term"] += bool(index.terms(ref))
        stats["other_passages"] += bool(entries)
        stats["other_page"] += any(addr[0] != n for addr,_ in entries)
        stats["other_10pp"] += any(abs(addr[0]-n) >= 10 for addr,_ in entries)
        groups = {index.outline.locate(*addr)[0] for addr,_ in entries} - {None}
        stats["multiple_named_sections"] += len(groups) >= 2
        for addr,forms in entries:
            ensure(set(forms) <= spans[addr] and not ar.overlaps(ref["segments"],*addr), "bad_route")
        if entries:
            link = index.read(ref, max(entries,key=lambda e:abs(e[0][0]-n)))
            book.verify(link["reference"])
            ensure(link["source"] == ref["id"] and link["cues"] and link["matches"], "unbound")
    return dict(counts=dict(stats), blocks=digest(graph.nodes), snapshot=book.snapshot)


def audit(monitor):
    tick = 0
    def check(force=False):
        nonlocal tick
        if force or time.monotonic()-tick > .3:
            protection(monitor)
            tick = time.monotonic()
    items,access,scope = shelf(check)
    from django.contrib.auth import get_user_model
    import blind_review as blind
    import context_desk as cd
    from theory_jobs import Archive
    from catalog.services import academic_links as links
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import argument_reading as ar
    actor = get_user_model().objects.get(username="stl-test-admin",is_active=True)
    cd.access(actor)
    guide = cd.artifact(cd.MANIFEST)
    auth = cd.authorized(actor,guide,[])
    ensure(len(auth[-1]) == 58 and auth[1] == access, "scope_drift")
    by_book = defaultdict(list)
    for _,c in blind.load_queue():
        by_book[c["edition"]].append(c)
    works = {v["work"] for v in items}
    index = links.MentionIndex(links.vocabulary(works))
    ensure(index.fingerprint == guide["lexicon"] and
           sha256(Path(ar.ctx.__file__).read_bytes()).hexdigest() == guide["code"], "stale_guide")
    code = [sha256(Path(path).read_bytes()).hexdigest() for path in
            (__file__,ar.__file__,links.__file__,cd.__file__,ar.ctx.__file__)]
    keys = []
    totals = Counter()
    used = 0
    def live():
        check(True)
        scope()
        cd.access(actor)
        ensure(cd.authorized(actor,guide,[]) == auth, "lost_access")
    with Archive(BASE/"artifacts") as store:
        for i,item in enumerate(items):
            live()
            if i % 4 == 0:
                time.sleep(.3)
                ensure(links.MentionIndex(links.vocabulary(works)).fingerprint == index.fingerprint, "terms_changed")
            ed = item["edition"]
            book,plan = volume(item,access,store,check,scope)
            ptr = guide["books"][ed]
            lookup = ar.ArgumentIndex(book,cd.artifact(ptr["key"],ptr["body"]),index,check)
            pool = by_book[ed]
            totals["anchors"] += sources(book,pool,access,check)
            key = digest(["argument-audit-1",SHA,cd.MANIFEST,blind.MASKED,code,book.snapshot,digest(plan)])
            if store.get(key) is not None:
                used += 1
            data = store.step("argument-audit",key,lambda:inspect(book,plan,lookup,pool,check,actor),live)
            ensure(book.snapshot == data["snapshot"] and data["counts"]["candidates"] == len(pool), "reuse")
            totals.update(data["counts"])
            keys.append([key,digest(data)])
            del book,plan,lookup
            if (i+1)%10 == 0:
                print("editions",i+1,flush=True)
        live()
        ensure(links.MentionIndex(links.vocabulary(works)).fingerprint == index.fingerprint, "terms_changed")
        ensure((totals["windows"],totals["pages"],totals["candidates"],totals["anchors"]) ==
               (26417,23462,1689,1469), "incomplete")
        receipt = dict(counts=dict(totals), keys=keys, code=code, guide=cd.MANIFEST, study=blind.MASKED,
                       scope=SHA, model_calls=0, judgments=0, publication=False)
        for key,body in keys:
            check()
            ensure(digest(store.get(key)) == body, "reload")
        store.put(digest(receipt),receipt)
        print("reused",used,digest(receipt),dict(totals))


if __name__ == "__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"argument-audit") as guard:
        audit(guard.check)
