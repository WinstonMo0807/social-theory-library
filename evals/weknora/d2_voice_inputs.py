"""Input ablation on four opened controls. Reuse the same local system prompt and schema."""
from collections import Counter
from hashlib import sha256
from pathlib import Path

from d2_voice_control import contrasts, main

PRIOR = "8e8e0d9e424315c0899cae3504b82487c2aeba48042c03abe25edb156872d26b"
VARIANTS = ("options", "whole", "both")


def display(data, shape, variant):
    from catalog.services.academic_reading import ensure
    ensure(variant in VARIANTS, "unknown_treatment")
    packet = {}
    if variant in ("options","both"):
        packet["可选值"] = {k: f["enum"] for k, f in shape["properties"].items() if "enum" in f}
    if variant in ("whole","both"):
        packet["原句"] = "".join(t for _, t in data["focus"])
    return dict(packet, **data)


def run(check, store, serial):
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import source_reading as sr
    prior = store.get(PRIOR)
    ensure(digest(prior)==PRIOR, "original_control")
    original = store.get(prior["seal"])
    ensure(digest(original)==prior["seal"] and original["model"]==serial.identity
           and original["prompt"]==digest(sr.INSTRUCTION)
           and original["code"]["protocol"]==sha256(Path(sr.__file__).read_bytes()).hexdigest(),
           "changed_control")
    keys = dict(prior["replies"])
    matrix = []
    for label, i in (("polarity",1), ("mode",1), ("name",0), ("scope",1)):
        text, expected = dict(contrasts())[label][i]
        data, shape = sr.packet(text, people=("陈宁","何平","周岚"))
        base = digest([prior["seal"],data,shape])
        ensure(keys[base]==digest(store.get(base)), "changed_baseline")
        matrix.append((label, base, data, shape, expected))
    plan=dict(prior=PRIOR, cases=[digest(row) for row in matrix], arms=list(VARIANTS),
              code=sha256(Path(__file__).read_bytes()).hexdigest(), publishable=False)
    seal=digest(plan)
    store.put(seal,plan)
    print("ablation",seal,flush=True)
    outputs=[]
    for variant in ("baseline", *VARIANTS):
        for name, base, data, shape, wanted in matrix:
            if variant=="baseline":
                key=base
                raw=store.get(key)
            else:
                payload=display(data,shape,variant)
                key=digest([seal,base,variant,payload])
                raw=serial.next("voice-input",key,payload,shape,check)
            if raw is not None:
                sr.validate(raw,shape)
                observed=dict(raw,speaker=data["people"].get(raw["speaker"],""))
                outputs.append(dict(arm=variant,task=name,reply=digest(raw),key=key,
                    errors=[k for k,v in wanted.items() if v!=observed[k]],held=raw["kind"]=="待辨"))
    counts={}
    pending=16-len(outputs)
    if not pending:
        for row in outputs:
            c=counts.setdefault(row["arm"],Counter())
            c.update(exact=int(not row["errors"]),held=int(row["held"]))
            c.update(row["errors"])
    report=dict(plan=seal,outputs=outputs,counts=counts,pending=pending,semantic_grade=None)
    check()
    store.put(digest(report),report)
    return dict(receipt=digest(report),pending=pending,counts=counts)


if __name__=="__main__":
    main(run,"voice-input-ablation")
