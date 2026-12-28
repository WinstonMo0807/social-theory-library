"""Reopen every indexed turn. Test negative pairings and withdrawal without editing records."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
from time import sleep
from d2_voice_scope import (ROOT, SHELF, lexicon, protocol, guarded, safe, locked, freeze, valid, key,
                            shelf, volume, desk, fetch, FOLDER, source)
import d2_inquiry as inquiry

PLAN="de7bb02adb41af5c2c22cf55cb28a988d6c562f469fc79d9a4a8a3ed963867c4"
ANSWERS="b725dd4527d33026a94c0f4935cb02d745ceb11bf92a68c9dcb9f381c48c7fa5"


def rebound(receipt,s,forms,store,check):
    previous=locked(inquiry.ROOT/"plan.json",PLAN)
    answers=locked(inquiry.ROOT/"answers.json",ANSWERS)
    valid(answers["plan"]==PLAN and inquiry.protocol()==previous["protocol"],"previous")
    tally=Counter()
    cases=[]
    for n,w,probes,current in inquiry.sources(check,store):
        ed=w.book.source["edition"]
        valid(previous["books"][str(n)]==inquiry.identity(w,probes),"wrong_question")
        table=stored(store,receipt["books"][ed])
        by_id={item[3]:item for item in table["rows"]}
        valid(len(by_id)==len(table["rows"]),"repeated")
        for probe,(handle,stamp,bound) in zip(probes,answers["books"][str(n)],strict=True):
            check()
            raw=store.get(handle)
            valid(key(raw)==stamp and w.request(probe,inquiry.MODEL)[0]==handle,"wrong_answer")
            row=w.bind(probe,inquiry.MODEL,raw)
            valid(key(row)==bound,"changed_question")
            active=set()
            findings=[]
            for p in row["proofs"]:
                ref=p["ref"]
                origin=p["parent"]
                found=[]
                record=by_id.get(origin["id"])
                if record:
                    text="".join(w.book.verify(origin))
                    flags,ids=record[-2:]
                    frames=s.turns(text,forms,flags)
                    valid([s.record_id(w.book,origin,f) for f in frames]==ids,"changed_statement")
                    for item,frame in zip(ids,frames,strict=True):
                        relation=s.clip_relation(w.book,origin,ref,frame)
                        tally[relation]+=1
                        if relation!="elsewhere":
                            active.add(item)
                            found.append([item,relation])
                            if "name" in s.categories(frame):
                                tally["name_overlaps"]+=1
                findings.append([ref["id"],found])
                tally.update(quotes=1,with_predicate=int(bool(record)),with_intersection=int(bool(found)),
                             multiple=int(len(found)>1))
            tally.update(questions=1,with_actor_context=int(bool(active)),
                         prior_held_with_context=int(bool(active) and row["status"]=="held"))
            cases.append([handle,findings])
        current()
    valid(tally["questions"]==33 and tally["quotes"]==138,"missing_cases")
    return dict(counts=dict(tally),results=key(cases))


def stored(store,entry):
    table=store.get(entry["table"][0])
    valid(key(table)==entry["table"][1] and table["snapshot"]==entry["snapshot"] and
          table["counts"]==entry["counts"],"stale")
    return table


def audit(check,store,stamp):
    from catalog.services.retrieval import attribution_scope as s
    from django.contrib.auth import get_user_model
    from reading.academic_reference import research_reference
    from reading import research

    desk.verify_directory(ROOT)
    receipt=locked(ROOT/"shelf.json",stamp)
    forms=s.Forms(lexicon(store))
    valid(protocol(s)==receipt["code"] and receipt["shelf"]==SHELF and
          receipt["lexicon"]==forms.lexicon and receipt["state"]=="private_locations","changed")
    manifest=locked(FOLDER/"shelf.json",SHELF)
    items,access,current=shelf(check)
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    tally,diagnosis,books=Counter(),Counter(),{}
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,current)
        atlas,queue=source(book,store,manifest)
        table=stored(store,receipt["books"][ed])
        s.check_table(book,atlas,table,forms)
        rows=[]
        selected={}
        actors=defaultdict(set)
        cues={}
        ids=set()
        # Reopen against current pages. Select a stable position for each available class per book.
        for ref,t in s.selected(book,atlas,table,forms,check):
            uid=s.record_id(book,ref,t)
            valid(uid not in ids,"duplicate")
            ids.add(uid)
            fields=s.parts(book,ref,t)
            values={k:"".join(book.verify(v)) for k,v in fields.items()}
            text="".join(book.verify(ref))
            valid(all(values[k]==text[a:b] for k,(a,b) in t["spans"].items()),"literal")
            categories=s.categories(t)
            diagnosis.update(categories)
            diagnosis["kind_"+t["kind"]]+=1
            diagnosis.update(cross=int(len(ref["segments"])>1),denied=int("denial" in fields),
                             recipient=int("recipient" in fields))
            tally.update(positions=1,fields=len(fields),pages=int(len(fields["words"]["segments"])>1))
            if "actor" in values and "name" in categories:
                actors[values["actor"]].add(values["words"])
            for g in [*categories,*(["joined"] if len(ref["segments"])>1 else []),
                      *(["denied"] if "denial" in fields else []),*(["listener"] if "recipient" in fields else [])]:
                if g not in selected or uid<selected[g]:
                    selected[g]=uid
            cues[uid]=(ref,t)
        valid(len(ids)==table["counts"].get("all",0),"missing")
        rows=[cues[uid] for uid in sorted(set(selected.values()))]
        network=s.graph(book,rows,forms)
        valid(len(network.nodes)==len(rows)*2 and not network.collection(kind="reading_lead")
              and all(not (v["publication_eligible"] or v["retrieval_eligible"] or v["speaker_verified"])
                      for v in network.nodes.values()),"wrong_publication_state")
        opened={}
        reader.refresh_from_db()
        valid(reader.is_active and not reader.is_staff,"reader")
        for ref,t in rows:
            check()
            fields=s.parts(book,ref,t)
            for proof in [ref,*fields.values()]:
                if proof["id"] in opened:
                    continue
                citation=research_reference(reader,book,proof)
                result=research.resolve_reference(citation["reference"],research.citation_reader(reader),strict=True)
                valid(result["source_status"]=="available" and
                      result["quote"]=="\n".join(book.verify(proof)),"reader_mismatch")
                opened[proof["id"]]=True
                tally.update(reopened=1,cross_open=int(len(proof["segments"])>1))
            words=fields["words"]["id"]
            uid=s.record_id(book,ref,t)
            for k in set([uid,words,fields["verb"]["id"],ref["id"]]):
                after=s.graph(book,rows,forms,[k])
                expected=set(network.nodes)-network.affected([k])
                valid(uid not in after.nodes and expected==set(after.nodes) and
                      all(after.nodes[x]==network.nodes[x] for x in expected),"withdrawal")
                tally.update(withdrawals=1,partial=int(bool(expected)))
        valid(s.graph(book,rows,forms).nodes==network.nodes and
              not s.graph(book,rows,forms,[item["rev"]]).nodes,"restore")
        # Independent negative check on literal content from two different source speakers.
        pair=next(((a,w) for a in sorted(actors) for b in sorted(actors) if b!=a
                   for w in sorted(actors[b]) if len(w)>=6 and not any(w in t for t in actors[a])),None)
        if pair:
            valid(not list(s.selected(book,atlas,table,forms,check,"name",*pair)),"fused")
            tally["wrong_pair_rejections"]+=1
        books[ed]=key([selected,list(opened),sorted(network.nodes)])
        tally.update(books=1,sampled=len(rows),graph=len(network.nodes))
        current()
        if not i%4:
            print("through",i,tally["positions"],tally["reopened"],flush=True)
            sleep(.15)
    current()
    valid(len(books)==58 and all(diagnosis[k]==receipt["counts"].get(k,0)
          for k in set(diagnosis)|s.CATEGORIES),"coverage")
    pilot=rebound(receipt,s,forms,store,check)
    current()
    valid(forms.lexicon==lexicon(store).fingerprint,"lexicon_changed")
    report=dict(source=stamp,versions=books,counts=dict(tally),pilot=pilot,plan=PLAN,answers=ANSWERS,
                state="private_locations")
    print("audit",freeze(ROOT/"audit.json",report),dict(tally),pilot,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("shelf")
    args=parser.parse_args()
    safe(lambda:guarded("scope-verify",lambda check,store:audit(check,store,args.shelf)))
