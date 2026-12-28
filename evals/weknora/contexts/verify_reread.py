"""Verify a private full-neighbour checkpoint independently, without running inference."""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from d2_wiki_role_audit import coordinates
from d2_work import BASE, desk

VERSION = "verify-reread-2"


def inspect_input(book, record, rows, title, binding, totals, unique, peers):
    from catalog.services.research import context_reread as rr
    oc = rr.oc
    a, b = record["start"], record["stop"]
    src = record["source"]
    method = oc.retry_request if "retry_of" in src else oc.request
    before = method(book, rows, a, b, src["model"])
    after, additions = rr.prepare(book, rows, record)
    expected = {}
    missed_cue = False
    for side, index in (("前文",a-1),("后文",b)):
        if not (0 <= index < len(rows) and rows[index].stream == rows[a].stream):
            valid(not before[2][side], "jump")
            continue
        ref = rows[index].proof
        sentence = "".join(book.verify(ref))
        n = len(before[2][side])
        valid(n == min(100, len(sentence)), "different_protocol")
        if n == len(sentence):
            if after:
                valid(sentence == after[2][side] == before[2][side], "unnecessary_change")
            continue
        valid(side in additions and after and after[2][side] == sentence, "partial_context")
        missing = additions[side]
        expected[side] = missing["id"]
        locs = coordinates(ref)
        left = index < a
        cut = locs[:-n] if left else locs[n:]
        valid(coordinates(missing) == cut, "wrong_edge")
        restored = "".join(book.verify(missing))
        valid((restored+before[2][side] if left else before[2][side]+restored)==sentence, "wrong_order")
        head = rr.rc.look.body_start(book, ref, title)
        if any(set(cut).intersection(locs[i:j]) for i,j,_ in rr.rc.offsets(sentence,head)):
            missed_cue = True
            totals["cue_neighbours"] += 1
        totals.update(additions=1, chars=len(cut), cross_page=int(len(missing["segments"])>1))
        totals["left" if left else "right"] += 1
        unique["neighbours"].add(ref["id"])
        unique["pieces"].add(missing["id"])
        unique["locations"].update((ref["edition"],p,c) for p,c in cut)
        totals["selected_elsewhere"] += int(bool(peers.intersection((ref["edition"],p,c) for p,c in cut)))
    totals["records"] += 1
    if not expected:
        valid(not after and not additions and binding is None,"redundant_call")
        totals["skipped"] += 1
        return
    valid(before[0]==src["input"] and after[0]==binding["input"] and after[0]!=before[0]
          and expected==binding["added"] and before[1]==after[1] and before[3:]==after[3:]
          and dict(after[2],前文=before[2]["前文"],后文=before[2]["后文"])==before[2], "confound")
    totals["jobs"] += 1
    totals["with_cue" if missed_cue else "without_cue"] += 1
    totals[binding["state"]] += 1


def verify_desk(watch, expected, missing, totals):
    import sequence_desk
    from django.contrib.auth import get_user_model
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    eds = sorted(expected)
    def call(pair,user=admin,**options):
        watch()
        req = dict(discourse=True,view="sequence",section="continuous",mode="units",editions=pair,query="#补读对照")
        response = sequence_desk.open_sequence(user,dict(req,**options))
        watch()
        return response
    def deny(reason, pair, **opts):
        try:
            call(pair,**opts)
        except (PermissionError,ValueError) as exc:
            valid((reason=="permission" and isinstance(exc,PermissionError)) or str(exc)==reason,"wrong_denial")
            totals["denied"] += 1
        else:
            raise ValueError("admitted")
    start = call([])
    valid(not start["blocks"] and {e["id"] for e in start["shelf"]}==set(eds),"wrong_shelf")
    deny("permission",eds[:1],user=reader)
    deny("request",eds[:3])
    deny("request",eds[:1],decision={})
    deny("not_compiled",[missing])
    changed_checked = False
    for i in range(0,len(eds),2):
        pair = eds[i:i+2]
        wanted = [stamp for ed in pair for stamp in expected[ed]]
        seen = []
        cursor = None
        while True:
            response = call(pair,cursor=cursor)
            totals["batches"] += 1
            blocks = response["blocks"]
            valid(len(blocks)<=6,"overflow")
            seen.extend(key(block) for block in blocks)
            valid(seen==wanted[:len(seen)],"changed_card")
            if not response["cursor"]:
                break
            cursor = [response["cursor"][k] for k in ("ordinal","edition","stamp")]
            valid(blocks and len(seen)<len(wanted),"stuck")
            if not changed_checked:
                deny("stale_cursor",pair,query="#语境",cursor=cursor)
                deny("stale_cursor",pair[:1],cursor=cursor)
                changed_checked = True
            sleep(.3)
        valid(seen==wanted and len(seen)==len(set(seen)), "missing_card")
        print("desk",i,len(seen),flush=True)


def audit(check,store):
    import chapter_thread_desk as app
    from catalog.services.research import context_reread as rr
    from catalog.models import Work
    watch,budget = limited(store,check)
    items,access,manifest,stages,preview,edits,off,fresh = sources(watch)
    stage = stages[-1]
    head,report = app.ui.reread_head(dict(checkpoint=preview),stage)
    valid(report and report["edits"]==key(edits), "other_corrections")
    expected,totals = {},Counter()
    unique = {k:set() for k in ("neighbours","pieces","locations","peer_units","peer_locations")}
    for item in items:
        ed = item["edition"]
        if ed not in report["books"]:
            continue
        fresh()
        book = app.authorized_volume(item,access,watch)
        title = Work.objects.get(pk=item["work"]).title
        records,view = app.ui.rebuild(book,manifest[ed],stage,watch)
        atlas = app.artifact(manifest[ed]["atlas"])
        queue = app.artifact(stage[3]["index"][ed]["queue"])
        ready = report["books"][ed]
        expected[ed] = []
        peers = {(ed,p,c) for r in records for e in r["entries"] for s in e["selected"]
                 for p,c in coordinates(s["ref"])}
        for r,rows,heading in rr.rc.windows(book,atlas,queue,records,view,watch):
            row = ready.get(r["id"])
            inspect_input(book,r,rows,heading,row,totals,unique,peers)
            if not row:
                continue
            current = rr.reopen(book,rows,r,row,app.artifact,withdrawn=off)
            req,added = rr.prepare(book,rows,r,withdrawn=off)
            if current is None:
                valid(not store.get(req[0]), "unreconciled_reply")
            links = app.ui.context_backlinks.cited_elsewhere(book,view,r,added)
            actual = set()
            for use in links:
                unique["peer_units"].add(use["unit"])
                for part in use["hits"]:
                    copied = tuple(coordinates(part["overlap"]))
                    actual.add((use["side"],use["unit"],part["role"],part["ref"]["id"],copied))
                    unique["peer_locations"].update((ed,p,c) for p,c in copied)
                    totals["overlap_citations"] += 1
            required = set()
            for side,missing in added.items():
                points = set(coordinates(missing))
                for other in records:
                    if other["id"]==r["id"]:
                        continue
                    for entry in other["entries"]:
                        for citation in entry["selected"]:
                            locs = tuple(x for x in coordinates(citation["ref"]) if x in points)
                            if locs:
                                required.add((side,entry["unit"]["id"],citation["role"],citation["ref"]["id"],locs))
            valid(actual==required, "lost_backlink")
            totals["jobs_with_peer"] += int(bool(actual))
            card = app.ui.reread_card(book,title,r,row,current,added,view)
            valid(("相邻段工作稿" in card["text"])==bool(links),"missing_notice")
            valid(len({p["key"] for p in card["proofs"]})==len(card["proofs"]),"repeated_piece")
            for p in card["proofs"]:
                valid(p["edition"]==ed and p["exact"]==book.pages[p["page"]-1].text[p["start"]:p["end"]]
                      and p["url"]==app.page_link(dict(asset=item["asset"],rev=item["rev"],
                                      segments=[dict(page_number=p["page"])])), "wrong_original")
                totals["anchors"] += 1
            expected[ed].append(key(card))
        valid(len(expected[ed])==len(ready),"lost_record")
        budget.measure(totals["records"],"desk")
    counts = report["counts"]
    valid(totals["records"]==counts["records"] and totals["chars"]==counts["added_chars"]
          and totals["skipped"]==counts["already_full"] and totals["additions"]==counts["neighbours"]
          and all(totals[k]==counts.get(k,0) for k in ("compared","incomplete","pending")), "mismatch")
    verify_desk(watch,expected,next(i["edition"] for i in items if i["edition"] not in expected),totals)
    fresh()
    valid(head==desk.last(BASE/rr.STATUS), "changed_head")
    files = [Path(__file__),Path(__file__).with_name("reread.py"),Path(app.ui.__file__),Path(rr.__file__),
             Path(app.ui.context_backlinks.__file__)]
    record = dict(version=VERSION,checkpoint=head["checkpoint"],plan=head["plan"],counts=dict(totals),
                  unique={k:len(s) for k,s in unique.items()},cards=key(expected),judgment=None,
                  code={f.name:sha(f) for f in files})
    stamp = key(record)
    store.put(stamp,record)
    valid(store.get(stamp)==record,"missing_report")
    store.event(VERSION,stamp,"verified",counts=dict(totals))
    print(stamp,dict(totals),record["unique"],flush=True)


if __name__=="__main__":
    safe(lambda:guarded(VERSION,audit))
