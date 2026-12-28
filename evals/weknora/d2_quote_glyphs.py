"""Check PDF glyphs at an unresolved opening without rewriting the original or exporting its text."""
from time import sleep

from d2_reported_passages import ROOT,freeze,guarded,safe,key,valid,locked,SEAL,FOLDER
from d2_work import shelf,volume,desk
from pressure_guard import mac_level
from d2_voice_cycle import resident
from resource_cycle import inactive


def audit(check,store):
    from catalog.models import Asset
    from django.conf import settings
    from catalog.services.retrieval import chapter_gap as gap,quotation_scope as qs
    import fitz
    desk.verify_directory(ROOT)
    levels=[]
    for _ in range(5):
        check()
        levels.append(mac_level())
        sleep(1)
    if levels.count(1)<2 or set(levels)-{1,2} or not inactive() or resident(check):
        store.event("quotation-pdf",SEAL,"deferred",levels=levels)
        raise InterruptedError
    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    books,access,current=shelf(check)
    book,plan=volume(books[34],access,store,check,current)
    selected=locked(FOLDER/"plan.json",SEAL)["books"]["35"]
    valid(selected["snapshot"]==book.snapshot,"changed")
    marks=qs.audit(book,plan,selected["run"],check)
    record,=[r for r in marks["records"] if "unmatched_open" in r["flags"]]
    n,x,_=record["open"]
    marker,=qs.markers(book,record)
    current()
    asset=Asset.objects.get(pk=book.source["asset"])
    path,stamp=gap.fingerprint(asset.file.path,settings.MEDIA_ROOT,book.source["asset_hash"],check)
    details=[]
    with fitz.open(path) as doc:
        valid(not doc.needs_pass and doc.page_count==len(book.pages),"unknown")
        p=doc[n-1]
        text=book.pages[n-1].text
        valid("".join(text.split())=="".join(p.get_text().split()),"disagreement")
        glyphs=[(chr(c[0]),c[1],c[3],t["font"]) for t in p.get_texttrace() for c in t["chars"]
                if chr(c[0]) in "“”‘’"]
        original=[(i,c) for i,c in enumerate(text) if c in "“”‘’"]
        valid([v[1] for v in original]==[v[0] for v in glyphs],"different_marks")
        for (i,c),(_,gid,bb,font) in zip(original,glyphs,strict=True):
            check()
            image=p.get_pixmap(matrix=fitz.Matrix(5,5),clip=fitz.Rect(bb),colorspace=fitz.csGRAY,alpha=False)
            ink=[k%image.width for k,v in enumerate(image.samples) if v<130]
            valid(ink,"invisible")
            details.append(dict(start=i,mark=c,gid=gid,font=key(font),ink=len(ink),width=image.width,
                                center=sum(ink)/len(ink),box=list(bb)))
    current()
    valid(gap.signature(path)==stamp,"changed_pdf")
    data=dict(snapshot=book.snapshot,markers=marks["id"],asset=book.source["asset_hash"],page=n,
              ref=marker["id"],start=x,details=details,backend=list(fitz.version),state="review_only")
    print("glyphs",freeze(ROOT/"glyphs.json",data),n,x,
          [(v["start"],v["gid"],round(v["center"])) for v in details])


if __name__=="__main__":
    safe(lambda:guarded("quote-glyphs",audit))
