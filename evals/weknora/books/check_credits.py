"""Independent physical checks for the page clues shown on the Mac. Never confirm an author."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path

from books import shelf_step, verify_physical
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited


def trace(book, ref, snap, page, layer):
    from catalog.services.research import physical_quotation as glyph, revision_boxes as boxes
    hint = boxes.locate(book, ref, 0, snap, page)
    text, = book.verify(ref)
    state = hint["state"]
    if snap.text_source == "embedded":
        valid(layer is not None and layer.page == snap.page_number, "wrong_layer")
        if state == "text":
            exact = boxes.margin_layer(book,ref,0,snap,page,layer)
            if exact["state"] == "exact_after_margins":
                return "margins", key(exact)
        # Do not substitute an identically worded running head when offsets differ.
        if layer.text == snap.text:
            direct = glyph.locate(book,ref,0,layer)
            if direct["state"] == "exact":
                valid(layer.text[direct["start"]:direct["end"]] == text, "changed_title")
                return "direct", key(direct)
    return ("block" if state == "block_hint" else "unresolved"), key(hint)


def run(check, store, args):
    import fitz
    import book_review_desk as ui
    from catalog.models import Asset, RevisionPage
    from catalog.services.research import reading_sections as rs, physical_quotation as glyph, revision_boxes
    watch,budget = limited(store,check)
    result = ui.artifact(args.support)
    args.after = result["source"]
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    valid(result["layout"]==plan["layout"] and result["knowledge"]==plan["knowledge"]
          and result["code"][1:]==[sha(Path(m.__file__)) for m in (rs.ra,ui,rs,rs.section)]
          and result["publication"] is False and not result["native_write"]
          and result["academic_acceptance"] is None,"wrong_analysis")
    inputs = defaultdict(dict)
    links = defaultdict(set)
    for uid,hint in result["sections"].items():
        valid(not hint["speaker_verified"] and not hint["publication_eligible"] and
              not hint["retrieval_eligible"] and hint["anchors"],"wrong_authority")
        for role,ref in hint["anchors"]:
            ed = ref["edition"]
            rid = ref["id"]
            valid(inputs[ed].setdefault(rid,(role,ref))==(role,ref),"different_anchor")
            links[rid].add(uid)
    anchors, books, states, kinds = {}, {}, Counter(), Counter()
    for n,item in enumerate(items,1):
        ed = item["edition"]
        if ed not in inputs:
            continue
        current()
        part = ui.artifact(receipt["books"][ed])
        book = ui.authorized_volume(item,access,watch)
        valid(part["entry"]["snapshot"] == book.snapshot and part["ordinal"] == n, "different_source")
        asset = Asset.objects.get(pk=item["asset"],edition_id=ed,kind=Asset.Kind.NORMALIZED)
        path,st = verify_physical.verified(asset,book,watch)
        by_page, per = defaultdict(list), Counter()
        for rid,(role,ref) in inputs[ed].items():
            book.verify(ref)
            seg, = ref["segments"]
            by_page[seg["page_number"]].append((role,ref))
        with fitz.open(str(path)) as pdf:
            valid(pdf.is_pdf and not pdf.needs_pass and pdf.page_count==len(book.pages),"wrong_pdf")
            for j,entries in sorted(by_page.items()):
                watch()
                page = pdf[j-1]
                snap = RevisionPage.objects.get(pk=book.pages[j-1].key,document_revision_id=item["rev"])
                layer = glyph.Layer.from_page(page) if snap.text_source=="embedded" else None
                for role,ref in entries:
                    rid = ref["id"]
                    valid(rid not in anchors,"duplicate_source")
                    status,stamp = trace(book,ref,snap,page,layer)
                    anchors[rid] = dict(edition=ed,role=role,page=j,trace=stamp,state=status,
                                        drafts=sorted(links[rid]))
                    states[status] += 1
                    kinds[role] += 1
                    per[status] += 1
        current()
        valid(path.stat()==st, "replaced_source")
        books[str(n)] = dict(pages=len(by_page),states=dict(per))
        if n in (2,35,46,4):
            print(n,books[str(n)],[(r["page"],r["role"],r["state"],len(r["drafts"]))
                                     for r in anchors.values() if r["edition"]==ed],flush=True)
        del book
        if len(books)%4==0:
            budget.measure(0,"credit-pages")
    current()
    valid(anchors.keys()==links.keys() and {u for r in anchors.values() for u in r["drafts"]}
          ==result["sections"].keys(),"lost_contribution")
    report = dict(program=[sha(Path(m)) for m in (__file__,glyph.__file__,revision_boxes.__file__)],
                  support=args.support, fitz=fitz.VersionBind, books=books, anchors=anchors,
                  states=dict(states), roles=dict(kinds), publication=False, academic_acceptance=None)
    store.put(key(report),report)
    print(key(report),len(books),sum(r["pages"] for r in books.values()),dict(kinds),dict(states),flush=True)


if __name__=="__main__":
    p = ArgumentParser()
    p.add_argument("--support",required=True)
    p.set_defaults(resume=None)
    args = p.parse_args()
    safe(lambda:protected("credit-pages",False,lambda check,store:run(check,store,args)))
