"""Re-open both trials with current rights. Count disagreement, never relevance or accuracy."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books.term_census import environment
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_scholar_trial import limited


def repeat(row):
    return {(item["index"],item["predicate"]) for item in row["links"] if len(item["links"])==2}


def quantify(row, prior, fetch):
    from catalog.services.research.chapter_arguments import ROLES
    n = len(row["originals"])
    left,right = row["decisions"]
    expected = [i for i in range(n) if i!=row["anchor"]]
    valid(all([p[0] for p in side]==expected for side in (left,right)),"bad_decision_order")
    detail = [[fetch(*p)["reply"] for p in chain] for chain in row["steps"]]
    a,b = [d[0] for d in detail]
    stats = Counter(others=n-1,model_calls=sum(map(len,detail)),same_voice=int(a["发言"]==b["发言"]),
                    same_scope_text=int(a["范围"]==b["范围"]),same_gloss=int(a["释义"]==b["释义"]),
                    absent_scopes=sum(not m["范围"].strip() for m in (a,b)))
    common = set()
    for (i,x,y,s),(_,u,v,t) in zip(left,right,strict=True):
        stats.update(same_screen=int(x==u),changed_screen=int(x!=u),
                     both_started=int(bool(y) and bool(v)),one_started=int(bool(y)!=bool(v)),
                     assigned=int(bool(y))+int(bool(v)),same_positive=int(x==u and x in ROLES),
                     reconsidered=sum(label=="作用有分歧" for label in (s,t)),
                     incomplete_text=sum(label=="表述不全" for label in (s,t)))
        for j,role,other in ((0,x,y),(1,u,v)):
            code = str(11+i if j==0 else 81-i)
            valid(detail[j][0]["逐句"][code]==role and
                  [p[code]["作用"] for p in detail[j][1:] if code in p]==([other] if other else []),
                  "different_labels")
            if other:
                stats.update(["from_"+role,"to_"+other])
        if s==t=="机器提议":
            opts = [next(p[code] for p in batch[1:] if code in p)
                    for code,batch in zip((str(11+i),str(81-i)),detail,strict=True)]
            stats.update(different_function=int(x!=u),different_voice=int(opts[0]["发言"]!=opts[1]["发言"]))
            if x==u:
                common.add((i,ROLES[x]))
                stats.update(["repeat_"+x])
        elif "机器提议" in (s,t):
            stats.update(one_final=1)
    valid(common==repeat(row),"wrong_repeats")
    stats.update(repeated=len(common),outside=sum(len(m["links"])==2 and m["outside"] for m in row["links"]))
    if prior is not None:
        valid(all(row[k]==prior[k] for k in ("window","first","run","anchor","originals","origins")),
              "changed_window")
        past = repeat(prior)
        stats.update(old_repeated=len(past),same_both_protocols=len(common&past),
                     prior_only=len(past-common),now_only=len(common-past))
    return dict(stats)


def run(check,store,args):
    import book_review_desk as ui
    from catalog.services.research import chapter_arguments as ca, argument_steps as steps, reading_register as rr

    watch,_ = limited(store,check)
    items,select,current,ctx = environment(args.after,watch)
    scope = {k:ctx[k] for k in ("source","knowledge","layout")}
    register = desk.last(BASE/rr.STATUS)
    index = rr.available(register,scope,ui.artifact)
    head = desk.last(BASE/ca.STATUS)
    valid(index and head["checkpoint"]==args.comparison and head["state"]==steps.VERSION,"stale")
    result = ca.available(head,scope,register["checkpoint"],ui.artifact)
    plan = ui.artifact(result["plan"])
    control = ca.available(dict(head,state=ca.VERSION,checkpoint=plan["control"]),scope,
                           register["checkpoint"],ui.artifact)
    base = ui.artifact(control["plan"])
    authority = ui.artifact(scope["layout"])
    valid(result["model"]==control["model"] and plan["scope"]==base["scope"]==scope and
          plan["summary"]==base["summary"] and plan["requests"].keys()==base["requests"].keys(),
          "changed_source")
    def guard():
        current()
        valid(head==desk.last(BASE/ca.STATUS) and register==desk.last(BASE/rr.STATUS),"different_head")
    summary = {}
    for n,request in plan["requests"].items():
        guard()
        valid(request[0]==base["requests"][n][0],"changed_focus")
        item = items[int(n)-1]
        ed = item["edition"]
        packets = []
        edition,_ = select(int(n),{item["work"]},packets=packets)
        point = index["index"][ed]
        part = ui.artifact(point["part"])
        rows = []
        for trial in (control,result):
            if n in trial["holds"]:
                valid(ed not in trial["books"],"held_visible")
                rows.append(None)
                continue
            row, = trial["books"][ed]
            card, = ca.cards(edition.view,part,ui.artifact(point["register"]),packets,authority["contexts"],
                             trial,ui.artifact,"",watch)
            valid(request[0]==row["window"] and key(row)==card["id"],"lost_window")
            rows.append(row)
        old,new = rows
        stats = quantify(new,old,ui.artifact) if new else {}
        summary[n] = dict(old_complete=old is not None,complete=new is not None,counts=stats)
        print(n,summary[n],flush=True)
    guard()
    valid(sum(r["counts"].get("repeated",0) for r in summary.values())==result["counts"].get("repeated",0)
          and sum(r["counts"].get("model_calls",0) for r in summary.values())==result["counts"]["calls"],
          "wrong_total")
    record = dict(comparison=args.comparison,control=plan["control"],code=sha(Path(__file__)),
                  cases=summary,publication=False,academic_acceptance=None)
    store.put(key(record),record)
    valid(ui.artifact(key(record))==record,"unreadable")
    guard()
    print("matched",key(record))


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--comparison",required=True)
    args = cli.parse_args()
    safe(lambda:protected("argument-stability",False,lambda check,store:run(check,store,args)))
