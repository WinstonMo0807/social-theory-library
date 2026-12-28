"""Post-score location audit. No queries, new model calls, tuning or semantic grades."""
from collections import Counter
from pathlib import Path
from d2_route_questions import ROOT, KINDS, key, sha, locked, freeze, guarded, safe, valid, load_routes
from d2_route_score import position, pools

METRICS = {"chapter":"d09d33d0c5e1b02a70677c7387184d522bae22a9907cb96ad3b629aa353ef551",
           "excerpt":"de8b2ffc76e774884e5db4a198e9e5c7593acaff19be1f0d34bc2533800b18e5"}


def inspect(check, store):
    report={}
    for kind in KINDS:
        folder=ROOT/kind
        score=locked(folder/"metrics.json",METRICS[kind])
        raw=locked(folder/"results.json",score["results"])
        seal=locked(folder/"seal.json",score["seal"])
        plan=locked(ROOT/"plan.json",seal["plan"])
        pairs=locked(folder/"pairs.json",locked(folder/"lock.json",seal["lock"])["pairs"])
        targets=locked(folder/"targets.json",plan["targets"][kind])
        from catalog.services.retrieval.route_search import ReadingGuide
        parts,identity,_,_,current=load_routes(check,store,seal["catalogue"])
        guide=ReadingGuide(parts,identity["scope"],identity["generation"],check)
        lookup={"refs":guide.documents}
        possible={p["windows"][0] for p in guide.positions.values()}
        totals=Counter()
        for qid,(handle,digest) in raw["entries"].items():
            check()
            row=store.get(handle)
            valid(key(row)==digest and row["query"]==qid,"changed")
            i,named=pairs[qid]
            target=targets[i]
            route=row["route"]
            first,pool=pools(row)["C"]
            offered=[v["document"] for v in route["offers"]]
            promoted=[v["entered"] for v in route["changes"]]
            replaced=[v["displaced"] for v in route["changes"] if v["displaced"]]
            def hit(ids,source=row):
                return int(bool(position(source,ids,target)))
            a=hit(row["arms"]["C"])
            b=hit(route["top"])
            valid(a==(score["ranks"][qid]["C"]<=20) and b==(score["ranks"][qid]["D3"]<=20),
                  "different_outcome")
            valid(set(promoted)<=set(offered)<=possible,"offer_outside")
            totals.update(n=1, guide=hit(possible,lookup), offer=hit(offered,lookup),
                          entered=hit(promoted), displaced=hit(replaced),
                          net_new_raw=(1-hit(first))*hit(promoted),
                          recovered_pool=(1-hit(pool))*hit(route["pool"]),
                          lost_pool=hit(pool)*(1-hit(route["pool"])),
                          lost_before_sort=a*(1-b)*(1-hit(route["pool"])),
                          lost_after_sort=a*(1-b)*hit(route["pool"]),
                          recovered_raw=(1-hit(first))*b, recovered_selection=hit(first)*(1-hit(pool))*b,
                          recovered_sort=hit(pool)*(1-a)*b,
                          losses_with_other_edition=sum(hit([c["displaced"]]) and
                              row["refs"][c["entered"]]["edition"]!=target["edition"]
                              for c in route["changes"] if c["displaced"]))
        current()
        valid(totals["lost_before_sort"]+totals["lost_after_sort"]==score["deltas"]["lost_20"]
              and totals["recovered_raw"]+totals["recovered_selection"]+totals["recovered_sort"]
                  ==score["deltas"]["gained_20"],"accounting")
        report[kind]=dict(totals)
        print(kind,report[kind])
    print("audit",freeze(ROOT/"losses.json",dict(code=sha(Path(__file__)),metrics=METRICS,totals=report)))


if __name__=="__main__":
    safe(lambda:guarded("route-losses",inspect))
