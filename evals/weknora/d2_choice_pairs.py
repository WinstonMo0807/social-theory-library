"""Previously unused paired controls. Never provide labels, pair IDs or rule outputs to the reader."""
from d2_choice_run import main,fingerprint


def cases():
    return [
        ("theory", ("季川",), [
            ("理论家季川认为，承认构成了共同体的基础。",dict(speaker="季川",mode="转述")),
            ("我主张，季川的理论没有说明共同体如何形成。",dict(speaker="",voice="作者",mode="自述"))]),
        ("attribution", ("孟庭","林原"), [
            ("在评述孟庭的著作时，林原提出礼物也会产生义务。",dict(speaker="林原",mode="转述")),
            ("在评述林原的著作时，孟庭提出礼物也会产生义务。",dict(speaker="孟庭",mode="转述"))]),
        ("response", ("程森",), [
            ("研究者程森指出职业分化促成合作，我不同意这一解释。",dict(speaker="程森",polarity="肯定",attitude="反对")),
            ("研究者程森指出职业分化促成合作，我赞成这一解释。",dict(speaker="程森",polarity="肯定",attitude="赞同"))]),
        ("material", ("顾婉",), [
            ("被访者顾婉说：“我们不在集市上交易。”",dict(speaker="顾婉",voice="受访者",mode="引语",polarity="否定")),
            ("我认为，顾婉的叙述不能代表整个街区。",dict(speaker="",voice="作者",polarity="否定"))]),
        ("translation", ("沈杭",), [
            ("译者注：此处保留沈杭版的旧译名。",dict(speaker="",voice="译者")),
            ("译者沈杭写道：“这里的群体以亲属为界。”",dict(speaker="沈杭",mode="引语"))]),
        ("english", ("Rosa Bell",), [
            ("Rosa Bell argues that collective memory does not imply consensus.",dict(speaker="Rosa Bell",polarity="否定")),
            ("I argue that Rosa Bell overlooks the role of public rituals.",dict(speaker="",voice="作者",mode="自述"))])]


def run(check,store,reader):
    from catalog.services.academic_reading import digest,ensure
    from catalog.services.retrieval import speaker_choice as sc
    pairs=[]
    for group,names,items in cases():
        for text,expected in items:
            packet,shape=sc.sr.packet(text,people=names)
            ensure(set(packet["people"].values())==set(names),"unavailable_options")
            pairs.append((digest(text),group,packet,shape,expected))
    pairs.sort(key=lambda x:x[0])
    design=dict(artificial=True,code=fingerprint(__file__),identity=reader.profile(),
                cases=[digest(r) for r in pairs],order="alternating",arms=list(sc.ARMS))
    seal=digest(design)
    store.put(seal,design)
    print("sealed",seal,flush=True)
    data={a:[] for a in sc.ARMS}
    receipts=[]
    for i,(source,group,packet,shape,expected) in enumerate(pairs):
        for arm in (sc.ARMS if i%2==0 else reversed(sc.ARMS)):
            result=reader.read("choice-control",arm,packet,shape,source,check)
            if result is None:
                return dict(seal=seal,pending=len(pairs)*2-len(receipts))
            key,raw,answer=result
            receipts.append(dict(id=source,arm=arm,key=key,reply=digest(raw)))
            observed=dict(answer,speaker=packet["people"].get(answer["speaker"],""))
            data[arm].append(dict(id=source,expected=expected,observed=observed,group=group))
        if i%2:
            print("validated",len(receipts),flush=True)
    ensure(len({r["key"] for r in receipts})==24,"duplicate_reply")
    scores={k:sc.field_counts(rows) for k,rows in data.items()}
    record=dict(seal=seal,scores=scores,receipts=receipts,expert_grade=None)
    check()
    store.put(digest(record),record)
    return dict(receipt=digest(record),scores=scores)


if __name__=="__main__":
    main("choice-control",run,6)
