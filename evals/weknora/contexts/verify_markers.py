"""Independent readback of authorized source markers, their coverage, and control costs."""
from collections import Counter
from pathlib import Path
import json

from contexts.session import protected,safe
from contexts import markers,position_ablation as order
from contexts.measure import costs
from d2_discourse_plan import valid,key,sha
from d2_ordered_units import BASE,MODEL,desk
from d2_scholar_trial import limited
from d2_ordered_wiki import sources

# Paired passages, explicit locator targets only. Do not use these as scholarly labels.
FRESH = (
    ("受访者周明告诉我：“村里的借贷没有利息。”",("周明","告诉"),()),
    ("我把村民的来信交给了调查员。",(),()),
    ("译者表示两处译名应区别使用。",("译者","表示"),()),
    ("该学派的分类仅限于北部村庄。",(),("仅限于","北部村庄")),
    ("只有当财产由子女继承时，兄弟才有权分配。",(),("只有","继承")),
    ("档案标注的地点为江北。",(),()),
    ("They argue that rules are negotiated.",("They","argue"),()),
    ("These estimates are restricted to tenant households.",(),("restricted","households")),
    ("第二章列出三份专题书目。",(),()),
    ("她没有说过家庭关系会消失。",("她","没有","说过"),()),
    ("企业提供的不包括运输服务。",(),("不包括","运输服务")),
    ("The interviews took place in April.",(),()),
)


def lexical(md,compare,forms,watch,store,control):
    sets = {}
    for group,req,score in markers.synthetic(md,watch,store)[0]:
        samples = []
        for text in req[2]["正文"]:
            samples.extend((k,text[a:b]) for k,a,b,_,_ in compare.spans(text,forms))
        raw = {field:[s for k,s in samples if k==kind] for field,kind in md.FIELDS.items()}
        # Only exercise the scorer. No fabricated model reply is saved or treated as a reading.
        simulated = dict(input=req[0],model=MODEL,request=key([MODEL,*req[1:]]),reply=raw)
        totals = sets.setdefault(group,Counter())
        totals.update(score(simulated)[0])
        totals["total"]+=1
        observed = store.get(req[0])
        valid(key(observed)==control["bindings"][req[0]]["response"],"wrong_model_answer")
        data = md.decode(req,MODEL,observed)
        for label,kind in md.FIELDS.items():
            for word in data[label]:
                if not any(word in line for line in req[2]["正文"]):
                    state = ("neighbor_only" if word in req[2]["前文"] or word in req[2]["后文"]
                             else "not_literal")
                    totals["model_"+state]+=1
    counts = sets["fresh"] = Counter()
    for text,speaker,condition in FRESH:
        cuts = list(compare.spans(text,forms))
        correct = True
        for kind,need in (("speech",speaker),("condition",condition)):
            hits = [text[a:b] for k,a,b,_,_ in cuts if k==kind]
            score = bool(len(hits)==1 and all(x in hits[0] for x in need)) if need else not hits
            label = kind+("_present" if need else "_absent")
            counts[label]+=1
            counts[label+"_ok"]+=int(score)
            correct &= score
        counts["both_ok"]+=int(correct)
        counts["total"]+=1
    return {k:dict(v) for k,v in sets.items()}


def meter(watch,store,ablation,control,shelf):
    expected = {}
    for h,row in ablation["bindings"].items():
        if row["arm"]!="original":
            expected[h] = (order.PROTOCOL+"-"+row["arm"],"saved" if row["complete"] else "failed",132)
    for group in (control,shelf):
        for h,row in group["bindings"].items():
            valid(h not in expected,"duplicate_request")
            expected[h] = (group["job"],"saved" if row["state"]=="complete" else "failed",row["limit"])
    def read(file):
        valid(file.is_file() and not file.is_symlink() and not file.stat().st_mode & 0o077,"unsafe_file")
        with file.open() as f:
            for i,line in enumerate(f):
                if i%1000==0:
                    watch()
                yield json.loads(line)
    usage,stamp = costs(read(BASE/"artifacts/jobs.jsonl"),read(BASE/"discourse-1/model.jsonl"),expected)
    return dict(usage={k:dict(v) for k,v in usage.items()},calls=stamp)

def differences(book,refs,word,md):
    state,proof = md.origin.locate(book,word,refs)
    if not proof:
        return state
    literal = "".join(book.verify(proof))
    if word==literal:
        return "exact"
    if literal==word.strip():
        return "trim"
    if " ".join(literal.split())==" ".join(word.split()):
        return "gap_length"
    import re
    def tokens(s):
        return re.findall(r'[a-zA-Z0-9]+',s)
    if tokens(literal)!=tokens(word):
        return "word_boundary"
    return "interior"


def audit(check,store):
    import ordered_desk as ui, voice_scope_desk
    from books.knowledge import reopen
    from catalog.services.research import marker_comparison as compare,reading_markers as md
    watch,_ = limited(store,check)
    items,access,_,_,preview,edits,off,fresh = sources(watch)
    ids = []
    def report(name):
        h = desk.last(BASE/(name+".status.jsonl"))
        uid = h["checkpoint"]
        body = ui.artifact(uid)
        valid(not h["pending"] and h["plan"]==body["plan"] and body["model"]==MODEL,"changed_trial")
        ids.append(uid)
        return body
    ablation = report(order.PROTOCOL)
    control = report(md.VERSION+"-control")
    shelf = report(md.VERSION+"-shelf")
    valid(ids==["cc318fe13413769eba8c5e4effc96dd248c8957a14f03eaf5b099f8090ed45f7","9ae6ba075663f792dc615e0fd59cebb149136531e0342bea8b8a8736f02861bf","bed3a94f02fddfef97fd4d082f8879df4d6bb167e014485ac394f6b537158cbc"],"moved")
    _,forms,_ = voice_scope_desk.load()
    panels = lexical(md,compare,forms,watch,store,control)
    print("literal",panels,flush=True)
    measured = meter(watch,store,ablation,control,shelf)
    print(measured,flush=True)
    source,receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/md.book_review.STATUS)
    current = ui.artifact(head["checkpoint"])
    visible = md.book_review.active(source,head,current)
    initial = shelf["origin"]
    valid(len(items)==initial["editions"]==58 and initial["preview"]==preview and
          initial["source"]==source["checkpoint"] and initial["knowledge"]==head["checkpoint"]
          and initial["edits"]==key(edits),"changed_books")
    selected = initial["records"]
    totals,by_type,locations = Counter(),{},Counter()
    samples,marked,seen = {},{},set()
    evidence_sets = {"rule":set(),"model":set(),"both":set()}
    for item in items:
        watch()
        ed = item["edition"]
        row = ui.artifact(receipt["books"][ed])
        valid(row["edition"]==ed,"wrong_edition")
        totals["editions"]+=1
        if not row["entry"]["bindings"]:
            valid(not row["summary"]["counts"]["drafts"],"missing_drafts")
            continue
        fresh()
        book,records,_,_ = reopen(item,access,row,watch)
        totals["active_books"]+=1
        for record in records:
            watch()
            rid = record["id"]
            if not record["entries"]:
                continue
            uids = {e["unit"]["id"] for e in record["entries"]}
            valid(uids<=visible and not uids&seen,"wrong_scope")
            seen.update(uids)
            totals.update(packets=1,drafts=len(uids))
            req,refs,_ = md.prepare(book,record,withdrawn=off)
            result = None
            group = "no_model"
            if rid in selected:
                edition,h,group = selected[rid]
                totals.update(selected=1,selected_units=len(uids))
                valid(edition==ed and req[0]==h,"wrong_source")
                b = shelf["bindings"][h]
                if b["state"]=="complete":
                    answer = ui.artifact(h,b["response"])
                    raw = md.decode(req,MODEL,answer)
                    for values in raw.values():
                        locations.update(differences(book,refs,t,md) for t in values)
                    result = md.bind(book,record,answer,withdrawn=off)
                    valid(b["proof"]==result["id"],"different_read")
                    totals["replies"]+=1
                else:
                    valid(b["state"]=="truncated" and not store.get(h) and
                          ui.artifact(b["response"])==dict(job=shelf["job"],handle=h,limit=req[-1],state="incomplete"),
                          "bad_failure")
                    totals["truncated"]+=1
                samples[rid] = b["proof"]
            data = compare.matching(book,record,forms,result,withdrawn=off)
            if data["cues"] or rid in selected:
                marked[rid] = data["id"]
            counts = by_type.setdefault(group,Counter())
            counts.update(packets=1,units=len(uids),cards=int(rid in selected or bool(data["cues"])))
            for m in data["cues"].values():
                for s,t in zip(m["ref"]["segments"],book.verify(m["ref"]),strict=True):
                    valid(book.pages[s["page_number"]-1].text[s["start"]:s["end"]]==t,"moved_quote")
                sources_seen = {v[0] for v in m["sources"]}
                kind = "both" if len(sources_seen)>1 else next(iter(sources_seen))
                for src in sources_seen|{kind}:
                    evidence_sets[src].add(m["ref"]["id"])
                counts.update({kind+"_"+m["kind"]:1})
                counts["overlap"]+=int(any(row[1]=="overlap" for row in m["uses"]))
                counts["outside_selected_sentences"]+=int(not m["uses"])
            for revoked in {rid,req[0],*data["cues"],*[m["ref"]["id"] for m in data["cues"].values()]}:
                try:
                    compare.matching(book,record,forms,result,withdrawn=off|{revoked})
                except ValueError as e:
                    valid(str(e) in {"withdrawn","inactive_record","inactive_request"},"unrelated_rejection")
                    totals["denied"]+=1
                else:
                    raise ValueError("wrongly_active")
        fresh()
        del records,book
    valid(seen==visible and samples.keys()==selected.keys() and ui.compilation(ui.latest())[0]==source
          and desk.last(BASE/md.book_review.STATUS)==head,"different_drafts")
    outcome = dict(protocol="marker-verification-1",inputs=ids,code={p.name:sha(p) for p in (
                    Path(__file__),Path(compare.__file__),Path(md.__file__),Path(compare.ranges.__file__))},
                   tests=panels,usage=measured,locations=dict(locations),totals=dict(totals),cards=marked,
                   unique={k:len(v) for k,v in evidence_sets.items()},by_type={k:dict(v) for k,v in by_type.items()},
                   semantic_acceptance=None)
    stamp = key(outcome)
    store.put(stamp,outcome)
    valid(store.get(stamp)==outcome,"lost_measurement")
    print(stamp,dict(totals),dict(locations),outcome["unique"],outcome["by_type"],flush=True)


if __name__=="__main__":
    safe(lambda:protected("marker-audit",False,audit))
