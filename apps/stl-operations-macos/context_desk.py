"""Read-only companion to the existing Mac desk, with no model or published judgments."""
from collections import defaultdict, namedtuple
from hashlib import sha256
import heapq
import json
from pathlib import Path
import re
import subprocess
import time

from catalog.models import EvidenceSegment, RevisionPage, Work
from catalog.services.academic_links import MentionIndex, vocabulary
from catalog.services.retrieval import context_dossiers as dossiers
from catalog.services.retrieval import context_names
from catalog.services.research import work_mentions as wm
from catalog.services.retrieval.report_wiki import Reports, ambiguous_forms, spelling_key, verify_position
from catalog.services.knowledge_sources import digest
from catalog.services.retrieval import scholarly_context as ctx
from catalog.services.retrieval.academic_exact import live_scope
from catalog.services.retrieval.locators import current_source_locators
from catalog.services.retrieval.research_review import citation
from common.capabilities import Capability, has_capability
from reading import research
from compilation_status import request as action, verify_directory
from weknora_control import ROOT, private

BASE=ROOT/"d2-20261225"
MANIFEST="2c25e374523e41164bbc081db8a3a3800a11afaf269260fbe520f74f397d1693"
WORK_MENTIONS="064c10c132ff20251f0798d207753d84dd4b8ca548619d6dfd238fa4ad438aef"
LIMIT=12
SPEECH="e366c36f84db358f92259e1c7860fbaeafc8ce63f49909f2075ec8ab8d5f4d98"
WORDING="6ad31f2dcd2d0b0509dd590f6dfba879ee38d3011fcf00763e73a64725eb2237"
PAIR_MODES=("other_work","same_edition")
PERSON_MODES=("person_all","person_report","person_mention","person_ambiguous","person_across")
PERSON_INDEX="55f40019f9186e82faa999ba0166b89e623f21f18cbbc63d23e4579898b0716c"
Candidate=namedtuple("Candidate","edition work page start end right cues mention")
KINDS={"work":"作品","person":"学者","knowledge_node":"知识节点","topic":"主题",
       "subdiscipline":"分支学科","discipline":"学科"}
LABELS=dict(definition="界定",condition="限定",negation="否定",objection="批评或反例",
            revision="修正",reported="引语或转述",speaker="发言者",method="方法材料",note="注释线索")


def access(user):
    if not (user.is_authenticated and user.is_active and
            all(has_capability(user,c) for c in (Capability.MANAGE_SEARCH_RUNTIME,Capability.VIEW_EVIDENCE))):
        raise PermissionError


def guard():
    last=0
    def check(force=False):
        nonlocal last
        if not force and time.monotonic()-last<.4:
            return
        last=time.monotonic()
        if action(BASE)!="release" or subprocess.check_output(
                ["/usr/sbin/sysctl","-n","kern.memorystatus_vm_pressure_level"],timeout=2).strip() not in (b"1",b"2"):
            raise ValueError("held")
    return check


def artifact(key,expected=None):
    ctx.require(re.fullmatch("[a-f0-9]{64}",key))
    folder=BASE/"artifacts"
    verify_directory(folder)
    path=folder/(key+".json")
    ctx.require(private(path) and path.is_file() and not path.stat().st_mode & 0o077
                and path.stat().st_size<=12_000_000)
    envelope=json.loads(path.read_bytes())
    body=envelope["body"]
    stamp=sha256(json.dumps(body,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    ctx.require(envelope["key"]==key and envelope["digest"]==stamp)
    ctx.require(stamp==expected if expected is not None else digest(body)==key)
    return body


def authorized(principal,manifest,selected):
    who,statuses,items=live_scope(principal,selected or None)
    allowed={}
    for item in items:
        row=manifest["books"].get(item["edition"])
        if row and (row["stamp"],row["revision"],row["asset"],row["work"])==(
                item["revision"],item["rev"],item["asset"],item["work"]):
            allowed[item["edition"]]=item
    ctx.require(who and allowed and (not selected or set(selected)==set(allowed)))
    return who,statuses,allowed


def derived(guide,editions,role,keys,check):
    for ed,item in editions.items():
        check()
        record=guide["books"][ed]
        part=artifact(record["key"],record["body"])
        ctx.require(part["classification"]=="navigation_only" and part["protocol"]==ctx.PROTOCOL
                    and part["lexicon"]==guide["lexicon"] and
                    all(part["source"][k]==v for k,v in item.items()))
        for n,uid,checksum,row in ctx.browse(part["pages"],role,keys,check):
            yield ed,n,uid,checksum,row,None
        del part


def literal(editions,role,phrase,check):
    """Unknown expressions retain eligibility. Search original revision pages, not the cue set."""
    revision_to_ed={v["rev"]:k for k,v in editions.items()}
    pages=RevisionPage.objects.filter(document_revision_id__in=revision_to_ed,text__contains=phrase).order_by(
        "document_revision_id","page_number").values_list("document_revision_id","page_number","pk","text","content_hash")
    for rev,n,pk,text,checksum in pages.iterator(chunk_size=24):
        check()
        ctx.require(digest(text)==checksum)
        edition=revision_to_ed[str(rev)]
        pos=text.find(phrase)
        for sent in ctx.sentence_rows([(n,text)],max_chars=340):
            if pos<0:
                break
            if pos>=sent.end:
                continue
            ctx.require(sent.start<=pos)
            row=[sent.start,sent.end,ctx.signals(sent.text,sent.start),[]]
            if ctx.matches(row,role,None):
                yield edition,n,str(pk),checksum,row,[pos,pos+len(phrase)]
            pos=text.find(phrase,sent.end)


def naming(manifest,allowed,query,check):
    record=artifact(WORDING)
    ctx.require(record["inputs"]==MANIFEST and record["scope"]==manifest["scope"]
                and record["state"]=="unreviewed_wording"
                and record["code"]==sha256(Path(context_names.__file__).read_bytes()).hexdigest())
    key=digest(query) if query else None
    for ed,item in allowed.items():
        check()
        pointer=record["books"][ed]
        part=artifact(pointer["key"],pointer["body"])
        ctx.require(part["state"]==record["state"] and all(part["source"][k]==v for k,v in item.items()))
        for n,uid,checksum,hits in part["pages"]:
            for hit in hits:
                if key is None or hit[4]==key:
                    yield ed,n,uid,checksum,[hit[0],hit[1],[],[]],hit


def work_rows(index,allowed,role,query,expand,check,directory):
    for entry in wm.select(artifact(WORK_MENTIONS),MANIFEST,index,allowed,role,query,expand,check):
        ed,signal=entry[0],entry[-1]
        k=signal["term"]
        stats=directory.setdefault(k,dict(id=k,name=index.entries[k]["term"],sources=set(),total=0))
        stats["sources"].add(allowed[ed]["work"])
        stats["total"]+=1
        yield entry


def take(rows,after):
    """Round-robin by edition, source order within each. Keep at most one screen in memory."""
    counts=defaultdict(int)
    def ordered():
        for r in rows:
            ed=r[0]
            counts[ed]+=1
            rank=(counts[ed],ed)
            if not after or rank>after:
                yield rank,r
    batch=heapq.nsmallest(LIMIT+1,ordered(),key=lambda x:x[0])
    return batch[:LIMIT],len(batch)>LIMIT,dict(counts)


TOPIC_LABELS={"inside":"检索词在待核发言范围内","outside":"检索词只在发言范围外出现",
              "context":"同段有检索词，发言归属未定"}


def topic_location(pos,excerpt,topic):
    """Match exact surface text only. A positive result says nothing about endorsement."""
    ctx.require(topic and len(excerpt)==pos["end"]-pos["start"])
    if topic not in excerpt:
        return None
    if pos["category"]=="report":
        left,right,_=pos["frames"][0]["spans"]["proposition"]
        ctx.require(pos["start"]<=left<right<=pos["end"])
        if topic in excerpt[left-pos["start"]:right-pos["start"]]:
            return "inside"
        return "outside"
    return "context"


def resolve_forms(entries,query,expand,conflicts):
    exact=ctx.term_keys(entries,query,False)
    if spelling_key(query) in conflicts:
        return exact,True,False
    if not expand or not exact:
        return exact,False,False
    expanded=ctx.term_keys(entries,query,True)
    safe={k for k in expanded if spelling_key(entries[k]["term"]) not in conflicts}
    return safe,False,safe!=expanded


def person_rows(manifest,allowed,index,role,keys,check,*,directory=None,topic="",inside=False,conflicts=None):
    from catalog.services.retrieval import speaker_index as si
    report=artifact(PERSON_INDEX)
    ctx.require(report["guide"]==MANIFEST and report["speech"]==SPEECH
                and report["scope"]==manifest["scope"] and report["lexicon"]==index.fingerprint
                and report["approved"] is False
                and report["code"]==sha256(Path(si.__file__).read_bytes()).hexdigest())
    if keys is not None and not keys:
        return
    if conflicts is None:
        conflicts=ambiguous_forms(index.entries)
    for ed in allowed:
        check()
        volume=artifact(report["books"][ed])
        ctx.require(volume["source"]["edition"]==ed)
        positions=si.collect([volume],allowed,index.fingerprint,term_keys=keys)
        if topic:
            positions=list(positions)
            page_ids={p["uid"] for p in positions}
            pages={}
            if page_ids:
                qs=RevisionPage.objects.filter(document_revision_id=allowed[ed]["rev"],pk__in=page_ids)
                for uid,text,checksum in qs.values_list("pk","text","content_hash").iterator(chunk_size=24):
                    check()
                    ctx.require(digest(text)==checksum)
                    pages[str(uid)]=(text,checksum)
                ctx.require(set(pages)==page_ids)
        shown=set()
        for p in positions:
            term=index.entries[p["term"]]
            if spelling_key(term["term"]) in conflicts:
                p=dict(p,category="ambiguous",identityConflict=True)
            if topic:
                text,checksum=pages[p["uid"]]
                ctx.require(p["checksum"]==checksum)
                location=topic_location(p,text[p["start"]:p["end"]],topic)
                if location is None or (inside and location!="inside"):
                    continue
            if p["name"] in shown:
                continue
            shown.add(p["name"])
            if directory is not None:
                count_form(directory,allowed[ed],term,p["category"])
            if role!="person_all" and role!="person_"+p["category"]:
                continue
            yield ed,p["page"],p["uid"],p["checksum"],[p["start"],p["end"],[],[]],p


def count_form(directory,item,term,category):
    spelling=" ".join(term["term"].split())
    entry=directory.setdefault(spelling,dict(editions=set(),works=set(),report=0,mention=0,ambiguous=0))
    entry["editions"].add(item["edition"])
    entry["works"].add(item["work"])
    entry[category]+=1


def report_notes(manifest,allowed,index,keys,check):
    notes=Reports(allowed,index.entries)
    rows=person_rows(manifest,allowed,index,"person_report",keys,check,conflicts=notes.conflicts)
    positions={}
    batch=[]
    def verify():
        pages=RevisionPage.objects.filter(pk__in={r[2] for r in batch},
            document_revision_id__in={allowed[r[0]]["rev"] for r in batch}).only(
                "document_revision_id","page_number","text","content_hash")
        by_id={str(page.pk):page for page in pages}
        for row in batch:
            check()
            p=row[-1]
            ctx.require(p["uid"] in by_id)
            notes.add(by_id[p["uid"]],p)
            positions[p["id"]]=row
        batch.clear()
    for row in rows:
        batch.append(row)
        if len(batch)==24:
            verify()
    if batch:
        verify()
    return notes,positions


def cross_reports(manifest,allowed,index,keys,check,directory,topic,*,withdrawn=()):
    """No model calls or review data. Re-check both works before counting any links."""
    if len({v["work"] for v in allowed.values()})<2:
        return
    notes,positions=report_notes(manifest,allowed,index,keys,check)
    _,selected=notes.view(phrase=topic,across=True,withdrawn=withdrawn)
    for key,excerpt in selected.items():
        check()
        row=positions[key]
        p=row[-1]
        count_form(directory,allowed[row[0]],index.entries[p["term"]],"report")
        yield (*row[:-1],dict(p,excerpt=excerpt))


def name_cards(directory):
    """Only aggregate the current selection. Spelling alone never merges people."""
    cards=[]
    for name,row in sorted(directory.items()):
        cards.append(dict(id=digest(["person-form",name]),name=name,works=len(row["works"]),
                          editions=len(row["editions"]),reports=row["report"],other=row["mention"],
                          ambiguous=row["ambiguous"]))
    return cards


def person_label(item,page,pos,index):
    verify_position(item,page,pos,index.entries)
    a,b=pos["left"],pos["right"]
    name=page.text[a:b]
    labels=["姓名「"+name+"」"]
    for frame in pos["frames"]:
        x,y,_=frame["spans"]["reporting"]
        labels.append("发言动词「"+page.text[x:y]+"」")
        if "negative" in frame["spans"]:
            labels.append("含否定字样")
    return " · ".join(labels)


def speech_rows(manifest,allowed,query,check):
    """Rows contain only positions. Check source visibility before inspecting the matching edition."""
    from catalog.services.retrieval import speech_evidence
    report=artifact(SPEECH)
    ctx.require(report["guide"]==MANIFEST and report["scope"]==manifest["scope"]
                and report["code"][0]==sha256(Path(speech_evidence.__file__).read_bytes()).hexdigest())
    # Validate the original ordinal mapping before opening any per-book object.
    ids=list(manifest["books"])
    ctx.require(sha256("\n".join(ids).encode()).hexdigest()==
                "67b6ced681e83a22708cc5c822e434eb4c9b5673072253291029166c8955c69a")
    for ed,key in zip(ids,report["books"],strict=True):
        check()
        if ed not in allowed:
            continue
        part=artifact(key)
        item=allowed[ed]
        ctx.require(part["edition"]==ed and part["revision"]==item["revision"] and part["approved"] is False)
        by_page=defaultdict(list)
        for node in part["nodes"]:
            if node["kind"]=="speech_location":
                by_page[node["page"]].append(node)
        pages=RevisionPage.objects.filter(document_revision_id=item["rev"],page_number__in=by_page).only(
            "text","page_number","content_hash").order_by("page_number")
        for page in pages.iterator(chunk_size=16):
            check()
            ctx.require(digest(page.text)==page.content_hash)
            for node in by_page.pop(page.page_number):
                a,b=node["range"]
                if query and query not in page.text[a:b]:
                    continue
                yield ed,page.page_number,str(page.pk),page.content_hash,[a,b,[],[]],node
        ctx.require(not by_page)


def speech_label(item,page,node):
    def identity(a,b):
        return digest([item["rev"],[(str(page.pk),a,b,digest(page.text[a:b]))]])
    left,right=node["range"]
    ctx.require(0<=left<right<=len(page.text) and node["refs"][0]==identity(left,right))
    labels={"speaker":"发言标记","reporting":"引出方式","negative":"否定字样","reaction":"随后回应"}
    excerpts=[]
    for key,(a,b,proof) in node["spans"].items():
        ctx.require(left<=a<b<=right and proof==identity(a,b) and proof in node["refs"])
        if key in labels:
            excerpts.append(labels[key]+"「"+page.text[a:b]+"」")
    l,r,_=node["spans"]["proposition"]
    return " · ".join(excerpts)+f" · 待核范围 [{l}, {r})"


def paired(manifest,allowed,index,role,keys,cursor,check):
    """Re-select within visible books. Never filter a preselected global pair after the fact."""
    source=dossiers.Dossiers(index,allowed)
    groups=defaultdict(list)
    for ed,n,uid,checksum,row,_ in derived(manifest,allowed,"term",keys,check):
        cues=[(ctx.ROLES[k],a,b) for k,a,b in row[2]]
        if not any(k in {"definition","condition","objection","revision"} for k,_,_ in cues):
            continue
        for k,a,b in row[3]:
            if k in source.ambiguous or (keys is not None and k not in keys):
                continue
            entry=index.entries[k]
            target=entry["kind"],entry["target"]
            if target[0]=="work" and target[1] not in source.works:
                continue
            ref=(ed,n,uid,checksum,row,[a,b])
            groups[target].append(Candidate(ed,allowed[ed]["work"],n,a,b,row[1],cues,(k,ref)))
    counts=defaultdict(int)
    rows,labels=[],[]
    ordinal=0
    start=cursor[0] if cursor else 0
    for target,group in sorted(groups.items()):
        check()
        group.sort(key=lambda r:(r.work,r.edition,r.page,r.start,r.mention[0]))
        chosen=dossiers.examples(group).get(role)
        if not chosen:
            continue
        ordinal+=1
        if ordinal==start:
            ctx.require(cursor[1]==chosen[-1][1][0])
        for j,(k,ref) in enumerate(chosen):
            counts[ref[0]]+=1
            if ordinal<=start or len(rows)>=LIMIT:
                continue
            # A different rank for each side, even within the same edition.
            rows.append(((2*ordinal-1+j,ref[0]),ref))
            side="界定线索" if not j else "限定、异议或修正线索"
            label=f"第 {ordinal} 组 · {KINDS.get(target[0],'词条')}「{index.entries[k]['term']}」 · {side}"
            labels.append((ordinal,j,label))
    ctx.require(start<=ordinal)
    return rows,ordinal>start+LIMIT//2,dict(counts),labels


def addresses(rows,statuses,role):
    """Use only a live, already verified anchor containing the selected original range."""
    candidates=defaultdict(list)
    for uid,a,b,key in EvidenceSegment.objects.filter(page_id__in={r[2] for _,r in rows},
            order=0).values_list("page_id","start","end","anchor_id"):
        candidates[str(uid)].append((b-a,str(key),a,b))
    anchors={}
    targets={}
    for rank,(_,_,uid,_,row,term) in rows:
        options=[term] if term else [row[:2],*([a,b] for k,a,b in row[2] if role in ("any",ctx.ROLES[k]))]
        for a,b in options:
            choices=[c for c in candidates[uid] if c[2]<=a and b<=c[3]]
            if choices:
                anchors[rank]=min(choices)[1]
                targets[rank]=(a,b)
                break
    live=current_source_locators([dict(anchor_id=k) for k in set(anchors.values())],statuses)
    return {rank:(live[k],targets[rank]) for rank,k in anchors.items() if k in live}


def page_only(user,item,page,start,end):
    """Keep an exact selection even if the retrieval index has no covering anchor."""
    raw=dict(work_id=item["work"],edition_id=item["edition"],asset_id=item["asset"],
             document_revision_id=item["rev"],pdf_page=page.page_number,
             content_hash=page.content_hash,selection_start=start,selection_end=end)
    resolved=research.resolve_reference(raw,research.citation_reader(user),strict=True)
    target=f'/reader/{item["asset"]}?page={page.page_number}&revision={item["rev"]}'
    ctx.require(resolved["source_status"]=="available" and resolved["reader_url"]==target
                and all(resolved[k]==v for k,v in raw.items()) and resolved["quote"]==page.text[start:end])
    return dict(asset=item["asset"],revision=item["rev"],page=page.page_number)


def render(rows,statuses,allowed,titles,index,keys,query,role,check,user):
    source={str(p.pk):p for p in RevisionPage.objects.filter(pk__in={r[2] for _,r in rows},
        document_revision_id__in=[v["rev"] for v in allowed.values()]).only(
            "document_revision_id","page_number","text","printed_label","content_hash")}
    # Never move the reader to a different occurrence just because the same word recurs.
    adjusted=[]
    frames={}
    for rank,(ed,n,uid,checksum,row,literal_hit) in rows:
        if role=="naming":
            frames[rank]=literal_hit
            literal_hit=literal_hit[2:4]
        elif role=="speech":
            frames[rank]=literal_hit
            literal_hit=literal_hit["spans"]["speaker"][:2]
        elif role in (*PERSON_MODES,*wm.MODES):
            frames[rank]=literal_hit
            literal_hit=[literal_hit["left"],literal_hit["right"]]
        found=next(([a,b] for k,a,b in row[3] if keys is not None and k in keys),None)
        adjusted.append((rank,(ed,n,uid,checksum,row,literal_hit or found)))
    urls=addresses(adjusted,statuses,role)
    hits=[]
    for rank,(ed,n,uid,checksum,row,term) in adjusted:
        check()
        item=allowed[ed]
        page=source[uid]
        ctx.require(str(page.document_revision_id)==item["rev"] and n==page.page_number
                    and digest(page.text)==checksum==page.content_hash)
        if role in wm.MODES:
            start,end,cue=wm.bind(page,item,frames[rank],index,row[:2])
        else:
            start,end=ctx.verify_row(page.text,row,index.entries) if row[2] or row[3] else row[:2]
        if role in wm.MODES:
            ctx.require(term==[frames[rank]["left"],frames[rank]["right"]])
        elif role=="naming":
            wording=context_names.verify(frames[rank],page,item["rev"])
            ctx.require(not query or wording==query)
            # Include surrounding text by default so a denial or quotation is not hidden.
            start=max(0,start-60)
            end=min(len(page.text),end+90)
        elif role=="speech":
            ctx.require(not query or query in page.text[start:end])
        elif role in PERSON_MODES:
            ctx.require(keys is None or frames[rank]["term"] in keys)
        elif term:
            end=max(end,term[1])
            if not keys and role not in PAIR_MODES:
                ctx.require(page.text[term[0]:term[1]]==query)
        labels=[LABELS[ctx.ROLES[k]]+"「"+page.text[a:b]+"」" for k,a,b in row[2]]
        forms=list(dict.fromkeys(page.text[a:b] for _,a,b in row[3]))
        if forms:
            labels.insert(0,"词形「"+"、".join(forms)+"」")
        url=""
        fallback=None
        address=f"页内字符 [{start}, {end})"
        if rank in urls:
            loc,(a,b)=urls[rank]
            seg=loc["segments"][0]
            ctx.require((loc["asset_id"],loc["edition_id"],loc["document_revision_id"],seg["page_number"])==
                        (item["asset"],ed,item["rev"],n) and seg["start"]<=a and b<=seg["end"] and
                        page.text[seg["start"]:seg["end"]]==seg["exact"])
            url=citation(loc)
            if a!=start or b!=end:
                address+=f" · 锚点核对区间 [{a}, {b})"
        else:
            fallback=page_only(user,item,page,start,end)
            address+=" · 已核原文区间，链接仅回页"
        caption=titles[ed]+f" · PDF {n}"+(f" · 印刷页 {page.printed_label}" if page.printed_label else "")
        context=page.text[max(0,start-120):start],page.text[end:end+120]
        hits.append(dict(id=digest([uid,checksum,start,end]),title=caption,url=url,
                         selection=dict(edition=ed,revision=item["rev"],page=n,start=start,end=end,
                                        checksum=checksum,stamp=item["revision"]),
                         info=page.text[start:end],before=context[0],after=context[1],
                         cue="  ·  ".join(labels),address=address,edition=ed,pageTarget=fallback))
        if role in wm.MODES:
            p=frames[rank]
            hits[-1].update(cue=cue,sourceID=hits[-1]["id"],id=p["id"])
        elif role=="naming":
            x,y=frames[rank][:2]
            hits[-1].update(cue="命名或释义线索 · "+page.text[x:y],wording=wording,
                            sourceID=hits[-1]["id"],id=frames[rank][5])
        elif role=="speech":
            node=frames[rank]
            label=" · ".join(v for v in node["hints"] if v)+"线索，待核归属"
            if node["flags"]:
                label+=" · 多重线索"
            hits[-1].update(cue=speech_label(item,page,node),pairLabel=label,
                            sourceID=hits[-1]["id"],id=node["id"])
        elif role in PERSON_MODES:
            p=frames[rank]
            label={"report":"姓名紧接发言动词，待核归属","mention":"姓名提及，未匹配发言句式",
                   "ambiguous":"同句有多重线索，待辨"}[p["category"]]
            if p.get("identityConflict"):
                label="姓名所指待辨，未归到具体人物"
            hits[-1].update(cue=person_label(item,page,p,index),pairLabel=label,
                            sourceID=hits[-1]["id"],id=p["id"])
            if role=="person_across":
                note=p["excerpt"]
                ctx.require(all(page.text[x:y]==note["fields"][field]
                                for field,(x,y,_) in p["frames"][0]["spans"].items()))
                hits[-1]["report"]=note
    return hits


def supplement(user,request,*,monitor=None):
    """Rebind a desk excerpt or a masked candidate. Nothing in this route saves a judgment."""
    from catalog.services.academic_reading import authorized_volume,ensure
    from catalog.services.retrieval import argument_reading as ar
    from reading.academic_reference import research_reference
    access(user)
    check=monitor or guard()
    check(True)
    guide=artifact(MANIFEST)
    seed=request["supplement"]
    ensure(type(seed) is dict and "decision" not in request,"bad_selection")
    masked="index" in seed
    if masked:
        import blind_review as blind
        _,queue,review_scope=blind.select_queue(seed.get("study","original"),
                       blind.access_for(blind.citation_reader(user)))
        i=seed["index"]
        ensure(set(seed) in ({"index","id"},{"index","id","study"}) and type(i) is int
               and 0<=i<len(queue),"bad_review_item")
        _,candidate=queue[i]
        ensure(candidate["id"]==seed["id"],"changed_review_item")
        ed=candidate["edition"]
    else:
        ensure(set(seed)=={"edition","revision","page","start","end","checksum","stamp"},"bad_seed")
        ed=seed["edition"]
    ensure(type(ed) is str and ed in guide["books"],"outside_shelf")
    who,statuses,allowed=authorized(user,guide,[ed])
    item=allowed[ed]
    check()
    book=authorized_volume(item,statuses,check,raw_only=masked)
    if masked:
        loc=blind.rebound(candidate,statuses,opened=book)
        proof=book.evidence(candidate["segments"])
        ensure(book.verify(proof)==[s["exact"] for s in loc["segments"]],"masked_source_changed")
    else:
        n=seed["page"]
        ensure(type(n) is int and 1<=n<=len(book.pages) and seed["checksum"]==book.pages[n-1].checksum
               and seed["stamp"]==item["revision"] and seed["revision"]==item["rev"],"changed_page")
        proof=book.evidence([(n,seed["start"],seed["end"])])
    role=request.get("cue","any")
    literal=request.get("word","")
    start=request.get("offset",0)
    ensure(type(start) is int and start>=0 and type(literal) is str and len(literal)<=160 and
           role in ("any",*ar.ROLES),"bad_filter")
    stamp=digest(["argument-desk-2",who,MANIFEST,book.snapshot,seed,proof["id"],literal,role])
    ensure(not start or request.get("stamp")==stamp,"stale_cursor")
    groups,blank=ar.surroundings(book,proof)
    local=[]
    related=[]
    def pieces(ref,kind):
        texts=ar.verify_reading(book,ref,lambda part:research_reference(user,book,part),check)
        for seg,text in zip(ref["segments"],texts,strict=True):
            n=seg["page_number"]
            yield dict(id=digest([ref["id"],seg]),kind=kind,text=text,start=seg["start"],end=seg["end"],
                       target=dict(asset=item["asset"],revision=item["rev"],page=n),printed=seg["printed_label"])
    for kind,ref in groups:
        local.extend(pieces(ref,kind))
    total=0
    words=[]
    sections=[]
    if masked:
        ensure(not start and not literal and role=="any","masked_review_only")
        if "page_source" in candidate:
            # Reopen the selected pages via the reader's current ACL and checksums.
            # A second whole-volume read would load every unrelated page again.
            verified = ar.verify_reading(book,proof,lambda part:research_reference(user,book,part),check)
            ensure([s["exact"] for s in loc["segments"]]==verified,"changed_selection")
        ensure(blind.rebound(candidate,statuses,opened=book)==loc,"anchor_changed")
        blind.current_scope(review_scope,blind.access_for(blind.citation_reader(user)))
    else:
        pointer=guide["books"][ed]
        ensure(sha256(Path(ctx.__file__).read_bytes()).hexdigest()==guide["code"],"changed_guide")
        index=MentionIndex(vocabulary({v["work"] for v in guide["books"].values()}))
        ensure(index.fingerprint==guide["lexicon"],"lexicon_changed")
        lookup=ar.ArgumentIndex(book,artifact(pointer["key"],pointer["body"]),index,check)
        for piece in local:
            if piece["kind"]=="focus":
                piece["section"]=lookup.outline.locate(piece["target"]["page"],piece["start"],piece["end"])[1]
        words=sorted({book.pages[n-1].text[x:y] for rows in lookup.terms(proof).values()
                      for n,_,x,y in rows})
        previous=None
        for entry in lookup.destinations(proof,check,literal=literal,role=role):
            group,label=lookup.outline.locate(*entry[0])
            if previous!=(group,label):
                sections.append(dict(label=label,first=total,count=0))
                previous=(group,label)
            sections[-1]["count"]+=1
            if start<=total<start+6:
                note=lookup.read(proof,entry,literal=literal)
                piece,=pieces(note["reference"],"related")
                signals=[LABELS[c["role"]]+"「"+c["text"]+"」" for c in note["cues"]]
                links=list(dict.fromkeys(("、".join(match["source"])+" → " if match["word"] not in
                                          match["source"] else "")+match["word"] for match in note["matches"]))
                related.append(dict(piece,signals=signals,forms=links,section=label))
            total+=1
        ensure(not start or (start<total and start%6==0),"outside_page")
        ensure(MentionIndex(vocabulary({v["work"] for v in guide["books"].values()})).fingerprint==
               index.fingerprint,"terms_changed")
    check(True)
    access(user)
    ensure(authorized(user,guide,[ed])==(who,statuses,allowed),"lost_access")
    return dict(stamp=stamp,local=local,blank=blank,masked=masked,words=words,
                related=related,total=total,offset=start,sections=sections)


def open_context(user,request,*,monitor=None):
    access(user)
    verify_directory(BASE)
    check=monitor or guard()
    check(True)
    manifest=artifact(MANIFEST)
    ctx.require(manifest["protocol"]==ctx.PROTOCOL and manifest["complete"] and
                manifest["stage"]=="navigation_only" and
                sha256(Path(ctx.__file__).read_bytes()).hexdigest()==manifest["code"])
    selected=request.get("editions",[])
    ctx.require(type(selected) is list and len(selected)<=2 and len(set(selected))==len(selected))
    who,statuses,allowed=authorized(user,manifest,selected)
    role=request.get("role","definition")
    query=request.get("query","")
    expand=request.get("expand",False)
    topic=request.get("personText","")
    inside=request.get("withinSpeech",False)
    ctx.require(type(topic) is str and len(topic)<=160 and "\0" not in topic and type(inside) is bool)
    topic=topic.strip()
    ctx.require((not topic or role in PERSON_MODES) and (not inside or (topic and role=="person_report")))
    if role=="person_across" and topic:
        inside=True
    ctx.require(type(query) is str and len(query)<=160 and type(expand) is bool
                and role in ("any","naming","speech",*ctx.ROLES,*PAIR_MODES,*PERSON_MODES,*wm.MODES) and "\0" not in query)
    query=query.strip()
    works={v["work"] for v in manifest["books"].values()}
    index=MentionIndex(vocabulary(works))
    ctx.require(index.fingerprint==manifest["lexicon"])
    pointer=PERSON_INDEX if role in PERSON_MODES else {"naming":WORDING,"speech":SPEECH}.get(role)
    if role in wm.MODES:
        from catalog.services.research.edition_labels import publications
        cards=publications(allowed,statuses)
        pointer=[WORK_MENTIONS,digest(cards)]
    if role in ("naming","speech"):
        import wording_desk
        pointer=[pointer,wording_desk.RECEIPT]
    stamp=digest([who,MANIFEST,allowed,role,query,expand,pointer,topic,inside] if role in PERSON_MODES
                 else [who,MANIFEST,allowed,role,query,expand,pointer])
    cursor=request.get("cursor",[])
    ctx.require(type(cursor) is list and (not cursor or (request.get("stamp")==stamp and
                len(cursor)==2 and type(cursor[0]) is int and cursor[0]>0 and cursor[1] in allowed)))
    ambiguous=skipped=False
    conflicts=ambiguous_forms(index.entries) if role in PERSON_MODES or expand or role in PAIR_MODES else set()
    compare=role in PAIR_MODES
    if (expand or compare or role in PERSON_MODES) and query and role not in ("naming","speech",*wm.MODES):
        keys,ambiguous,skipped=resolve_forms(index.entries,query,expand,conflicts)
    else:
        keys=None
    if role in wm.MODES:
        titles={v["work"]:cards[ed]["title"] for ed,v in allowed.items()}
        names={ed:cards[ed]["caption"] for ed in allowed}
    else:
        titles={str(w):t for w,t in Work.objects.filter(pk__in={v["work"] for v in allowed.values()}).values_list("pk","title")}
        names={ed:titles[v["work"]] for ed,v in allowed.items()}
    directory={}
    if role in wm.MODES:
        rows,more,counts=take(work_rows(index,allowed,role,query,expand,check,directory),tuple(cursor))
    elif compare:
        rows,more,counts,pair_labels=paired(manifest,allowed,index,role,keys,cursor,check)
    elif role=="naming":
        rows,more,counts=take(naming(manifest,allowed,query,check),tuple(cursor))
    elif role=="speech":
        rows,more,counts=take(speech_rows(manifest,allowed,query,check),tuple(cursor))
    elif role=="person_across":
        rows,more,counts=take(cross_reports(manifest,allowed,index,keys,check,directory,topic),tuple(cursor))
    elif role in PERSON_MODES:
        rows,more,counts=take(person_rows(manifest,allowed,index,role,keys,check,directory=directory,
                                         topic=topic,inside=inside,conflicts=conflicts),tuple(cursor))
    else:
        source=(literal(allowed,role,query,check) if query and not keys else derived(manifest,allowed,role,keys,check))
        rows,more,counts=take(source,tuple(cursor))
    hits=render(rows,statuses,allowed,names,index,keys,query,role,check,user)
    if role in wm.MODES:
        for hit,(_,entry) in zip(hits,rows,strict=True):
            hit["pairLabel"]=f'待核作品 · 《{titles[entry[-1]["target"]]}》'
            if {"pages","quotes"} & entry[-1]["marks"].keys():
                from work_trace_desk import seal
                hit["workTrace"]=dict(id=hit["id"],editions=selected,seal=seal(who,allowed,hit["id"]))
    if role in ("naming","speech") and hits:
        wording_desk.attach(hits,allowed,artifact,manifest["scope"],SPEECH,WORDING,check)
    if topic:
        for hit,(_,entry) in zip(hits,rows,strict=True):
            location=topic_location(entry[-1],hit["info"],topic)
            ctx.require(location is not None and (not inside or location=="inside"))
            hit["cue"]+=" · "+TOPIC_LABELS[location]
    if compare:
        for hit,(ordinal,side,label) in zip(hits,pair_labels,strict=True):
            hit.update(pairLabel=label,sourceID=hit["id"],id=digest([stamp,ordinal,side,hit["id"]]))
    check(True)
    access(user)
    ctx.require(authorized(user,manifest,selected)==(who,statuses,allowed)
                and MentionIndex(vocabulary(works)).fingerprint==manifest["lexicon"])
    # The title list is independent of selected editions and never reveals an inaccessible volume.
    _,_,visible=authorized(user,manifest,[])
    if role in wm.MODES:
        all_cards=publications(visible,statuses)
        ctx.require(all(cards[k]==all_cards.get(k) for k in allowed))
        captions={ed:c["caption"] for ed,c in all_cards.items()}
    else:
        labels={str(w):t for w,t in Work.objects.filter(pk__in={v["work"] for v in visible.values()}).values_list("pk","title")}
        captions={ed:labels[v["work"]] for ed,v in visible.items()}
    shelf=[dict(id=k,title=captions[k],url="",info=("本次 "+str(counts.get(k,0))+" 处" if k in allowed else "范围外"))
           for k in visible]
    method=("已核同对象词形" if keys else "页内原字" if query else "原文提示")
    if ambiguous:
        method="词形所指待辨，仅查该词形，不扩展"
    if query and expand and not keys:
        method="未找到已核词形，已按页内原字查找"
    message=f"{method} · 检查 {len(allowed)} 版，{len(counts)} 版有 {sum(counts.values())} 个句段。"
    message+="提示仅供补读，不能证明归属、异议或思想影响。"
    if not query and role=="any":
        message+="仅列有提示或已核词形的句段。输入原字可查未标记句段。"
    if role=="naming":
        message=(f"检查 {len(allowed)} 版，{len(counts)} 版有 {sum(counts.values())} 处。"
                 "只查紧邻命名、译名或释义表达的引号原词。需核读否定、转述和用法，未并入词表。")
    if role=="speech":
        message=(f"检查 {len(allowed)} 版，{len(counts)} 版有 {sum(counts.values())} 处发言线索。"
                 "按原字过滤。这里只识别明确句式，名字、表述范围和态度均待核。")
    if role in PERSON_MODES:
        message=(f"限定 {len(allowed)} 版，{len(counts)} 版共 {sum(counts.values())} 个姓名位置。"
                 "只查已收录词形。被提到不等于发言，未匹配也可能有转述。")
        if role=="person_across":
            message=(f"检查 {len(allowed)} 版，找到 {sum(counts.values())} 处跨书发言线索。"
                     "同一词条须在至少两部作品中有发言句式。只查待核发言内的原词。"
                     "所指、论断是否相同及作者立场均需核页。")
            if len({item["work"] for item in allowed.values()})<2:
                message="需选两部不同作品或全馆。同一作品的两个版本不计为跨书。"
        if query and not any(index.entries[k]["kind"]=="person" for k in keys):
            message="姓名词形尚未收录。请切换到不限类型，按原字检索。"
        elif ambiguous:
            message+=" 姓名所指待辨，未扩展异名。"
    if compare:
        scope="不同作品" if role=="other_work" else "同版相隔至少 10 页"
        message=(f"{scope} · {len(allowed)} 版，{sum(counts.values())//2} 组。每个词条只举一组，"
                 "同句出现不代表同义、批评或影响。切回不限类型可排查原文。")
        if query and (not keys or ambiguous):
            message="词形未收录或所指待辨，暂不自动配对。可切回不限类型查原字。"
        elif role=="other_work" and len(set(v["work"] for v in allowed.values()))<2:
            message="跨书对读需要两部不同作品。可选第二部或切换到同版对读。"
    if role in wm.MODES:
        message=(f"范围内 {len(allowed)} 版，{len(counts)} 版有 {sum(counts.values())} 处与其他作品书名相同的写法。"
                 "只查可辨的馆藏词形。同名、邻近引号或页码不能证明引用、具体版本或影响。")
        if len(titles)<2:
            message="选两部不同作品或全馆。两书都须在检查范围内，同一作品的不同版本不互计。"
        elif not counts:
            message+=" 可清空书名或切到不限类型按原字查。"
    if skipped:
        message+=" 已跳过所指不唯一的异名，可单独按原字查找。"
    ctx.require(all(visible.get(k)==v for k,v in allowed.items()))
    next_page=None
    if more:
        next_page=dict(ordinal=rows[-1][0][0]//(2 if compare else 1),edition=rows[-1][0][1])
    response=dict(shelf=sorted(shelf,key=lambda x:(x["title"],x["id"])),blocks=[],hits=hits,
                  message=message,stamp=stamp,cursor=next_page)
    if role in wm.MODES:
        response["workDirectory"]=[dict(d,sources=len(d["sources"])) for d in
                                  sorted(directory.values(),key=lambda d:(-d["total"],d["name"],d["id"]))]
    if role in PERSON_MODES:
        response["directory"]=name_cards(directory)
    return response
