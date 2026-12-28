"""Independently inspect a held proposal against its raw sentences, including page joins."""
import re

from ..academic_reading import digest, ensure
from . import continuous_focus as focus, clause_review as prior

VERSION = "continuous-clauses-1"
cn = focus.cn
cr = focus.cr


def sections(book, rows):
    """Preserve the original trial's clause codes and explicit parent for each fragment."""
    body, parts = [], {}
    for index,row in enumerate(rows,1):
        text = "".join(book.verify(row.proof))
        offset = 0
        for endmark in re.finditer(r"[，,；;：:。！？!?]+[”’」』）)]*|\Z",text):
            end = endmark.end()
            if text[offset:end].strip():
                code = str(len(body)+1)
                body.append([code,str(index),text[offset:end]])
                part = cn.narrow(book,row.proof,offset,end)
                parts[code] = (str(index),part,row.proof)
            offset = end
        ensure(offset==len(text),"lost_clause")
    return body, parts


def request(book, rows, a, b, model, initial):
    prior_request = focus.request(book,rows,a,b,model)
    raw = cr.rv.reply(prior_request,model,initial)
    ensure(raw["释义"].strip() and raw["问题"].strip() and
           any(set(raw[k]) & set(raw[j]) for j in prior.ROLES for k in prior.ROLES if j!=k),"no_conflict")
    body,parts = sections(book,rows[a:b])
    ensure(1<=len(body)<=120,"needs_smaller_context")
    options = ["无",*parts]
    data = dict(待核释义=raw["释义"], 覆盖选项=list(prior.GRADES), 无对应短码="无", 原文=body)
    au = cn.au
    schema = au._object(**{k:au._enum(options) for k in prior.ROLES},
                        覆盖=au._enum(prior.GRADES), 疑点=au._text(100))
    return cr.rv.call(book,model,[VERSION,digest(initial)],prior.TASK,data,schema,260)


def bind(book, run, rows, a, b, model, roles, initial, answer):
    held = focus.bind(book,run,rows,a,b,model,roles,initial)
    ensure(held["holds"]==[[0,"multiple_roles_need_clauses"]] and not held["nodes"],"not_held")
    req = request(book,rows,a,b,model,initial)
    raw = cr.rv.reply(req,model,answer)
    ensure(type(raw) is dict and raw.keys()==req[3]["properties"].keys() and
           raw["覆盖"] in prior.GRADES and type(raw["疑点"]) is str and
           len(raw["疑点"])<=100 and "\x00" not in raw["疑点"],"invalid_review")
    _,parts = sections(book,rows[a:b])
    selected, seen, parents, concerns = [], set(), set(), set()
    source = initial["reply"]
    for k,use in prior.ROLES.items():
        code = raw[k]
        ensure(type(code) is str and (code=="无" or code in parts),"wrong_clause")
        if code=="无":
            if source[k]:
                concerns.add("unrecovered_"+use)
            continue
        if code in seen:
            concerns.add("same_clause")
        seen.add(code)
        n,part,parent = parts[code]
        parents.add(n)
        if n not in source[k]:
            concerns.add("different_sentence")
        selected.append(dict(role=use,ref=part,parent=parent))
    if raw["覆盖"]!=prior.GRADES[0] or raw["依据"]=="无":
        concerns.add("weak_basis")
    _,context = cr.context(book,rows,a,b)
    record = dict(input=req[0],original=held["input"],response=digest(answer),
                  statement=source["释义"],question=source["问题"],coverage=raw["覆盖"],concern=raw["疑点"],
                  selected=selected,same_sentence=len(parents)<len(seen),flags=sorted(concerns),
                  dependencies=list(dict.fromkeys([v["id"] for v in context]+[v["ref"]["id"] for v in selected])),
                  state="held",voice="未明",approval="unreviewed",publication_eligible=False,retrieval_eligible=False)
    return dict(record,id=digest([VERSION,record]))
