"""A matched test of explicit category words. Disagreement never edits a source."""
from ..academic_reading import ensure
from . import voice_probe as vp

VERSION = "speaker-polarity-words-1"


def render(section, invert):
    prompt, body, shape = vp.render(section,"compact",invert)
    words = {k:list(v.values()) for k,v in body["选项"].items()}
    for obj in shape["properties"].values():
        for name, choices in words.items():
            obj["properties"][name] = vp.dr._enum(choices)
    prompt = prompt.replace("所给选项对应的一个字母","所给中文选项的原词")
    ensure("字母" not in prompt and "选项的原词" in prompt,"instruction_drift")
    return prompt,dict(body,选项=words),shape


def decode(section,invert,reply):
    _, body, _ = render(section,invert)
    ensure(type(reply) is dict and set(reply)==set(body["原句"]),"different_slots")
    rows = []
    for sid,_,_ in section["focus"]:
        row = reply[str(sid)]
        ensure(type(row) is dict and row.keys()==vp.FIELDS.keys()
               and all(v in body["选项"][k] for k,v in row.items()),"different_terms")
        rows.append([row["声音"],row["极性"]])
    return rows


def differences(left,right):
    ensure(len(left)==len(right)>0,"empty_comparison")
    pairs = list(zip(left,right,strict=True))
    for a,b in pairs:
        for row in (a,b):
            ensure(len(row)==2 and row[0] in vp.dr.VOICES and row[1] in vp.dr.POLARITY,"unrecognized")
    return dict(n=len(pairs), voice=sum(a[0]==b[0] for a,b in pairs),
                polarity=sum(a[1]==b[1] for a,b in pairs), joint=sum(a==b for a,b in pairs),
                known=sum(a==b and "未明" not in a for a,b in pairs),
                unknown_left=sum("未明" in a for a in left),unknown_right=sum("未明" in a for a in right))
