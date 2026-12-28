"""Read the actual reader files, one at a time. Leave all PDF and revision bytes unchanged."""
from collections import Counter
import time
from d2_chapter_catalog import ATLAS, ROOT, locked, guarded, safe, key, valid, shelf, volume, freeze


def run(check,store):
    from catalog.services.retrieval import chapter_gap as gap
    from catalog.models import Asset
    from django.conf import settings
    import fitz
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    levels = []
    for _ in range(5):
        check()
        levels.append(mac_level())
        time.sleep(1)
    if levels.count(1)<2 or set(levels)-{1,2} or not inactive() or resident(check):
        store.event("gap",ATLAS,"deferred",levels=levels)
        raise InterruptedError
    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    mapping = locked(ROOT/"chapter-map.json", ATLAS)
    books, access, current = shelf(check)
    entries = []
    totals = Counter()
    for i,(item,token) in enumerate(zip(books,mapping["rows"],strict=True),1):
        current()
        outline = store.get(token)
        valid(key(outline)==token,"unbound")
        if not outline["blank"]:
            continue
        book, plan = volume(item,access,store,check,current)
        valid(plan["blank"]==outline["blank"] and book.snapshot==outline["snapshot"],"stale")
        asset = Asset.objects.get(pk=item["asset"])
        source, stamp = gap.fingerprint(asset.file.path,settings.MEDIA_ROOT,book.source["asset_hash"],check)
        compare = [37] if i==35 else []
        handle = key([gap.VERSION,list(fitz.version),book.snapshot,outline["blank"],compare])
        report = store.step("gap",handle,lambda:gap.inspect(book,source,stamp,outline["blank"],
                            check,compare=compare),current)
        valid(report["snapshot"]==book.snapshot and report["asset"]==asset.sha256 and
              [x["n"] for x in report["rows"] if not x["control"]]==outline["blank"] and
              stamp==gap.signature(source),"changed_pdf")
        entries.append([item["edition"],handle,key(report)])
        totals.update(books=1,bytes=stamp[2])
        for p in report["rows"]:
            if p["control"]:
                totals.update(controls=1, controls_ink=int(p["inside"]>0))
                continue
            totals.update(pages=1, pdf_text=int(p["glyphs"]>0), any_dark=int(p["dark"]>0),
                          center_dark=int(p["inside"]>0), many_dark=int(p["inside"]>=500),
                          images=int(p["images"]>0), vectors=int(p["vectors"]>0))
            if "poppler" in p:
                print("second",p["n"],p["dark"],p["inside"],p["glyphs"],
                      p["poppler"]["dark"],p["poppler"]["inside"],flush=True)
        if len(entries)%5==0:
            current()
            print(dict(totals),flush=True)
            time.sleep(1)
    current()
    valid(totals["pages"]==mapping["totals"]["blank"],"lost_page")
    print("receipt",freeze(ROOT/"chapter-gaps.json",dict(atlas=ATLAS,entries=entries,totals=dict(totals))))


if __name__=="__main__":
    safe(lambda:guarded("chapter-blank-pdf",run))
