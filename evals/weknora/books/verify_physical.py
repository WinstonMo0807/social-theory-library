"""Serial physical-file check of the 240 already-read sentences. Never save page text or images."""
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
from contexts.session import protected,safe
from books.knowledge import reopen
from d2_scholar_trial import limited
from d2_discourse_plan import valid,key,sha
from d2_ordered_units import BASE,desk
from d2_ordered_wiki import sources

AUDIT = "6b68babacc5bfeb5018083b17536d51d7f4a9e8a663d5bd17bf7c57be0408f20"


def verified(asset,book,check):
    path = Path(asset.file.path)
    valid(asset.status=="ready" and asset.is_current and str(asset.edition_id)==book.source["edition"]
          and asset.access_status==book.source["access"] and asset.sha256==book.source["asset_hash"]
          and asset.page_count==len(book.pages) and path.is_file() and not path.is_symlink(),"different_file")
    st = path.stat()
    valid(st.st_size==asset.byte_size,"wrong_size")
    sig = sha256()
    with path.open("rb") as f:
        while chunk:=f.read(512*1024):
            check()
            sig.update(chunk)
    valid(sig.hexdigest()==asset.sha256 and path.stat()==st,"wrong_bytes")
    return path,st


def render(page,check):
    import fitz
    scale = min(1.5,1050/max(page.rect.width,page.rect.height))
    check()
    px = page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False,annots=False)
    check()
    valid(0<px.width<=1052 and 0<px.height<=1052 and px.n==1,"render_size")
    return dict(width=px.width,height=px.height,digest=sha256(px.samples_mv).hexdigest())


def run(check,store):
    import fitz
    import ordered_desk as ui
    from catalog.models import Asset
    from catalog.services.research import physical_quotation as layer,book_review
    watch,budget = limited(store,check)
    items,access,_,_,preview,events,off,fresh = sources(watch)
    source,receipt = ui.compilation(ui.latest())
    gaps = ui.artifact(AUDIT)
    head = desk.last(BASE/book_review.STATUS)
    visible = book_review.active(source,head,ui.artifact(head["checkpoint"]))
    valid(len(items)==58 and receipt["origin"]["preview"]==preview and receipt["origin"]["edits"]==key(events)
          and gaps["source"]==source["checkpoint"] and gaps["knowledge"]==head["checkpoint"],"changed_reading")
    totals,anomalies,intervals = Counter(),Counter(),Counter()
    files,pages,answers,used = {},{},defaultdict(list),set()
    def current():
        fresh()
        valid(desk.last(BASE/book_review.STATUS)==head and ui.compilation(ui.latest())[0]==source,"moved")
    for n,item in enumerate(items,1):
        ed = item["edition"]
        if not any(v[0]==ed for v in gaps["positions"].values()):
            continue
        current()
        book,records,_,_ = reopen(item,access,ui.artifact(receipt["books"][ed]),watch)
        asset = Asset.objects.get(pk=item["asset"],edition_id=ed,kind=Asset.Kind.NORMALIZED)
        parent = Asset.objects.get(pk=asset.source_asset_id,edition_id=ed,kind=Asset.Kind.ORIGINAL)
        valid(str(parent.pk) not in off and str(asset.pk) not in off,"inactive_asset")
        normalized,one = verified(asset,book,watch)
        original,two = verified(parent,book,watch)
        files[ed]=[book.snapshot,str(asset.pk),str(parent.pk),asset.sha256,len(book.pages)]
        by_page = defaultdict(list)
        for r in records:
            watch()
            valid({e["unit"]["id"] for e in r["entries"]}<=visible and r["id"] not in off,"inactive_record")
            refs = {p["id"]:p for p in r["context"]}
            for c in r["coverage"]:
                mid = c["id"]
                ref = refs[mid]
                exact = book.verify(ref)
                valid(mid not in used and mid not in off and gaps["positions"][mid][:2]==[ed,r["id"]]
                      and key("".join(exact))==gaps["positions"][mid][-1],"wrong_sentence")
                used.add(mid)
                for j,s in enumerate(ref["segments"]):
                    valid(s["page_id"] not in off,"inactive_page")
                    by_page[s["page_number"]].append((ref,j))
        with fitz.open(str(original)) as pdf:
            valid(pdf.is_pdf and not pdf.needs_pass and pdf.page_count==len(book.pages),"wrong_document")
            for page_no,group in sorted(by_page.items()):
                watch()
                page = pdf[page_no-1]
                data = layer.Layer.from_page(page)
                page_id = book.pages[page_no-1].key
                valid(page_id not in pages,"duplicate_page")
                pages[page_id] = dict(render=render(page,watch),layer=key(data.text),
                                      physical=page_no,source=ed,rotation=page.rotation)
                totals["same_page"]+=int(data.text==book.pages[page_no-1].text)
                for ref,j in group:
                    watch()
                    row = layer.locate(book,ref,j,data)
                    valid(row["part"]==len(answers[ref["id"]]) and row["page_id"]==page_id,"page_order")
                    if row["state"]=="exact":
                        valid(data.text[row["start"]:row["end"]]==book.verify(ref)[j] and
                              all(0<=x<u<=1 and 0<=y<v<=1 for x,y,u,v in row["boxes"]),"wrong_locator")
                    else:
                        valid(not row["boxes"],"unsafe_box")
                    intervals[row["state"]]+=1
                    totals["rectangles"]+=len(row["boxes"])
                    answers[ref["id"]].append(row)
                del page,data
        current()
        valid(normalized.stat()==one and original.stat()==two,"file_replaced")
        totals.update(editions=1,file_hashes=2)
        print("edition",n,"pages",len(by_page),"segments",sum(map(len,by_page.values())),flush=True)
        del records,book
        budget.measure(0,"pdf")
    current()
    valid(answers.keys()==gaps["positions"].keys()==used,"partial")
    for mid,rows in answers.items():
        exact = all(row["state"]=="exact" for row in rows)
        crossed = len({row["page"] for row in rows})>1
        totals.update(sentences=1,exact=int(exact),crossing=int(crossed),crossing_exact=int(exact and crossed))
        if gaps["positions"][mid][2]=="anomaly":
            anomalies.update(sentences=1,exact=int(exact),crossing=int(crossed))
            anomalies.update("segment_"+r["state"] for r in rows)
    totals["pages"]=len(pages)
    obj = dict(protocol=layer.VERSION,scope=AUDIT,files=files,pages=pages,results=dict(answers),
               totals=dict(totals),segments=dict(intervals),anomalies=dict(anomalies),fitz=fitz.VersionBind,
               program=sha(Path(__file__)),binding=sha(Path(layer.__file__)),human_confirmation=None)
    uid=key(obj)
    store.put(uid,obj)
    valid(store.get(uid)==obj,"missing_report")
    print(uid,dict(totals),dict(intervals),dict(anomalies))


if __name__=="__main__":
    safe(lambda:protected("physical-quotation",False,run))
