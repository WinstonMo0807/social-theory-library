"""Build a source-word census for the authorized shelf, then actually exercise selected pairs.

No per-query drafts, titles, text, or search phrases in the output. This checks retrieval of
corresponding spellings, never whether the underlying theories have a scholarly relationship.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
import resource

from contexts.session import protected, safe, swap_mib
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def environment(after,check):
    import book_review_desk as ui
    from catalog.services.research import scan_dependencies,scan_queue,reading_alternatives,reading_attribution
    from books import layout_impact
    from catalog.services.research import reading_terms
    items,access,_,_,preview,edits,off,fresh = sources(check)
    snapshot = ui.latest()
    head,receipt = ui.compilation(snapshot)
    report = desk.last(BASE/ui.book_review.STATUS)
    scan = desk.last(BASE/scan_dependencies.STATUS)
    knowledge = ui.artifact(report["checkpoint"])
    layout = ui.artifact(scan["checkpoint"])
    valid(after==head["checkpoint"]==scan["source"] and report["checkpoint"]==scan["knowledge"]
          and layout["code"]==layout_impact.programs() and len(items)==len(receipt["books"])==58
          and receipt["origin"]["preview"]==preview and receipt["origin"]["edits"]==key(edits),
          "different_shelf")
    active = ui.book_review.active(head,report,knowledge)
    visible = reading_alternatives.usable(knowledge,scan,layout,scan_dependencies.VERSION,scan_queue.INDEX)
    manifest,guide,index = ui.term_guide()
    valid(guide["books"].keys()==receipt["books"].keys(), "wrong_guide")
    def current():
        check()
        fresh()
        valid(desk.last(BASE/ui.bc.STATUS)==head and desk.last(BASE/ui.book_review.STATUS)==report
              and desk.last(BASE/scan_dependencies.STATUS)==scan, "changed_head")

    def select(n,works,*,packets=None):
        current()
        item = items[n-1]
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        valid(part["ordinal"]==n and item["work"] in works,"different_order")
        if packets is None:
            packets = []
        valid(not packets,"nonempty_context")
        view = ui.reopen(item,access,part,snapshot[1]["index"][ed],visible,check,packets,nominate=True)
        findings = reading_attribution.assess(view.book,part,packets,ui.artifact,check)
        held = sorted(uid for uid,case in findings.items() if case["hold"] and uid in visible)
        valid(not set(held)&view.entries.keys() and view.entries.keys()|set(held)==visible&findings.keys(),
              "wrong_nomination")
        disputed = reading_terms.disputed_for(layout,ed,packets)
        return ui.open_terms(view,packets,guide,index,works,check,disputed=disputed),dict(
            part["summary"]["counts"],titles=held)

    context = dict(source=after,knowledge=report["checkpoint"],layout=scan["checkpoint"],
                   manifest=manifest,vocabulary=index.fingerprint,active=len(active),visible=len(visible))
    return items,select,current,context


def sweep(check,store,after):
    import book_review_desk as ui
    from catalog.services.research import reading_terms as rt
    start = monotonic()
    swap = swap_mib()
    watch,budget = limited(store,check)
    items,select,current,context = environment(after,watch)
    works = {item["work"] for item in items}
    seen,eligible,found = set(),set(),set()
    sources_by_term,targets = defaultdict(list),defaultdict(dict)
    totals = Counter()
    per_book,unread,held = {},set(),set()
    layout = ui.artifact(context["layout"])
    opened_contexts = set()
    for n in range(1,len(items)+1):
        watch()
        packets = []
        edition,counts = select(n,works,packets=packets)
        disputed = {p["id"]:p for row in packets for p in row["context"] if p["id"] in layout["contexts"]}
        opened_contexts.update(disputed)
        valid(disputed.keys()<=edition.intervals.held,"lost_dispute")
        # Independently check ranges using page identities, not page numbers.
        off = {**disputed}
        for row in packets:
            bad = {c["id"] for c in row["coverage"] if c["state"]=="原文异常"}
            off.update({p["id"]:p for p in row["context"] if p["id"] in bad})
        segments = [s for p in off.values() for s in p["segments"]]
        if not counts["second"]:
            unread.add(n)
        check()
        valid(not seen.intersection(edition.view.entries),"reused_id")
        seen.update(edition.view.entries)
        valid(not held.intersection(counts["titles"]),"reused_hold")
        held.update(counts["titles"])
        terms = set()
        for group,seeds in edition.seeds.items():
            for seed in seeds:
                watch()
                word,_ = edition.verify(seed.hit)
                clause = seed.part["ref"]
                valid(edition.text(seed.hit) in "".join(edition.book.verify(clause)) and
                      all(s["page_number"]==seed.hit.page for s in word["segments"]),"wrong_basis")
                entry = edition.index.entries[seed.hit.key]
                sources_by_term[group].append((n,seed.unit,seed.part["role"],rt.spelling_key(entry["term"])))
                terms.add(seed.unit)
        eligible.update(terms)
        withheld = 0
        for group,hits in edition.mentions.items():
            # Only evidence eligible for comparison. Raw text remains searchable.
            allowed = list(edition.available(group))
            if segments:
                expected = []
                for h in hits:
                    _,line = edition.verify(h)
                    pos, = line["segments"]
                    if not any(s["page_id"]==pos["page_id"] and pos["start"]<s["end"]
                               and s["start"]<pos["end"] for s in segments):
                        expected.append(h)
                valid(allowed==expected,"wrong_exclusion")
            withheld += len(hits)-len(allowed)
            if allowed:
                targets[group][n] = {rt.spelling_key(edition.index.entries[h.key]["term"]) for h in allowed}
        local = dict(editions=1,units=len(edition.view.entries),seeds=len(terms),
                     clauses=sum(map(len,edition.seeds.values())),postings=sum(map(len,edition.mentions.values())),
                     held_postings=withheld,held_sentences=len(edition.intervals.held))
        per_book[n] = local
        totals.update(local)
        del edition,counts
        if n%4==0 or n==len(items):
            print("checked",n,totals["units"],totals["seeds"],flush=True)
            budget.measure(0,"term-census")
    current()
    valid(not seen&held and len(seen|held)==context["visible"] and len(items)==58,"missing_units")
    valid(opened_contexts==layout["contexts"].keys(),"unseen_disputes")
    totals["layout_contexts"] = len(opened_contexts)
    current_layout = ui.artifact(context["layout"])
    valid(seen|held==current_layout["disputed"]["units"].keys(),"wrong_units")
    context.update(visible_before_titles=context["visible"],title_holds=sorted(held),visible=len(seen))
    pairs = defaultdict(Counter)
    by_type = defaultdict(set)
    frequency = defaultdict(set)
    for group,origins in sources_by_term.items():
        watch()
        for i,uid,role,word in origins:
            for j,words in targets[group].items():
                if i==j:
                    continue
                flags = ["shared"]
                if group[0]=="object":
                    flags.append("type_"+group[1])
                    frequency[group].add(uid)
                if word in words:
                    flags.append("same_form")
                if j in unread:
                    flags.append("unread")
                if group[0]=="literal":
                    flags.append("ambiguous")
                elif words-{word}:
                    flags.append("alias")
                if items[i-1]["work"]==items[j-1]["work"]:
                    flags.append("edition")
                if role!="supports":
                    flags.append("other_role")
                for flag in flags:
                    by_type[flag].add(uid)
                pairs[i,j].update(flags)
                found.add(uid)
    current()
    valid(found<=eligible<=seen and ui.term_guide()[2].fingerprint==context["vocabulary"],"changed_terms")
    available = sorted(pairs)
    rows = []
    # Select reproducibly from posting counts, without using any blind question.
    for kind in ("unread","alias","ambiguous","other_role","edition","shared"):
        eligible_pairs = [p for p in available if pairs[p][kind]]
        if not eligible_pairs:
            continue
        i,j = max(eligible_pairs,key=lambda p:pairs[p][kind])
        rows.append([kind,i,j])
    summary = dict(units_by_type={k:len(v) for k,v in by_type.items()},origins=len({i for i,j in pairs}),
                   objects=len(frequency),largest_object=max(map(len,frequency.values()),default=0),
                   destinations=len({j for i,j in pairs}),unread_destinations=len({j for i,j in pairs}&unread),
                   directed_pairs=len(pairs),withheld=context["active"]-context["visible"])
    code = [sha(Path(m.__file__)) for m in (ui,rt)]
    result = dict(context,summary=summary,samples=rows,books={str(n):row for n,row in per_book.items()},
                  totals=dict(totals),code=code,program=sha(Path(__file__)),publication=False,
                  academic_acceptance=None,seconds=round(monotonic()-start,3),
                  rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20,2),
                  swap_start=str(swap),swap_end=str(swap_mib()))
    current()
    uid = key(result)
    store.put(uid,result)
    valid(ui.artifact(uid)==result,"lost_census")
    print(uid,dict(totals),summary,rows,result["seconds"],result["rss_mib"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    safe(lambda:protected("term-census",False,lambda check,store:sweep(check,store,args.after)))
