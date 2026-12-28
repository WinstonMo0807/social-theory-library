"""Same selected editions before and after proximity-based supplemental reading.

Selection is by frozen edition order, not by question or observed relevance. No raw quotes or
answers leave the authorized process. The experiment checks paths only, never scholarly truth.
"""
from argparse import ArgumentParser
from collections import Counter
from itertools import islice
from pathlib import Path
from time import monotonic
import resource

from books.term_census import environment
from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid
from d2_scholar_trial import limited

CASES = ((4,35),(4,46),(35,46),(4,53),(35,53),(46,53))


def test_pair(a,b,current,watch):
    from catalog.services.research import reading_terms as rt,reading_echoes as echo
    from catalog.services.academic_reading import digest
    begin = monotonic()
    totals = Counter()
    origins = set()
    ordinary = set()
    supplemental = set()
    controls = 0
    seen = set()
    samples = {}
    def check_intersections(bind,row,graph,node,line):
        # Independent per-page intersection. Do not count a term's own ID as a new dependency.
        nonlocal controls
        src,dst = row[:2]
        seed = row[3]
        pages = {s["page_id"] for ref in src.parents[seed.unit]["context"] for s in ref["segments"]}
        later = set()
        for s in line["segments"]:
            pages.add(s["page_id"])
            for _,_,original in dst.intervals.sentences.get(s["page_number"],()):
                if any(p["page_id"]==s["page_id"] and p["start"]<s["end"] and s["start"]<p["end"]
                       for p in original["segments"]):
                    later.add(original["id"])
        valid(all(node["id"] in graph.affected([key]) for key in pages | later),"missed_sentence")
        totals["page_bound"] += 1
        later -= {line["id"],row[4]["id"] if isinstance(row[4],dict) else dst.verify(row[4])[0]["id"]}
        if later:
            totals["additional_boundaries"] += len(later)
            totals["paths_with_overlap"] += 1
            if totals["paths_with_overlap"]==1:
                valid(bind(*row,withdrawn={min(later)}) is None,"sentence_survived")
                valid(bind(*row)[1]==node,"changed_after_reopening")
                controls += 1
    for src,dst in rt.directions(a,b):
        origins.update(src.view.entries)
        for group in src.seeds.keys() & dst.mentions.keys():
            watch()
            targets = list(dst.available(group))
            totals["withheld_terms"] += len(dst.mentions[group])-len(targets)
            if not targets:
                continue
            seeds = src.seeds[group]
            for seed in seeds:
                ordinary.add(seed.unit)
                src.verify(seed.hit)
            for hit in targets:
                dst.verify(hit)
            totals["term_occurrences"] += len(targets)
    for row in islice(rt.matches(a,b,"",watch),6):
        watch()
        src,dst,group,seed,hit = row
        graph,node,(first,second,line) = rt.bind(*row)
        valid(not node["retrieval_eligible"] and not node["publication_eligible"]
              and node["id"] not in seen and node["id"] in graph.affected([node["subject"]])
              and node in graph.backlinks(second["id"]), "wrong_link")
        check_intersections(rt.bind,row,graph,node,line)
        seen.add(node["id"])
        totals["first_page"] += 1
        for off in (first["id"],second["id"],line["id"],seed.unit,src.index.fingerprint,
                    src.book.source["rev"],dst.book.source["asset"]):
            valid(rt.bind(*row,withdrawn={off}) is None,"not_withdrawn")
            controls += 1
        valid(rt.bind(*row,withdrawn={"unrelated"})[1]==node,"lost_after_restore")
        samples.setdefault("terms",node["id"])
    totals["term_ms"] = round((monotonic()-begin)*1000)
    current()
    begin = monotonic()
    lines = set()
    rows = list(echo.compare(a,b,"",watch))
    totals["scan_ms"] = round((monotonic()-begin)*1000)
    ids = {}
    shorter,longer = set(),set()
    for row in rows:
        watch()
        src,dst,kind,seed,word,line,signal,phrase = row
        graph,node,points = echo.bind(*row)
        valid(not node["retrieval_eligible"] and not node["publication_eligible"]
              and node["id"] not in seen and node["id"] in graph.affected([seed.unit])
              and node["id"] in graph.affected([word["id"]])
              and node in graph.backlinks(signal["id"]),"unbound_cue")
        valid(points[2]==line,"different_displayed_evidence")
        check_intersections(echo.bind,row,graph,node,line)
        seen.add(node["id"])
        lines.add(line["id"])
        supplemental.add(seed.unit)
        totals["supplement"] += 1
        totals["kind_"+kind] += 1
        totals["role_"+seed.part["role"]] += 1
        totals["length_4"] += int(len(phrase)==4)
        (shorter if len(phrase)==4 else longer).add(seed.unit)
        ids[id(row)] = node["id"]
        totals["cross_page"] += int(len(seed.hit["segments"])>1)
        if "cue" not in samples:
            samples["cue"] = node["id"]
            for off in (signal["id"],line["id"],word["id"],seed.unit,src.book.source["asset"],
                        dst.book.source["rev"],dst.index.fingerprint):
                valid(echo.bind(*row,withdrawn={off}) is None,"not_withdrawn")
                controls += 1
            valid(echo.bind(*row,withdrawn={"unrelated"})[1]==node,"lost_after_restore")
            match = next(rt.quoted_matches(src,dst,phrase,watch))
            _,literal,(_,target,_) = rt.bind(*match)
            valid(not literal["alias"] and match[1].text(target)==phrase, "different_literal")
            samples["exact"] = literal["id"]
    totals["supplement_ms"] = round((monotonic()-begin)*1000)
    projected = []
    for bundle in echo.bundles(rows,watch):
        target = bundle[0][5]
        valid(len(bundle)<=4 and all(row[5]==target for row in bundle),"different_line")
        links = [ids[id(row)] for row in bundle]
        projected.extend(links)
        totals["cards"] += 1
        totals["grouped"] += int(len(links)>1)
        if "echo" not in samples:
            samples["echo"] = digest([echo.VERSION,target["id"],links])
            local = echo.joint_card(bundle,{t.book.source["work"]:"测试" for t in (a,b)})
            valid(local["id"]==samples["echo"],"wrong_identity")
    valid(len(projected)==len(rows) and set(projected)==set(ids.values()),"omitted_links")
    totals["only_four"] = len(shorter-longer)
    totals["added_long"] = len(longer-ordinary)
    totals.update(visible=len(origins),with_terms=len(ordinary),with_echo=len(supplemental),
                  added=len(supplemental-ordinary),lines=len(lines),controls=controls)
    current()
    return dict(totals=dict(totals),samples=samples),origins,ordinary,supplemental,longer


def run(check,store,after):
    import book_review_desk as ui
    from catalog.services.research import reading_terms as rt,reading_echoes as echo
    watch,budget = limited(store,check)
    items,select,current,context = environment(after,watch)
    overall,terms,added,longer = set(),set(),set(),set()
    pairs = []
    for i,j in CASES:
        works = {items[n-1]["work"] for n in (i,j)}
        a,_ = select(i,works)
        b,counts = select(j,works)
        first,last = sorted((a,b),key=lambda t:t.book.source["edition"])
        result,all_units,old,new,long = test_pair(first,last,current,watch)
        longer.update(long)
        overall.update(all_units)
        terms.update(old)
        added.update(new)
        pairs.append(dict(result,left=i,right=j,right_second=counts["second"]))
        print(i,j,result["totals"],flush=True)
        del a,b,first,last
        budget.measure(0,"paired-words")
    current()
    valid(ui.term_guide()[2].fingerprint==context["vocabulary"],"changed_terms")
    summary = dict(visible=len(overall),with_terms=len(terms),with_echo=len(added),
                   added=len(added-terms),combined=len(terms|added),added_long=len(longer-terms),
                   added_only_four=len(added-terms-longer))
    result = dict(context,pairs=pairs,summary=summary,code=[sha(Path(m.__file__)) for m in (ui,rt,echo)],
                  program=sha(Path(__file__)),publication=False,academic_acceptance=None,
                  rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20,2))
    uid = key(result)
    store.put(uid,result)
    valid(ui.artifact(uid)==result,"lost_report")
    print(uid,summary,result["rss_mib"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    safe(lambda:protected("paired-words",False,lambda check,store:run(check,store,args.after)))
