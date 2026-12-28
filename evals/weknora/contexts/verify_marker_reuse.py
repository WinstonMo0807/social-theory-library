"""Ensure newly read units never borrow a previous marker, and unchanged units can be rebound."""
from collections import Counter
from pathlib import Path

from contexts.session import protected,safe
from d2_discourse_plan import valid,key,sha
from d2_ordered_units import BASE,desk
from d2_scholar_trial import limited
from d2_ordered_wiki import sources
from d2_desk_decode import decode

PREVIOUS = "4afd6dfff1d39158e6ee3952c8849bc704da3efd2ced809944b45b2d5895c227"


def verify(check,store):
    from django.contrib.auth import get_user_model
    from catalog.services.academic_wiki import page_link
    from books.knowledge import reopen
    import research_desk as app, book_review_desk as ui, marker_review as menu
    watch,_ = limited(store,check)
    items,access,_,_,preview,edits,off,fresh = sources(watch)
    index = {i["edition"]:i for i in items}
    previous = ui.artifact(PREVIOUS)
    source,receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/ui.book_review.STATUS)
    knowledge = ui.artifact(head["checkpoint"])
    visible = ui.book_review.active(source,head,knowledge)
    log,report = menu.state(source,head,receipt)
    valid(len(index)==58 and preview==receipt["origin"]["preview"] and key(edits)==receipt["origin"]["edits"]
          and previous["marker"]==log["checkpoint"] and report and previous["branch"]!=source["checkpoint"]
          and report["origin"]["source"]==previous["branch"],"not_rebound")
    prior = ui.artifact(report["origin"]["knowledge"])["result"]["units"]
    added = visible-prior.keys()
    valid(added and prior.keys()<=visible,"missing_update")
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    raw = dict(op="researchDesk",discourse=True,view="sequence",section="continuous",mode="book_review",
               query="",focus="markers")
    counts = Counter()
    checksums = {}
    def call(who,eds,cursor=None):
        result = app.serve(who,dict(raw,editions=eds,**({"cursor":cursor} if cursor else {})))
        decode(result)
        counts["decoded"]+=1
        return result
    opening = call(admin,[])
    pilots = [item["id"] for item in opening["shelf"] if item["pilot"]]
    valid(set(pilots)==previous["signatures"].keys() and not opening["blocks"],"wrong_shelf")
    _,forms,_ = menu.voices.load()
    rechecked = set()
    changed = set()
    for ed in pilots:
        fresh()
        book,records,_,_ = reopen(index[ed],access,ui.artifact(receipt["books"][ed]),watch)
        for rec in records:
            watch()
            rid = rec["id"]
            uids = {e["unit"]["id"] for e in rec["entries"]}
            if uids&added:
                valid(rid not in report["origin"]["records"],"new_adoption")
                changed.update(uids&added)
            if rid not in report["origin"]["records"]:
                continue
            rechecked.add(rid)
            active = ui.book_review.EditionReview(book,[rec],visible,watch)
            card, = menu.cards(active,[rec],report,forms,"",watch)
            counts["rebound"]+=1
            valid(uids<=prior.keys(),"changed_input")
            for unit in uids:
                withdrawn = ui.book_review.EditionReview(book,[rec],visible-{unit},watch)
                valid(not list(menu.cards(withdrawn,[rec],report,forms,"",watch)),"withdrawn_draft_visible")
                counts["withheld"]+=1
        result = checksums[ed] = []
        old = previous["signatures"][ed]
        cursor = None
        for _ in range(len(records)+2):
            watch()
            response = call(admin,[ed],cursor)
            valid("未变化的旧段" in response["message"],"silent_reuse")
            for card in response["blocks"]:
                signature = key(card)
                valid(signature not in result and (signature in old or "仅查原文规则" in card["kind"]),
                      "false_model_card")
                result.append(signature)
                for p in card["proofs"]:
                    page = p["page"]
                    valid(p["edition"]==ed and 1<=page<=len(book.pages)
                          and book.pages[page-1].text[p["start"]:p["end"]]==p["exact"] and
                          p["url"]==page_link(dict(book.source,segments=[dict(page_number=page)])),"bad_proof")
                    counts["pieces"]+=1
                    counts["manual_layout_pieces"]+=int(p["role"].startswith("空白待核"))
            c = response["cursor"]
            if not c:
                break
            cursor = [c["ordinal"],c["edition"],c["stamp"]]
        else:
            raise ValueError("pagination")
        valid([k for k in result if k in old]==old,"different_cards")
        counts.update(reused=len(old),new=len(result)-len(old))
        try:
            call(reader,[ed])
        except PermissionError:
            counts["denied"]+=1
        else:
            raise ValueError("reader")
        del book,records
    valid(changed==added and rechecked==report["origin"]["records"].keys(),"wrong_inputs")
    counts["new_drafts"] = len(changed)
    fresh()
    valid(desk.last(BASE/ui.book_review.STATUS)==head and ui.compilation(ui.latest())[0]==source
          and desk.last(menu.LOG)==log,"changed")
    obj = dict(previous=PREVIOUS,source=source["checkpoint"],knowledge=head["checkpoint"],
               counts=dict(counts),signatures=checksums,academic_accuracy=None,code={p.name:sha(p)
               for p in (Path(__file__),Path(menu.__file__),Path(ui.__file__),Path(menu.layout.__file__))})
    uid = key(obj)
    store.put(uid,obj)
    valid(store.get(uid)==obj,"lost_reuse")
    print(uid,dict(counts))


if __name__=="__main__":
    safe(lambda:protected("marker-reuse",False,verify))
