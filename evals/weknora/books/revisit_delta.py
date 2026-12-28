"""Compare consecutive book-revisit verifications without joining different judgements or editions."""
from argparse import ArgumentParser
from pathlib import Path

from books import check_revisits,term_census
from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid


def inventory(report):
    rows = {(ed,target,uid,path) for ed,data in report["paths"].items()
            for target,origins in data.items() for uid,paths in origins.items() for path in paths}
    valid(len(rows)==report["counts"]["cards"]==len({row[3] for row in rows})
          and len({row[:2] for row in rows})==report["counts"]["targets"],"wrong_count")
    return rows


def lineage(before,after,possible):
    """Match the exact two printed terms and their enclosing evidence, never just a page or topic."""
    _,a,*proofs = before
    _,b,*next_proofs = after
    def body(node):
        return {k:v for k,v in node.items() if k not in ("id","refs")}
    valid(a["id"]!=b["id"] and proofs==next_proofs and body(a)==body(b)
          and a["meaning"]=="unverified" and not a["publication_eligible"] and not b["retrieval_eligible"],
          "changed_comparison")
    old,new = set(a["refs"]),set(b["refs"])
    valid(old<new and new-old<=possible and len(old)==len(a["refs"]) and len(new)==len(b["refs"]),
          "changed_dependency")
    return sorted(new-old)


def run(check,store,args):
    import book_review_desk as ui
    from catalog.services.research import book_revisit as br,reading_attribution as ra
    old,new = map(ui.artifact,(args.earlier,args.current))
    items,select,current,context = term_census.environment(new["source"],check)
    current()
    scope = {i["edition"] for i in items}
    code = [sha(Path(m.__file__)) for m in (ui,br,br.terms,br.argument_roles,ra)]
    valid(all(new[k]==v for k,v in context.items()) and new["code"]==code
          and old["code"][1:]==code[1:] and old["vocabulary"]==new["vocabulary"]
          and old["manifest"]==new["manifest"],"different_rules")
    for row in (old,new):
        valid(not row["publication"] and row["academic_acceptance"] is None and row["paths"].keys()==scope
              and row["rule"]==key([row["code"],{k:row[k] for k in context},
                       sha(Path(check_revisits.__file__)),sha(Path(term_census.__file__))]),"wrong_receipt")
    before,after = (ui.artifact(r["source"]) for r in (old,new))
    a,b = (ui.artifact(r["layout"]) for r in (old,new))
    valid(before["origin"]==after["origin"] and before["books"].keys()==after["books"].keys()==scope
          and a["disputed"]["units"].items()<=b["disputed"]["units"].items(),"changed_access")
    first,last = inventory(old),inventory(new)
    known = a["disputed"]["units"]
    valid(all(r[2] in known for r in first) and all(r[2] in b["disputed"]["units"] for r in last),"hidden")
    unexpected = {row for row in last-first if row[2] in known}
    lost = first-last
    mapped = {}
    for n,item in enumerate(items,1):
        current()
        ed = item["edition"]
        required = {r for r in unexpected if r[0]==ed}
        if not required:
            continue
        earlier = ui.artifact(before["books"][ed])
        records = []
        edition,_ = select(n,{item["work"]},packets=records)
        valid(edition.book.snapshot==earlier["entry"]["snapshot"],"changed_revision")
        ids = [binding[-1] for binding in earlier["entry"]["bindings"]]
        wanted = set(ids)
        previous = [r for r in records if r["id"] in wanted]
        valid([r["id"] for r in previous]==ids,"lost_packet")
        prior = br.Revisit(edition,previous,a["by_edition"].get(ed,[]),check)
        active = br.Revisit(edition,records,b["by_edition"].get(ed,[]),check)
        possible = {ref["id"]:ref for r in records if r["id"] not in wanted for ref in r["context"]}
        affected = {r[2] for r in required}
        for candidate in active.candidates("",check):
            if candidate[1].unit not in affected:
                continue
            match = active.bind(*candidate)
            node = match[1]
            row = (ed,node["target"],node["subject"],node["id"])
            if row not in required:
                continue
            origin = prior.bind(*candidate)
            token = origin[1]["id"]
            valid(row[:3]+(token,) in lost and token not in mapped,"different_prior")
            added = lineage(origin,match,possible.keys())
            hit = candidate[2]
            for mid in added:
                check()
                valid(any(s["page_number"]==hit.page and s["start"]<hit.row[1] and hit.row[0]<s["end"]
                          for s in possible[mid]["segments"])
                      and active.bind(*candidate,withdrawn=[mid]) is None,"lost_withdrawal")
            mapped[token] = [node["id"],added]
        current()
    valid(mapped.keys()=={r[3] for r in lost} and {s for s,_ in mapped.values()}=={r[3] for r in unexpected}
          and len(lost)==len(unexpected),"unexplained_change")
    added = last-first-unexpected
    earlier = {r[:2] for r in first}
    targets = {r[:2] for r in added}
    delta = dict(rebound=len(mapped),new_dependencies=sum(len(d) for _,d in mapped.values()),
                 distinct_dependencies=len({m for _,d in mapped.values() for m in d}),
                 new_paths=len(added),new_units=len({r[2] for r in added}),
                 new_readings=len({r[:3] for r in added}),existing_targets=len(targets&earlier),
                 new_targets=len(targets-earlier))
    result = dict(before=args.earlier,after=args.current,counts=delta,successors=mapped,
                  program=sha(Path(__file__)),publication=False,academic_acceptance=None)
    current()
    store.put(key(result),result)
    valid(ui.artifact(key(result))==result,"lost_delta")
    current()
    print("delta",key(result),delta)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--earlier",required=True)
    cli.add_argument("--current",required=True)
    args = cli.parse_args()
    safe(lambda:protected("revisit-delta",False,lambda check,store:run(check,store,args)))
