"""Deterministic cues for attribution review. No implicit person, citation, or stance."""
import re
from ..academic_reading import digest,ensure
from . import report_origin as origin, reported_passages as rp

VERSION = "introductions-1"
BREAK = re.compile(r"[。！？!?；;：:，,、”“「」『』]")
TITLE = re.compile(r"《([^《》\n]{1,80})》")
LEAD = re.compile(r"^(?:正如|据|按|例如|但|而|如)?(?P<subject>[\u3400-\u9fff·]{1,9}?)(?:也曾|曾经|曾|却|也|还|就|又|明确|这样|进一步|接着|曾这样|所)?$")
ROLE = re.compile(r"^(?P<actor>[\u3400-\u9fff·]{1,9}?)(?:对|向)(?P<to>[\u3400-\u9fff·]{1,8})$")
UNSAFE = re.compile(r"由于|因而|据|如果|可以|或者|换句|一般|虽然|所以|为什么|怎么|不是|没有|不曾|有人|据说|所|着|了|在|的|是|都|从|认为|指出|对|向|与|使|给|为|听|并|请|让|这样|来说|可见|譬如|比如|简单|也就是|换言|应该|不|常常|这里|因此|由此|需要")


def offset(ref, marker):
    total=0
    for s in ref["segments"]:
        if s["page_number"]==marker[0] and s["start"]<=marker[1]<s["end"]:
            return total+marker[1]-s["start"]
        total+=s["end"]-s["start"]
    raise ValueError("outside_context")


def inspect(book,record,context):
    ensure(record["passage"]==context["quote"],"unrelated")
    fields=[]
    for frame in record["frames"]:
        ref=context[frame["side"]]
        verb=frame["reporting"]
        if not ref:
            continue
        text="".join(book.verify(ref))
        begin=offset(ref,origin.coords(verb))
        stop=begin+len("".join(book.verify(verb)))
        ensure(origin.cn.narrow(book,ref,begin,stop)==verb,"wrong_verb")
        prefix=text[:begin]
        end=max((m.end() for m in re.finditer(r"[。！？!?；;]",prefix)),default=0)
        def add(kind,a,b):
            if a<b and text[a:b].strip():
                fields.append(dict(kind=kind,ref=origin.cn.narrow(book,ref,a,b),reporting=verb["id"]))
        add("introduction",end,stop)
        for m in TITLE.finditer(prefix,end):
            add("title",m.start(),m.end())
        if frame["speaker"] or frame["side"]!="before":
            continue
        edge=max((m.end() for m in BREAK.finditer(prefix)),default=0)
        # A left-truncated phrase is not a grammatical subject.
        if not edge and len(text)>=180:
            continue
        index=[n for n in range(edge,begin) if not text[n].isspace()]
        value="".join(text[n] for n in index)
        if not value:
            continue
        def capture(kind,match,group):
            a,b=match.span(group)
            add(kind,index[a],index[b-1]+1)
        recipient=ROLE.fullmatch(value)
        if recipient:
            if not UNSAFE.search(recipient["actor"]):
                capture("subject",recipient,"actor")
            capture("recipient",recipient,"to")
            continue
        candidate=LEAD.fullmatch(value)
        if candidate and len(candidate["subject"])>=2 and not UNSAFE.search(candidate["subject"]):
            capture("subject",candidate,"subject")
    links=[p["id"] for p in context.values() if p]+[v["ref"]["id"] for v in fields]
    data=dict(source=VERSION,fields=fields,parent=record["id"],edition=book.source["edition"],
              refs=list(dict.fromkeys(links)),state="machine_candidate",speaker_verified=False,
              retrieval_eligible=False,publication_eligible=False)
    return dict(data,id=digest(data))


def graph(book,record,context,draft,*,withdrawn=()):
    base=rp.graph(book,[record])
    ensure(draft==inspect(book,record,context),"altered_introduction")
    refs=set(draft["refs"]).union(base.nodes[record["id"]]["refs"])
    node=dict(draft,kind="introduction",parents=[record["id"]])
    return rp.ResearchLinks([*base.nodes.values(),node],refs,withdrawn=withdrawn)
