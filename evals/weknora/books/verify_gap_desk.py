"""Audit the current Mac gap filter independently, including evidence without a draft."""
from collections import Counter
from pathlib import Path
from contexts.session import protected,safe
from books.knowledge import reopen
from d2_desk_decode import decode
from d2_scholar_trial import limited
from d2_discourse_plan import valid,key,sha
from d2_ordered_units import BASE,desk
from d2_ordered_wiki import sources

AUDIT = "6b68babacc5bfeb5018083b17536d51d7f4a9e8a663d5bd17bf7c57be0408f20"


def run(check,store):
    from django.contrib.auth import get_user_model
    from catalog.services.academic_wiki import page_link
    import book_review_desk as ui,research_desk as app
    watch,_ = limited(store,check)
    items,access,_,_,_,_,off,fresh = sources(watch)
    current = ui.artifact(AUDIT)
    source,receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/ui.book_review.STATUS)
    valid(current["source"]==source["checkpoint"] and current["knowledge"]==head["checkpoint"],"expired")
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    base = dict(op="researchDesk",discourse=True,view="sequence",section="continuous",mode="book_review",
                query="",focus="gaps")
    totals = Counter()
    def call(ids,who=admin,**fields):
        watch()
        payload = app.serve(who,dict(base,editions=ids,**fields))
        decode(payload)
        totals["decoded"]+=1
        valid(all(p["edition"] in ids for b in payload["blocks"] for p in b["proofs"]),"wrong_selection")
        return payload
    def reject(ids,who=admin,**fields):
        try:
            call(ids,who,**fields)
        except (ValueError,PermissionError) as e:
            valid(str(e)!="held" and not str(e).startswith("decode_"),"other_error")
            totals["denied"]+=1
            return
        raise ValueError("wrong_user")
    def pages(ids,focus):
        cursor,stamp = None,None
        for _ in range(len(current["positions"])+1):
            data = call(ids,focus=focus,**({"cursor":cursor} if cursor else {}))
            if stamp is None:
                stamp=data["stamp"]
            valid(data["stamp"]==stamp,"changed_page")
            yield data
            c=data["cursor"]
            if not c:
                return
            cursor = [c[k] for k in ("ordinal","edition","stamp")]
        raise ValueError("loop")
    by_id = {item["edition"]:item for item in items}
    opening = call([])
    pilots = [i["id"] for i in opening["shelf"] if i["pilot"]]
    valid(len(pilots)==4 and set(by_id)=={i["id"] for i in opening["shelf"]},"shelf")
    reject(pilots[:1],reader)
    reject(pilots[:1]*2)
    reject(pilots[:3])
    reject(pilots[:1],decision={})
    signatures = {}
    all_cards,missing,marked,used = {},set(),set(),set()
    for ed in pilots:
        fresh()
        book,records,_,_ = reopen(by_id[ed],access,ui.artifact(receipt["books"][ed]),watch)
        expected = {}
        for r in records:
            if any(not c["uses"] or c["state"]=="原文异常" for c in r["coverage"]) or r["holds"] or r["check"].strip():
                expected[key([ui.reading_gaps.VERSION,book.snapshot,r["id"]])] = r
        checks = signatures[ed] = []
        ids = all_cards[ed] = set()
        for page in pages([ed],"gaps"):
            for block in page["blocks"]:
                r=expected.pop(block["id"])
                ids.add(block["id"])
                checks.append(key(block))
                actual = [(p["page"],p["start"],p["end"],p["exact"],p["url"]) for p in block["proofs"]]
                want = [(s["page_number"],s["start"],s["end"],txt,page_link(dict(ref,segments=[s])))
                        for ref in r["context"] for s,txt in zip(ref["segments"],book.verify(ref),strict=True)]
                valid(actual==want,"wrong_location")
                totals.update(cards=1,pieces=len(actual),empty=int(not r["entries"]),holds=len(r["holds"]))
                words = {e["unit"]["id"]:e["unit"]["statement"] for e in r["entries"]}
                for c in r["coverage"]:
                    uid = c["id"]
                    valid(current["positions"][uid][:2]==[ed,r["id"]] and uid not in off,"bad_position")
                    if not c["uses"]:
                        missing.add(uid)
                    if c["state"]=="原文异常":
                        marked.add(uid)
                        valid("疑似原文异常" in str([p["role"] for p in block["proofs"]]),"hidden_marker")
                        for draft,_,_ in c["uses"]:
                            valid(words[draft] in block["text"],"missing_warning")
                            used.add(draft)
        valid(not expected,"missing_packet")
        del book,records
    valid(len(missing)==current["totals"]["second"]-current["totals"]["with_uses"] and
          len(marked)==current["totals"]["anomaly"] and set(current["affected"])==used and
          totals["empty"]==current["totals"]["packets_without_draft"] and totals["holds"]==current["totals"]["holds"],
          "coverage")
    totals.update(missing=len(missing),marked=len(marked),affected=len(used))
    pair = sorted(pilots,key=lambda ed:-len(all_cards[ed]))[:2]
    got = []
    for i,page in enumerate(pages(pair,"gaps")):
        if i==0:
            c=page["cursor"]
            token=[c[k] for k in ("ordinal","edition","stamp")]
            reject(pair,cursor=token,focus="all")
            reject(pair,cursor=token,query="x")
            reject(pair[:1],cursor=token)
            b=page["blocks"][0]
            r=call(pair,query=b["proofs"][0]["exact"][:8])
            valid(b["id"] in {b["id"] for b in r["blocks"]},"query")
        got.extend(b["id"] for b in page["blocks"])
    valid(len(set(got))==len(got) and set(got)==set.union(*(all_cards[ed] for ed in pair)),"cross_scope")
    totals["pair_cards"]=len(got)
    fresh()
    valid(ui.compilation(ui.latest())[0]==source and desk.last(BASE/ui.book_review.STATUS)==head,"moved")
    record = dict(audit=AUDIT,source=source["checkpoint"],signatures=signatures,counts=dict(totals),
                  code={p.name:sha(p) for p in (Path(__file__),Path(ui.__file__),Path(ui.reading_gaps.__file__))},
                  verified_ocr=None)
    uid=key(record)
    store.put(uid,record)
    valid(store.get(uid)==record,"lost_report")
    print(uid,dict(totals))


if __name__=="__main__":
    safe(lambda:protected("gap-check",False,run))
