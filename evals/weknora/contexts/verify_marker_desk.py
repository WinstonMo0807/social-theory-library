"""Private operator route check. Match every returned quote to the current physical page."""
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from contexts.session import protected,safe
from d2_discourse_plan import valid,key,sha
from d2_ordered_units import BASE,desk
from d2_scholar_trial import limited
from d2_ordered_wiki import sources
from d2_desk_decode import decode

PROOF = "f11e408a4d8e3b0c1c0e3fcdcd640004f783396a8ab9b9a8947ceeb7c129b7fa"


def verify(check,store):
    from django.contrib.auth import get_user_model
    import research_desk as app, book_review_desk as ui, marker_review as menu
    from catalog.services.academic_reading import digest
    from catalog.services.academic_wiki import page_link
    watch,budget = limited(store,check)
    items,access,_,_,_,_,off,fresh = sources(watch)
    auth = get_user_model().objects.filter(is_active=True)
    admin = auth.get(username="stl-test-admin")
    reader = auth.get(username="stl-test-reader")
    proof = ui.artifact(PROOF)
    src,receipt = ui.compilation(ui.latest())
    knowledge = desk.last(BASE/ui.book_review.STATUS)
    log,report = menu.state(src,knowledge,receipt)
    valid(log["checkpoint"]==proof["inputs"][-1],"changed_measurement")
    raw = dict(op="researchDesk",discourse=True,view="sequence",section="continuous",mode="book_review",
               query="",focus="markers")
    actual = ui.authorized_volume
    expected = {digest([menu.JOB,rid,stamp]) for rid,stamp in proof["cards"].items()}
    checks = Counter()
    def call(eds,user=admin,**overrides):
        watch()
        opened = {}
        def monitored(item,status,guard):
            valid(item["edition"] in eds and item["edition"] not in opened,"wrong_volume")
            def guarded():
                watch()
                guard()
            book = actual(item,status,guarded)
            opened[item["edition"]] = book
            return book
        with patch.object(ui,"authorized_volume",side_effect=monitored):
            response = app.serve(user,dict(raw,editions=eds,**overrides))
        watch()
        decode(response)
        checks["decoded"]+=1
        for block in response["blocks"]:
            valid(block["id"] in expected and "原词待核" in block["kind"],"unexpected_card")
            for piece in block["proofs"]:
                b = opened[piece["edition"]]
                n = piece["page"]
                valid(1<=n<=len(b.pages) and
                      b.pages[n-1].text[piece["start"]:piece["end"]]==piece["exact"] and
                      page_link(dict(b.source,segments=[dict(page_number=n)]))==piece["url"],"wrong_source")
        return response

    def deny(*args,**kw):
        try:
            call(*args,**kw)
        except (ValueError,PermissionError) as exc:
            valid(str(exc) not in {"wrong_volume","unexpected_card","wrong_source","held"} and
                  not str(exc).startswith("decode_"),"other_error")
            checks["denied"]+=1
        else:
            raise ValueError("unauthorized")
    opening = call([])
    pilots = [r["id"] for r in opening["shelf"] if r["pilot"]]
    valid(len(pilots)==4 and {x["id"] for x in opening["shelf"]}=={i["edition"] for i in items}
          and not opening["blocks"],"wrong_shelf")
    deny(pilots[:1],reader)
    deny(pilots[:3])
    deny(pilots[:1]*2)
    deny(pilots[:1],decision={})
    deny(["wrong-edition"])
    with patch.object(menu,"artifact",return_value=dict(report,model="unknown")):
        deny(pilots[:1])
    def collect(eds):
        seen,cursor,head,checksums = set(),None,None,[]
        for _ in range(len(expected)+1):
            response = call(eds,**({"cursor":cursor} if cursor else {}))
            if head is None:
                head = response
            valid(response["stamp"]==head["stamp"],"changed_stamp")
            for block in response["blocks"]:
                valid(block["id"] not in seen,"repeated_card")
                seen.add(block["id"])
                if len(eds)==1:
                    checks["pieces"]+=len(block["proofs"])
                    checks["manual_layout_pieces"]+=sum(p["role"].startswith("空白待核") for p in block["proofs"])
                checksums.append(key(block))
            c = response["cursor"]
            if not c:
                return seen,head,checksums
            cursor = [c["ordinal"],c["edition"],c["stamp"]]
        raise ValueError("pagination")
    found,checksums = {},{}
    for ed in pilots:
        fresh()
        seen,_,rows = collect([ed])
        found[ed] = seen
        checksums[ed] = rows
    valid(set.union(*found.values())==expected and sum(map(len,found.values()))==len(expected),"lost_card")
    order = sorted(pilots,key=lambda ed:-len(found[ed]))
    pair = order[:2]
    seen,first,_ = collect(pair)
    valid(seen==found[pair[0]]|found[pair[1]],"pair_scope")
    checks["single_cards"] = len(expected)
    checks["pair_cards"] = len(seen)
    c = first["cursor"]
    token = [c["ordinal"],c["edition"],c["stamp"]]
    deny(pair,cursor=token,query="different")
    deny(pair,cursor=token,focus="all")
    deny(pair[:1],cursor=token)
    deny(pair,cursor=[*token[:2],"0"*64])
    anchor = first["blocks"][0]
    clip = anchor["proofs"][0]["exact"]
    filtered = call(pair,query=clip[:8])
    valid(anchor["id"] in {b["id"] for b in filtered["blocks"]},"filter_lost")
    for ed in order:
        checks["editions"]+=1
    fresh()
    valid(desk.last(BASE/ui.book_review.STATUS)==knowledge and ui.compilation(ui.latest())[0]==src
          and desk.last(menu.LOG)==log,"moved")
    obj = dict(proof=PROOF,branch=src["checkpoint"],marker=log["checkpoint"],counts=dict(checks),
               signatures=checksums,code={p.name:sha(p) for p in (Path(__file__),Path(menu.__file__),
                   Path(ui.__file__),Path(menu.layout.__file__),Path(menu.comparison.__file__))},
               academic_acceptance=None)
    stamp = key(obj)
    store.put(stamp,obj)
    valid(store.get(stamp)==obj,"lost_report")
    print("verified",stamp,dict(checks))


if __name__=="__main__":
    safe(lambda:protected("check-markers-desk",False,verify))
