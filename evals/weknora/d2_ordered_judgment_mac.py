"""Read-only layer checks. No real source decision is synthesized or submitted."""
from collections import Counter
import os
from pathlib import Path
from unittest.mock import patch


def simulated_form(local,check):
    """Only invented words, a non-user identity and an in-memory receipt sink."""
    from catalog.services.academic_reading import Volume,Page,digest,ensure
    oc=local.review.oc
    text="只有天气晴好，船队才会出发。"
    source=dict(work="test",edition="sample",revision="fixture",pages=1,
                asset="00000000-0000-4000-8000-000000000001",rev="00000000-0000-4000-8000-000000000002")
    book=Volume(source,[Page(1,"mock","1",text,digest(text))],[])
    plan=book.plan(check,780)
    run=dict(first=0,stop=1,group=plan["parts"][0]["group"],start=[1,0],end=[1,len(text)])
    rows=list(oc.cr.lines(book,plan,run,check))
    primary=oc.cr.request(book,rows,0,1,"fixture")
    packet=oc.Packet(0,0,0,1,primary[0],digest("old"),((rows[0].proof["id"],"限定"),))
    key,task,body,shape,limit=oc.request(book,rows,0,1,"fixture")
    unit=dict(类别="理论限定",问题="谁能出发？",释义="船队出发有天气条件。",范围="虚构示例",
              发言="未明",语气="肯定",依据=["2"],限定=["1"],反证=[],修正=[],举例=[])
    raw=dict(input=key,model="fixture",request=digest(["fixture",task,body,shape,limit]),
             reply=dict(判断=[unit],待查=""))
    record=oc.bind(book,rows,packet,0,1,"fixture",raw)
    view=oc.project(book,[record])
    fake={}
    root=Path("memory-fixture")
    def show(actor):
        return list(local.first(root,actor,book,"测试",[record],view,"",check))
    with patch.object(local,"last",side_effect=lambda p:fake.get(p,{})),\
         patch.object(local,"record_first",side_effect=lambda p,d:fake.update({p:d})):
        first=show("fixture-a")
        sample=first[0]
        stamp=digest("sample")
        response=dict(id=sample["id"],stamp=stamp,checked=True,grade="原意相符",voice="未明",
                      stance="肯定",speaker=0,scope=1,roles=["限定","直接依据"],seconds=1.25)
        for changed in [dict(id="fake"),dict(stamp="other"),dict(checked=False),dict(scope=3),
                        dict(scope=True),dict(grade="批准"),dict(roles=["直接依据"]),dict(seconds=-1),
                        dict(adjudicated=True),dict(voice="other")]:
            try:
                local.save(root,first,dict(response,**changed),stamp)
            except ValueError:
                continue
            raise AssertionError
        ensure(not fake,"unexpected_write")
        local.save(root,first,response,stamp)
        saved=show("fixture-a")[0]
        other=show("fixture-b")[0]
        ensure(not saved["judgment"] and "我的初评" in saved["text"] and other["judgment"]
               and "我的初评" not in other["text"] and saved["id"]!=other["id"] and
               len(fake)==1 and next(iter(fake.values()))["adjudicated"] is False,"personal_scope")
        try:
            local.save(root,[saved],response,stamp)
        except ValueError:
            return dict(invalid=10,isolation=True,replace_rejected=True)
        raise AssertionError


def exercise(root,view,inspect,deny,eds,reader,targets,page,report,check):
    from catalog.services.academic_reading import ensure
    import unit_judgment as local
    ensure(all(Path(m.__file__).resolve().is_relative_to(root) for m in (view.review,local)),"unbundled")
    head,review=view.review_head(page,report)
    ensure(review and head["checkpoint"]==os.environ["REVIEW_CHECKPOINT"],"stale")
    counts=Counter()
    labels=Counter()
    def browse(selection,mode,query=""):
        seen=set()
        params=dict(mode=mode,query=query)
        while True:
            check()
            a=inspect(selection,**params)
            if mode=="unit_reviews":
                ensure("人工未核" in a["message"] and "不能据此" in a["message"],"unsafe_message")
            for b in a["blocks"]:
                ensure(b["id"] not in seen,"repeated_id")
                seen.add(b["id"])
                yield b
            p=a.get("cursor")
            if not p:
                break
            cursor=[p[k] for k in ("ordinal","edition","stamp")]
            if "cursor" not in params and not query:
                deny(selection,mode=mode,query="edited",cursor=cursor)
                deny(selection,mode="units",cursor=cursor)
            params["cursor"]=cursor

    for mode in ("unit_first","unit_reviews"):
        deny(eds[:1],reader,mode=mode)
        deny(targets[:1],mode=mode)
        deny(eds[:3],mode=mode)
        ensure(not inspect([],mode=mode)["blocks"],"default_scope")
    deny(eds[:1],mode="unit_reviews",decision={})
    with patch.object(local,"last",return_value={}),patch.object(local,"record_first",side_effect=AssertionError):
        deny(eds[:1],mode="unit_first",decision={})
    for ed in eds:
        count=report["books"][ed]["counts"]["proposals"]
        with patch.object(local,"record_first",side_effect=AssertionError),\
             patch.object(view,"review_head",side_effect=AssertionError),\
             patch.object(local,"last",return_value={}):
            # Simulate no previous personal decision. Do not inspect anyone's saved responses.
            masked=list(browse([ed],"unit_first"))
            for b in masked:
                ensure(b["kind"]=="原文初评 · 尚未记录" and b["text"].startswith("待查机器释义 · ")
                       and "→" not in b["kind"] and b["judgment"] is not None,"revealed")
                roles={p["role"] for p in b["proofs"]}
                expected={"分句 "+str(n+1) for n in range(b["judgment"]["size"])}
                ensure({s for s in roles if not s.endswith(" · 原句与上下文")}==expected,"original_clauses")
                counts.update(masked=1,clauses=len(expected))
            ensure(len(masked)==count,"lost_masked")
        comparisons=list(browse([ed],"unit_reviews"))
        ensure(len(comparisons)==count,"not_all")
        for b in comparisons:
            ensure(b["kind"].startswith("机器复读 · ") and not b.get("judgment"),"mixed")
            if b["id"] in review["books"][ed]["bindings"]:
                ensure("发言身份" in b["text"] and "→" in b["text"],"missing_pair")
                roles={p["role"] for p in b["proofs"] if "→" in p["role"]}
                ensure(roles,"no_roles")
                counts.update(pairs=1,uses=len(roles))
                grade,=[s.split(" · ",1)[1] for s in b["text"].splitlines() if s.startswith("模型整段判读 · ")]
                labels.update(["grade_"+grade])
                counts.update(inconsistent=int("整段与分句冲突" in b["kind"]),
                              shared=int("同段另一释义" in b["text"]),
                              markers=sum("原字 · " in r["role"] for r in b["proofs"]))
                ensure(not any("发言线索" in r or "范围线索" in r for r in roles),"unreliable_position")
        ensure(not {b["id"] for b in masked} & {b["id"] for b in comparisons},"cross_id")
        for b in comparisons:
            prior={p["role"] for p in b["proofs"] if " · 依据 → " in p["role"]}
            kept={s for s in prior if s.endswith("→ 依据")}
            ensure(prior and ("原依据全部改判" in b["text"])==(not kept)
                   and ("原依据部分改判" in b["text"])==(0<len(kept)<len(prior)),"basis_label")
        for label,flag in (("作用分歧","changed_role"),("归属分歧","changed_voice"),
                           ("原依据全部改判","all_changed"),("原依据部分改判","some_changed"),
                           ("归属改判缺出处","unlocated_change")):
            hits={b["id"] for b in browse([ed],"unit_reviews",label)}
            ensure(hits=={b["id"] for b in comparisons if label in b["text"]},"filter")
            counts.update({flag:len(hits)})
    for label,n in labels.items():
        ensure(review["counts"][label]==n,"wrong_grade")
    for flag in ("changed_role","changed_voice"):
        ensure(counts[flag]==review["counts"].get("flag_"+flag,0),"wrong_flag")
    ensure(counts["pairs"]==review["counts"]["reviews"] and counts["uses"]==review["counts"]["clauses"],
           "changed_projection")
    ensure(counts["inconsistent"]==review["counts"].get("flag_inconsistent",0),"conflict_hidden")
    last=view.last
    with patch.object(view,"last",side_effect=lambda p: {} if p==view.REVIEW_LOG else last(p)):
        a=inspect(eds[:1],mode="unit_reviews")
        ensure(not a["blocks"] and "没有匹配" in a["message"],"false_success")
    with patch.object(view,"last",side_effect=lambda p: dict(head,units="outdated") if p==view.REVIEW_LOG else last(p)):
        ensure(not inspect(eds[:1],mode="unit_reviews")["blocks"],"stale_review")
    return dict(checkpoint=head["checkpoint"],counts=dict(counts),labels=dict(labels),
                fixture=simulated_form(local,check))
