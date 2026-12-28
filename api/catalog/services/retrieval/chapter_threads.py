"""Chronological chapter dossiers. Machine reading, literal prompts and arguments stay separate."""
from collections import Counter, defaultdict
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import argument_ranges as ar, chapter_lookups as look, ordered_compilation as oc

VERSION = "chapter-thread-1"
rq = oc.progress.rq
GAPS = {"image_gap", "unplaced_parent", "separate_descendant", "nested_chapter"}
ATTENTION = {"限定", "异议", "自我修正", "注释", "引述", "访谈"}
CAUTION = {"condition", "objection", "revision", "note", "reported", "speaker", "negation"}


def inventory(atlas, queue, ledger):
    """Keep an explicit reason for every skipped group. Never infer kinship by adjacency."""
    groups = rq.sequence.groups(atlas)
    ensure(queue["units"] == digest(groups) and queue["atlas"] == digest(atlas)
           and ledger["queue"] == digest(queue)
           and len(atlas["runs"]) == len(queue["runs"]) == len(ledger["runs"]), "changed_outline")
    for g in groups:
        issues = set(g["flags"]) & GAPS
        if g["kind"] != "chapter":
            issues.add("outside_chapter")
        if g["gaps"]:
            issues.add("image_gap")
        for i in g["runs"]:
            run = atlas["runs"][i]
            if not run.get("title"):
                issues.add("missing_heading")
            packets = queue["runs"][i]["packets"]
            complete = bool(packets) and all(p["input"] in ledger["replies"] for p in packets)
            ensure(complete == bool(ledger["runs"][i]["counts"]["complete_runs"]), "wrong_coverage")
            if not complete:
                issues.add("unread_section")
        yield g, sorted(issues)


def chapter(atlas, queue, ledger, root):
    ensure(type(root) is int and root >= 0, "invalid_root")
    found = [g for g,held in inventory(atlas,queue,ledger) if g["root"] == root and not held]
    ensure(len(found) == 1, "incomplete_chapter")
    return found[0]


@dataclass
class Thread:
    group: dict
    rows: list
    proofs: dict
    graph: ResearchLinks
    counts: dict
    seal: str

    def links(self):
        return self.graph.collection(kind="chapter_revisit")

    def around(self, index, radius=1):
        """An actual section boundary remains visible even between consecutive sentences."""
        ensure(type(radius) is int and 0 <= radius <= 5 and 0 <= index < len(self.rows), "bounds")
        return [self.rows[j] for j in range(max(0,index-radius),min(len(self.rows),index+radius+1))
                if self.rows[j]["run"] == self.rows[index]["run"]]


def _draft(kind, refs, parents, **data):
    node = dict(protocol=VERSION,kind=kind,refs=list(dict.fromkeys(refs)),parents=parents,
                approval="unreviewed",state="machine_candidate",speaker_verified=False,
                publication_eligible=False,retrieval_eligible=False,**data)
    return dict(node,id=digest(node))


def assemble(book, plan, atlas, queue, ledger, root, records, fetch, lexicon, check, *, withdrawn=()):
    """Call after live authorization and oc.replay. Bind every first and second reading by position."""
    rq.anchors(book,plan,atlas)
    g = chapter(atlas,queue,ledger,root)
    denied = set(withdrawn)
    if g["id"] in denied or book.snapshot in denied or any(book.source.get(k) in denied
            for k in ("work","asset","edition","rev","revision","scope")):
        return None
    def hidden(ref):
        return ref["id"] in denied or any(s["page_id"] in denied for s in ref["segments"])
    selected = {p["input"]:i for i in g["runs"] for p in queue["runs"][i]["packets"]}
    parts = [r for r in records if r["source"]["initial"] in selected]
    view = oc.project(book,parts,denied)
    proofs = dict(view.proofs)
    bases = {}
    counts = Counter(sections=len(g["runs"]), sections_second=0, lines=0, second=0, drafts=0)
    for part in parts:
        check()
        src = part["source"]
        i = selected[src["initial"]]
        ensure(ledger["replies"][src["initial"]] == src["initial_response"]
               and len(part["coverage"]) == part["stop"]-part["start"],"wrong_record")
        if (any(k in denied for k in (part["id"],src["input"],src["response"],src.get("retry_of"))) or
                any(hidden(p) for p in part["context"])):
            continue
        counts.update(held=len(part["holds"]),pending_notes=int(bool(part["check"])))
        for n,cell in enumerate(part["coverage"],part["start"]):
            ensure((i,n) not in bases,"duplicate_reading")
            bases[i,n] = (cell,part)
    rows = []
    nodes = list(view.graph.nodes.values())
    locations = {}
    for i in g["runs"]:
        check()
        job,run = queue["runs"][i],atlas["runs"][i]
        title = run["title"]
        book.verify(title)
        if hidden(title):
            return None
        proofs[title["id"]] = title
        lines = rq.reopen(book,plan,atlas,queue,i,queue["model"],check)
        ensure(lines and len({v.stream for v in lines}) == 1,"interrupted_text")
        h, = title["segments"]
        ensure(tuple(run["start"]) <= (h["page_number"],h["start"]) <
               (h["page_number"],h["end"]) <= tuple(run["end"]),"detached_heading")
        answered = 0
        for j,p in enumerate(job["packets"]):
            check()
            parent = p["input"]
            signature = ledger["replies"][parent]
            if parent in denied or signature in denied:
                return None
            _,labels = oc.progress.inspect_answer(book,job,lines,queue["model"],j,
                                                  fetch(parent,signature),signature)
            for n,(uid,role) in enumerate(labels,p["start"]):
                line = lines[n]
                ref = line.proof
                if hidden(ref):
                    return None
                ensure(ref["id"] == uid and uid not in locations, "wrong_original")
                proofs[uid] = ref
                offset = look.body_start(book,ref,title)
                body = "".join(book.verify(ref))[offset:]
                direct = bool(body.strip(" \n\t。；:："))
                signals = {look.cues.ROLES[t]:look.narrow(book,ref,a,b)
                           for t,a,b in look.cues.signals(body,offset)} if direct else {}
                frames = []
                for frame in ar.parse(body):
                    a,b = frame["fields"]["mark"]
                    mark = look.narrow(book,ref,a+offset,b+offset)
                    if hidden(mark):
                        return None
                    proofs[mark["id"]] = mark
                    frames.append([frame["kind"],mark["id"],frame["issues"]])
                proofs.update((s["id"],s) for s in signals.values())
                if any(hidden(s) for s in signals.values()):
                    return None
                cell,record = bases.pop((i,n),(None,None))
                uses = []
                state = "待二读"
                if cell:
                    ensure(cell["id"] == uid and cell["label"] == role
                           and record["source"]["initial"] == parent,"wrong_second_pass")
                    answered += 1
                    uses = [[note,usage,pid] for note,usage,pid in cell["uses"]
                            if note in view.notes and view.notes[note] not in denied]
                    state = "待补读" if cell["uses"] and not uses else cell["state"]
                question = direct and ("?" in body or "？" in body)
                coarse = role in ATTENTION or bool(signals.keys() & CAUTION)
                alert = direct and (coarse or bool(frames))
                node = _draft("chapter_line",[uid,title["id"],*(r["id"] for r in signals.values()),
                              *(f[1] for f in frames)],[],
                              edition=ref["edition"],group=g["id"],run=i,ordinal=n,
                              original=uid,heading=title["id"],initial=parent,response=signature,
                              label=role,literal_question=question,alert=alert,body_start=offset,
                              signals={k:v["id"] for k,v in signals.items()},flags=list(line.flags),frames=frames)
                nodes.append(node)
                locations[uid] = len(rows)
                rows.append(dict(node,uses=uses,second=state,part=record["id"] if cell else None))
                counts.update(lines=1,questions=int(question),initial_questions=int(role=="问题"),
                              alerts=int(alert),extra_alerts=int(alert and not coarse),
                              cross_page=int(len(ref["segments"])>1),
                              heading_overlap=int(offset>0),revisit=int(state in ("待补读","原文异常")))
        counts.update(second=answered,sections_second=int(answered == len(lines)))
    ensure(not bases and len(rows)==sum(queue["runs"][i]["counts"]["lines"] for i in g["runs"]),
           "outside_chapter")
    # An explicit sentence, the first-pass label and a draft question have different origins.
    origins = []
    for r in parts:
        for e in r["entries"]:
            u = e["unit"]["id"]
            if u not in view.notes or view.notes[u] in denied:
                continue
            for p in e["selected"]:
                ensure(p["parent"]["id"] in locations and p["ref"]["id"] in proofs and
                       [u,p["role"],p["ref"]["id"]] in rows[locations[p["parent"]["id"]]]["uses"],
                       "displaced_use")
            origins.append(u)
    counts.update(drafts=len(origins),missing=counts["lines"]-counts["second"])
    # Original questions are useful even before a second pass. Search only literal body text.
    known = {e["term"] for e in lexicon.entries.values() if e["kind"]!="work"
             and e["trust"] in ("authoritative","verified")}
    leads = defaultdict(list)
    for j,row in enumerate(rows):
        if not j%32:
            check()
        if not row["literal_question"] and row["label"]!="问题" and not row["uses"]:
            continue
        forms = []
        if row["literal_question"] or row["label"]=="问题":
            forms.append((row["original"],None))
        forms.extend((pid,note) for note,role,pid in row["uses"] if role=="supports")
        for pid,note in forms:
            basis = proofs[pid]
            begin = look.body_start(book,basis,proofs[row["heading"]])
            if note and begin:
                counts.update(mixed_supports=1)
                continue
            text = "".join(book.verify(basis))
            for word,a,b in look.forms(text[begin:],known):
                leads[word].append((j,pid,note,text,a+begin,b+begin))
    for k,dest in enumerate(rows):
        if not k%16:
            check()
        if not dest["alert"] and "definition" not in dest["signals"] and dest["label"] not in {
                "概念","方法","解释","论点","材料"}:
            continue
        ref = proofs[dest["original"]]
        offset = dest["body_start"]
        text = "".join(book.verify(ref))
        chosen = {}
        for word,x,y in look.forms(text[offset:],known):
            x,y = x+offset,y+offset
            for j,pid,note,left,a,b in leads.get(word,()):
                if rows[j]["run"]==dest["run"]:
                    continue
                size = len(word)
                while a+size < b and x+size < y and left[a+size] == text[x+size]:
                    size += 1
                literal = text[x:x+size]
                if not look.literal.terms(literal).keys()-look.literal.FILLER:
                    continue
                score = (size, literal in known, -x, -a)
                key = (j,pid,note)
                if key not in chosen or score > chosen[key][0]:
                    chosen[key] = (score,a,x,size)
        for (j,pid,note),(_,a,x,size) in chosen.items():
            src = rows[j]
            one = look.narrow(book,proofs[pid],a,a+size)
            two = look.narrow(book,ref,x,x+size)
            ensure("".join(book.verify(one))=="".join(book.verify(two)), "different_spelling")
            for w in (one,two):
                proofs[w["id"]] = w
            parents = [src["id"],dest["id"]]
            if note:
                parents.append(view.notes[note])
            nodes.append(_draft("chapter_revisit",[pid,one["id"],two["id"],ref["id"]],parents,
                                edition=ref["edition"],group=g["id"],source_index=j,target_index=k,
                                proposal=note,basis=pid,word=one["id"],other=two["id"],
                                alert=dest["alert"],meaning="unverified"))
    graph = ResearchLinks(nodes,proofs.keys(),withdrawn=denied)
    if any(row["id"] not in graph.nodes for row in rows):
        return None
    links = graph.collection(kind="chapter_revisit")
    counts.update(paths=len(links),from_questions=sum(not v["proposal"] for v in links),
                  to_alert=sum(v["alert"] for v in links),source_sentences=len({v["source_index"] for v in links}),
                  target_sentences=len({v["target_index"] for v in links}))
    seal = digest([VERSION,book.snapshot,g["id"],lexicon.fingerprint,rows,
                   sorted(graph.nodes),dict(counts)])
    return Thread(g,rows,proofs,graph,dict(counts),seal)
