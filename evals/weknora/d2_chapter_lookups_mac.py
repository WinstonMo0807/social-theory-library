"""Exercise actual signed lookup code, the existing test principals and the Swift response decoder."""
from collections import Counter,defaultdict
from pathlib import Path
from unittest.mock import patch
import os


def exercise(root,view,inspect,deny,eds,reader,targets,check):
    from catalog.services.academic_reading import ensure
    import chapter_lookup_desk as local
    ensure(all(Path(m.__file__).resolve().is_relative_to(root) for m in (local,local.look)),"outside_bundle")
    state=view.increment(view.current())
    words=view.MentionIndex(view.vocabulary(set()))
    head,report=local.catalog(state,view.last(view.CHECKED),words)
    ensure(head["checkpoint"]==os.environ["LOOKUP_CHECKPOINT"] and report and
           report["books"].keys()==set(eds+targets),"wrong_report")
    counts=Counter()
    mode="chapter_lookups"
    distribute=local.distribute
    def verify_order(book,groups):
        raw=list(groups)
        spread=distribute(book,raw)
        def form(g):
            return "".join(book.verify(g[0][1]["other"]))
        def prior(g):
            return min(list(local.CUES).index(n["cue"]) for n,_ in g),not g[0][0]["listed"],-len(form(g))
        initial=sorted(raw,key=prior)
        sequence=[form(g) for _,_,g in spread]
        first=min(len(set(sequence)),6)
        ensure(len(set(sequence[:6]))==first and
               Counter(n["id"] for g in raw for n,_ in g)==
               Counter(n["id"] for _,_,g in spread for n,_ in g),"lost_choice")
        tally=Counter(sequence)
        seen=Counter()
        for i,total,g in spread:
            seen[form(g)]+=1
            ensure(tally[form(g)]==total and seen[form(g)]==i,"wrong_count")
        counts.update(directions=1,before=len({form(g) for g in initial[:6]}),after=first,
                      candidates=len(spread),distinct=len(tally))
        return spread
    tested=set()
    def show(selected,**args):
        scope=tuple(sorted(selected))
        if not args and scope not in tested:
            tested.add(scope)
            with patch.object(local,"distribute",side_effect=verify_order):
                result=inspect(selected,mode=mode,**args)
        else:
            result=inspect(selected,mode=mode,**args)
        for row in result["blocks"]:
            parts=defaultdict(list)
            for p in row["proofs"]:
                parts[p["role"]].append(p)
            def literal(k):
                return "".join(p["exact"] for p in parts[k])
            word=literal("出发原词")
            left=literal("初选依据")
            other=literal("另处原句")
            ensure(word and word==literal("相同写法") and word in left and left in literal("出发原句")
                   and word in other and "待核" in row["kind"],"unbound")
            a=parts["出发原词"][0]["edition"]
            b=parts["相同写法"][0]["edition"]
            ensure(set(selected)=={a,b} and a in eds and all(
                p["edition"]==(a if role.startswith("出发") or role=="初选依据" else b)
                for role,batch in parts.items() for p in batch),"wrong_pair")
            cues=[role for role in parts if role.startswith("原字提示")]
            ensure(cues and all(literal(k) and literal(k) in other for k in cues),"moved_cue")
            if os.environ.get("ROLE_AUDIT"):
                ensure("出发 · " in row["text"] and "另处 · " in row["text"],"missing_check")
                for k in parts:
                    if k.startswith("出发同分句提示"):
                        ensure(literal(k) in left,"moved_start")
                if "两端都有近处提示" in row["text"]:
                    ensure(any(k.startswith("出发同分句提示") for k in parts) and
                           "另处 · 与原词同分句" in row["text"],"no_nearby")
                    counts.update(both_nearby=1)
                for prefix,source in (("出发",literal("出发原句")),("另处",other)):
                    for x,y,_ in local.ranges.roles.LABELS.values():
                        u,v=prefix+" · "+x,prefix+" · "+y
                        if u in parts or v in parts:
                            ensure(literal(u) and literal(v) and literal(u) in source and literal(v) in source
                                   and (word in literal(u) or word in literal(v)),"incorrect_role")
                            counts.update(directions_checked=1)
            counts.update(cards=1,comparisons=int(a!=b),within=int(a==b),cues=len(cues),
                          split=int(len(parts["另处原句"])>1))
        return result
    shelf=show([])
    ensure({r["id"] for r in shelf["shelf"]}==set(eds+targets) and not shelf["blocks"],"scope")
    deny(eds[:1],reader,mode=mode)
    deny(eds[:3],mode=mode)
    deny(eds[:1]*2,mode=mode)
    deny(eds[:1],mode=mode,decision={})
    deny(["other"],mode=mode)
    ensure(not show(targets[:2])["blocks"],"unselected_origin")
    for ed in eds:
        check()
        data=show([ed])
        ensure(data["blocks"] and data["cursor"],"no_page")
        counts.update(books=1)
        if counts["books"]==1:
            token=data["cursor"]
            cursor=[token[k] for k in ("ordinal","edition","stamp")]
            deny([ed],mode=mode,query="换筛选",cursor=cursor)
            deny([ed,targets[0]],mode=mode,cursor=cursor)
            deny([ed],mode="unit_links",cursor=cursor)
            page=show([ed],cursor=cursor)
            ensure(page["blocks"] and not {v["id"] for v in data["blocks"]}.intersection(
                   v["id"] for v in page["blocks"]),"repeated")
            first=data["blocks"][0]
            word="".join(p["exact"] for p in first["proofs"] if p["role"]=="相同写法")
            ensure(first["id"] in {v["id"] for v in show([ed],query=word)["blocks"]},"lost_term")
        dest=next(t for t in targets if ed in view.artifact(*report["books"][t]["table"])["table"]["by_origin"])
        pair=show([ed,dest])
        ensure(pair["blocks"],"no_target")
        if counts["books"]==1:
            ensure(show([dest,ed])==pair,"pair_reordered")
        print("checked lookups",counts["books"],counts["cards"],flush=True)
    if os.environ.get("ROLE_AUDIT"):
        from hashlib import sha256
        roles=local.ranges.roles
        audit=view.artifact(os.environ["ROLE_AUDIT"])
        ensure(Path(roles.__file__).resolve().is_relative_to(root)
               and audit["inputs"]["code"][0]==sha256(Path(roles.__file__).read_bytes()).hexdigest()
               and audit["inputs"]["protocol"]==roles.VERSION and audit["state"]=="review_only"
               and audit["inputs"]["ranges"]==local.ranges.current()[0]["checkpoint"]
               and audit["inputs"]["lookup"]==head["checkpoint"],"wrong_role_code")
        stats={ed:view.artifact(*v) for ed,v in audit["books"].items()}
        for metric,phrase in (("groups_role","原词位于待核的"),("groups_both_cues","两端都有近处提示")):
            dest=max(targets,key=lambda e:stats[e]["counts"].get(metric,0))
            ensure(stats[dest]["counts"][metric]>0,"empty_control")
            for start in eds:
                selected=show([start,dest],query=phrase)["blocks"]
                if selected:
                    ensure(all(phrase in row["text"] for row in selected),"ignored_filter")
                    break
            else:
                raise AssertionError("missing_target")
        for role in ("qualifies","distinguishes"):
            dest=max(stats,key=lambda e:stats[e]["labels"].get(role,0))
            phrase="句内候选 · "+roles.LABELS[role][0]
            selected=inspect([dest],mode="range_words",query=phrase)["blocks"]
            ensure(selected and all(phrase in row["text"] for row in selected),"role_filter")
            counts.update(local_roles=len(selected))
        actual=local.ranges.current
        pinned=actual()
        with patch.object(local.ranges,"current",side_effect=[pinned,({},*pinned[1:])]):
            deny(eds[:1],mode=mode)
        ensure(counts["both_nearby"] and counts["directions_checked"],"missing_comparisons")
    with patch.object(local,"last",return_value={}):
        off=show(eds[:1])
        ensure(not off["blocks"] and "尚无匹配" in off["message"],"stale_catalog")
    actual=view.last
    with patch.object(view,"last",side_effect=lambda p:{} if p==view.CHECKED else actual(p)):
        ensure(not show(eds[:1])["blocks"],"unchecked")
    with patch.object(local,"last",side_effect=[head,{}]):
        deny(eds[:1],mode=mode)
    ensure(local.catalog(state,view.last(view.CHECKED),words)==(head,report),"restoration")
    return dict(stamp=head["checkpoint"],counts=dict(counts))
