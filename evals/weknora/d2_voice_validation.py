"""New matched synthetic passages, separated from the opened input ablation and any library notes."""
from collections import Counter
from hashlib import sha256
from pathlib import Path

from d2_voice_control import main
from d2_voice_inputs import display


def cases():
    # Expected values describe a subset of explicitly controlled features, never paraphrase quality.
    return [
        ("bound", [
            ("征地改变了家庭的收入结构。", dict(polarity="肯定", limit=0)),
            ("只有在兼业家庭中，征地才改变收入结构。", dict(polarity="肯定", limit=1))]),
        ("position", [
            ("本文主张，户籍并非流动的唯一门槛。", dict(voice="作者", mode="自述", polarity="否定")),
            ("本文主张，户籍是流动的唯一门槛。", dict(voice="作者", mode="自述", polarity="肯定"))]),
        ("contrast", [
            ("教授沈青主张习惯法提供了正当性，但我质疑这种看法。", dict(speaker="沈青", attitude="反对", polarity="肯定")),
            ("教授沈青主张习惯法提供了正当性，我完全同意这一观点。", dict(speaker="沈青", attitude="赞同", polarity="肯定"))]),
        ("source", [
            ("与研究者丁澜交换意见后，教授顾茗指出学校也会改变邻里联系。", dict(speaker="顾茗", voice="被引学者")),
            ("与研究者顾茗交换意见后，教授丁澜指出学校也会改变邻里联系。", dict(speaker="丁澜", voice="被引学者"))]),
        ("speech", [
            ("被访者吴原回忆道：“夏天我们会到外地做工。”", dict(voice="受访者", mode="引语", speaker="吴原")),
            ("被访者吴原告诉我，他们夏天会到外地做工。", dict(voice="受访者", mode="转述", speaker="吴原"))]),
        ("english", [
            ("I argue that counting registered households cannot establish kinship ties.", dict(voice="作者", mode="自述", polarity="否定")),
            ("I argue that counting registered households can establish kinship ties.", dict(voice="作者", mode="自述", polarity="肯定"))])]


def run(check,store,serial):
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import source_reading as sr
    matrix=[]
    for label, pair in cases():
        for text,expected in pair:
            request,shape=sr.packet(text,people=("丁澜","吴原","顾茗","沈青"))
            for arm in ("baseline","options"):
                data=request if arm=="baseline" else display(request,shape,arm)
                matrix.append((arm,label,data,shape,expected))
    matrix.sort(key=lambda row:digest(row[2]))
    plan=dict(model=serial.identity,prompt=digest(sr.INSTRUCTION),
              script=sha256(Path(__file__).read_bytes()).hexdigest(),
              protocol=sha256(Path(sr.__file__).read_bytes()).hexdigest(),
              arms=["baseline","options"], ids=[digest(x) for x in matrix], artificial=True)
    seal=digest(plan)
    store.put(seal,plan)
    print("validation",seal,flush=True)
    rows=[]
    for arm,label,data,shape,expected in matrix:
        key=digest([seal,data,shape])
        raw=serial.next("voice-validation",key,data,shape,check)
        if raw is None:
            break
        values=dict(raw,speaker=data["people"].get(raw["speaker"],""))
        rows.append(dict(arm=arm,label=label,key=key,output=digest(raw),
                         errors=[k for k,v in expected.items() if values[k]!=v]))
    pending=len(matrix)-len(rows)
    scores={}
    if not pending:
        ensure(len({r["key"] for r in rows})==24,"duplicate_case")
        for arm in plan["arms"]:
            results=[r for r in rows if r["arm"]==arm]
            passed=Counter(r["label"] for r in results if not r["errors"])
            scores[arm]=dict(exact=sum(passed.values()),pairs=sum(v==2 for v in passed.values()),
                             errors=dict(Counter(k for r in results for k in r["errors"])))
    check()
    record=dict(plan=seal,results=rows,pending=pending,scores=scores,independent_expert=None)
    store.put(digest(record),record)
    return dict(receipt=digest(record),pending=pending,scores=scores)


if __name__=="__main__":
    main(run,"voice-validation")
