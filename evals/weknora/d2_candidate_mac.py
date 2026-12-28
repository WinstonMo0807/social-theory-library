"""Exercise the packaged incremental reader, including rejection of mismatched coverage receipts."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from time import time_ns
import traceback
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from pressure_guard import TrialGuard


def exercise(monitor,base,root):
    from readonly import g
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure, digest
    from d2_desk_decode import decode
    import research_desk as app
    import ordered_units_desk as ui
    import compilation_status as console
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in (ui,ui.oc,app,console)), "outside")
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        ensure(cur.fetchone()[0]=="on","database")
    actors=get_user_model().objects.filter(is_active=True)
    staff,reader=(actors.get(username="stl-test-"+v) for v in ("admin","reader"))
    def check():
        monitor.check()
        if console.request(base)!="release":
            raise InterruptedError
    request=dict(op="researchDesk",discourse=True,view="sequence",section="continuous",
                 editions=[],query="",mode="unit_delta")
    counts=Counter()
    state=ui.current()
    fresh=ui.increment(state)
    ensure(fresh and fresh[0]["parent"]==state[0]["checkpoint"],"unconfirmed")
    audit=ui.artifact(ui.last(ui.CHECKED)["audit"])
    manifest=ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    statuses,books=ui.allowed(staff,manifest,[])
    scope=fresh[2]["books"].keys()
    changed=[ed for ed in scope if fresh[2]["books"][ed]["counts"]["covered"]>
             state[2]["books"].get(ed,{}).get("counts",{}).get("covered",0)]
    ensure(changed and scope<=books.keys(),"no_increment")
    ed=changed[0]
    other=next(k for k in scope if k not in changed)
    def deny(actor,**kw):
        check()
        try:
            app.serve(actor,dict(request,**kw))
        except (PermissionError,ValueError):
            counts.update(refused=1)
        else:
            raise ValueError("unexpected_permission")
    def inspect(eds,**kw):
        check()
        want=set(eds)
        original=ui.authorized_volume
        def bounded(item,*args):
            ensure(item["edition"] in want,"wrong_volume")
            return original(item,*args)
        with patch.object(ui,"authorized_volume",side_effect=bounded):
            answer=app.serve(staff,dict(request,editions=eds,**kw))
        decode(answer)
        counts.update(decoded=1)
        ensure(len(answer["blocks"])<=6,"too_many")
        return answer
    deny(reader,editions=[ed])
    deny(staff,editions=[ed],decision={})
    deny(staff,editions=[ed,ed])
    deny(staff,editions=[next(k for k in books if k not in scope)])
    ensure(not inspect([])["blocks"] and not inspect([other])["blocks"],"leak")
    ensure(not inspect([ed],query="__no-such-text-test-01__")["blocks"],"filter")
    original=ui.last
    def wrong(path):
        data=original(path)
        return dict(data,parent="different") if path==ui.CHECKED else data
    with patch.object(ui,"last",side_effect=wrong):
        hidden=inspect([ed])
        ensure(not hidden["blocks"] and "暂无" in hidden["message"],"obsolete")
    def tampered(path):
        data=original(path)
        return dict(data,counts={}) if path==ui.CANDIDATE else data
    with patch.object(ui,"last",side_effect=tampered):
        deny(staff,editions=[ed])
    artifact=ui.artifact
    receipt=ui.last(ui.CHECKED)["audit"]
    for change in (dict(code=[]),dict(scope=0),dict(increment={"lines":-1}),dict(promoted=True)):
        def mismatch(k,*args):
            data=artifact(k,*args)
            return dict(data,**change) if k==receipt else data
        with patch.object(ui,"artifact",side_effect=mismatch):
            deny(staff,editions=[ed])
    old_blocks=set()
    added=set()
    for edition in sorted(changed):
        check()
        book=ui.authorized_volume(books[edition],statuses,check)
        records,view=ui.rebuild(book,manifest[edition],fresh,check)
        old={r[-1] for r in state[2]["books"].get(edition,{}).get("bindings",())}
        expected=set()
        for r in records:
            ids={e["unit"]["id"] for e in r["entries"]}
            if r["id"] in old:
                old_blocks.update(ids|{r["id"]})
                continue
            added.update(ids)
            expected.update(ids)
            if r["holds"] or any(not x["uses"] or x["state"]=="原文异常" for x in r["coverage"]):
                expected.add(r["id"])
        seen=set()
        answer=inspect([edition])
        pair=inspect([edition,other])
        ensure(pair["blocks"]==answer["blocks"],"wrong_second_book")
        while True:
            check()
            for row in answer["blocks"]:
                ensure(row["id"] in expected-seen and row["id"] not in old_blocks
                       and row["proofs"],"unexpected_block")
                seen.add(row["id"])
                for p in row["proofs"]:
                    n=p["page"]
                    a,b=p["start"],p["end"]
                    page=book.pages[n-1]
                    link=urlsplit(p["url"])
                    ensure(p["edition"]==edition and link.hostname=="books.winstonmo.com" and
                           link.scheme=="https" and link.path=="/reader/"+books[edition]["asset"] and
                           parse_qs(link.query)==dict(page=[str(n)],revision=[books[edition]["rev"]])
                           and page.checksum==digest(page.text) and 0<=a<b<=len(page.text) and
                           page.text[a:b]==p["exact"],"wrong_text")
                    counts.update(page_parts=1)
            cursor=answer.get("cursor")
            if not cursor:
                break
            after=[cursor[k] for k in ("ordinal","edition","stamp")]
            if not counts["next"]:
                deny(staff,editions=[edition],query="change",cursor=after)
                deny(staff,editions=[edition],mode="units",cursor=after)
                deny(staff,editions=[edition,other],cursor=after)
            answer=inspect([edition],cursor=after)
            ensure(answer["blocks"],"no_progress")
            counts.update(next=1)
        ensure(seen==expected,"truncated")
        counts.update(blocks=len(seen))
    check()
    ensure(not added.intersection(old_blocks) and len(added)==audit["increment"]["notes"]
           and ui.current()==state and ui.increment(state)==fresh,"replaced")
    counts.update(notes=len(added),editions=len(changed))
    if os.environ.get("WITNESS_CHECKPOINT"):
        stamp,trial,plan=ui.witness_head(state)
        ensure(stamp==os.environ["WITNESS_CHECKPOINT"] and
               Path(ui.witness.__file__).resolve().is_relative_to(root),"trial")
        hidden_query="原句复查"
        saved_cursor=None
        requests={}
        excerpt_sets=Counter()
        statements=Counter()
        review_head,prior_reviews=ui.review_head(state[0],state[2])
        for edition,chosen in plan["chosen"].items():
            check()
            book=ui.authorized_volume(books[edition],statuses,check)
            records,_=ui.rebuild(book,manifest[edition],fresh,check)
            entries={x["unit"]["id"]:(r,x) for r in records for x in r["entries"]}
            prior_bindings=prior_reviews["books"][edition]["bindings"]
            old_opinions=ui.review.reopen(book,records,prior_bindings,trial["inputs"]["model"],artifact,check)
            moved={}
            for uid,opinion in old_opinions.items():
                before={i:x for i,x in enumerate(opinion["rows"],1) if x["previous"]=="supports"}
                after={i:x for i,x in enumerate(opinion["rows"],1) if x["role"]=="supports"}
                if not before.keys().isdisjoint(after):
                    continue
                moved[uid]=(before,after)
                first={r["parent"]["id"] for r in before.values()}
                second={r["parent"]["id"] for r in after.values()}
                situation=("no_replacement" if not second else "other_sentence" if not first & second
                           else "mixed_sentences" if second-first else "within_sentence")
                counts.update([situation])
                counts.update(moved=1,prior_slices=len(before),new_slices=len(after),
                              moved_voice=int("changed_voice" in opinion["flags"]),
                              moved_positive=int(opinion["grade"]=="原意相符"),
                              moved_conflict=int("inconsistent" in opinion["flags"]))
            params=dict(mode="unit_reviews",query="原依据全部改判")
            shown=set()
            while True:
                data=inspect([edition],**params)
                for item in data["blocks"]:
                    uid=item["id"]
                    ensure(uid in moved and uid not in shown,"wrong_moved")
                    shown.add(uid)
                    before,after=moved[uid]
                    expected="请查分句 "+"、".join(map(str,before))+"。"
                    secondary=("复读另选的依据 · 分句 "+"、".join(map(str,after))+"。"
                               if after else "复读没有指出直接依据。")
                    ensure(expected in item["text"] and secondary in item["text"],"wrong_sequence")
                    for i,r in {**before,**after}.items():
                        actual=[p for p in item["proofs"] if p["role"].startswith(str(i)+" · ") and
                                "→" in p["role"]]
                        ensure([p["exact"] for p in actual]==book.verify(r["ref"]),"different_clause")
                        for p,s in zip(actual,r["ref"]["segments"],strict=True):
                            ensure((p["page"],p["start"],p["end"])==(s["page_number"],s["start"],s["end"]),
                                   "wrong_coordinates")
                c=data.get("cursor")
                if not c:
                    break
                params["cursor"]=[c[k] for k in ("ordinal","edition","stamp")]
            ensure(shown==moved.keys(),"hidden_move")
            for uid,(record,entry) in entries.items():
                check()
                unit=entry["unit"]
                req,_=ui.witness.prepare(book,record,entry,trial["inputs"]["model"])
                prior=requests.setdefault(req[0],[])
                # Identical prompts permit inference reuse. They need not have identical evidence roles.
                evidence=tuple(sorted((p["ref"]["id"],p["role"]) for p in entry["selected"]))
                prior.append((evidence,unit["suggested_voice"],unit["scope"],unit["kind"],unit["question"]))
                excerpt_sets[tuple(ref for ref,role in evidence if role=="supports")]+=1
                statements[edition,unit["statement"]]+=1
                if uid in chosen:
                    ensure(chosen[uid][1]==req[0],"different_trial_input")
            for mode,group in (("units","old"),("unit_delta","added")):
                expected={k for k,pair in chosen.items() if pair[0]==group}
                seen=set()
                answer=inspect([edition],mode=mode,query=hidden_query)
                while True:
                    for row in answer["blocks"]:
                        uid=row["id"]
                        ensure(uid in expected-seen and hidden_query in row["text"],"wrong_sample")
                        seen.add(uid)
                        if uid in trial["held"]:
                            ensure("截断" in row["text"],"silently_skipped")
                            continue
                        handle,sig,expected_id=trial["books"][edition][uid]
                        reply=ui.artifact(handle,sig)
                        result=ui.witness.bind(book,*entries[uid],trial["inputs"]["model"],reply)
                        ensure(expected_id==result["id"] and "机器建议" in row["text"],"unmarked")
                        shared=sum(t[1]==handle for t in chosen.values())>1
                        ensure(("共用复查回答" in row["text"])==shared,"duplicate_opinion")
                        counts.update(shared=int(shared))
                        if "inconsistent" in result["flags"]:
                            ensure("选句冲突" in row["text"] and not any(
                                "复查" in p["role"] or "原词待核" in p["role"] for p in row["proofs"]),
                                "conflicting_attachment")
                            counts.update(hidden_conflicts=1)
                            continue
                        for name,ref in result["positions"].items():
                            label=dict(sentence="复查所在原句",clause="复查分句",actor="发言原词待核",
                                       scope="限定原词待核")[name]
                            for part in ui.pieces(book,ref,label):
                                ensure(sum(label in proof["role"] and all(proof[k]==part[k] for k in
                                       ("url","exact","page","start","end","edition"))
                                       for proof in row["proofs"])==1,"wrong_slice")
                                counts.update([name+"_parts"])
                    c=answer.get("cursor")
                    if not c:
                        break
                    after=[c[k] for k in ("ordinal","edition","stamp")]
                    saved_cursor=(edition,mode,after)
                    answer=inspect([edition],mode=mode,query=hidden_query,cursor=after)
                ensure(seen==expected,"missing_readback")
                counts.update({group+"_witnesses":len(seen)})
            ensure(not inspect([edition],mode="unit_first",query=hidden_query)["blocks"],"leaked_to_first")
        groups=[v for v in requests.values() if len(v)>1]
        ensure(ui.review_head(state[0],state[2])[0]==review_head and ui.witness_head(state)[0]==stamp
               and counts["moved"]==plan["diagnosis"]["all_lost"],"changed_opinions")
        ensure(sum(statements.values())==sum(excerpt_sets.values())==sum(map(len,requests.values()))
               ==fresh[2]["counts"]["proposals"],"proposal_inventory")
        counts.update(distinct_inputs=len(requests),distinct_wordings=len(statements),
                      distinct_basis=len(excerpt_sets),reused_basis=sum(n>1 for n in excerpt_sets.values()),
                      same_input_groups=len(groups),same_input_items=sum(map(len,groups)))
        for n,label in enumerate(("evidence","voice","scope","kind","question")):
            counts["different_"+label]=sum(len({r[n] for r in group})>1 for group in groups)
        ensure(saved_cursor and counts["old_witnesses"]==16 and counts["added_witnesses"]==8,"coverage")
        edition,mode,after=saved_cursor
        def expired(path):
            return {} if path==ui.WITNESS else original(path)
        with patch.object(ui,"last",side_effect=expired):
            ensure(not inspect([edition],mode=mode,query=hidden_query)["blocks"],"stale")
            ensure(inspect([edition],mode=mode)["blocks"],"lost_original")
            deny(staff,editions=[edition],mode=mode,query=hidden_query,cursor=after)
        with patch.object(ui,"witness_head",side_effect=[(stamp,trial,plan),None]):
            deny(staff,editions=[edition],mode=mode,query=hidden_query)
        check()
    return dict(parent=state[0]["checkpoint"],candidate=fresh[0]["checkpoint"],counts=dict(counts),
                program=sha256(Path(__file__).read_bytes()).hexdigest(),package=root.parents[2].name)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"candidate-mac") as monitor:
            result=exercise(monitor,base,Path(os.environ["ST"]).resolve())
            path=base/("candidate-mac-"+str(time_ns())+".json")
            payload=json.dumps(result,sort_keys=True).encode()
            with path.open("xb") as f:
                f.write(payload)
            print(path.name,sha256(payload).hexdigest(),result,flush=True)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)
